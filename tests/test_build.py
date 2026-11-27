from osms_mold.build import infer_coverage
from osms_mold.config import SizingConfig, load_brand
from osms_mold.normalize import normalize_location, normalize_location_code, normalize_season, size_columns


def test_infer_coverage_regular_steps():
    assert infer_coverage([7.0, 7.5, 8.0]) == {"7": ["7"], "7.5": ["7.5"], "8": ["8"]}
    out = infer_coverage([7.0, 8.0, 9.0])
    assert out["7"] == ["7", "7.5"]  # 1:2


def test_infer_coverage_irregular_is_none():
    assert infer_coverage([5.0, 6.0, 8.5]) is None


def test_infer_coverage_overrides_win():
    out = infer_coverage([7.0, 8.0], {"7": ["6", "7"]}, SizingConfig())
    assert out["7"] == ["6", "7"]


def test_normalizers():
    assert normalize_season("SS25") == "S25"
    assert normalize_season("junk") != "junk"
    assert normalize_location("viet nam") == "Vietnam"
    assert normalize_location_code("Vietnam") == "VN"
    assert normalize_location_code("Atlantis") == "AT"
    assert size_columns()[:3] == ["1", "1.5", "2"] and size_columns()[-1] == "18"


def test_brand_configs():
    m, s = load_brand("merrell"), load_brand("Saucony")
    assert m.suffix == "_merrell" and s.suffix == ""
    assert m.brand_key == "merrell"
