"""Legacy-to-v3 mold master data mapping helpers.

Single source of truth for the Bottoming Mold Master Data Standard
(docs/reference/, v3.0 Definition + v3.1 Standard).

Mold ID format: {MoldFamily}-{Type}-{Position}(-B)
  Type     in {OS, MS, OT}
  Position in {PRI, BOT, HEEL}
  -B       = Blocker stage suffix

Family-code suffix rules from the standard (documented here, NOT applied
as splitting logic; DQ check I19 flags candidates):
  -1/-2/-3 trailing digits  -> Revision attribute on the asset record
  -A/-B/-C trailing letters -> Mold Set attribute on the asset record
  -E/-4E width, -M/-W gender -> separate Mold Family (kept as-is)

Brand-specific family-code prefixes (SA, MRS, ...) are NOT hardcoded here;
they come from the brand config via :func:`family_patterns`.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import NamedTuple, Sequence

# ---------------------------------------------------------------------------
# Controlled vocabulary (v3.0 Definition §6, §7.2)
# ---------------------------------------------------------------------------

MOLD_TYPES = {"OS": "Outsole", "MS": "Midsole", "OT": "Other"}
SOLE_TYPE_TO_TYPE = {"Outsole": "OS", "Midsole": "MS", "Other": "OT"}

POSITION_BY_DIGIT = {"1": "PRI", "2": "BOT", "3": "HEEL"}
POSITION_NAMES = {"PRI": "Primary", "BOT": "Bottom Layer", "HEEL": "Heel"}

STAGES = ["Default", "Blocker"]
ASSET_STATUSES = ["Active", "Inactive", "In Repair", "Retired"]
MOLD_SETS = ["A", "B", "C", "D"]

CONSTRUCTION_TYPES = {
    frozenset({"PRI"}): "Single Piece",
    frozenset({"PRI", "BOT"}): "Vertical Split",
    frozenset({"PRI", "HEEL"}): "Main + Heel",
    frozenset({"PRI", "BOT", "HEEL"}): "3-Way",
}

# Legacy component codes observed in source data: OS1, OS2, MS1, MS1-1,
# MS2, MS2-1, MS3. The "-1" sub-suffix marks a Blocker (confirmed by
# "Blocker" in every matching display name).
LEGACY_COMPONENT_RE = re.compile(r"^(OS|MS|OT)(\d)(?:-(\d+))?$")

MOLD_ID_RE = re.compile(
    r"^(?P<family>.+)-(?P<type>OS|MS|OT)-(?P<position>PRI|BOT|HEEL)(?P<blocker>-B)?$"
)

# Default non-prefixed standard family pattern (e.g. T-123, W456).
DEFAULT_EXTRA_STANDARD_PATTERNS = (r"^[TW]-?\d+[0-9A-Z]*$",)


class FamilyPatterns(NamedTuple):
    """Compiled family-code patterns for one brand."""

    standard: re.Pattern
    width_variant: re.Pattern


def family_patterns(
    prefixes: Sequence[str],
    extra_standard_patterns: Sequence[str] = DEFAULT_EXTRA_STANDARD_PATTERNS,
) -> FamilyPatterns:
    """Build the standard-family and width-variant regexes for a brand.

    Standard family: ``<PREFIX>-<digits>[0-9A-Z]*`` (optional width/gender
    suffix kept inside the family, e.g. SA-2654E) or any ``extra`` pattern.

    Width variants are legitimate separate families (v3.0 §6.1) and may be
    hyphenated (SA-2017-E, SA-2654-4E).
    """
    alt = "|".join(re.escape(p) for p in prefixes)
    standard_parts = [rf"^({alt})-\d+[0-9A-Z]*$"] if prefixes else []
    standard_parts.extend(extra_standard_patterns)
    standard = re.compile("|".join(standard_parts) if standard_parts else r"(?!)")
    width = re.compile(rf"^({alt})-\d+-?(4E|E|M|W)$" if prefixes else r"(?!)")
    return FamilyPatterns(standard, width)


# ---------------------------------------------------------------------------
# Legacy -> v3 derivation
# ---------------------------------------------------------------------------

def normalize_family(mold_code) -> str:
    """Family codes are opaque identifiers; only whitespace is cleaned."""
    return str(mold_code).strip()


def is_legacy_family_code(family: str, patterns: FamilyPatterns) -> bool:
    """True for frozen non-standard codes (S1612, FLIP, M-461, ...)."""
    return not (patterns.standard.match(family) or patterns.width_variant.match(family))


def derive_component(legacy_code, display_name=None):
    """Map a legacy component code to (type, position, stage).

    Returns None when the code cannot be mapped (caller quarantines).
    """
    m = LEGACY_COMPONENT_RE.match(str(legacy_code).strip().upper())
    if not m:
        return None
    type_, digit, sub = m.groups()
    position = POSITION_BY_DIGIT.get(digit)
    if position is None:
        return None
    if sub is not None and sub != "1":
        return None  # unknown sub-suffix
    is_blocker = sub is not None or "BLOCKER" in str(display_name or "").upper()
    return type_, position, "Blocker" if is_blocker else "Default"


def build_mold_id(family, type_, position, stage="Default") -> str:
    mold_id = f"{family}-{type_}-{position}"
    return mold_id + "-B" if stage == "Blocker" else mold_id


def short_mold_id(type_, position, stage="Default") -> str:
    """Short form without family prefix — used for Excel sheet names."""
    short = f"{type_}-{position}"
    return short + "-B" if stage == "Blocker" else short


def parse_mold_id(mold_id):
    """Parse a governed Mold ID into its segments, or None if invalid."""
    m = MOLD_ID_RE.match(str(mold_id))
    if not m:
        return None
    return {
        "family": m.group("family"),
        "type": m.group("type"),
        "position": m.group("position"),
        "stage": "Blocker" if m.group("blocker") else "Default",
    }


def component_description(type_, position, stage="Default") -> str:
    """Human-readable supplementary description, e.g. 'Midsole Bottom Layer Blocker'."""
    base = f"{MOLD_TYPES[type_]} {POSITION_NAMES[position]}"
    return base + " Blocker" if stage == "Blocker" else base


def derive_construction_type(positions):
    """Construction type from the set of non-blocker positions of one
    (family, type). Returns None when PRI is missing (governance gap)."""
    return CONSTRUCTION_TYPES.get(frozenset(positions))


# ---------------------------------------------------------------------------
# Physical Asset identity: Mold Set, Revision, Asset ID (v3.0 Definition §7.2)
# ---------------------------------------------------------------------------

MOLD_SET_LETTERS = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")  # A-Z (owner decision; standard lists A-D)
DEFAULT_MOLD_SET = "A"   # "A (default/implied)"
DEFAULT_REVISION = 0     # "0 = original"

# Fixed namespace for seeded (deterministic) Asset IDs. NEVER change this:
# doing so re-mints every seeded ID.
ASSET_ID_NAMESPACE = uuid.UUID("6f1c2a4e-8b7d-4c52-9a3e-0d5b7e1f4a90")

# Suffix after the family code in the original source code:
#   -1 | -2 ...   revision        (MRS-1879-1  -> rev 1)
#   -A | -B ...   mold set        (MRS-1775-B  -> set B; "MRS-1842 G" -> set G)
#   -1-C | -1C    revision + set  (MRS-1873-1-C -> rev 1, set C)
# Separator before the suffix is "-" or whitespace.
_CODE_SUFFIX_RE = re.compile(r"^[-\s](?:(\d+)[-\s]?([A-Z])?|([A-Z]))$")


def parse_code_suffix(family, original_code):
    """Derive (revision, mold_set, status) from the original source code.

    `family` is the corrected family code; `original_code` is the code as it
    appeared before correction (source column `mold_code_note`). Returns
    status "ok" (including the no-suffix default), or "unparsed" when the
    original code does not extend the family code in a recognised way — the
    caller should quarantine the row rather than guess.
    """
    fam = str(family).strip().upper()
    orig = str(original_code).strip().upper() if original_code is not None else ""
    if not orig or orig == fam:
        return DEFAULT_REVISION, DEFAULT_MOLD_SET, "ok"
    if not orig.startswith(fam):
        return DEFAULT_REVISION, DEFAULT_MOLD_SET, "unparsed"
    m = _CODE_SUFFIX_RE.match(orig[len(fam):])
    if not m:
        return DEFAULT_REVISION, DEFAULT_MOLD_SET, "unparsed"
    rev, set_after_rev, set_alone = m.groups()
    revision = int(rev) if rev is not None else DEFAULT_REVISION
    mold_set = set_after_rev or set_alone or DEFAULT_MOLD_SET
    return revision, mold_set, "ok"


def seed_asset_ids(mold_id, assets):
    """Assign a deterministic UUID5 `assetId` to each asset lacking one.

    Identical (set, revision, vendor) assets are told apart by their sorted
    content, not list position, so the same source data always yields the
    same IDs. Seeding applies only to the first generation of an asset;
    rows created later must use uuid4 and are never re-seeded.
    """

    def ident(a):
        return (a.get("moldSet"), a.get("revision"),
                a.get("vendorId") or a.get("vendorName") or "")

    def content(a):
        return json.dumps({k: v for k, v in a.items() if k != "assetId"},
                          sort_keys=True, default=str)

    groups = {}
    for a in assets:
        groups.setdefault(ident(a), []).append(a)
    for (mold_set, revision, vendor), members in groups.items():
        for n, a in enumerate(sorted(members, key=content), start=1):
            if not a.get("assetId"):
                a["assetId"] = str(uuid.uuid5(
                    ASSET_ID_NAMESPACE,
                    f"{mold_id}|{mold_set}|{revision}|{vendor}|{n}"))
    return assets
