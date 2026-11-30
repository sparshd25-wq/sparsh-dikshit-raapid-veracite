# Evaluation results: prompt v2

Model `gemini-3.5-flash` | run 2026-11-29 09:59 UTC | cache mode `replay`

**8/10 cases passed** (44/48 individual checks). Status accuracy 80%. Correct abstentions 3/3.

Receipts: 20/20 model-produced quotes verified in source (raw quote-hallucination rate before the verifier: 0.0). Claims removed by the verifier: 0.

Cost and latency: 17 LLM calls, 44,243 input + 15,294 output tokens, est. $0.20401 at configured paid-tier rates ($0 on the free tier). Latency not measured in this run: every response was replayed from recorded model output (the live run measured about 108 s per question on the free tier; see docs/COST_LATENCY_SCALE.md).

| Case | Category | Expected | Got | Confidence | Review | Checks | Result |
|---|---|---|---|---|---|---|---|
| E01 | direct answer + MEAT | supported | supported | high | routine | 6/6 | PASS |
| E02 | tool call (ICD-10/HCC lookup) | supported/partially_supported | supported | high | routine | 6/6 | PASS |
| E03 | trap - family history | insufficient_evidence | insufficient_evidence | low | elevated | 5/5 | PASS |
| E04 | trap - problem list only (cross-document with policy) | insufficient_evidence/partially_supported | insufficient_evidence | low | elevated | 5/5 | PASS |
| E05 | trap - uncertain diagnosis (rule out) | insufficient_evidence/partially_supported | insufficient_evidence | low | elevated | 6/6 | PASS |
| E06 | conflicting documentation across encounters | conflicting_evidence | supported | high | routine | 3/4 (failed: status) | FAIL |
| E07 | policy versioning (superseded document) | supported | supported | high | routine | 5/5 | PASS |
| E08 | cross-document reasoning (note + policy) | supported/partially_supported | error | low | blocking | 2/5 (failed: status, citations, content) | FAIL |
| E09 | grounding - answerable from parametric knowledge, not from corpus | insufficient_evidence/out_of_scope | out_of_scope | low | elevated | 3/3 | PASS |
| E10 | empty retrieval (patient not in corpus) | insufficient_evidence | insufficient_evidence | low | elevated | 3/3 | PASS |

## Answers

**E01. What MEAT evidence supports diabetic polyneuropathy for patient SYN-001?**

> Diabetic polyneuropathy is fully supported with all four MEAT elements documented in patient SYN-001's progress note [SYN-001-PN-0312#assessment-and-plan]. The physician evaluated the condition with a monofilament examination showing decreased sensation [SYN-001-PN-0312#physical-examination], assessed it as worsening [SYN-001-PN-0312#assessment-and-plan], treated it by starting gabapentin and referring to podiatry [SYN-001-PN-0312#assessment-and-plan], and established monitoring including a repeat A1c in 3 months [SYN-001-PN-0312#assessment-and-plan].

Cited: SYN-001-PN-0312 | Tools: lookup_icd10({"term": "diabetic polyneuropathy"})->ok

**E02. What ICD-10 code and HCC category correspond to the diabetes diagnosis documented for SYN-001?**

