from osms_mold.export import safe_filename


def test_safe_filename_replaces_path_separators():
    assert safe_filename("MRS-846/96E04000") == "MRS-846_96E04000"
    assert safe_filename(r'A\B:C*D?"E<F>G|H') == "A_B_C_D__E_F_G_H"


def test_safe_filename_keeps_normal_codes():
    assert safe_filename("SA-2301") == "SA-2301"
    assert safe_filename("S1612") == "S1612"
