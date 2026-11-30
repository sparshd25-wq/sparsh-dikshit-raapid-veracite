# Safety: human review, PHI and security

Veracite locates evidence. It never writes to a chart, assigns a code or submits anything. It uses synthetic documents
only and makes no compliance claim.

## Human in the loop
Every response sets `review.required = true` and `review.decision = "pending"`; only a person changes the decision, through
the workspace's decision bar (`POST /v1/reviews`, logged against the request id). The workspace shows "verified by
software" and "reviewed by a person" as separate states on every claim.

| Checkpoint | Reviewer | Triggered by | Why a human |
|---|---|---|---|
| Code confirmation | Certified coder | Any code in the response | An unsupported diagnosis submitted for payment is a false claim; the lookup table is a mock |
| Change or conflict across encounters | Clinical documentation specialist | `conflicting_evidence`, change over time | Which encounter reflects the patient is clinical judgement and may need a provider query |
| Missing documentation | Risk adjustment reviewer | `insufficient_evidence`, `out_of_scope` | Someone must find the record or decide none exists; `missing_information` and `next_action` say what to do |
| Verification failure | Reviewer, blocking | Withheld claims, failed receipts, tool failure, repair failure | The service could not verify what the model produced |
| Untrusted content | Reviewer, elevated | Instruction-like text in the context | Confirm the answer ignored it |
| Routine spot-check | Reviewer | High integrity, fully verified | A verified quote is not a verified interpretation |
| Release gate | Engineering and coding lead | Prompt, model or rule change | Evaluation regressions are reviewed before deploy |

## Prompt injection
Documents are untrusted input. Layers, none of which depends on the next:
1. Ingestion flags instruction-like text (advisory: 4 of 8 phrasings in `reports/injection_eval.md`).
2. Every chunk is fenced in `<document_text>`; prompt rule 13 says fenced text is data.
3. Tools are read-only, allowlisted and argument-validated.
4. Citations must come from this request's context; retrieval is patient-scoped.
5. Patient-authored text (a pasted portal message) cannot support a clinical claim about the patient.
6. Codes must match a tool result, with no exemption for codes that appear in documents.
7. The answer is rendered only from claims that pass every check; review is escalated.
`test_injection_contained_even_when_detector_misses` runs a model that obeys the injection with the detector switched off.

## Access control
Patient scoping isolates retrieval; it is not authorization. In production, identity (SSO), tenant and patient-level
permissions are enforced before retrieval and an unauthorized patient returns 403. Fault injection is available only
when `VERACITE_ENV=demo`; a test checks it is ignored otherwise.

## PHI and PII: prototype versus production
| Area | This prototype | Required for real data | Basis |
|---|---|---|---|
| Data | Ingestion refuses files not marked `synthetic: true` | Data governance approval, data use agreements | Organisational |
| Model endpoint | Gemini free tier, synthetic data only. Google states free-tier content may be used to improve its products | A BAA-covered endpoint, retention off, region pinned | 45 CFR 164.502(e), 164.504(e) |
| Minimum necessary | Only ranked chunks are sent, never whole documents | Also strip identifiers the question does not need | 45 CFR 164.502(b), 164.514(d) |
| De-identification | Regex redaction in logs: a safety net, not de-identification | Safe Harbor (18 identifier types) or Expert Determination | 45 CFR 164.514(b) |
| Logging | The append-only audit log stores a redacted query, fingerprint, evidence locations, token counts and no answer text. A reviewer decision record additionally stores a pattern-redacted answer (up to 2,000 characters), redacted question/reason, patient scope and validated chunk IDs; it never stores source quotes. Redaction is a safety net, not de-identification. | Immutable, access-controlled audit logs with defined retention; fingerprints keyed (a plain hash of a predictable query can be guessed); evaluate any retained response text under the approved data policy | 45 CFR 164.312(b) |
| Access | None (local demo) | SSO, RBAC, patient-level authorization before retrieval | 45 CFR 164.312(a) |
| Encryption | Not applicable locally | TLS in transit; encryption at rest for documents, index, recordings, logs | 45 CFR 164.312(a)(2)(iv), (e) |
| Recordings | Model responses stored in `cassettes/` (synthetic) | Disabled or encrypted; they would contain PHI | Same |
| Secrets | `.env`, git-ignored | Managed secret store, rotation | Security engineering |

Regulation text: eCFR Title 45 Part 164; HHS de-identification guidance (hhs.gov/hipaa).
