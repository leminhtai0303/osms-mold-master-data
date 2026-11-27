"""Data-quality and v3-governance checks over a built mold_data JSON."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd

from .config import BrandConfig
from .standard import parse_mold_id

SUPPORTED_SCHEMAS = ("5.0", "5.1")


def load_data(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if data.get("schemaVersion") not in SUPPORTED_SCHEMAS:
        raise ValueError(
            f"Expected schemaVersion in {SUPPORTED_SCHEMAS}, got {data.get('schemaVersion')!r} "
            "— re-run `mold-data build` first.")
    return data


def iter_assets(family):
    """Yield (mold_id, component, asset_index, asset) over the flat v5 structure."""
    for mold_id, comp in family.get("components", {}).items():
        for i, asset in enumerate(comp.get("assets", [])):
            yield mold_id, comp, i, asset


# ── Data quality checks (I1–I14) ────────────────────────────────────────────

def check_null_vendor_id(family):
    """I1 — asset has null vendorId"""
    return [f"{m} > asset[{i}]" for m, c, i, a in iter_assets(family) if a.get("vendorId") is None]


def check_null_daily_output(family):
    """I5 — asset has null dailyOutput"""
    return [f"{m} > asset[{i}]" for m, c, i, a in iter_assets(family)
            if a.get("capacity", {}).get("dailyOutput") is None]


def check_empty_coverage(family):
    """I7 — asset has an empty sizeCoverage array (no base sizes recorded)"""
    return [f"{m} > asset[{i}]" for m, c, i, a in iter_assets(family) if not a.get("sizeCoverage")]


def check_null_coverage_qty(family):
    """I8 — sizeCoverage entry has null qty"""
    hits = []
    for m, c, i, a in iter_assets(family):
        for j, entry in enumerate(a.get("sizeCoverage", [])):
            if entry.get("qty") is None:
                hits.append(f"{m} > asset[{i}] > sizeCoverage[{j}]: qty=null")
    return hits


def check_total_qty_mismatch(family):
    """I9 — totalMoldQty != sum(sizeCoverage qty values)"""
    hits = []
    for m, c, i, a in iter_assets(family):
        total = a.get("totalMoldQty")
        coverage = a.get("sizeCoverage", [])
        if total is not None and coverage:
            computed = sum(e.get("qty") or 0 for e in coverage)
            if computed != total:
                hits.append(f"{m} > asset[{i}]: declared={total}, sum_coverage_qty={computed}")
    return hits


def check_style_soletype_missing(family):
    """I11 — style lists a soleType that has no component in this family"""
    hits = []
    comp_sole_types = {comp.get("soleType") for comp in family.get("components", {}).values()}
    for brand, styles in family.get("stylesUsingThisFamily", {}).items():
        for style in styles:
            for st in style.get("soleTypes", []):
                if st not in comp_sole_types:
                    hits.append(f"{brand} > {style.get('styleName')}: '{st}' missing from components")
    return hits


def check_vendor_location_mismatch(family, vendor_ref, country_codes):
    """I12 — vendor shortName country suffix contradicts location.code"""
    country_codes = set(country_codes)
    hits = []
    seen_vendors = set()
    for m, c, i, a in iter_assets(family):
        vid = a.get("vendorId")
        if not vid or vid not in vendor_ref or vid in seen_vendors:
            continue
        seen_vendors.add(vid)
        vdata = vendor_ref[vid]
        loc_code = (vdata.get("location") or {}).get("code", "")
        short_name = vdata.get("shortName", "")
        suffix = short_name.split("-")[-1][:2].upper() if "-" in short_name else ""
        if suffix in country_codes and suffix != loc_code:
            hits.append(f"{m} > asset[{i}]: vendor {vid} "
                        f"shortName='{short_name}' but location='{loc_code}'")
    return hits


def check_duplicate_assets(family):
    """I13 — duplicate (vendorId, moldShopCode, initSeason, moldSet, revision) within a component"""
    hits = []
    for mold_id, comp in family.get("components", {}).items():
        seen = {}
        for i, a in enumerate(comp.get("assets", [])):
            key = (a.get("vendorId"), a.get("moldShopCode"), a.get("initSeason"),
                   a.get("moldSet"), a.get("revision"))
            if key in seen:
                hits.append(f"{mold_id}: asset[{seen[key]}] duplicates asset[{i}] — {key}")
            else:
                seen[key] = i
    return hits


def check_orphan_family(family):
    """I14 — no style references this mold family"""
    if not family.get("stylesUsingThisFamily"):
        return ["No styles reference this family"]
    return []


# ── v3 governance checks (I15–I19, docs/reference/ §9) ──────────────────────

def check_invalid_mold_id(family):
    """I15 — component key is not a governed Mold ID, or disagrees with stored fields"""
    hits = []
    family_code = family.get("moldFamily")
    for mold_id, comp in family.get("components", {}).items():
        parsed = parse_mold_id(mold_id)
        if parsed is None:
            hits.append(f"{mold_id}: does not match {{Family}}-{{Type}}-{{Position}}(-B)")
            continue
        if parsed["family"] != family_code:
            hits.append(f"{mold_id}: family segment '{parsed['family']}' != '{family_code}'")
        if comp.get("moldId") != mold_id:
            hits.append(f"{mold_id}: stored moldId '{comp.get('moldId')}' != key")
        for field in ("type", "position", "stage"):
            if comp.get(field) != parsed[field]:
                hits.append(f"{mold_id}: stored {field}='{comp.get(field)}' != '{parsed[field]}' from key")
    return hits


def check_missing_pri(family):
    """I16 — a (family, type) has components but no PRI position"""
    hits = []
    positions_by_type: dict = {}
    for comp in family.get("components", {}).values():
        positions_by_type.setdefault(comp.get("type"), set()).add(comp.get("position"))
    for type_, positions in sorted(positions_by_type.items(), key=str):
        if "PRI" not in positions:
            hits.append(f"{type_}: positions {sorted(positions)} exist but PRI is missing")
    return hits


def check_blocker_without_default(family):
    """I17 — a -B blocker Mold ID has no paired non-B Mold ID"""
    hits = []
    components = family.get("components", {})
    for mold_id, comp in components.items():
        if comp.get("stage") == "Blocker":
            paired = mold_id[:-2] if mold_id.endswith("-B") else mold_id
            if paired not in components:
                hits.append(f"{mold_id}: paired default '{paired}' is missing")
    return hits


def check_ot_not_pri(family):
    """I18 — an OT component uses a position other than PRI"""
    return [
        f"{m}: OT must always be PRI, found {c.get('position')}"
        for m, c in family.get("components", {}).items()
        if c.get("type") == "OT" and c.get("position") != "PRI"
    ]


def check_nonstandard_family_code(family, width_variant_re):
    """I19 — family code is frozen-legacy or carries suspicious suffixes

    Width/gender variants (-E/-4E/-M/-W) are legitimate separate families and
    are allow-listed. Trailing -1/-2/-3 or -A/-B/-C suggest a legacy Revision /
    Mold Set suffix that belongs on the asset record instead.
    """
    code = family.get("moldFamily", "")
    hits = []
    if code != code.strip():
        hits.append(f"'{code}': contains leading/trailing whitespace")
    if family.get("isLegacyCode"):
        hits.append(f"'{code}': non-standard code (frozen legacy — retain, do not replicate)")
    elif not width_variant_re.match(code) and re.search(r"-(\d|[A-D])$", code):
        hits.append(
            f"'{code}': trailing suffix looks like a Revision/Mold Set marker — "
            "should be an asset attribute, not part of the family code")
    return hits


# ── Registry ────────────────────────────────────────────────────────────────

# key -> (label, sheet name)
ISSUES = {
    "I1_null_vendorId":        ("I1 · Null vendorId",              "I1 - Null vendorId"),
    "I5_null_dailyOutput":     ("I5 · Null dailyOutput",           "I5 - Null dailyOutput"),
    "I7_empty_coverage":       ("I7 · Empty sizeCoverage",         "I7 - Empty sizeCoverage"),
    "I8_null_coverage_qty":    ("I8 · Null sizeCoverage qty",      "I8 - Null sizeCoverage qty"),
    "I9_total_qty_mismatch":   ("I9 · totalMoldQty mismatch",      "I9 - TotalQty mismatch"),
    "I11_style_stype_missing": ("I11 · Style soleType missing",    "I11 - Style soleType miss"),
    "I12_vendor_loc_mismatch": ("I12 · Vendor location mismatch",  "I12 - Vendor loc mismatch"),
    "I13_duplicate_assets":    ("I13 · Duplicate assets",          "I13 - Duplicate assets"),
    "I14_orphan_family":       ("I14 · Orphan family",             "I14 - Orphan family"),
    "I15_invalid_mold_id":     ("I15 · Invalid Mold ID",           "I15 - Invalid Mold ID"),
    "I16_missing_pri":         ("I16 · Missing PRI",               "I16 - Missing PRI"),
    "I17_blocker_unpaired":    ("I17 · Blocker without default",   "I17 - Blocker unpaired"),
    "I18_ot_not_pri":          ("I18 · OT not PRI",                "I18 - OT not PRI"),
    "I19_nonstd_family_code":  ("I19 · Non-standard family code",  "I19 - Nonstd family code"),
}
ISSUE_LABELS = {k: v[0] for k, v in ISSUES.items()}
SHEET_NAMES = {k: v[1] for k, v in ISSUES.items()}


def build_checks(data: dict, brand: BrandConfig) -> list[tuple[str, Callable[[dict], list[str]]]]:
    vendor_ref = data["reference"]["vendors"]
    width_re = brand.patterns.width_variant
    return [
        ("I1_null_vendorId", check_null_vendor_id),
        ("I5_null_dailyOutput", check_null_daily_output),
        ("I7_empty_coverage", check_empty_coverage),
        ("I8_null_coverage_qty", check_null_coverage_qty),
        ("I9_total_qty_mismatch", check_total_qty_mismatch),
        ("I11_style_stype_missing", check_style_soletype_missing),
        ("I12_vendor_loc_mismatch",
         lambda f: check_vendor_location_mismatch(f, vendor_ref, brand.country_codes)),
        ("I13_duplicate_assets", check_duplicate_assets),
        ("I14_orphan_family", check_orphan_family),
        ("I15_invalid_mold_id", check_invalid_mold_id),
        ("I16_missing_pri", check_missing_pri),
        ("I17_blocker_unpaired", check_blocker_without_default),
        ("I18_ot_not_pri", check_ot_not_pri),
        ("I19_nonstd_family_code", lambda f: check_nonstandard_family_code(f, width_re)),
    ]


@dataclass
class DQResult:
    df: pd.DataFrame           # per-family counts + details, indexed by family
    count_cols: list[str]

    @property
    def flag_df(self) -> pd.DataFrame:
        """Families with issues, sorted by most issue types hit."""
        idx = self.df[self.df["total_issues"] > 0].sort_values("total_issues", ascending=False).index
        return (self.df.loc[idx, ["total_issues"] + self.count_cols]
                .rename(columns={"total_issues": "Total Issues", **ISSUE_LABELS}))


def run_checks(data: dict, brand: BrandConfig) -> DQResult:
    checks = build_checks(data, brand)
    rows = []
    for family_code, family in data["families"].items():
        row = {"family": family_code, "total_issues": 0}
        for col, fn in checks:
            hits = fn(family)
            row[col] = len(hits)
            row[col + "_detail"] = " | ".join(hits) if hits else ""
            row["total_issues"] += 1 if hits else 0
        rows.append(row)
    df = pd.DataFrame(rows).set_index("family")
    return DQResult(df, [c for c, _ in checks])


def write_report(result: DQResult, path: str | Path) -> Path:
    """Excel report: 'Flag Matrix' sheet plus one sheet per issue with hits."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df = result.df
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        result.flag_df.to_excel(writer, sheet_name="Flag Matrix")
        for col in result.count_cols:
            affected = df[df[col] > 0][[col, col + "_detail"]].copy()
            if affected.empty:
                continue
            affected = (affected
                        .rename(columns={col: "instance_count", col + "_detail": "detail"})
                        .sort_values("instance_count", ascending=False))
            affected.index.name = "family"
            affected.to_excel(writer, sheet_name=SHEET_NAMES[col])
    return path
