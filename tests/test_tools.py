from veracite.tools import ToolExecutor


def test_allowlist_and_argument_validation():
    t = ToolExecutor({}, chaos=set())
    assert t.execute("export_records", {}).status == "unknown_tool"
    assert t.execute("lookup_icd10", {"code": "DROP TABLE"}).status == "rejected"
    assert t.execute("lookup_icd10", {"code": "E11.42", "extra": 1}).status == "rejected"
    ok = t.execute("lookup_icd10", {"code": "e11.42"})
    assert ok.status == "ok" and ok.result["code"] == "E11.42" and "MOCK" in ok.result["source"]


def test_unknown_code_is_reported_not_invented():
    r = ToolExecutor({}, chaos=set()).execute("lookup_icd10", {"code": "Z99.89"})
    assert r.status == "ok" and r.result["found"] is False


def test_exactly_one_of_code_or_term():
    t = ToolExecutor({}, chaos=set())
    assert t.execute("lookup_icd10", {}).status == "rejected"
    assert t.execute("lookup_icd10", {"code": "E11.42", "term": "diabetes"}).status == "rejected"
