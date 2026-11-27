# OSMS Mold Master Data

ETL pipeline and Excel deliverables for sole-mold master data, governed
by the **Bottoming Mold Master Data Standard v3.0/v3.1** in
[`docs/reference/`](docs/reference/) — the source of truth for naming,
hierarchy, and governance rules.

## The standard in one paragraph

Mold data has two layers. The **Mold ID** is the product definition —
`{MoldFamily}-{Type}-{Position}(-B)` with Type ∈ {OS, MS, OT}, Position
∈ {PRI, BOT, HEEL}, and `-B` marking a blocker preform (e.g.
`SA-2301-MS-PRI-B`). The **Physical Asset** is an actual mold at a
vendor (size coverage, mold set, revision, status). Governance: PRI
always exists; BOT/HEEL require PRI; OT is always PRI; every `-B` pairs
with a non-B; legacy non-standard family codes (e.g. `S1612`) are
frozen — retained but never replicated.

## Package

The logic lives in the installable package `src/osms_mold/`; the notebooks
are thin wrappers for exploration. Brand differences (source file/sheet
names, brand filter, family-code prefixes, output suffix, location tables,
sizing range) are in one YAML file per brand.

```
raw Excel (DATA_ROOT) ──mold-data build──► data/mold_data{_brand}.json (schema 5.1)
                                            ├─mold-data dq────► data/dq_issues_by_family{_brand}.xlsx
                                            └─mold-data export► data/output{_brand}/{Family}.xlsx
                                                                (needs Windows + Excel + template)
```

| Module | Purpose |
|--------|---------|
| `config.py` | `BrandConfig` (loaded from YAML), `Workspace` paths |
| `standard.py` | v3 standard: vocabularies, Mold ID, legacy→v3 mapping, asset IDs |
| `normalize.py` | cleaning / normalisation helpers |
| `sources.py` | read + clean the raw workbooks |
| `build.py` | lookup maps, family/component/asset assembly, quarantine |
| `dq.py` | checks I1–I19 + Excel report |
| `export.py` | per-family workbooks via Excel COM (`TemplateLayout` holds template coordinates) |
| `cli.py` | `mold-data` command |

### Adding a brand

Create `my_brand.yaml` (see `src/osms_mold/brands/merrell.yaml` for the keys;
only `name` is required) and run `mold-data build --brand path/to/my_brand.yaml`,
or drop it in a folder named by `MOLD_BRANDS_DIR` and use `--brand my_brand`.

## Repository layout

| Path | Purpose |
|------|---------|
| `src/osms_mold/` | The package (+ built-in brand YAMLs in `brands/`) |
| `tests/` | pytest suite |
| `docs/reference/` | **Authoritative standard** (Definition v3.0 + Standard v3.1) |
| `docs/Mold Data – JSON Structure & Template Changes (v5).md` | JSON schema + template change log |
| `docs/Mold Management Excel – *.md` | Excel design spec, owner guide, user guide |
| `docs/templates/MoldFamily_(Template).xlsx` | Per-family workbook template |
| `notebooks/` | Thin wrappers over the package |
| `scripts/update_template_v3.py` | One-time template migration to v3 naming (already applied) |
| `data/` | Generated artifacts (mostly not tracked) |

## Setup

Requires [uv](https://docs.astral.sh/uv/). `export` additionally needs
Windows with Microsoft Excel (COM).

```
uv sync --extra export     # drop --extra export if you only build / run DQ
```

Create `.env` with the location of the raw source files:

```
DATA_ROOT=<folder containing the mold list and "Mold Capacity Management.xlsm">
```

## Running

```
uv run mold-data build  --brand merrell
uv run mold-data dq     --brand merrell
uv run mold-data export --brand merrell --max-families 3   # omit the limit for all
uv run mold-data all    --brand merrell
uv run pytest
```

Quarantined rows (unmappable codes, irregular sizing, ...) are saved to
`data/quarantine{_brand}.xlsx`. `dq` and `export` refuse a JSON whose
`schemaVersion` is not 5.0/5.1.

## Data-quality & governance checks

`mold-data dq` flags, per family: null vendor IDs (I1),
null daily output (I5), coverage/quantity inconsistencies (I7–I9),
style/component mismatches (I11), vendor-location conflicts (I12),
duplicate assets (I13), orphan families (I14), and the v3 governance
rules — invalid Mold IDs (I15), missing PRI (I16), unpaired blockers
(I17), OT not PRI (I18), and non-standard family codes (I19).

## Notes

- The legacy→v3 component mapping (OS1→OS-PRI, MS2-1→MS-BOT-B, …) lives
  in `src/osms_mold/standard.py`; see §1.7 of the JSON structure doc.
- `scripts/update_template_v3.py` already migrated the template's
  `_dimMoldHierarchies` table and labels; re-running it is harmless but
  unnecessary. If the table is ever refreshed via Power Query, the
  upstream `master_references.xlsx` must carry the same 8 short Mold IDs.
