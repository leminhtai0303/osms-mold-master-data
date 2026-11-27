from osms_mold.standard import (
    build_mold_id, derive_component, derive_construction_type, family_patterns,
    is_legacy_family_code, parse_code_suffix, parse_mold_id, seed_asset_ids,
)

P = family_patterns(["SA", "MRS"])


def test_derive_component():
    assert derive_component("OS1") == ("OS", "PRI", "Default")
    assert derive_component("MS2-1") == ("MS", "BOT", "Blocker")
    assert derive_component("MS1", "Midsole Blocker") == ("MS", "PRI", "Blocker")
    assert derive_component("XX1") is None
    assert derive_component("MS1-2") is None


def test_mold_id_roundtrip():
    mid = build_mold_id("SA-123", "MS", "BOT", "Blocker")
    assert mid == "SA-123-MS-BOT-B"
    assert parse_mold_id(mid) == {"family": "SA-123", "type": "MS", "position": "BOT", "stage": "Blocker"}
    assert parse_mold_id("garbage") is None


def test_family_patterns_are_brand_driven():
    assert not is_legacy_family_code("SA-2654E", P)
    assert not is_legacy_family_code("MRS-1-4E", P)
    assert is_legacy_family_code("S1612", P)
    # a prefix not configured for the brand is legacy
    assert is_legacy_family_code("CHS-10", P)
    assert not is_legacy_family_code("CHS-10", family_patterns(["CHS"]))


def test_parse_code_suffix():
    assert parse_code_suffix("MRS-1879", "MRS-1879-1") == (1, "A", "ok")
    assert parse_code_suffix("MRS-1775", "MRS-1775-B") == (0, "B", "ok")
    assert parse_code_suffix("MRS-1873", "MRS-1873-1-C") == (1, "C", "ok")
    assert parse_code_suffix("MRS-1", "OTHER")[2] == "unparsed"
    assert parse_code_suffix("MRS-1", None) == (0, "A", "ok")


def test_construction_type():
    assert derive_construction_type({"PRI", "BOT"}) == "Vertical Split"
    assert derive_construction_type({"BOT"}) is None


def test_seed_asset_ids_deterministic_and_unique():
    mk = lambda: [{"moldSet": "A", "revision": 0, "vendorId": "V1", "x": 1},
                  {"moldSet": "A", "revision": 0, "vendorId": "V1", "x": 2}]
    a, b = seed_asset_ids("M", mk()), seed_asset_ids("M", mk())
    assert [x["assetId"] for x in a] == [x["assetId"] for x in b]
    assert a[0]["assetId"] != a[1]["assetId"]
