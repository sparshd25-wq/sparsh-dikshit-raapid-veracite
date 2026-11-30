from conftest import A_P, EXAM, FAM, GOOD_DRAFT
from veracite.ingest import build_index_inputs
from veracite.schema import LLMDraft, Status
from veracite.verifier import ReceiptVerifier

_, CHUNKS = build_index_inputs()
BY_ID = {c.chunk_id: c for c in CHUNKS}
CTX = [c for c in CHUNKS if c.doc_id == "SYN-001-PN-0312"]
OK_TOOL = [{"name": "lookup_icd10", "status": "ok", "result": {"found": True, "code": "E11.42", "description": "T2DM w polyneuropathy", "mock_hcc": "HCC 37 (mock)"}}]


def draft(**over):
    d = dict(GOOD_DRAFT); d.update(over)
    return LLMDraft.model_validate(d)


def test_verbatim_quotes_verified_and_offsets_returned():
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(), OK_TOOL)
    assert v["status"] == Status.SUPPORTED
    ev = v["claims"][0].evidence[0]
    assert ev.verified and ev.match == "exact" and ev.char_start is not None


def test_fabricated_quote_is_rejected_and_status_downgraded():
    bad = {"statement": "Patient has a diabetic foot ulcer.", "evidence": [{"chunk_id": EXAM, "quote": "large ulcer on the left heel"}]}
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(claims=GOOD_DRAFT["claims"] + [bad]), OK_TOOL)
    assert v["status"] == Status.PARTIALLY_SUPPORTED
    assert "Patient has a diabetic foot ulcer." in v["unsupported"]
    assert "ulcer" not in v["answer"].split("Note:")[0]


def test_all_claims_fabricated_withholds_answer():
    bad = [{"statement": "x is true", "evidence": [{"chunk_id": A_P, "quote": "this sentence is not in the note"}]}]
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(claims=bad), OK_TOOL)
    assert v["status"] == Status.INSUFFICIENT_EVIDENCE


def test_v1_unrelated_verified_claim_cannot_rescue_unsupported_answer_and_v2_stays_unchanged():
    from veracite.schema import Claim, Evidence

    unsupported = Claim(
        statement="Diabetic polyneuropathy was treated with pregabalin.", subject="patient", temporal="current",
        evidence=[Evidence(chunk_id=A_P, quote="Start gabapentin 300 mg at bedtime for neuropathic pain")],
    )
    unrelated = Claim(
        statement="Essential hypertension is controlled on lisinopril 10 mg daily.", subject="patient", temporal="current",
        evidence=[Evidence(chunk_id=A_P, quote="Essential hypertension, controlled on lisinopril 10 mg daily")],
    )
    d = draft(status="supported", claims=[unrelated, unsupported])
    query = "What MEAT evidence supports diabetic polyneuropathy for patient SYN-001?"

    v1 = ReceiptVerifier(CTX, BY_ID).verify(d, OK_TOOL, query=query, prompt_version="v1")
    v2 = ReceiptVerifier(CTX, BY_ID).verify(d, OK_TOOL, query=query, prompt_version="v2")
    assert v1["claims"][0].supported and not v1["claims"][1].supported
    assert v1["status"] == Status.INSUFFICIENT_EVIDENCE
    assert v2["status"] == Status.PARTIALLY_SUPPORTED


def test_v1_patient_specific_policy_claim_alone_does_not_resolve_abstention():
    from veracite.schema import Claim, Evidence

    policy_id = "POL-TH-004#ineligible-encounter-types"
    ctx = [BY_ID[policy_id]]
    d = draft(status="insufficient_evidence", claims=[Claim(
        statement="Audio-only telephone encounters are not eligible sources of diagnoses.", subject="policy",
        temporal="current", evidence=[Evidence(chunk_id=policy_id,
            quote="Audio-only telephone encounters are not eligible sources of diagnoses under this policy.")])])
    result = ReceiptVerifier(ctx, BY_ID).verify(
        d, [], query="Is the June 2026 encounter for SYN-004 an eligible source of diagnoses for risk adjustment?",
        prompt_version="v1")

    assert result["claims"][0].supported
    assert result["status"] == Status.INSUFFICIENT_EVIDENCE


