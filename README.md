# Veracite

Grounded question answering over clinical notes and payer policies, built for RAAPID's Applied AI Engineer take-home
(Task 1: grounded GenAI microservice). All documents are synthetic; there is no PHI.

Sparsh Dikshit, IIT Kanpur

![Ask page](docs/img/ask.png)

| Search | API |
|---|---|
| ![Search](docs/img/search.png) | ![API](docs/img/api.png) |

Deliverables: [architecture note (2 pages)](docs/ARCHITECTURE_NOTE.pdf) · [walkthrough video](VIDEO_URL) ·
[evaluation reports](reports/) · [design decisions](docs/DESIGN.md)

## Quick start
Requires Python 3.11 or newer. On first setup, create the project environment and install the pinned dependencies once:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock
```

After that, double-click `run.bat`; it checks the existing environment and starts the API and browser workspace. It does
not reinstall dependencies on each start. If `.venv` is missing, the script prints the setup commands and exits.

| | |
|---|---|
| Windows | double-click `run.bat` |
| macOS / Linux | `./run.sh` |

The server runs at http://localhost:8000. Manual equivalent:
```bash
source .venv/bin/activate                               # Windows: .venv\Scripts\activate
python -m uvicorn veracite.api:app --host 127.0.0.1 --port 8000
```
Without an API key the service still retrieves and returns the relevant passages with citations (status
`evidence_only`, labelled as not interpreted). With a key, or with recorded responses in `cassettes/`, it returns full
model answers. To enable live Gemini answers, set `GEMINI_API_KEY` in your local `.env`; `.env` is ignored by Git and is
never created or overwritten by `run.bat`.

## Using the application
* **Ask:** choose a patient (or none for policy questions), type a question or pick an example, submit. The result shows
  the status, the answer with citations, missing information, the next action, and tabs for the evidence table (each
  statement with its quote, source and checks), the retrieved passages, MEAT elements, tool calls, processing steps and
  the raw JSON. The cited document opens on the right with quotes highlighted. A reviewer records a decision (accept,
  reject, request documentation, escalate) and can export the result as an HTML/JSON report.
* **Search documents:** keyword and semantic search over all chunks, filterable by patient and document type. No model.
* **Documents:** the nine documents and their chunks.
* **Evaluation:** results of every evaluation script.
* **Review log:** persisted decisions searchable by question, patient, request or document, with redacted question/response text, model, rationale, patient scope and clickable evidence source IDs. Explicit decisions are stored in `veracite_reviews.sqlite3`; `VERACITE_REVIEW_DB_PATH` can override its location.
* **API:** every endpoint with an editable request, the equivalent `curl` command and the live JSON response.

## How it works
```
question
  → patient scope check      refuses a mismatched patient_id, two patients, or "the patient" with no identifier
  → query normalisation      abbreviation expansion (CKD, EF, ...), spelling correction against the corpus
  → hybrid retrieval         BM25 + LSA vectors, Reciprocal Rank Fusion, scoped to one patient's chart + policies
  → evidence gate            abstains without a model call if nothing relevant was retrieved
  → model draft + tools      Gemini with native function calling: lookup_icd10 (mock), check_policy_status
  → schema validation        strict Pydantic model; one repair retry with the exact error
  → verification             per claim: quote exists in the source, quote supports the claim, policy in force
  → answer rendering         the answer is assembled only from claims that passed verification
  → review routing           evidence integrity, missing information, next action, review priority
