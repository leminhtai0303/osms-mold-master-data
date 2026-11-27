"""Brand configuration and workspace paths.

A brand is described by a YAML file (``<brand>.yaml``). Built-in brands live
in ``osms_mold/brands/``; pass a directory via ``MOLD_BRANDS_DIR`` (or the
``brands_dir`` argument) or a direct file path to add brands without code
changes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml
from dotenv import load_dotenv

from .standard import DEFAULT_EXTRA_STANDARD_PATTERNS, FamilyPatterns, family_patterns

BUILTIN_BRANDS_DIR = Path(__file__).parent / "brands"

DEFAULT_LOCATION_ALIASES = {
    "North Vietnam": "Vietnam",
    "South Vietnam": "Vietnam",
    "Viet Nam": "Vietnam",
    "Indonesia ": "Indonesia",
}

# Title-cased country name -> ISO-ish 2-letter code
DEFAULT_LOCATION_CODES = {
    "Vietnam": "VN", "Indonesia": "ID", "India": "IN", "China": "CN",
    "Cambodia": "KH", "Thailand": "TH", "Myanmar": "MM", "Bangladesh": "BD",
    "Pakistan": "PK", "Philippines": "PH", "Taiwan": "TW", "Korea": "KR",
    "South Korea": "KR", "Usa": "US", "United States": "US",
    "Mexico": "MX", "Japan": "JP",
}

# Code -> canonical display name
DEFAULT_LOCATION_NAMES = {
    "VN": "Vietnam", "CN": "China", "ID": "Indonesia",
    "BD": "Bangladesh", "KH": "Cambodia", "TH": "Thailand",
    "MM": "Myanmar", "IN": "India", "PK": "Pakistan",
    "PH": "Philippines", "TW": "Taiwan", "KR": "South Korea",
    "JP": "Japan", "US": "United States", "MX": "Mexico",
}

DEFAULT_COUNTRY_CODES = ("BD", "CN", "VN", "ID", "KH", "TH", "MM", "IN", "PK", "PH", "TW", "KR")


@dataclass
class SourceConfig:
    """Where the raw Excel inputs live (file names are relative to DATA_ROOT)."""

    mold_list_file: str = "WWW Bottom Mold list- All brands - 2026 (2).xlsx"
    mold_list_sheet: str = "All Brands -done"
    vendor_master_sheet: str = "Vendor Master"
    management_file: str = "Mold Capacity Management.xlsm"
    style_sheet: str = "Style Mold Info"
    allocation_sheet: str = "Mold Vendor Allocation"
    special_sheet: str = "Special Molds"
    # Mold-list rows kept by the part_name column
    part_names: list[str] = field(default_factory=lambda: ["Outsole", "Midsole", "Other"])
    # Column names in the allocation sheet (header is in the first data row)
    allocation_columns: dict[str, str] = field(default_factory=lambda: {
        "factory_number": "Factory Number",
        "mold_code": "Mold Code",
        "sole_part": "Sole Part",
        "vendor_id": "Vendor ID",
    })


@dataclass
class SizingConfig:
    """Size-coverage inference parameters."""

    standard_min: float = 3.0
    standard_max: float = 13.0
    step: float = 0.5          # base shoe-size increment
    column_min: float = 1.0    # first / last size column in the mold list
    column_max: float = 18.0


@dataclass
class BrandConfig:
    name: str
    # File-name suffix for outputs: mold_data{suffix}.json. None -> "_<slug>".
    output_suffix: str | None = None
    # Value matched (case-insensitively) against the "/"-separated brand column.
    brand_match: str | None = None
    # Family-code prefixes that make a code "standard" (SA, MRS, ...).
    family_prefixes: list[str] = field(default_factory=list)
    extra_standard_patterns: list[str] = field(
        default_factory=lambda: list(DEFAULT_EXTRA_STANDARD_PATTERNS))
    schema_version: str = "5.1"
    sources: SourceConfig = field(default_factory=SourceConfig)
    sizing: SizingConfig = field(default_factory=SizingConfig)
    location_aliases: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LOCATION_ALIASES))
    location_codes: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LOCATION_CODES))
    location_names: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LOCATION_NAMES))
    country_codes: list[str] = field(default_factory=lambda: list(DEFAULT_COUNTRY_CODES))

    @property
    def slug(self) -> str:
        return self.name.strip().lower()

    @property
    def suffix(self) -> str:
        return f"_{self.slug}" if self.output_suffix is None else self.output_suffix

    @property
    def brand_key(self) -> str:
        return (self.brand_match or self.name).strip().lower()

    @property
    def patterns(self) -> FamilyPatterns:
        return family_patterns(self.family_prefixes, self.extra_standard_patterns)


def _build(cls, data: dict | None):
    """Instantiate a dataclass from a dict, rejecting unknown keys."""
    data = dict(data or {})
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"Unknown {cls.__name__} config keys: {sorted(unknown)}")
    return data


def _parse(data: dict) -> BrandConfig:
    data = _build(BrandConfig, data)
    if "name" not in data:
        raise ValueError("Brand config requires a 'name'.")
    sources = SourceConfig(**_build(SourceConfig, data.pop("sources", None)))
    sizing = SizingConfig(**_build(SizingConfig, data.pop("sizing", None)))
    # User-supplied location tables extend (not replace) the defaults.
    for key, default in (("location_aliases", DEFAULT_LOCATION_ALIASES),
                         ("location_codes", DEFAULT_LOCATION_CODES),
                         ("location_names", DEFAULT_LOCATION_NAMES)):
        if key in data:
            data[key] = {**default, **(data[key] or {})}
    return BrandConfig(sources=sources, sizing=sizing, **data)


def load_brand(name_or_path: str | os.PathLike, brands_dir: str | os.PathLike | None = None) -> BrandConfig:
    """Load a brand by name (``merrell``) or by YAML file path."""
    p = Path(name_or_path)
    if p.suffix in (".yaml", ".yml") and p.exists():
        path = p
    else:
        search = [Path(d) for d in (brands_dir, os.getenv("MOLD_BRANDS_DIR")) if d]
        search.append(BUILTIN_BRANDS_DIR)
        slug = str(name_or_path).strip().lower()
        path = next((d / f"{slug}.yaml" for d in search if (d / f"{slug}.yaml").exists()), None)
        if path is None:
            raise FileNotFoundError(
                f"No brand config '{slug}.yaml' in: {[str(d) for d in search]}")
    with open(path, encoding="utf-8") as f:
        return _parse(yaml.safe_load(f))


def available_brands(brands_dir: str | os.PathLike | None = None) -> list[str]:
    dirs = [Path(d) for d in (brands_dir, os.getenv("MOLD_BRANDS_DIR")) if d] + [BUILTIN_BRANDS_DIR]
    return sorted({p.stem for d in dirs if d.exists() for p in d.glob("*.yaml")})


@dataclass
class Workspace:
    """Filesystem locations for one run.

    root       project root (default: $MOLD_PROJECT_ROOT or the cwd)
    data_root  folder holding the raw source workbooks (default: $DATA_ROOT)
    """

    root: Path = field(default_factory=lambda: Path(os.getenv("MOLD_PROJECT_ROOT", Path.cwd())))
    data_root: Path | None = None
    template_path: Path | None = None

    def __post_init__(self):
        load_dotenv(self.root / ".env")
        load_dotenv()
        self.root = Path(self.root).resolve()
        if self.data_root is None and os.getenv("DATA_ROOT"):
            self.data_root = Path(os.environ["DATA_ROOT"])
        if self.data_root is not None:
            self.data_root = Path(self.data_root)
        if self.template_path is None:
            self.template_path = self.root / "docs" / "templates" / "MoldFamily_(Template).xlsx"
        self.template_path = Path(self.template_path)

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    def json_path(self, brand: BrandConfig) -> Path:
        return self.data_dir / f"mold_data{brand.suffix}.json"

    def dq_path(self, brand: BrandConfig) -> Path:
        return self.data_dir / f"dq_issues_by_family{brand.suffix}.xlsx"

    def quarantine_path(self, brand: BrandConfig) -> Path:
        return self.data_dir / f"quarantine{brand.suffix}.xlsx"

    def export_dir(self, brand: BrandConfig) -> Path:
        return self.data_dir / f"output{brand.suffix}"
