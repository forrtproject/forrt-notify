from forrt_notify.sources.osf_versions import base_id, parse_version, related_dois, sibling_ids


def test_parse_version():
    assert parse_version("pzgxw_v3") == ("pzgxw", 3)
    assert parse_version("pzgxw") == ("pzgxw", None)


def test_base_id():
    assert base_id("pzgxw_v3") == "pzgxw"
    assert base_id("pzgxw") == "pzgxw"


def test_sibling_ids_excludes_self():
    assert sibling_ids("abc_v2", max_version=3) == ["abc_v1", "abc_v3"]


def test_sibling_ids_unversioned_is_empty():
    assert sibling_ids("abc") == []


def test_related_dois_versioned():
    out = related_dois("10.31234/osf.io/abc_v2", "10.1037/xyz", max_version=3)
    assert out == sorted(
        {
            "10.1037/xyz",
            "10.31234/osf.io/abc",
            "10.31234/osf.io/abc_v1",
            "10.31234/osf.io/abc_v3",
        }
    )


def test_related_dois_unversioned_includes_all_versions():
    out = related_dois("10.31234/osf.io/abc", None, max_version=2)
    assert out == ["10.31234/osf.io/abc_v1", "10.31234/osf.io/abc_v2"]


def test_related_dois_non_osf_doi_only_returns_vor():
    assert related_dois("10.5281/zenodo.1", "10.1234/x") == ["10.1234/x"]


def test_related_dois_normalises_and_excludes_self():
    out = related_dois("https://doi.org/10.31234/OSF.IO/ABC_v1", "doi:10.1037/XYZ", max_version=2)
    assert out == ["10.1037/xyz", "10.31234/osf.io/abc", "10.31234/osf.io/abc_v2"]


def test_related_dois_all_none():
    assert related_dois(None, None) == []