```
Details and the reasoning for each choice: [docs/DESIGN.md](docs/DESIGN.md).

* **Corpus:** 9 synthetic documents (6 clinical notes, 3 fictional policies) in `corpus/`, 46 chunks. They include
  cases that test grounding: a family-history condition, a negated finding, a rule-out diagnosis, a problem-list-only
  condition, values that change between encounters, a superseded policy, an audio-only visit and a prompt-injection
  message.
* **Chunking:** one chunk per note section; sections over 220 estimated tokens are split on sentences with one sentence
  of overlap. Chunks keep character offsets so citations can be highlighted. Documents are never sent whole; retrieved
  chunks are packed into a token budget and anything dropped is recorded.
* **Tool calling:** the model decides when to call `lookup_icd10`; the service executes it (allowlist, argument
  validation, 2 s timeout) and returns the result to the model. Codes not confirmed by a lookup are removed from the
  answer. The ICD-10/HCC table is a mock.
* **Verification:** quotes must match the source exactly, after normalisation, or by fuzzy match that preserves every
  number, negation and content word (a one-letter typo is tolerated only when it can mean a single word in the source).
  The support check rejects claims whose quote is about a relative, negated, uncertain, historical, patient-written,
  contradicts a number, uses a previous value as current, differs in negation, or lacks the claim's key terms.
* **Concept matching:** short queries must match every concept word, so "chest pain" never returns a note about knee
  pain. The evidence gate also abstains when most of a question's key terms appear nowhere in the documents.

## Assignment requirements
| Requirement | Implementation | Evidence |
|---|---|---|
| Ingest 5–10 mock documents | `corpus/`, `veracite/ingest.py` | `tests/test_ingest.py` |
| Retrieve only relevant chunks (in-memory) | `veracite/retrieval.py` | [retrieval](reports/retrieval_ablation.md), [patient scope](reports/scope_eval.md) |
| Answer strictly from context with inline citations | `veracite/verifier.py` (rendering from verified claims) | [stress test](reports/verifier_stress.md), [claim support](reports/claim_support.md) |
| Call an external tool or function | `veracite/tools.py`, loop in `veracite/pipeline.py` | `test_happy_path_with_real_tool_call`, case E02 |
| Schema-enforced JSON output | `veracite/schema.py` | strict-schema and repair tests |
| Grounding | gate, prompt rules, verification, rendering | [gate](reports/gate_eval.md), cases E09, E10 |
| Chunking strategy and overflow plan | [docs/DESIGN.md](docs/DESIGN.md#chunking) | `test_oversized_section_split_with_overlap`, `test_context_budget_drops_and_records` |
| Retry/repair on invalid output | `Veracite._validate` | `test_malformed_json_repaired`, `test_repair_fails_twice_returns_controlled_error` |
| Prompt iteration v1 → v2 | `prompts/system_v1.md`, `prompts/system_v2.md` | [prompts/CHANGELOG.md](prompts/CHANGELOG.md) |
| ≥2 failure modes handled | 10, listed below | `tests/test_pipeline.py` |
| Eval set of 5–10 queries with results | `evals/cases.yaml` (10 core + 6 adversarial) | `make eval`, `reports/eval_v2.md` |
| Refuse or flag unsupported answers | gate, scope refusals, withheld claims | cases E03, E04, E05, E09, E10, A02, A03, A05 |
| Confidence / missing-information signal | `confidence`, `missing_information`, `next_action` | every response |
| Human in the loop | review routing, reviewer decisions | [docs/SAFETY.md](docs/SAFETY.md) |
| PHI/PII handling | redacted audit log, synthetic-only ingestion | [docs/SAFETY.md](docs/SAFETY.md) |
| Token cost, latency, scaling | `meta` on every response | [docs/COST_LATENCY_SCALE.md](docs/COST_LATENCY_SCALE.md) |
| Short note (1–2 pages) | [docs/ARCHITECTURE_NOTE.pdf](docs/ARCHITECTURE_NOTE.pdf) | |

### Failure modes
| Failure | Handling |
|---|---|
| Patient not in corpus | abstain before the model |
| Nothing relevant retrieved | evidence gate abstains before the model |
| Patient scope mismatch, two patients, none named | refused before retrieval (422 at the API for a mismatched `patient_id`) |
| Malformed JSON | one repair retry with the parser error, then a controlled error response with the evidence |
| Schema violation / unknown fields | strict validation, same repair path, counted as schema drift |
| Tool timeout or error | recorded, model told not to guess, review set to blocking |
| Rate limit (429) | exponential backoff with jitter |
| Model unavailable (no key, outage, missing recording) | falls back to verified extracted passages (`evidence_only`) |
| Fabricated or misattributed evidence | claim withheld by the quote or support check |
| Prompt injection in a document | flagged, fenced, tool allowlist, context-only citations, patient-written text cannot support claims |

Failures 4–8 can be simulated from **Ask → Options** when `VERACITE_ENV=demo`.

## Evaluation results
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

Methodology and limits of what the automated checks show: [docs/EVALUATION.md](docs/EVALUATION.md).

## Commands
```bash
pytest -q                       # unit and failure-path tests (no model needed)
make offline                    # deterministic evaluations
make eval                       # end-to-end evaluation with the model (v2, v1, comparison); records responses
make replay                     # rerun the recorded evaluation without a key
python scripts/check_setup.py   # verify the API key and list available model ids
python -m veracite ask "Is CKD stage 4 supported for SYN-002?" --json
```

## API
| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/query` | answer a question; returns `VeraciteResponse` JSON |
| POST | `/v1/query/stream` | same, with processing steps streamed as server-sent events |
| POST | `/v1/search` | ranked passages, no model |
| GET | `/v1/documents`, `/v1/documents/{id}` | corpus and chunk offsets |
| POST / GET | `/v1/reviews` | record and list reviewer decisions |
| GET | `/v1/tools/icd10?code=` | the mock ICD-10/HCC lookup the model calls as a tool |
| GET | `/v1/reports`, `/v1/health` | evaluation results, service status |

