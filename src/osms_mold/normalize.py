"""Generic cleaning / normalisation helpers for the raw Excel data."""

from __future__ import annotations

import re
from typing import Mapping

import numpy as np
import pandas as pd

from .config import DEFAULT_LOCATION_ALIASES, DEFAULT_LOCATION_CODES

# --- DataFrame cleaning ----------------------------------------------------


def clean_df_col_names(df: pd.DataFrame) -> pd.DataFrame:
    """Lower-case, first-line-only, snake_case column names (in place)."""
    df.rename(columns={col: normalize_col_name(col) for col in df.columns}, inplace=True)
    return df


def replace_whitespace(df: pd.DataFrame) -> pd.DataFrame:
    return df.replace(
        to_replace=[
            r"^\s*$",   # empty or whitespace-only
            r"^NA$",    # NA
            r"^N/A$",   # N/A
            r"^\xa0$",  # non-breaking space
        ],
        value=np.nan,
        regex=True,
    )


def normalize_col_name(col_name) -> str:
    return str(col_name).split("\n")[0].strip().lower().replace(" ", "_").replace("-", "_")


def pick_col(columns, candidates):
    """First candidate present in `columns`, else None."""
    for c in candidates:
        if c in columns:
            return c
    return None


# --- Value normalisers -----------------------------------------------------


def none_if_nan(x):
    if pd.isna(x):
        return None
    return x


def to_int_or_none(x):
    x = none_if_nan(x)
    if x is None:
        return None
    try:
        return int(float(x))
    except Exception:
        return x


def to_float_or_none(x):
    x = none_if_nan(x)
    if x is None:
        return None
    try:
        return float(x)
    except Exception:
        return x


def normalize_numeric_or_text(x):
    x = none_if_nan(x)
    if x is None:
        return None
    try:
        f = float(x)
        return int(f) if f.is_integer() else f
    except Exception:
        return str(x).strip()


def normalize_code(s):
    s = none_if_nan(s)
    if s is None:
        return None
    s = str(s).strip().upper()
    s = re.sub(r"[^A-Z0-9]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or None


def normalize_mold_code(s):
    s = none_if_nan(s)
    if s is None:
        return None
    return str(s).strip().upper()


def normalize_season(value):
    if pd.isna(value):
        return np.nan
    value = str(value).strip().upper()
    replacements = {"SPR": "S", "SS": "S", "AW": "F", "FW": "F"}
    for old, new in replacements.items():
        if value.startswith(old):
            value = value.replace(old, new, 1)
    return value if re.match(r"^[SF]\d{2}$", value) else np.nan


def normalize_location(value, aliases: Mapping[str, str] = DEFAULT_LOCATION_ALIASES):
    if pd.isna(value):
        return np.nan
    value = str(value).strip().title()
    return aliases.get(value, value)


def normalize_location_code(location_name, code_map: Mapping[str, str] = DEFAULT_LOCATION_CODES):
    location_name = none_if_nan(location_name)
    if location_name is None:
        return None
    key = str(location_name).strip().title()
    if key in code_map:
        return code_map[key]
    fallback = re.sub(r"[^A-Za-z]", "", key).upper()
    return fallback[:2] if fallback else None


def component_code_from_name(component_name):
    """'OS1 (Outsole Primary)' -> 'OS1'."""
    s = none_if_nan(component_name)
    if s is None:
        return None
    s = str(s).strip()
    m = re.match(r"^([^\s(]+)", s)
    return m.group(1) if m else s


def ensure_list(x):
    x = none_if_nan(x)
    if x is None:
        return []
    if isinstance(x, (list, tuple, set)):
        return list(x)
    return [str(x)]


def size_columns(lo: float = 1.0, hi: float = 18.0, step: float = 0.5) -> list[str]:
    """Size column headers: '1', '1.5', ..., '18'."""
    return [str(x).replace(".0", "") for x in np.arange(lo, hi + step, step)]