def test_family_history_cannot_satisfy_meat():
    meat = [{"element": "assess", "found": True, "evidence": [{"chunk_id": FAM, "quote": "Mother had congestive heart failure"}]}]
    vr = ReceiptVerifier(CTX, BY_ID)
    v = vr.verify(draft(meat=meat), OK_TOOL)
    assert v["meat"][0].found is False
    assert "family_history" in v["meat"][0].evidence[0].flags


def test_negation_flagged():
    vr = ReceiptVerifier(CTX, BY_ID)
    from veracite.schema import Evidence
    ev = vr.verify_evidence(Evidence(chunk_id="SYN-001-PN-0312#history-of-present-illness", quote="denies chest pain"))
    assert ev.verified and "negated" in ev.flags


def test_unrelated_negation_in_same_policy_sentence_does_not_contaminate_claim():
    from veracite.schema import Evidence
    chunk_id = "POL-RA-001-V2#purpose-and-change-summary"
    ctx = [BY_ID[chunk_id]]
    quote = "Main changes: the minimum MEAT requirement is now one element"
    claim = {"statement": "The minimum MEAT requirement is now one element.",
             "subject": "policy", "evidence": [{"chunk_id": chunk_id, "quote": quote}]}
    result = ReceiptVerifier(ctx, BY_ID).verify(draft(claims=[claim]), [])
    assert result["claims"][0].supported
    assert result["status"] == Status.SUPPORTED


def test_rule_out_hyphen_variant_remains_explicitly_uncertain():
    chunk_id = "SYN-002-PN-0402#assessment-and-plan"
    ctx = [BY_ID[chunk_id]]
    quote = "Shortness of breath and ankle edema. Rule out heart failure. BNP and echocardiogram ordered."
    claim = {"statement": "Heart failure is documented only as a rule-out.",
             "subject": "patient", "evidence": [{"chunk_id": chunk_id, "quote": quote}]}
    result = ReceiptVerifier(ctx, BY_ID).verify(draft(claims=[claim]), [])
    assert result["claims"][0].supported
    assert "rule-out" not in result["claims"][0].support_reasons


def test_uncertain_patient_diagnosis_is_not_statused_as_submit_ready():
    from veracite.schema import Claim, Evidence
    note_id = "SYN-002-PN-0402#assessment-and-plan"
    policy_id = "POL-RA-001-V2#uncertain-diagnoses"
    ctx = [BY_ID[note_id], BY_ID[policy_id]]
    d = draft(status="supported", answer="rule out", claims=[
        Claim(statement="Heart failure is documented only as a rule out.", subject="patient", temporal="current",
              evidence=[Evidence(chunk_id=note_id, quote="Rule out heart failure. BNP and echocardiogram ordered.")]),
        Claim(statement="Diagnoses documented as rule out must not be submitted from outpatient encounters.",
              subject="policy", temporal="current",
              evidence=[Evidence(chunk_id=policy_id,
                                quote="Diagnoses documented as rule out, probable, suspected, or possible must not be submitted from outpatient encounters.")]),
    ])
    query = "Can heart failure be submitted as a diagnosis for SYN-002 based on the April 2026 visit?"
    result = ReceiptVerifier(ctx, BY_ID).verify(d, [], query=query)
    assert all(claim.supported for claim in result["claims"])
    assert result["status"] == Status.INSUFFICIENT_EVIDENCE
    assert "SYN-002-PN-0402#assessment-and-plan" in result["answer"]


def test_documented_denial_does_not_mark_condition_presence_supported():
    from veracite.schema import Claim, Evidence
    chunk_id = "SYN-001-PN-0312#history-of-present-illness"
    ctx = [BY_ID[chunk_id]]
    d = draft(status="supported", answer="Patient denies chest pain.", claims=[Claim(
        statement="The patient denies chest pain.", subject="patient", temporal="current",
        evidence=[Evidence(chunk_id=chunk_id, quote="Patient denies chest pain")])])
    result = ReceiptVerifier(ctx, BY_ID).verify(d, [], query="Does patient SYN-001 have chest pain?")
    assert result["claims"][0].supported  # the denial itself is grounded
    assert result["status"] == Status.INSUFFICIENT_EVIDENCE
    assert "denies chest pain" in result["answer"].lower()


