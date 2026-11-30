"""Export one Excel workbook per mold family from the JSON, using the
MoldFamily template. Windows + desktop Excel only (COM via pywin32); the rest
of the package works without it.

The workbook has array formulas, validation and an INDIRECT chain keyed on the
sheet name, so it must be driven through Excel rather than openpyxl.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .dq import SUPPORTED_SCHEMAS
from .standard import short_mold_id


_UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str) -> str:
    """Make a family code usable as a Windows file name (e.g. 'A/B' -> 'A_B')."""
    return _UNSAFE_FILENAME_CHARS.sub("_", str(name)).strip(" .") or "_"


@dataclass(frozen=True)
class TemplateLayout:
    """Hard-coded coordinates of MoldFamily_(Template).xlsx."""

    summary_sheet: str = "Summary"
    component_sheet: str = "{Component}"
    master_ref_sheet: str = "_Master_Ref"
    vendor_table: str = "_dimVendor"
    factory_table: str = "_dimFactory"
    summary_first_row: int = 7
    summary_last_row: int = 31          # also the styles block rows (R:T)
    inventory_first_row: int = 9
    inventory_last_row: int = 43
    max_vendor_cols: int = 4            # columns B-E
    sheet_name_max: int = 31

    @property
    def summary_capacity(self) -> int:
        return self.summary_last_row - self.summary_first_row + 1

    @property
    def inventory_capacity(self) -> int:
        return self.inventory_last_row - self.inventory_first_row + 1


DEFAULT_LAYOUT = TemplateLayout()


def to_stripped(value):
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def as_number_or_none(value):
    if value is None:
        return None
    try:
        return float(value)
    except Exception:
        return None


_INVALID_SHEET_CHARS = r"[\[\]\:\*\?\/\\]"


def safe_sheet_name(name, max_len: int = 31):
    name = "Sheet" if name is None else str(name)
    name = re.sub(_INVALID_SHEET_CHARS, "-", name).strip()
    if len(name) > max_len:
        name = name[:max_len]
    return name or "Sheet"


def comp_short_id(comp):
    """Short Mold ID (e.g. 'MS-PRI-B') — Excel sheet name and Summary Mold ID column."""
    return short_mold_id(comp.get("type"), comp.get("position"), comp.get("stage"))


def clear_gen_py_cache() -> None:
    """Clear a stale win32com gen_py cache (fixes AttributeError: CLSIDToPackageMap)."""
    import win32com.client.gencache as gencache

    gen_py = Path(gencache.GetGeneratePath())
    if gen_py.exists():
        shutil.rmtree(gen_py, ignore_errors=True)
        gen_py.mkdir(parents=True, exist_ok=True)


# ── Template lookups ────────────────────────────────────────────────────────

def _normalize_table_values(values):
    if values is None:
        return []
    if not isinstance(values, tuple):
        return [[values]]
    if len(values) == 0:
        return []
    if isinstance(values[0], tuple):
        return [list(r) for r in values]
    return [list(values)]


def read_listobject_records(ws, table_name):
    lo = ws.ListObjects(table_name)
    rows = _normalize_table_values(lo.Range.Value)
    if not rows:
        return []
    headers = rows[0]
    return [{headers[i]: row[i] if i < len(row) else None for i in range(len(headers))}
            for row in rows[1:]]


def build_lookup_maps(ws_master, layout: TemplateLayout = DEFAULT_LAYOUT):
    vendor_short_by_id = {}
    for row in read_listobject_records(ws_master, layout.vendor_table):
        vid = to_stripped(row.get("Vendor ID"))
        short = to_stripped(row.get("Vendor Short Name"))
        if vid and short:
            vendor_short_by_id[vid] = short

    factory_name_by_number = {}
    for row in read_listobject_records(ws_master, layout.factory_table):
        number = row.get("Factory Number")
        name = to_stripped(row.get("Factory Name"))
        if number is None or not name:
            continue
        try:
            key = str(int(float(number)))
        except Exception:
            key = str(number).strip()
        factory_name_by_number[key] = name
    return vendor_short_by_id, factory_name_by_number


# ── Pure data shaping ───────────────────────────────────────────────────────

def iter_component_records(fam):
    for mold_id, comp in (fam.get("components") or {}).items():
        for asset in comp.get("assets") or []:
            yield mold_id, comp, asset


def collect_summary_rows(fam, vendor_short_by_id, vendor_location_by_id=None):
    vendor_location_by_id = vendor_location_by_id or {}
    rows = []
    for mold_id, comp, asset in iter_component_records(fam):
        cap = asset.get("capacity") or {}
        vendor_id = to_stripped(asset.get("vendorId"))
        vendor_short = (vendor_short_by_id.get(vendor_id) if vendor_id else None) \
            or to_stripped(asset.get("vendorName")) or ""
        rows.append({
            # Summary col A = short Mold ID; must equal the component sheet name
            "component_code": comp_short_id(comp),
            "sole_type": comp.get("soleType"),
            "component_name": to_stripped(comp.get("componentDescription")),
            "vendor_short_name": vendor_short,
            "location": vendor_location_by_id.get(vendor_id) if vendor_id else None,
            "total_mold_qty": as_number_or_none(asset.get("totalMoldQty")),
            "ownership": to_stripped(asset.get("ownership")),
            "condition": to_stripped(asset.get("condition")),
            "mold_shop": to_stripped(asset.get("moldShopCode")),
            "init_season": to_stripped(asset.get("initSeason")),
            "daily_output": as_number_or_none(cap.get("dailyOutput")),
            "mold_init_cost": as_number_or_none(asset.get("moldCost")),
            "comments": to_stripped(asset.get("comments")),
        })
    return rows


# ── Worksheet writers ───────────────────────────────────────────────────────

def write_summary(ws, family_code, fam, vendor_short_by_id, warnings,
                  vendor_location_by_id=None, layout: TemplateLayout = DEFAULT_LAYOUT):
    first, last = layout.summary_first_row, layout.summary_last_row

    ws.Cells(1, 2).Value = family_code
    styles_by_brand = fam.get("stylesUsingThisFamily") or {}
    brands = list(styles_by_brand.keys())
    ws.Cells(2, 2).Value = ", ".join(brands) if brands else None

    # Clear only key-in columns: A (Mold ID), D (Vendor), H-N (asset/capacity), R-T (styles).
    # B/C/E/F/G are formula or lookup columns — do not touch them.
    ws.Range(f"A{first}:A{last}").ClearContents()
    ws.Range(f"D{first}:D{last}").ClearContents()
    ws.Range(f"H{first}:N{last}").ClearContents()
    ws.Range(f"R{first}:T{last}").ClearContents()

    rows = collect_summary_rows(fam, vendor_short_by_id, vendor_location_by_id)
    if len(rows) > layout.summary_capacity:
        warnings.append(f"{family_code}: Summary rows truncated from {len(rows)} to {layout.summary_capacity}.")
        rows = rows[:layout.summary_capacity]

    if rows:
        end = first + len(rows) - 1
        ws.Range(f"A{first}:A{end}").Value = tuple((r["component_code"],) for r in rows)
        ws.Range(f"D{first}:D{end}").Value = tuple((r["vendor_short_name"] or None,) for r in rows)
        ws.Range(f"H{first}:N{end}").Value = tuple(
            (r["ownership"], r["condition"], r["mold_shop"],
             r["init_season"], r["daily_output"], r["mold_init_cost"], r["comments"])
            for r in rows)

    # Styles block (R:T — style name, outsole flag, midsole flag)
    style_rows = []
    for brand, styles_list in styles_by_brand.items():
        for s in (styles_list or []):
            name = to_stripped(s.get("styleName"))
            if not name:
                continue
            sole_types = s.get("soleTypes") or []
            style_rows.append((name, "Outsole" in sole_types, "Midsole" in sole_types))

    if len(style_rows) > layout.summary_capacity:
        warnings.append(f"{family_code}: Styles truncated from {len(style_rows)} to {layout.summary_capacity}.")
        style_rows = style_rows[:layout.summary_capacity]
    if style_rows:
        ws.Range(f"R{first}:T{first + len(style_rows) - 1}").Value = tuple(style_rows)


def write_component_sheet(ws, family_code, comp, vendor_short_by_id, factory_name_by_number,
                          warnings, layout: TemplateLayout = DEFAULT_LAYOUT):
    short_id = comp_short_id(comp)
    r0, r1 = layout.inventory_first_row, layout.inventory_last_row
    header_row = r0 - 1
    ncols = layout.max_vendor_cols

    ws.Cells(2, 2).Value = family_code
    ws.Cells(3, 2).Value = to_stripped(comp.get("moldId"))
    ws.Cells(4, 2).Value = to_stripped(comp.get("componentDescription")) or None
    ws.Cells(5, 2).Value = to_stripped(comp.get("designCompound")) or None

    # Inventory: A = shoe sizes, B-E = vendor qty columns
    ws.Range(f"A{r0}:E{r1}").ClearContents()

    def vendor_label(a):
        vid = to_stripped(a.get("vendorId"))
        return (vendor_short_by_id.get(vid) if vid else None) or to_stripped(a.get("vendorName")) or ""

    assets = comp.get("assets") or []
    vendor_order = []
    for a in assets:
        label = vendor_label(a)
        if label not in vendor_order:
            vendor_order.append(label)

    if len(vendor_order) > ncols:
        warnings.append(f"{family_code}/{short_id}: Vendor columns truncated from {len(vendor_order)} to {ncols}.")
        vendor_order = vendor_order[:ncols]

    vendor_to_col = {}
    header = [None] * ncols
    for i, value in enumerate(vendor_order):
        vendor_to_col[value] = 2 + i  # B = 2
        header[i] = value if value else None
    ws.Range(f"B{header_row}:E{header_row}").Value = (tuple(header),)

    # Key by full shoe-size pattern, not just base size: entries sharing a base
    # size but with different coverage (["3.5"] vs ["3.5","4","4.5"]) are
    # distinct physical molds and need separate rows.
    pattern_meta: dict = {}
    for asset in assets:
        label = vendor_label(asset)
        if label not in vendor_to_col:
            continue
        col = vendor_to_col[label]
        for entry in asset.get("sizeCoverage") or []:
            shoe_sizes = entry.get("shoeSizes") or []
            if not shoe_sizes:
                continue
            qty = as_number_or_none(entry.get("qty"))
            if qty is None:
                continue
            key = ", ".join(shoe_sizes)
            meta = pattern_meta.setdefault(key, {"base_f": float(shoe_sizes[0]),
                                                 "n": len(shoe_sizes), "qty_by_col": {}})
            meta["qty_by_col"][col] = meta["qty_by_col"].get(col, 0.0) + qty

    # Same base size: 1:1 before 1:3
    patterns = sorted(pattern_meta, key=lambda k: (pattern_meta[k]["base_f"], pattern_meta[k]["n"]))
    if len(patterns) > layout.inventory_capacity:
        warnings.append(f"{family_code}/{short_id}: Inventory rows truncated from "
                        f"{len(patterns)} to {layout.inventory_capacity}.")
        patterns = patterns[:layout.inventory_capacity]
    for row, key in enumerate(patterns, start=r0):
        ws.Cells(row, 1).Value = key
        for col, qty in pattern_meta[key]["qty_by_col"].items():
            ws.Cells(row, col).Value = qty

    # Sourcing rules: H = factory name, K = vendor short name
    ws.Range(f"H{r0}:H{r1}").ClearContents()
    ws.Range(f"K{r0}:K{r1}").ClearContents()
    rules = comp.get("sourcingRules") or []
    if len(rules) > layout.inventory_capacity:
        warnings.append(f"{family_code}/{short_id}: Sourcing rules truncated from "
                        f"{len(rules)} to {layout.inventory_capacity}.")
        rules = rules[:layout.inventory_capacity]

    if rules:
        factory_vals, vendor_vals = [], []
        for rule in rules:
            number = rule.get("factoryNumber")
            if number is None:
                factory_name = None
            else:
                try:
                    key = str(int(float(number)))
                except Exception:
                    key = str(number).strip()
                factory_name = factory_name_by_number.get(key)
            vid = to_stripped(rule.get("vendorId"))
            factory_vals.append((factory_name,))
            vendor_vals.append((vendor_short_by_id.get(vid) if vid else None,))
        end = r0 + len(rules) - 1
        ws.Range(f"H{r0}:H{end}").Value = tuple(factory_vals)
        ws.Range(f"K{r0}:K{end}").Value = tuple(vendor_vals)


# ── Orchestration ───────────────────────────────────────────────────────────

def export_one_family(app, template_abs, family_code, fam, out_path, vendor_short_by_id,
                      factory_name_by_number, vendor_location_by_id=None,
                      layout: TemplateLayout = DEFAULT_LAYOUT):
    warnings: list[str] = []
    wb = app.Workbooks.Open(template_abs)
    try:
        ws_summary = wb.Worksheets(layout.summary_sheet)
        ws_template = wb.Worksheets(layout.component_sheet)

        write_summary(ws_summary, family_code, fam, vendor_short_by_id, warnings,
                      vendor_location_by_id, layout)

        sheet_names = {s.Name for s in wb.Worksheets}
        created: set[str] = set()

        for comp in (fam.get("components") or {}).values():
            # Copy with a single positional Before argument. Named args
            # (Copy(After=...)) are silently dropped by win32com dynamic
            # dispatch — Excel then copies the sheet into a new workbook — and
            # Copy(None, after) passes Before=Null, which Excel treats as
            # "insert before the first sheet". The new sheet is then found by
            # name-set difference, independent of where Excel inserted it.
            before = {s.Name for s in wb.Worksheets}
            ws_template.Copy(wb.Worksheets(wb.Worksheets.Count))
            new_names = [s.Name for s in wb.Worksheets if s.Name not in before]
            if len(new_names) != 1:
                raise RuntimeError(f"{family_code}: worksheet copy failed ({new_names})")
            new_ws = wb.Worksheets(new_names[0])

            # Sheet name = short Mold ID — must match Summary col A for INDIRECT
            base = safe_sheet_name(comp_short_id(comp), layout.sheet_name_max)
            target, n = base, 1
            while target in sheet_names or target in created:
                n += 1
                target = safe_sheet_name(f"{base}_{n}", layout.sheet_name_max)
            new_ws.Name = target
            created.add(target)
            sheet_names.add(target)

            write_component_sheet(new_ws, family_code, comp, vendor_short_by_id,
                                  factory_name_by_number, warnings, layout)

        app.DisplayAlerts = False
        ws_template.Delete()
        app.DisplayAlerts = True
        wb.SaveAs(str(out_path), FileFormat=51)  # 51 = .xlsx
    finally:
        wb.Close(SaveChanges=False)
    return warnings


def export_all_families(json_path, template_path, output_dir, max_families=None,
                        skip_existing=False, layout: TemplateLayout = DEFAULT_LAYOUT,
                        progress=print):
    """Export every family to <output_dir>/<family>.xlsx.

    Returns (written_files, skipped_files, warnings).
    """
    import win32com.client as win32  # Windows + Excel only

    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    if data.get("schemaVersion") not in SUPPORTED_SCHEMAS:
        raise ValueError(f"Expected schemaVersion in {SUPPORTED_SCHEMAS}, "
                         f"got {data.get('schemaVersion')!r} — re-run `mold-data build` first.")
    families = data.get("families") or {}
    if not families:
        raise ValueError("No families found in JSON.")

    vendor_location_by_id = {
        vid: ((v.get("location") or {}).get("name") or (v.get("location") or {}).get("code") or "")
        for vid, v in data.get("reference", {}).get("vendors", {}).items()
    }

    out_dir = Path(output_dir).resolve()
    template_abs = str(Path(template_path).resolve())
    out_dir.mkdir(parents=True, exist_ok=True)

    clear_gen_py_cache()
    app = win32.DispatchEx("Excel.Application")
    app.Visible = False
    app.DisplayAlerts = False

    written, skipped, all_warnings = [], [], []
    total = len(families) if max_families is None else min(len(families), max_families)

    try:
        template_wb = app.Workbooks.Open(template_abs)
        vendor_short_by_id, factory_name_by_number = build_lookup_maps(
            template_wb.Worksheets(layout.master_ref_sheet), layout)
        template_wb.Close(SaveChanges=False)

        for i, (family_code, fam) in enumerate(families.items(), start=1):
            if max_families is not None and i > max_families:
                break
            out_path = out_dir / f"{safe_filename(family_code)}.xlsx"
            if skip_existing and out_path.exists():
                skipped.append(str(out_path))
                progress(f"[{i}/{total}] SKIP {family_code}   ", end="\r", flush=True)
                continue
            progress(f"[{i}/{total}] {family_code}   ", end="\r", flush=True)
            all_warnings.extend(export_one_family(
                app, template_abs, family_code, fam, out_path, vendor_short_by_id,
                factory_name_by_number, vendor_location_by_id, layout))
            written.append(str(out_path))
        progress()
    finally:
        app.Quit()

    return written, skipped, all_warnings
