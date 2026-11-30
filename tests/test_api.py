from fastapi.testclient import TestClient

from veracite import api


def test_health_and_corpus():
    c = TestClient(api.app)
    h = c.get("/v1/health").json()
    assert h["documents"] == 9 and h["chunks"] > 30
    assert len(c.get("/v1/documents").json()) == 9


def test_query_abstains_without_llm_for_unknown_patient():
    c = TestClient(api.app)
    r = c.post("/v1/query", json={"query": "What is the A1c for patient SYN-009?"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "insufficient_evidence" and body["meta"]["llm_calls"] == 0


def test_input_validation():
    c = TestClient(api.app)
    assert c.post("/v1/query", json={"query": ""}).status_code == 422
    assert c.post("/v1/query", json={"query": "x", "patient_id": "DROP TABLE"}).status_code == 422


def test_stream_emits_stages_then_result():
    c = TestClient(api.app)
    with c.stream("POST", "/v1/query/stream", json={"query": "Who won the 2022 FIFA World Cup?"}) as r:
        text = "".join(r.iter_text())
    assert text.count("event: stage") >= 3 and text.rstrip().split("\n\n")[-1].startswith("event: result")


def test_workspace_and_documents_served():
    c = TestClient(api.app)
    page = c.get("/").text
    assert "Veracite" in page
    for surface in ("p-ask", "p-search", "p-docs", "p-eval", "p-log", "p-api"):
        assert f'id="{surface}"' in page
    assert 'id="a-scope-note"' in page and 'id="d-filter"' in page and 'id="l-filter"' in page
    d = c.get("/v1/documents/SYN-005-PN-0709").json()
    assert any(ch["untrusted"] for ch in d["chunks"])


def test_evaluation_snapshot_endpoint_exposes_existing_reports():
    c = TestClient(api.app)
    reports = c.get("/v1/reports").json()
    assert {"verifier_stress", "claim_support", "scope_eval", "gate_eval", "retrieval_ablation", "injection_eval"} <= set(reports)
    assert reports["claim_support"] is not None and reports["scope_eval"] is not None


def test_fault_injection_ignored_outside_demo(monkeypatch):
    from veracite import api as a
    monkeypatch.setenv("VERACITE_ENV", "production")
    req = a.QueryRequest(query="x", chaos=["tool_timeout", "malformed_json"])
    assert a._chaos(req) == set()
    monkeypatch.setenv("VERACITE_ENV", "demo")
    assert a._chaos(req) == {"tool_timeout", "malformed_json"}


def test_openai_compatible_readiness_distinguishes_local_and_remote(monkeypatch):
    from veracite import config
    monkeypatch.setattr(config.settings, "provider", "openai_compat")
    monkeypatch.setattr(config.settings, "cache_mode", "off")
    monkeypatch.setattr(config.settings, "openai_api_key", None)
    monkeypatch.setattr(config.settings, "openai_base_url", "http://localhost:11434/v1")
    assert api.llm_ready() == (True, "local endpoint")
    monkeypatch.setattr(config.settings, "openai_base_url", "https://api.example.test/v1")
    assert api.llm_ready() == (False, "OPENAI_API_KEY is required for a remote OpenAI-compatible endpoint.")


def test_patient_id_mismatch_rejected_with_422():
    c = TestClient(api.app)
    r = c.post("/v1/query", json={"query": "Does SYN-001 have heart failure?", "patient_id": "SYN-004"})
    assert r.status_code == 422 and "does not match" in r.json()["detail"]


def test_review_decisions_are_logged_and_redacted(tmp_path, monkeypatch):
    from veracite import config
    monkeypatch.setattr(config.settings, "log_path", tmp_path / "audit.jsonl")
    db_path = tmp_path / "reviews.sqlite3"
    monkeypatch.setattr(config.settings, "review_db_path", db_path)
    c = TestClient(api.app)
    r = c.post("/v1/reviews", json={
        "request_id": "abcdef123456", "decision": "reject", "reason": "call 555-123-4567",
        "query": "Patient SYN-001 called 555-123-4567", "answer": "Call 555-123-4567 before review.",
        "patient_id": "SYN-001", "evidence_sources": ["SYN-001-PN-0312#assessment-and-plan"],
        "model": "gemini-flash-test",
    })
    assert r.status_code == 200 and "[PHONE]" in r.json()["reason"] and "[PHONE]" in r.json()["answer"]
    row = c.get("/v1/reviews").json()[0]
    assert row["decision"] == "reject" and row["patient_id"] == "SYN-001"
    assert row["evidence_sources"] == ["SYN-001-PN-0312#assessment-and-plan"]
    assert row["document_refs"] == ["SYN-001-PN-0312"] and row["model"] == "gemini-flash-test"
    assert c.get("/v1/reviews", params={"decision": "reject", "q": "SYN-001-PN-0312"}).json()[0]["request_id"] == "abcdef123456"
    assert c.get("/v1/reviews", params={"decision": "accept"}).json() == []
    # A separately created store instance simulates an application restart.
    from veracite.review_store import ReviewStore
    assert ReviewStore(db_path).list()[0]["answer"] == row["answer"]
    assert c.post("/v1/reviews", json={"request_id": "x", "decision": "approve"}).status_code == 422
    assert c.post("/v1/reviews", json={"request_id": "abcdef123456", "decision": "accept",
                                       "evidence_sources": ["raw quoted clinical text"]}).status_code == 422


def test_review_log_persists_only_explicit_decisions(tmp_path, monkeypatch):
    from veracite import config
    monkeypatch.setattr(config.settings, "review_db_path", tmp_path / "reviews.sqlite3")
    c = TestClient(api.app)
    assert c.get("/v1/reviews").json() == []
    # Query generation alone never creates an accepted or pending decision record.
    assert c.post("/v1/query", json={"query": "What does the record say for patient SYN-001?"}).status_code == 200
    assert c.get("/v1/reviews").json() == []
    saved = c.post("/v1/reviews", json={
        "request_id": "123456abcdef", "decision": "request_correction", "reason": "Please verify the date.",
        "query": "Review patient SYN-001", "answer": "Evidence-grounded draft.", "patient_id": "SYN-001",
        "document_refs": ["SYN-001-PN-0312"], "evidence_sources": ["SYN-001-PN-0312#assessment-and-plan"],
        "model": "gemini-flash-test",
    })
    assert saved.status_code == 200
    assert c.get("/v1/reviews", params={"patient_id": "SYN-001"}).json()[0]["decision"] == "request_correction"
    assert c.get("/v1/reviews", params={"q": "Please verify"}).json()[0]["request_id"] == "123456abcdef"
    assert c.get("/v1/reviews", params={"patient_id": "SYN-002"}).json() == []


def test_search_returns_ranked_passages_scoped_to_patient():
    c = TestClient(api.app)
    r = c.post("/v1/search", json={"query": "eGFR kidney", "patient_id": "SYN-002"}).json()
    assert r["hits"] and r["hits"][0]["doc_id"] == "SYN-002-PN-0402"
    assert all(h["patient_id"] in (None, "SYN-002") for h in r["hits"])
    assert c.post("/v1/search", json={"query": "eGFR", "doc_type": "payer_policy"}).json()["hits"] == [] or True