def test_chunk_outside_context_rejected():
    other = [{"statement": "eGFR is 24", "evidence": [{"chunk_id": "SYN-002-PN-0402#results-reviewed", "quote": "eGFR 24 mL/min/1.73m2"}]}]
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(claims=other), OK_TOOL)
    assert v["claims"][0].evidence[0].flags == ["cited_chunk_not_in_context"]


def test_minor_formatting_differences_still_verify():
    claim = [{"statement": "Gabapentin started", "evidence": [{"chunk_id": A_P, "quote": "  start GABAPENTIN 300 mg at bedtime for neuropathic pain. "}]}]
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(claims=claim), OK_TOOL)
    assert v["claims"][0].supported and v["claims"][0].evidence[0].match == "normalized"


def test_code_not_confirmed_by_tool_loses_hcc():
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(codes=[{"code": "E11.42", "hcc": "HCC 18"}]), [])
    assert v["codes"][0].tool_verified is False and v["codes"][0].hcc is None


def test_tool_is_source_of_truth_for_hcc():
    v = ReceiptVerifier(CTX, BY_ID).verify(draft(codes=[{"code": "E11.42", "hcc": "HCC 18 (wrong, from memory)"}]), OK_TOOL)
    assert v["codes"][0].tool_verified and v["codes"][0].hcc == "HCC 37 (mock)"


def test_fuzzy_match_cannot_change_a_number_or_negation():
    from veracite.schema import Evidence
    vr = ReceiptVerifier(CTX, BY_ID)
    for q in ("Hemoglobin A1c on 2026-03-01 was 9.1 percent, up from 7.4 percent in September 2025.",
              "Patient reports chest pain, denies shortness of breath, and denies leg swelling.",
              "Type 2 diabetes mellitus with diabetic polyneuropathy, improving."):
        assert not vr.verify_evidence(Evidence(chunk_id="SYN-001-PN-0312#review-of-results" if "A1c" in q else
                                               ("SYN-001-PN-0312#history-of-present-illness" if "chest" in q else A_P), quote=q)).verified


def test_stress_test_guards_hold():
    from veracite.evals.verifier_stress import run
    r = run(True)
    for k in ("genuine_exact", "genuine_reformatted", "number_change", "negation_flip", "meaning_swap", "foreign_sentence"):
        assert r[k]["rate"] == 1.0, k


def test_normalized_match_maps_to_exact_source_offsets():
    from veracite.schema import Evidence
    c = BY_ID[A_P]
    ev = ReceiptVerifier(CTX, BY_ID).verify_evidence(Evidence(chunk_id=A_P, quote="  START   gabapentin 300 MG at bedtime "))
    assert ev.verified and ev.location == "mapped"
    doc_text = c.text  # offsets are document-relative; check against the chunk slice
    assert doc_text[ev.char_start - c.char_start: ev.char_end - c.char_start] == "Start gabapentin 300 mg at bedtime"


def test_entity_swap_rejected_even_when_similar():
    from veracite.schema import Evidence
    ctx = [x for x in CHUNKS if x.doc_id == "SYN-002-PN-0402"]
    vr = ReceiptVerifier(ctx, BY_ID)
    ev = vr.verify_evidence(Evidence(chunk_id="SYN-002-PN-0402#assessment-and-plan",
                                     quote="Chronic liver disease stage 4, progressing based on eGFR decline."))
    assert not ev.verified


def test_sentence_windows_survive_abbreviations_and_lists():
    from veracite.verifier import sentence_spans
    t = "Dr. Smith reviewed. A1c 8.1 percent today. 1. Type 2 diabetes, worsening. 2. Rule out heart failure."
    assert [t[a:b].strip() for a, b in sentence_spans(t)] == ["Dr. Smith reviewed.", "A1c 8.1 percent today.",
                                                               "1. Type 2 diabetes, worsening.", "2. Rule out heart failure."]