Interactive documentation at `/docs`. Response fields are defined in [veracite/schema.py](veracite/schema.py).

## Configuration
Set in `.env` (see `.env.example`): `GEMINI_API_KEY`, `VERACITE_MODEL` (exact model id, default `gemini-3.5-flash-lite`),
`VERACITE_THINKING_LEVEL`, `VERACITE_CACHE` (`demo`, `auto`, `replay`, `off`), `VERACITE_ENV` (`demo` enables failure
simulation), `VERACITE_PROVIDER` (`gemini` or `openai_compat` for Groq/Ollama), and paid-tier prices for cost estimates.

For a walkthrough, set `VERACITE_CACHE=demo` and restart. The first successful model request warms a process-local
cache; repeat the exact same question, patient scope, prompt version and retrieval mode to use it. Cached model output
is visibly labeled and passes through validation and citation verification again. Entries use an ephemeral HMAC key,
expire after 15 minutes, are limited to 128 entries and are never written to disk; restarting clears the cache. A
failed live request is never cached. The persistent `auto`, `record` and `replay` cassette modes are intended for
synthetic evaluation data only.

## Project structure
```
corpus/          synthetic notes and policies
veracite/        ingest, retrieval, tools, schema, providers, pipeline, verifier, confidence, phi, api, cli
veracite/evals/  evaluation scripts
web/             browser UI (served by the API)
evals/           test cases, held-out probes, claim-support labels
prompts/         system prompts v1 and v2, repair and tool-enforcement prompts, changelog
reports/         generated evaluation results; history/ holds the first live run
tests/           pytest suite
docs/            architecture note, design, evaluation, safety, cost and scaling
```

## Limitations
* The support check is rule-based; it catches misattribution, negation, uncertainty, tense and number mismatches but
  does not understand clinical meaning.
* The evidence gate is permissive by design and stops only part of the irrelevant questions; the rest are handled by
  verification.
* LSA is a lightweight offline baseline, not a neural embedding model. Evidence integrity is not a calibrated probability.
* The ICD-10/HCC table is a mock. Only Markdown documents are ingested.
* Patient scoping restricts retrieval; it is not access control.
