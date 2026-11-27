"""Build the mold master-data JSON (schema 5.x) from the raw Excel sources.

Pipeline: :func:`build_json` = load -> clean -> lookup maps -> family/component/
asset assembly -> post-passes. Each lookup map is its own function so it can
be tested or reused in isolation.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from . import sources
from .config import BrandConfig, SizingConfig
from .normalize import (
    component_code_from_name,
    none_if_nan,
    normalize_code,
    normalize_location,
    normalize_location_code,
    normalize_mold_code,
    normalize_numeric_or_text,
    pick_col,
    size_columns,
    to_float_or_none,
    to_int_or_none,
)
from .standard import (
    ASSET_STATUSES,
    MOLD_SETS,
    MOLD_TYPES,
    POSITION_NAMES,
    SOLE_TYPE_TO_TYPE,
    STAGES,
    build_mold_id,
    component_description,
    derive_component,
    derive_construction_type,
    is_legacy_family_code,
    normalize_family,
    parse_code_suffix,
    seed_asset_ids,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lookup maps
# ---------------------------------------------------------------------------

def build_vendor_reference_map(vendor_master_df: pd.DataFrame, mold_df: pd.DataFrame,
                               brand: BrandConfig) -> tuple[dict, dict]:
    """Return (vendor_reference_map keyed by Vendor ID, upper short name -> Vendor ID).

    Vendor locations missing from the vendor master are back-filled from the
    mold list (business rule: one vendor = one location, first row wins).
    """
    cols = set(vendor_master_df.columns)
    id_col = pick_col(cols, ["vendor_id", "vendor_no", "factory_id", "supplier_id", "id"])
    short_col = pick_col(cols, ["vendor_short_name", "vendor_shortname", "short_name", "vendor_code", "vendor"])
    full_col = pick_col(cols, ["vendor_name", "vendor_full_name", "supplier_name", "factory_name", "name"])
    loc_col = pick_col(cols, ["location", "country", "vendor_location", "factory_location", "factory_country"])

    def loc_of(raw_loc):
        loc_name = normalize_location(raw_loc, brand.location_aliases) if raw_loc else None
        loc_code = normalize_location_code(loc_name, brand.location_codes) if loc_name else None
        if loc_code:
            return {"code": loc_code, "name": brand.location_names.get(loc_code, loc_name)}
        return None

    vendors: dict = {}
    if id_col is not None:
        for _, vm_row in vendor_master_df.iterrows():
            vendor_id = none_if_nan(vm_row.get(id_col))
            if vendor_id is None:
                continue
            vendor_id = str(vendor_id).strip()
            short_name = none_if_nan(vm_row.get(short_col)) if short_col else None
            full_name = none_if_nan(vm_row.get(full_col)) if full_col else None
            loc_raw = none_if_nan(vm_row.get(loc_col)) if loc_col else None
            vendors[vendor_id] = {
                "name": full_name or short_name,
                "shortName": short_name,
                "location": loc_of(loc_raw),
            }
    else:
        log.warning("vendor_id column not found in Vendor Master — reference.vendors will be empty.")

    name_to_id = {
        info["shortName"].strip().upper(): vid
        for vid, info in vendors.items() if info.get("shortName")
    }

    for _, row in mold_df.iterrows():
        v_name = none_if_nan(row.get("vendor_name"))
        if v_name is None:
            continue
        vid = name_to_id.get(v_name.strip().upper())
        if vid is None or vendors[vid].get("location") is not None:
            continue
        # location is already normalised by clean_mold_list
        loc = loc_of(none_if_nan(row.get("location")))
        if loc:
            vendors[vid]["location"] = loc

    log.info("vendor_reference_map: %d vendors", len(vendors))
    return vendors, name_to_id


def build_style_map(style_df: pd.DataFrame) -> dict:
    """{ moldCode -> { brand -> [{styleName, soleTypes}] } }.

    A style that uses different families for OS vs MS appears under each
    family with the matching soleTypes subset.
    """
    raw: dict = {}
    for _, r in style_df.iterrows():
        brand = none_if_nan(r.get("Brand"))
        style_name = none_if_nan(r.get("Style_Name"))
        if brand is None or style_name is None:
            continue
        for code, sole in ((normalize_mold_code(r.get("Outsole_Name")), "Outsole"),
                           (normalize_mold_code(r.get("Midsole_Name")), "Midsole")):
            if code:
                raw.setdefault(code, {}).setdefault(brand, {}).setdefault(style_name, set()).add(sole)

    out = {
        code: {
            brand: [{"styleName": sn, "soleTypes": sorted(st)} for sn, st in styles.items()]
            for brand, styles in brands.items()
        }
        for code, brands in raw.items()
    }
    log.info("style_map_by_mold: %d mold families", len(out))
    return out


def build_allocation_map(alloc_df: pd.DataFrame) -> dict:
    """{ moldCode -> { componentCode -> [{factoryNumber, vendorId}] } } (per-component sourcing rules)."""
    out: dict = {}
    for _, r in alloc_df.iterrows():
        mold_code = normalize_mold_code(r.get("mold_code"))
        component_code = component_code_from_name(none_if_nan(r.get("sole_part")))
        if mold_code is None or component_code is None:
            continue
        rule = {
            "factoryNumber": none_if_nan(r.get("factory_number")),
            "vendorId": none_if_nan(r.get("vendor_id")),
        }
        rules = out.setdefault(mold_code, {}).setdefault(str(component_code), [])
        if rule not in rules:
            rules.append(rule)
    log.info("allocation_map_by_mold: %d mold families", len(out))
    return out


def build_special_sizing(special_df: pd.DataFrame) -> dict:
    """{ (moldCode, componentCode) -> { moldSize -> [shoeSizes] } }.

    Sheet columns ("Size 7") are shoe sizes; cell values are mold sizes.
    """
    size_cols = [c for c in special_df.columns if str(c).strip().startswith("Size ")]
    out: dict = {}
    for _, r in special_df.iterrows():
        mold_code = normalize_mold_code(r.get("Mold Code"))
        comp_code = component_code_from_name(r.get("Sole Part"))
        if mold_code is None or comp_code is None:
            continue
        mold_to_shoes = out.setdefault((mold_code, str(comp_code)), {})
        for col in size_cols:
            shoe_size = str(col).replace("Size", "").strip()
            mold_size_raw = normalize_numeric_or_text(r.get(col))
            if mold_size_raw is None:
                continue
            try:
                mold_size_f = float(str(mold_size_raw))
            except (ValueError, TypeError):
                continue
            key = str(int(mold_size_f)) if mold_size_f.is_integer() else str(mold_size_f)
            shoes = mold_to_shoes.setdefault(key, [])
            if shoe_size not in shoes:
                shoes.append(shoe_size)
    return out


# ---------------------------------------------------------------------------
# Sizing inference
# ---------------------------------------------------------------------------

def _size_str(v: float) -> str:
    v = round(v, 1)
    return str(int(v)) if v == int(v) else str(v)


def infer_coverage(base_sizes, overrides=None, sizing: SizingConfig | None = None):
    """Infer shoe-size coverage for each base size in a single vendor entry.

    base_sizes : list[float]            sizes where qty is recorded for this vendor
    overrides  : dict[str, list[str]]   manual overrides {size_str: [shoe_sizes]}

    Returns {base_size_str: [shoe_size_str, ...]} if the sizing pattern is
    regular, or None if it cannot be classified (irregular gaps -> quarantine).

    Step detection uses the standard range only:
      uniform step s -> n = round(s / base step) shoe sizes per mold
        step 0.5 -> 1:1, step 1.0 -> 1:2, step 1.5 -> 1:3, ...
      non-uniform -> None;  0 or 1 standard sizes -> assume the base step (1:1)

    Extension sizes (outside the standard range): if the offset from the
    first standard size is a multiple of the step they get the same coverage,
    otherwise a 1:1 fallback.
    """
    sizing = sizing or SizingConfig()
    base = sizing.step
    overrides = overrides or {}

    non_overridden = [m for m in base_sizes if _size_str(m) not in overrides]
    standard = sorted(m for m in non_overridden if sizing.standard_min <= m <= sizing.standard_max)

    if len(standard) >= 2:
        gaps = [round(standard[i + 1] - standard[i], 1) for i in range(len(standard) - 1)]
        if len(set(gaps)) != 1:
            return None
        step = gaps[0]
    else:
        step = base

    n = round(step / base)
    s_min = standard[0] if standard else (min(non_overridden) if non_overridden else None)

    result = {}
    for m in base_sizes:
        key = _size_str(m)
        if key in overrides:
            result[key] = overrides[key]
            continue
        if s_min is not None:
            remainder = round((m - s_min) % step, 9)
            fits = remainder < 1e-9 or abs(remainder - step) < 1e-9
        else:
            fits = True
        count = n if fits else 1
        result[key] = [_size_str(m + base * i) for i in range(count)]
    return result


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

@dataclass
class BuildResult:
    data: dict
    quarantine: pd.DataFrame

    @property
    def asset_count(self) -> int:
        return sum(len(c["assets"]) for f in self.data["families"].values()
                   for c in f["components"].values())


def _quarantine(reason, family, sole_type, component_code, vendor_name, vendor_id, row,
                base_sizes=None, **extra):
    rec = {
        "reason": reason,
        "mold_code": family,
        "sole_type": sole_type,
        "component_code": str(component_code),
        "vendor_name": vendor_name,
        "vendor_id": vendor_id,
        "location": none_if_nan(row.get("location")),
        "base_sizes": base_sizes if base_sizes is not None else [],
    }
    rec.update(extra)
    return rec


def _combined_comment(row):
    comment = none_if_nan(row.get("comments"))
    remark = none_if_nan(row.get("remark"))
    if comment and remark and comment != remark:
        return f"{comment} | {remark}"
    return comment or remark


def build_families(mold_df, brand, vendor_vendors, name_to_id, style_map, alloc_map, special_map):
    """Walk the mold list and assemble the nested families dict + quarantine records."""
    patterns = brand.patterns
    size_cols = size_columns(brand.sizing.column_min, brand.sizing.column_max, brand.sizing.step)

    result = {
        "schemaVersion": brand.schema_version,
        "lastUpdated": date.today().isoformat(),
        "reference": {
            "vendors": vendor_vendors,
            "moldShops": {},
            "moldTypes": MOLD_TYPES,
            "positions": {p: POSITION_NAMES[p] for p in ("PRI", "BOT", "HEEL")},
            "stages": STAGES,
            "assetStatuses": ASSET_STATUSES,
            "moldSets": MOLD_SETS,
        },
        "families": {},
    }
    quarantine: list[dict] = []

    for _, row in mold_df.iterrows():
        mold_code = none_if_nan(row.get("mold_code")) or none_if_nan(row.get("mold_code_note"))
        if mold_code is None:
            continue
        family = normalize_family(mold_code)
        mold_code_key = normalize_mold_code(mold_code)

        sole_type = none_if_nan(row.get("part_name")) or "Unknown"
        component_name = none_if_nan(row.get("component_name"))
        compound = none_if_nan(row.get("compound"))
        component_code = component_code_from_name(component_name)
        if component_code is None:
            continue

        vendor_name = none_if_nan(row.get("vendor_name"))
        mold_shop_name = none_if_nan(row.get("mold_shop"))
        mold_shop_code = normalize_code(mold_shop_name) if mold_shop_name else None
        vendor_id = name_to_id.get(vendor_name.strip().upper()) if vendor_name else None

        if mold_shop_code and mold_shop_code not in result["reference"]["moldShops"]:
            result["reference"]["moldShops"][mold_shop_code] = {"name": mold_shop_name}

        # Legacy -> v3 Mold ID derivation
        parsed = derive_component(component_code, component_name)
        if parsed is None or SOLE_TYPE_TO_TYPE.get(sole_type) != parsed[0]:
            quarantine.append(_quarantine(
                "unmappable_component_code" if parsed is None else "type_mismatch",
                family, sole_type, component_code, vendor_name, vendor_id, row))
            continue
        type_, position, stage = parsed
        mold_id = build_mold_id(family, type_, position, stage)

        fam = result["families"].setdefault(family, {
            "moldFamily": family,
            "designFamily": family,
            "isLegacyCode": is_legacy_family_code(family, patterns),
            "notes": None,
            "stylesUsingThisFamily": {},
            "components": {},
        })
        if not fam["stylesUsingThisFamily"] and mold_code_key in style_map:
            fam["stylesUsingThisFamily"] = style_map[mold_code_key]

        # Component block (Mold ID = product definition layer)
        comp = fam["components"].setdefault(mold_id, {
            "moldId": mold_id,
            "legacyCode": str(component_code),
            "type": type_,
            "position": position,
            "stage": stage,
            "soleType": sole_type,
            "componentDescription": component_description(type_, position, stage),
            "constructionType": None,  # derived in post-pass
            "designCompound": compound,
            "notes": None,
            "sourcingRules": [],
            "assets": [],
        })
        if comp.get("designCompound") is None and compound is not None:
            comp["designCompound"] = compound

        if not comp["sourcingRules"]:
            # Sourcing sheets still speak legacy codes ("Sole Part" = OS1 etc.)
            comp["sourcingRules"] = alloc_map.get(mold_code_key, {}).get(str(component_code), [])

        # Coverage inference (per vendor)
        qty_by_base = {s: to_int_or_none(row.get(s)) for s in size_cols if pd.notna(row.get(s))}
        base_floats = [float(s) for s in qty_by_base]
        overrides = special_map.get((mold_code_key, str(component_code)), {})

        inferred = infer_coverage(base_floats, overrides, brand.sizing)
        if inferred is None:
            quarantine.append(_quarantine(
                "irregular_sizing", family, sole_type, component_code, vendor_name, vendor_id,
                row, sorted(qty_by_base.keys(), key=float)))
            continue  # family and component blocks already created above

        coverage_lens = {len(inferred[b]) for b in qty_by_base}
        if not coverage_lens:
            size_grouping = None
        elif len(coverage_lens) == 1:
            size_grouping = f"1:{coverage_lens.pop()}"
        else:
            size_grouping = "mixed"

        # Mold Set / Revision come from the suffix of the ORIGINAL code
        # (mold_code_note); the corrected family code has the suffix stripped.
        revision, mold_set, suffix_status = parse_code_suffix(
            family, none_if_nan(row.get("mold_code_note")))
        if suffix_status != "ok":
            quarantine.append(_quarantine(
                "unparsed_code_suffix", family, sole_type, component_code, vendor_name,
                vendor_id, row, sorted(qty_by_base.keys(), key=float),
                original_code=none_if_nan(row.get("mold_code_note"))))
            continue

        asset = {
            "assetId": None,  # seeded in post-pass
            "vendorId": vendor_id,
            "moldShopCode": mold_shop_code,
            "moldSet": mold_set,
            "revision": revision,
            "status": None,  # Active/Inactive/In Repair/Retired — to be backfilled
            "ownership": none_if_nan(row.get("mold_ownership")),
            "condition": none_if_nan(row.get("mold_condition")),
            "conditionNote": none_if_nan(row.get("mold_condition_note")),
            "moldCost": to_float_or_none(row.get("a_mold_cost")),
            "initSeason": none_if_nan(row.get("season")),
            "lastDemandSeason": none_if_nan(row.get("last_demand_season")),
            "capacity": {
                "dailyOutput": to_float_or_none(row.get("daily_output")),
                "actualOutput": to_float_or_none(row.get("actual_output")),
            },
            "totalMoldQty": to_int_or_none(row.get("total_mold_qty")),
            "sizeCoverage": [
                {"shoeSizes": inferred[b], "qty": qty}
                for b, qty in sorted(qty_by_base.items(), key=lambda x: float(x[0]))
            ],
            "sizeGrouping": size_grouping,
            "comments": _combined_comment(row),
        }
        if vendor_id is None and vendor_name:
            asset["vendorName"] = vendor_name
        comp["assets"].append(asset)

    return result, quarantine


def apply_post_passes(result: dict) -> None:
    """Derive Construction Type per (family, type) and seed deterministic asset IDs."""
    for fam in result["families"].values():
        # Positions are collected regardless of stage: a blocker is a production
        # stage of the same position, not an extra piece in the assembled sole.
        positions_by_type: dict = {}
        for comp in fam["components"].values():
            positions_by_type.setdefault(comp["type"], set()).add(comp["position"])
        for comp in fam["components"].values():
            comp["constructionType"] = derive_construction_type(positions_by_type[comp["type"]])

    for fam in result["families"].values():
        for mold_id, comp in fam["components"].items():
            seed_asset_ids(mold_id, comp["assets"])

    ids = [a["assetId"] for f in result["families"].values()
           for c in f["components"].values() for a in c["assets"]]
    assert len(ids) == len(set(ids)), "duplicate assetId generated"


def build_json(brand: BrandConfig, data_root: str | Path | None = None,
               raw: sources.RawData | None = None) -> BuildResult:
    """Full build for one brand. Pass `raw` to skip reading Excel (tests)."""
    if raw is None:
        if data_root is None:
            raise ValueError("data_root (DATA_ROOT) is required to read the source workbooks.")
        raw = sources.load_raw(brand, data_root)

    mold_df = sources.clean_mold_list(raw.mold_list, brand)
    style_df = sources.clean_style(raw.style)
    alloc_df = sources.clean_allocation(raw.allocation, brand)
    vendor_df = sources.clean_vendor_master(raw.vendor_master)
    special_df = sources.clean_special(raw.special)

    vendors, name_to_id = build_vendor_reference_map(vendor_df, mold_df, brand)
    result, quarantine = build_families(
        mold_df, brand, vendors, name_to_id,
        build_style_map(style_df), build_allocation_map(alloc_df), build_special_sizing(special_df))
    apply_post_passes(result)
    return BuildResult(result, pd.DataFrame(quarantine))


def write_json(result: dict, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False, default=str)
    return path


def write_quarantine(df: pd.DataFrame, path: str | Path) -> Path | None:
    """Save quarantined rows (list columns are stringified). No-op when empty."""
    if df.empty:
        return None
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = df.copy()
    out["base_sizes"] = out["base_sizes"].apply(lambda v: ", ".join(map(str, v)))
    out.to_excel(path, index=False)
    return path
