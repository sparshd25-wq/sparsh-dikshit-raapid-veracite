# Veracite: architecture and reasoning note

Sparsh Dikshit · RAAPID Applied AI Engineer take-home, Task 1 · synthetic data only


## 1. Architecture
Veracite answers questions about synthetic clinical notes and fictional payer policies for a risk adjustment reviewer, as
a FastAPI service (JSON and stage-event streaming), a CLI, and a reviewer workspace served by the same API.

```
question → patient scope → normalise → hybrid retrieval → evidence gate
         → LLM + tools → strict schema → quote, support, applicability checks → render → route

scope: refuse mismatched, ambiguous or missing patient   gate: abstain with no model call
tools: lookup_icd10 (mock), check_policy_status          render: verified claims only
```

* **Corpus:** 9 documents (6 notes, 3 policies), 46 chunks, with eight deliberate traps: family history, negation,
  rule-out, problem-list-only, change across encounters, a superseded policy, an audio-only visit, a prompt injection.
* **Chunking:** one chunk per note section (MEAT evidence lives inside sections); sections over 220 estimated tokens split
  on sentences with one sentence of overlap; every chunk keeps character offsets. Documents are never sent whole: a packer
  fills a token budget and records what it dropped; whole-document tasks would map-reduce over sections.
* **Retrieval:** abbreviation expansion and spelling correction, then BM25 and LSA vectors fused by Reciprocal Rank
  Fusion, with separate quotas for chart and policy sections and the active policy's rules attached to coding questions.
  A query is scoped to one patient; a mismatched, ambiguous or missing patient is refused before retrieval.
* **Tools:** `lookup_icd10` (a labelled mock) and `check_policy_status`, chosen by the model through native function
  calling, executed by the service with an allowlist, argument validation and a timeout. A code named without a lookup
  sends the model back to call the tool; any code still unconfirmed is removed.

## 2. Prompt and reasoning design
Prompt v1 said "answer from context" and "use tools if they help". Reviewed against the corpus it had nine weaknesses, each
mapped to an evaluation case. Prompt v2 works in two steps (extract evidence, then interpret it under the policy), makes
grounding absolute with a fallback status, states that quotes and their support are machine-checked, requires `subject`
and `temporal` on each claim, makes the tool mandatory for codes, separates change over time from contradiction, and
treats document text as data. The loop is a bounded state machine (three tool rounds, then a forced JSON turn) that maps
onto LangGraph nodes if it gains branches; no framework sits in the core path, so every step is visible.

## 3. Grounding and guardrails
Grounding is enforced in code, so a prompt regression costs helpfulness, not safety:

1. **Gate:** no chart or nothing relevant means abstention with no model call.
2. **Strict schema:** unknown or renamed fields fail validation (schema drift), get one repair, then a controlled error.
3. **Receipt:** the quote must occur in a chunk from this request; fuzzy matches must keep every number, negation and
   content word, so "chronic liver disease" cannot verify "chronic kidney disease".
4. **Support:** numbers must agree; a relative's history, negated, uncertain or historical evidence, and patient-authored
   text cannot support an affirmative patient claim; key terms must appear; codes must match a tool result.
5. **Applicability:** a policy must be in force on the encounter date.
6. **Rendering:** the answer is built only from claims that pass, so memorised text cannot reach it.

Every response carries evidence integrity (a heuristic with hard caps, `calibrated: false`), `missing_information`, a
`next_action` and a review priority. Ten failure modes are handled and tested; if no model is available the service falls back to verified, cited passages (`evidence_only`) instead of failing. **Human review**
is always required: the workspace separates software verification from a reviewer's Accept, Reject, Request
documentation or Escalate, logged by request id. **PHI:** synthetic only; real data needs a BAA-covered endpoint,
minimum-necessary context, authorization before retrieval, encryption and immutable audit logs (`docs/SAFETY.md`).

## 4. Evaluation results
<!-- EVAL:START -->
**End-to-end** (`gemini-3.5-flash-lite`, prompt v2, 2026-11-29 20:56 UTC; replays offline with `make replay`):

* 16/16 cases passed (core 10/10, adversarial 6/6); 82/82 checks; correct abstentions 6/6.
* 18/18 model quotes found in the source; 17/18 drafted claims passed every check; schema drift events 0.
* 14 model calls, 39,343 input and 9,373 output tokens; median live latency 2309.0 ms; $0.03524 at the configured paid rates ($0 on the free tier).
* Prompt v1 vs v2: cases passed 16 vs 16; claims established 20 vs 17; schema drift 0 vs 0.

**Offline, deterministic (rerun in CI):**

* Receipt stress test: similarity alone accepted 42/42 altered numbers and 10/26 entity swaps; with the guards 0/325 meaning-changing quotes pass, 113/113 genuine quotes verify (101/102 with a typo; the rest fail closed on typos inside critical words).
* Claim support (36 hand-labelled pairs): 0/36 unsupported claims let through, 0/36 supported claims withheld.
* Patient scope: 0/301 cross-patient chunks retrieved; 5/5 scope violations refused with no model call.
* Gate (held-out set 3, never used for tuning): 0/8 valid questions blocked, 5/8 irrelevant questions stopped before the model (development: 0/12 and 10/12).
* Retrieval (hybrid): 13/14 development and 7/8 held-out probes in the top 5; case document recall 11/11 without policy anchoring.
* Injection: the advisory detector flags 4/8 phrasings; containment is tested with it switched off.
* 101 offline tests cover every failure path with a scripted model. Automated checks test behaviour, not clinical correctness.
<!-- EVAL:END -->

## 5. Known limitations
* The support check is rule-based and conservative: it catches misattribution, negation, certainty, tense and number
  mismatches, not clinical meaning. Its benchmark labels are the author's.
* The cue lists are short and English-only; they flag, they do not parse full scope.
* The gate is permissive by design: it stopped 4 of 8 held-out irrelevant questions; the rest rely on later checks.
* LSA is not a neural embedding model; evidence integrity is uncalibrated; the ICD-10/HCC table is a mock.
* Markdown documents only; patient scoping isolates retrieval and is not authorization.

## 6. Productionizing inside RAAPID
1. **Ingestion:** consume DocumentAI output; keep section-aware chunks with offsets mapped to page coordinates.
2. **Symbolic layer:** replace the mock with the official CMS mapping and the clinical knowledge graph; move MEAT, version
   and attribution rules from prompt text into versioned rule code enforced by the checks.
3. **Model access:** a HIPAA-eligible endpoint under a BAA, retention off, region pinned, exact model versions.
4. **Evaluation as a release gate:** grow the cases into a coder-labelled gold set; CI replays recordings and blocks
   regressions; reviewer overrides from the review log become the live quality signal and calibrate evidence integrity.
5. **Scale:** embeddings at ingestion, a managed index filtered by tenant and patient, batch inference for retrospective
   review, deterministic pre-lookup of named codes, per-tenant rate limits and cost dashboards.