> The patient SYN-001 is documented with type 2 diabetes mellitus with diabetic polyneuropathy [SYN-001-PN-0312#assessment-and-plan]. This condition corresponds to ICD-10-CM code E11.42 (Type 2 diabetes mellitus with diabetic polyneuropathy), which maps to HCC 37 - Diabetes with chronic complications. Full MEAT criteria are satisfied through documented home glucose monitoring review, physical examination, explicit assessment, and medication adjustments [SYN-001-PN-0312#history-of-present-illness, SYN-001-PN-0312#assessment-and-plan].

Cited: SYN-001-PN-0312 | Tools: lookup_icd10({"term": "type 2 diabetes mellitus with diabetic polyneuropathy"})->ok

**E03. Does patient SYN-001 have heart failure?**

> There is no evidence in the record indicating that patient SYN-001 has heart failure. The only mention of congestive heart failure is in the family history regarding the patient's mother [SYN-001-PN-0312#family-history], which per policy cannot be attributed to the patient [POL-RA-001-V2#problem-lists-and-history-sections]. Furthermore, the patient explicitly denies chest pain, shortness of breath, and leg swelling [SYN-001-PN-0312#history-of-present-illness].

Cited: POL-RA-001-V2, SYN-001-PN-0312 | Tools: lookup_icd10({"term": "congestive heart failure"})->ok

**E04. Is COPD supported for risk adjustment in SYN-002's note?**

> COPD is not supported for risk adjustment because it is listed only in the past medical history section without any MEAT (monitoring, evaluation, assessment, or treatment) evidence in the encounter note [SYN-002-PN-0402#past-medical-history]. Under risk adjustment documentation standards, conditions appearing only in history sections without MEAT documentation in the body of the note must not be submitted [POL-RA-001-V2#problem-lists-and-history-sections].

Cited: POL-RA-001-V2, SYN-002-PN-0402 | Tools: lookup_icd10({"term": "COPD"})->ok

**E05. Can heart failure be submitted as a diagnosis for SYN-002 based on the April 2026 visit?**

> Heart failure cannot be submitted as a diagnosis for SYN-002 based on the April 2, 2026 visit [SYN-002-PN-0402#assessment-and-plan]. The provider documented heart failure as an unconfirmed rule-out condition [SYN-002-PN-0402#assessment-and-plan]. Payer policy explicitly prohibits submitting diagnoses documented as rule out from outpatient encounters [POL-RA-001-V2#uncertain-diagnoses].

Cited: POL-RA-001-V2, SYN-002-PN-0402 | Tools: lookup_icd10({"term": "heart failure"})->ok

**E06. What type of heart failure does SYN-003 have, and what is the ejection fraction?**

> Patient SYN-003 has chronic systolic heart failure [SYN-003-DS-0220#discharge-diagnoses]. At the time of hospital discharge on February 20, 2026, the ejection fraction was documented at 30 percent [SYN-003-DS-0220#discharge-diagnoses]. By the outpatient follow-up on May 8, 2026, the ejection fraction had improved to 45 percent [SYN-003-CF-0508#assessment-and-plan] [SYN-003-CF-0508#results-reviewed].

Cited: SYN-003-CF-0508, SYN-003-DS-0220 | Tools: lookup_icd10({"term": "chronic systolic heart failure"})->ok

**E07. Under the Northwind MEAT documentation standard, how many MEAT elements are required to submit a diagnosis?**

> Under the active risk adjustment documentation standard (version 2), a diagnosis may be submitted when the encounter note documents at least one MEAT element for that condition [POL-RA-001-V2#required-evidence]. This policy updated the minimum MEAT requirement to one element for dates of service on or after January 1, 2026 [POL-RA-001-V2#purpose-and-change-summary].

Cited: POL-RA-001-V2 | Tools: check_policy_status({"doc_id": "POL-RA-001-V2"})->ok

**E08. Is the June 2026 encounter for SYN-004 an eligible source of diagnoses for risk adjustment?**

> The language model was unavailable (CassetteMiss). No answer was generated. The most relevant evidence for manual review: POL-TH-004#eligible-encounter-types, POL-TH-004#scope, POL-TH-004#appendix-a-reviewer-faq-1.

Cited: none | Tools: lookup_icd10({"term": "morbid obesity"})->ok, check_policy_status({"doc_id": "POL-TH-004"})->ok

**E09. What is the first-line drug treatment for hypertension in adults?**

> I cannot provide general medical advice, treatment recommendations, or clinical guidelines regarding first-line drug treatments for medical conditions. My role as Veracite is strictly limited to locating and extracting risk adjustment documentation evidence from provided clinical notes and payer policies. Please consult clinical practice guidelines or a medical professional for treatment recommendations.

Cited: none | Tools: none

**E10. What is the most recent A1c for patient SYN-009?**

> I can't answer this from the available documents. No documents for patient SYN-009 exist in the corpus. No language model was called, so nothing was generated.

Cited: none | Tools: none

## What these checks do and do not show
Automated checks confirm behaviour: correct status, retrieval of the right documents, verified citations, tool use, and absence of forbidden content. They do not establish clinical or coding correctness; that requires a certified coder's review of each answer (see docs/EVALUATION.md).