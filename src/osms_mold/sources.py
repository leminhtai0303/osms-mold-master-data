"""Read and clean the raw Excel inputs. All layout knowledge (file names,
sheet names, column names) comes from the brand config."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .config import BrandConfig
from .normalize import (
    clean_df_col_names,
    normalize_col_name,
    normalize_location,
    normalize_season,
    replace_whitespace,
)

log = logging.getLogger(__name__)

# Target dtypes of the cleaned mold list (columns after clean_df_col_names).
_STR_COLS = [
    "brand", "part_name", "mold_code", "compound", "vendor_name", "location",
    "mold_shop", "season", "last_demand_season", "mold_ownership",
    "mold_condition", "comments", "remark", "actual_output",
]
_FLOAT_COLS = (
    ["a_mold_cost", "daily_output", "total_mold_qty"]
    + [str(x).replace(".0", "") for x in
       [1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5, 5.5, 6, 6.5, 7, 7.5, 8, 8.5, 9, 9.5,
        10, 10.5, 11, 11.5, 12, 17.5, 18]]
)


@dataclass
class RawData:
    mold_list: pd.DataFrame
    vendor_master: pd.DataFrame
    style: pd.DataFrame
    allocation: pd.DataFrame
    special: pd.DataFrame


def load_raw(brand: BrandConfig, data_root: str | Path) -> RawData:
    """Read every source sheet exactly as stored (no cleaning)."""
    src = brand.sources
    root = Path(data_root)
    mold_list = root / src.mold_list_file
    management = root / src.management_file
    return RawData(
        mold_list=pd.read_excel(mold_list, sheet_name=src.mold_list_sheet),
        vendor_master=pd.read_excel(mold_list, sheet_name=src.vendor_master_sheet),
        style=pd.read_excel(management, sheet_name=src.style_sheet),
        allocation=pd.read_excel(management, sheet_name=src.allocation_sheet),
        special=pd.read_excel(management, sheet_name=src.special_sheet),
    )


def clean_mold_list(raw: pd.DataFrame, brand: BrandConfig) -> pd.DataFrame:
    """Typed, normalised mold list restricted to the brand's sole parts."""
    df = replace_whitespace(clean_df_col_names(raw.copy()))

    missing = []
    for col in _STR_COLS:
        if col in df.columns:
            df[col] = df[col].astype(str)
        else:
            missing.append(col)
    for col in _FLOAT_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            missing.append(col)
    if missing:
        log.warning("Mold list columns not found: %s", ", ".join(missing))

    df["season"] = df["season"].apply(normalize_season)
    df["last_demand_season"] = df["last_demand_season"].apply(normalize_season)
    df["brand"] = df["brand"].apply(lambda x: x.split("/"))
    df["vendor_name"] = df["vendor_name"].str.strip().str.upper()
    df["location"] = df["location"].apply(lambda v: normalize_location(v, brand.location_aliases))

    key = brand.brand_key
    keep = df["part_name"].isin(brand.sources.part_names) & df["brand"].apply(
        lambda brands: key in [b.strip().lower() for b in brands])
    return df[keep]


def clean_style(raw: pd.DataFrame) -> pd.DataFrame:
    """First four columns -> Brand, Style_Name, Outsole_Name, Midsole_Name."""
    df = raw.iloc[:, :4].copy()
    df.columns = ["Brand", "Style_Name", "Outsole_Name", "Midsole_Name"]
    df = replace_whitespace(df)
    return df.dropna(subset=["Brand", "Style_Name"], how="all")


def clean_allocation(raw: pd.DataFrame, brand: BrandConfig) -> pd.DataFrame:
    """Allocation sheet: header sits in the first data row. Columns are
    renamed to the canonical names used by the builder."""
    df = raw.copy()
    df.columns = df.iloc[0]
    df = df[1:]
    cols = brand.sources.allocation_columns
    df = df[[cols["factory_number"], cols["mold_code"], cols["sole_part"], cols["vendor_id"]]]
    df.columns = ["factory_number", "mold_code", "sole_part", "vendor_id"]
    return df


def clean_vendor_master(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.copy()
    df.columns = [normalize_col_name(c) for c in df.columns]
    return replace_whitespace(df)


def clean_special(raw: pd.DataFrame) -> pd.DataFrame:
    return replace_whitespace(raw.copy())
