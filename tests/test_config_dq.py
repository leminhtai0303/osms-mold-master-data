import pytest

from osms_mold.config import load_brand
from osms_mold.dq import run_checks

BRAND_YAML = """
name: Acme
family_prefixes: [AC]
sizing: {standard_min: 4.0}
location_codes: {Laos: LA}
"""


def test_new_brand_needs_only_a_yaml(tmp_path):
    f = tmp_path / "acme.yaml"
    f.write_text(BRAND_YAML)
    b = load_brand(f)
    assert b.suffix == "_acme" and b.sizing.standard_min == 4.0
    assert b.location_codes["Laos"] == "LA" and b.location_codes["Vietnam"] == "VN"  # extends defaults
    assert not b.patterns.standard.match("SA-123") and b.patterns.standard.match("AC-123")


def test_unknown_config_key_rejected(tmp_path):
    f = tmp_path / "bad.yaml"
    f.write_text("name: X\nnope: 1\n")
    with pytest.raises(ValueError):
        load_brand(f)


def test_dq_flags_basic_issues():
    data = {"reference": {"vendors": {}}, "families": {"AC-1": {
        "moldFamily": "AC-1", "isLegacyCode": False, "stylesUsingThisFamily": {},
        "components": {"AC-1-MS-BOT": {
            "moldId": "AC-1-MS-BOT", "type": "MS", "position": "BOT", "stage": "Default",
            "soleType": "Midsole",
            "assets": [{"vendorId": None, "capacity": {}, "sizeCoverage": []}]}}}}}
    r = run_checks(data, load_brand("merrell"))
    row = r.df.loc["AC-1"]
    assert row["I1_null_vendorId"] == 1      # null vendor
    assert row["I14_orphan_family"] == 1     # no styles
    assert row["I16_missing_pri"] == 1       # MS without PRI
    assert row["I18_ot_not_pri"] == 0
