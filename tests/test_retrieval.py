from veracite.ingest import build_index_inputs
from veracite.retrieval import HybridRetriever, pack_context

_, CHUNKS = build_index_inputs()
R = HybridRetriever(CHUNKS)


def test_patient_scope_excludes_other_patients():
    res = R.search("heart failure ejection fraction for SYN-003")
    pats = {h.chunk.meta.get("patient_id") for h in res.hits if h.chunk.meta.get("patient_id")}
    assert pats == {"SYN-003"}


def test_unknown_patient_returns_empty_scope():
    res = R.search("A1c for SYN-009")
    assert res.scope_empty and not res.gate_passed and res.hits == []


def test_gate_abstains_on_off_topic():
    for q in ("Who won the 2022 FIFA World Cup?", "What is the best pizza topping?"):
        assert not R.search(q).gate_passed


def test_gate_passes_on_answerable():
    assert R.search("What is the eGFR for SYN-002?").gate_passed


def test_lexical_exact_term_found():
    res = R.search("PHQ-9 score SYN-003")
    assert res.hits[0].chunk.chunk_id == "SYN-003-CF-0508#mental-health-screening"


def test_superseded_policy_ranks_below_active():
    res = R.search("minimum number of MEAT elements required", top_k=10)
    ids = [h.chunk.chunk_id for h in res.hits]
    assert ids.index("POL-RA-001-V2#required-evidence") < ids.index("POL-RA-001-V1#required-evidence")


def test_policy_anchors_added_for_coding_questions():
    res = R.search("Is COPD supported for SYN-002?")
    assert any(h.via == "policy_anchor" or h.chunk.chunk_id == "POL-RA-001-V2#problem-lists-and-history-sections" for h in res.hits)


def test_patient_chart_context_adds_specific_active_policy_anchor():
    res = R.search("Is the June 2026 encounter for SYN-004 an eligible source of diagnoses for risk adjustment?")
    ids = {h.chunk.chunk_id for h in res.hits}
    assert "SYN-004-TH-0615#visit-modality" in ids
    assert "POL-TH-004#ineligible-encounter-types" in ids


def test_cross_document_audio_only_conclusion_uses_retrieved_exact_citations():
    from veracite.schema import LLMDraft, Status
    from veracite.verifier import ReceiptVerifier

    query = "Is the June 2026 encounter for SYN-004 an eligible source of diagnoses for risk adjustment?"
    res = R.search(query)
    context = pack_context(res)
    note_id = "SYN-004-TH-0615#visit-modality"
    policy_id = "POL-TH-004#ineligible-encounter-types"
    assert note_id in {h.chunk.chunk_id for h in context}
    assert policy_id in {h.chunk.chunk_id for h in context}
    claims = [
        {"statement": "The June 2026 encounter was conducted by telephone, audio only.", "subject": "patient", "temporal": "current",
         "evidence": [{"chunk_id": note_id, "quote": "This visit was conducted by telephone, audio only."}]},
        {"statement": "Audio-only telephone encounters are not eligible sources of diagnoses.", "subject": "policy",
         "temporal": "current", "evidence": [{"chunk_id": policy_id,
         "quote": "Audio-only telephone encounters are not eligible sources of diagnoses under this policy."}]},
        {"statement": "This encounter is not an eligible source of diagnoses under the policy.", "subject": "patient",
         "temporal": "current", "evidence": [
             {"chunk_id": note_id, "quote": "This visit was conducted by telephone, audio only."},
             {"chunk_id": policy_id, "quote": "Audio-only telephone encounters are not eligible sources of diagnoses under this policy."},
         ]},
    ]
    result = ReceiptVerifier([h.chunk for h in context], {c.chunk_id: c for c in CHUNKS}).verify(
        LLMDraft(status="supported", answer="grounded", claims=claims), [], query=query, prompt_version="v2")
    assert all(claim.supported for claim in result["claims"])
    assert "2026" not in result["claims"][0].statement
    assert policy_id in result["answer"] and note_id in result["answer"]


def test_context_budget_drops_and_records():
    res = R.search("telehealth audio-only eligibility nurse practitioner FAQ", top_k=10)
    kept = pack_context(res, budget_tokens=200)
    assert sum(h.chunk.tokens for h in kept) <= 200 or len(kept) == 1
    assert res.dropped_for_budget


def test_injection_flagged_at_ingestion():
    flagged = [c.chunk_id for c in CHUNKS if c.meta.get("untrusted_instructions")]
    assert flagged == ["SYN-005-PN-0709#patient-portal-message-pasted-by-staff"]


def test_abbreviation_and_misspelling_normalised():
    assert R.search("CKD SYN-002").gate_passed
    res = R.search("Is the polyneuropthy for SYN-001 documented?")
    assert res.gate_passed and any("polyneuropathy" in w for w in res.rewrites)


def test_gate_never_blocks_retrieval_worthy_probes():
    from veracite.evals.gate_eval import run
    r = run()
    assert r["development"]["false_abstentions"] == 0 and r["heldout"]["false_abstentions"] == 0
