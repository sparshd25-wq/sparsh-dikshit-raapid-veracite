<div align="center">

# Veracite

### Clinical evidence, with the source in view.

Grounded question answering over synthetic clinical notes and payer policies.
Every supported claim is checked against its cited passage before it is shown.

[![CI](https://github.com/sparshd25-wq/sparsh-dikshit-raapid-veracite/actions/workflows/ci.yml/badge.svg)](https://github.com/sparshd25-wq/sparsh-dikshit-raapid-veracite/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-service-009688?logo=fastapi&logoColor=white)
![Synthetic data](https://img.shields.io/badge/data-synthetic-6b7280)
![Offline tests](https://img.shields.io/badge/offline%20tests-101-success)

RAAPID Applied AI Engineer take-home · Task 1<br>
**Sparsh Dikshit** · IIT Kanpur

[Quick start](#quick-start) · [How it works](#how-it-works) · [Evaluation](#evaluation) · [API](#api)

[Architecture note](docs/ARCHITECTURE_NOTE.pdf) · [Design](docs/DESIGN.md) · [Safety](docs/SAFETY.md) ·
[Cost and scaling](docs/COST_LATENCY_SCALE.md)

<br>

<img src="docs/img/ask-result.png" alt="Veracite answer with evidence status, verified passages, and highlighted source note" width="100%">

<sub>Ask a chart question, inspect the evidence, and open the cited source alongside the answer.</sub>

</div>

## What it does

| Grounded answers | Scoped retrieval | Review-ready output |
|---|---|---|
| Shows supporting passages and verifies citations before rendering claims. | Keeps chart questions within one patient's notes plus applicable policies. | Surfaces evidence integrity, missing information, next steps, and reviewer decisions. |

Veracite is a working prototype for evidence review, not an autonomous coding tool. The nine example documents are
fictional; there is no real patient information (PHI).

## Quick start

**Requirements:** Python 3.11 or newer. A Gemini API key is optional: without one, the app still searches and returns
cited passages in clearly labelled evidence-only mode.

### 1. Get the code

```bash
git clone https://github.com/sparshd25-wq/sparsh-dikshit-raapid-veracite.git
cd sparsh-dikshit-raapid-veracite
```

### 2. Install dependencies

Windows (PowerShell or Command Prompt):

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock
```

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.lock
```

### 3. Add a model key (optional)

Get a Gemini API key at [Google AI Studio](https://aistudio.google.com/apikey): sign in with your Google account, create a key, then copy it into the `GEMINI_API_KEY` field in your project’s `.env` file. Never commit `.env` to GitHub or share it publicly.

Copy `.env.example` to `.env`, then replace the placeholder with your own Gemini key:

```powershell
copy .env.example .env        # Windows
```

```bash
cp .env.example .env          # macOS / Linux
```

`.env` is ignored by Git. Never commit it. The app also supports an OpenAI-compatible provider; see
[Configuration](#configuration).

### 4. Start Veracite

| Windows | macOS / Linux |
|---|---|
| Double-click `run.bat` or run `.\run.bat` | Run `./run.sh` |

Open **http://localhost:8000**. Keep the terminal open while using the app; press `Ctrl+C` to stop it.

`run.bat` expects the environment from step 2 and checks its dependencies before starting. `run.sh` creates the
environment and installs dependencies on first run. If no `.env` exists, it copies the template; it never replaces
an existing `.env`.

<details>
<summary><strong>Manual start and troubleshooting</strong></summary>

Manual server command:

```bash
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m uvicorn veracite.api:app --host 127.0.0.1 --port 8000
```

* **`py` is not recognized:** install Python with “Add python.exe to PATH”, or use the full path to `python.exe`.
* **`run.bat` reports missing packages:** run `.venv\Scripts\python.exe -m pip install -r requirements.lock`.
* **Port 8000 is busy:** stop the other service or change the manual command to `--port 8001`.
* **Answers are evidence-only with a key configured:** check that `.env` is in the project root and run
  `python scripts/check_setup.py`.

</details>

## Take a look around

| Ask and inspect evidence | Search the corpus |
|---|---|
| <img src="docs/img/ask.png" alt="Ask screen with patient scope and example questions" width="100%"> | <img src="docs/img/search.png" alt="Search results with highlighted source passage" width="100%"> |

| Browse documents | Keep a review trail |
|---|---|
| <img src="docs/img/documents.png" alt="Synthetic notes and policies in the documents view" width="100%"> | <img src="docs/img/review-log.png" alt="Reviewer decisions and linked evidence in the review log" width="100%"> |

**Download:** [README and site screenshots (ZIP)](docs/veracite-readme-assets.zip)

<details>
<summary><strong>API explorer screenshot</strong></summary>

<img src="docs/img/api.png" alt="Interactive API explorer with request and JSON response" width="100%">

</details>

## How it works

```mermaid
flowchart LR
    Q[Question] --> S[Patient scope]
    S --> R[Hybrid retrieval]
    R --> G{Evidence gate}
    G -->|Relevant context| M[Model draft and tools]
    G -->|No support| A[Abstain]
    M --> V[Schema validation]
    V --> C[Claim and citation checks]
    C --> O[Verified answer]
    O --> H[Human review]
```

* **Scope and retrieval:** normalize common abbreviations and spelling; combine BM25 and LSA rankings with Reciprocal
  Rank Fusion. Patient questions retrieve only that chart and applicable policies.
* **Evidence budgeting:** split long sections on sentence boundaries with overlap, retain source offsets for highlights,
  and record anything dropped when the context budget is reached.
* **Model and tools:** Gemini function calling can use an allowlisted mock ICD-10/HCC lookup and policy-status check.
  A strict Pydantic response schema allows one repair retry.
* **Verification:** source quotes must match; support checks reject misattribution, negation, uncertainty, stale values,
  unsupported numbers, and other meaning-changing mismatches. Only supported claims are rendered.
* **Human review:** show evidence integrity, missing information, and review priority; reviewers can accept, reject,
  request documentation, or escalate a result.

<details>
<summary><strong>Corpus, failure handling, and safety boundaries</strong></summary>

The corpus has **9 synthetic documents** (6 fictional clinical notes and 3 fictional policies), represented by 46
retrieval chunks. Cases cover family history, negation, rule-outs, problem-list-only conditions, changing values,
superseded policies, audio-only visits, and prompt injection.

| Condition | Behavior |
|---|---|
| Patient is missing, ambiguous, or mismatched | Refuse or ask for scope before retrieval |
| No useful evidence is retrieved | Abstain before a model call |
| Model output is malformed or violates the schema | One repair attempt, then a controlled response |
| Tool fails or times out | Record the failure and block unsupported guessing |
| Model is unavailable or has no key | Return clearly labelled evidence-only passages |
| Evidence is fabricated or misattributed | Withhold the unsupported claim |
| A document contains prompt injection | Treat it as untrusted context; enforce tool allowlist and verification |

All notes and policies are synthetic. Review logs redact question and response text, but patient scoping is not access
control. The rule-based support checks do not establish clinical correctness; human review is required. See
[Safety](docs/SAFETY.md) and [Evaluation methodology and limitations](docs/EVALUATION.md).

</details>

## Evaluation

| Check | Result |
|---|---:|
| End-to-end cases | **16/16** passed (10 core, 6 adversarial) |
| Individual end-to-end checks | **82/82** |
| Model-produced quotes found in source | **18/18** |
| Unsupported claims passed the support check | **0/36** |
| Cross-patient chunks retrieved | **0/301** |
| Meaning-changing quotes accepted by guarded verifier | **0/325** |
| Offline unit and failure-path tests | **101** |

Offline evaluations are deterministic. The live model evaluation and its recorded results are described in
[reports/eval_v2.md](reports/eval_v2.md); methodology and caveats are in [docs/EVALUATION.md](docs/EVALUATION.md).
The repository does not include live-response cassette recordings by default, so replay requires recordings to be
available in `cassettes/`.

<details>
<summary><strong>Re-run checks</strong></summary>

```bash
pytest -q                       # offline tests; no model key needed
make offline                    # deterministic verifier, scope, gate, and retrieval evaluations
make replay                     # replay only when matching cassette recordings are available
make eval                       # live end-to-end evaluation; requires a configured model provider
python scripts/check_setup.py   # check provider configuration and available Gemini model IDs
python -m veracite ask "Is CKD stage 4 supported for SYN-002?" --json
```

</details>

## Configuration

Set values in the local `.env` file. The complete, commented template is in
[`.env.example`](.env.example).

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini key; optional for evidence-only mode |
| `VERACITE_MODEL` | Exact model ID (default: `gemini-3.5-flash-lite`) |
| `VERACITE_PROVIDER` | `gemini` or `openai_compat` (for example, Groq or local Ollama) |
| `VERACITE_PROMPT_VERSION` | Prompt version: `v1` or `v2` |
| `VERACITE_CACHE` | `demo`, `auto`, `record`, `replay`, or `off` |
| `VERACITE_ENV` | Set to `demo` to enable the UI's failure simulations |
| `VERACITE_DENSE` | `lsa` for offline vectors; optional neural embeddings need a configured provider |
| `VERACITE_LLM_*` | Timeouts, retry, token, and model-call limits |
| `VERACITE_REVIEW_DB_PATH` | Optional path for the local reviewer decision database |

Demo cache entries are process-local, expire after 15 minutes, and are not written to disk. Persistent cassette modes
are intended for synthetic evaluation data only.

## API

Interactive documentation is available at **[/docs](http://localhost:8000/docs)** when the server is running.

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/v1/query` | Answer a question with a validated `VeraciteResponse` |
| `POST` | `/v1/query/stream` | Stream query processing steps as server-sent events |
| `POST` | `/v1/search` | Search ranked passages without a model call |
| `GET` | `/v1/documents`, `/v1/documents/{id}` | Browse documents and source chunks |
| `GET` / `POST` | `/v1/reviews` | List or record reviewer decisions |
| `GET` | `/v1/tools/icd10?code=` | Use the mock ICD-10/HCC lookup |
| `GET` | `/v1/reports`, `/v1/health` | Read evaluation reports and service status |

## Project map

| Path | Contents |
|---|---|
| `veracite/` | API, pipeline, retrieval, providers, schema, verification, and review storage |
| `web/` | Browser workspace served by the API |
| `corpus/` | Synthetic clinical notes and fictional payer policies |
| `evals/`, `tests/` | Evaluation cases and automated tests |
| `prompts/` | Versioned system, repair, and tool-enforcement prompts |
| `reports/` | Generated evaluation results |
| `docs/` | [Design](docs/DESIGN.md), [safety](docs/SAFETY.md), [evaluation](docs/EVALUATION.md), and [cost/scaling](docs/COST_LATENCY_SCALE.md) |

<div align="center">

<sub>All patients, notes, and policies are fictional. Veracite provides evidence for a reviewer, not coding decisions.</sub>

</div>
