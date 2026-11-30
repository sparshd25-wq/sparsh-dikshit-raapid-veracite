# Design decisions

Each section gives the decision, the reason, the alternative rejected and the evidence.

## Four things that are easy to confuse
| | Meaning | Where Veracite checks it |
|---|---|---|
| The model **knows** X | X is in its training data | Not trusted. Prompt rule 1; answers are rendered only from verified claims, so memorised text cannot reach the answer (E09) |
| The retriever **found** text about X | A chunk is lexically or semantically similar | `retrieval.py`, evidence gate |
| A quote **exists** | The quoted words occur in a chunk this request was given | Receipt check (`verifier.locate`) |
| The quote **supports** the claim | Numbers, attribution, negation, certainty, tense and key terms agree | Support check (`ReceiptVerifier.support`) |

## Patient scope (before retrieval)
A request is refused before any search when its `patient_id` contradicts the patient named in the question (422 at the
API), when it names two patients, or when it is about "the patient", "he" or "she" without an identifier. A
patient-scoped query retrieves only that chart plus the policies. Result: 0 of 301 retrieved chunks from another patient,
5 of 5 scope violations refused with no model call (`reports/scope_eval.md`). This isolates retrieval; it is not
authorization (`docs/SAFETY.md`).

## Chunking
* **One chunk per note section.** Coders reason per section and MEAT evidence lives inside sections, so a citation points
  at one passage and a family-history sentence never shares a chunk with the assessment.
* **220 estimated tokens, one-sentence overlap** for long sections (the policy FAQ). Fixed 1,000-token windows would merge
  whole notes and blur citations; semantic chunking adds a model dependency for documents that already have headings.
* **Metadata travels with the chunk** (patient, encounter date and type, provider type, policy version and status) and is
  printed in the context header, because eligibility and versioning are metadata questions.
* **Beyond the context window:** documents are never sent whole. `pack_context` adds ranked chunks to a token budget and
  records what it dropped. Whole-document tasks would map-reduce over sections.
* Scope: Markdown only. PDF, OCR, tables and page coordinates are production integrations.

## Retrieval
Abbreviation expansion and spelling correction (every rewrite reported), then BM25 and latent semantic (LSA) vectors fused
by Reciprocal Rank Fusion. LSA is a deterministic, offline, zero-cost baseline, not a neural embedding model; a Gemini
embedding backend is pluggable (`VERACITE_DENSE=gemini`). Chart and policy sections get separate quotas so policy text
cannot crowd out exam and lab evidence, and coding questions always carry the active policy's governing rules.
Measured (`reports/retrieval_ablation.md`): 13/14 development and 7/8 held-out probes in the top 5; hybrid is the only
retriever that recalls every expected document on all 11 cases without policy anchoring.

## Evidence gate
Abstains before any model call when the patient has no chart; when fewer than 34% of the question's content terms appear
in any single retrieved passage and the best semantic match is under 0.12; or when most of the question's key terms appear
nowhere in the corpus and no passage covers half of the question (coding questions exempt, since codes come from the tool). It is deliberately permissive: blocking a
valid question is the costly error. Held-out set 3, written after the final rule: 0/8 valid blocked, 5/8 irrelevant stopped
(`reports/gate_eval.md` records how sets 1 and 2 shaped the rule). Questions that pass but cannot be answered are handled
by the prompt and the support check.

## Tool calling
The model receives JSON-schema declarations, decides mid-reasoning to call `lookup_icd10` (exactly one of `code` or
`term`) or `check_policy_status`, and the service executes the call: allowlisted, argument-validated, timed out at 2 s,
result fed back. If a valid draft names a code with no matching lookup, the model is sent back once to call the tool
(`prompts/tool_enforcement.md`). Any code or HCC still unconfirmed, structured or in prose, is removed from the answer.
Codes that appear inside documents get no exemption, because injected text can contain codes. A timed-out thread is
abandoned, not killed (Python cannot cancel a running thread); a real HTTP tool would use a transport timeout and a
circuit breaker.

## Structured output
`LLMDraft` is strict (`extra="forbid"`): a renamed or unknown field fails validation, is counted as schema drift and goes
through one repair retry with the exact error; a second failure returns a controlled error that still carries the
evidence. Answering statuses require at least one claim. `VeraciteResponse` adds what only code may write: the three
checks per claim, the rendered answer, evidence integrity, review routing, trace, cost and latency. Validation guarantees
shape, not truth; the checks below exist for truth.

## The three checks
1. **Receipt.** Exact match; then normalized (case, whitespace, quote characters) with an index map back to exact source
   offsets; then fuzzy (similarity 0.92 or above) only if every number, negation, meaning-critical word and content word
   survives, aligned word by word over the full source span. Fuzzy matching exists to tolerate typos and filler words,
   never a different word. Stress test: similarity alone accepted 42/42 altered numbers and 10/26 entity swaps
   ("chronic liver disease" for "chronic kidney disease"); with the guards 0 of 325 meaning-changing quotes pass and every
   genuine quote verifies (`reports/verifier_stress.md`). Typos inside critical words fail closed by design.
2. **Support.** Rule-based and conservative. A number in the claim must appear in the evidence (a different number means
   *contradicted*); a relative's history cannot support a patient claim; negated or uncertain evidence cannot support an
   affirmative claim; historical evidence (NegEx-style scope) cannot support a current claim; patient-authored text (a
   portal message) is not provider documentation; most key terms of the claim must appear in the evidence; codes must
   match a tool result. Benchmark: 0/20 unsupported claims let through, 0/20 supported claims withheld, 19/20 exact labels
   (`reports/claim_support.md`, author-labelled development data).
3. **Applicability.** A policy applies if it was in force on the latest encounter date in context; a superseded policy
   cited for a later encounter is flagged and cannot support a claim.

The answer is rendered from claims that pass all three, with their chunk citations. The model's own wording is returned
as `draft_answer` for audit and never shown as the answer.

## When no model is available
If there is no API key, the provider is down, or a recorded response is missing, the service does not return an error
screen. It selects the sentences in the retrieved chunks that best match the question, runs them through the same quote
and support checks, and returns them with citations under status `evidence_only` ("passages found, not interpreted"),
with review set to elevated. Retrieval and evidence keep working; only interpretation is withheld. Search
(`/v1/search`) never uses a model.

## Change over time versus contradiction
Values that differ across dated encounters (EF 30% in February, 45% "improved" in May) are reported as
`change_over_time`, not as a conflict. `conflicting_evidence` is reserved for statements that cannot be reconciled from
the context; the verifier downgrades a conflict draft whose only conflicts are changes over time. This came from the first
live run, where the original expectation was wrong (`prompts/CHANGELOG.md`).

## Evidence integrity (returned as `confidence`)
`0.15 retrieval + 0.25 receipt integrity + 0.25 claim support + 0.15 MEAT coverage + 0.20 consistency` (MEAT omitted when
not applicable), banded at 0.75 and 0.5, then capped by rules: conflicts, withheld claims, failed receipts, tool failures
and unconfirmed codes can never be "high". It is a transparent heuristic over the checks, returned with
`calibrated: false`; calibrating it needs coder-labelled outcomes.

## Why no LangChain, LlamaIndex or vector database
The assignment asks to see the reasoning loop, the repair path and the grounding mechanism. Written directly, each is
short and visible in a stack trace; a framework would hide exactly what is being assessed. The loop is a bounded state
machine (scope, retrieve, gate, draft, tool, validate, verify, route) that maps one-to-one onto LangGraph nodes if it gains
branches. Forty-six chunks fit in memory; a vector database adds an operational dependency with no measurable benefit here.
