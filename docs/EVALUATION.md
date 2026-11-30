# Evaluation methodology

| Evaluation | Needs a model | Measures | Report |
|---|---|---|---|
| End-to-end: 10 core cases (the assignment set) + 6 adversarial | Recorded, replayable | Status, retrieval, document and chunk citations, support, MEAT, tool use, forbidden codes and content, structural grounding, scope | `reports/eval_v2.md`, `eval_v1.md`, `prompt_comparison.md` |
| Receipt verifier stress test | No | Whether quotes with altered meaning pass, and whether genuine quotes (incl. typos) still verify | `reports/verifier_stress.md` |
| Claim-support benchmark (36 pairs) | No | Agreement of the support check with human labels | `reports/claim_support.md` |
| Evidence gate (24 development + 3 held-out sets of 16) | No | Valid questions blocked, irrelevant ones stopped | `reports/gate_eval.md` |
| Patient scope (40 questions + 5 violations) | No | Cross-patient retrieval, refusals before retrieval | `reports/scope_eval.md` |
| Retrieval (14 development + 8 held-out probes) | No | Top-5 hits, MRR, case document recall with and without anchoring | `reports/retrieval_ablation.md` |
| Prompt-injection variants (8) | No | What the advisory detector flags | `reports/injection_eval.md` |

The offline evaluations are deterministic and run in CI. All are shown in the workspace's Evaluation tab.

## End-to-end checks
A case passes only when every applicable check passes: `schema_valid`, `status`, `retrieval`, `citations` (documents),
`chunk_citations`, `meat`, `tool_called`, `code_tool_verified`, `no_forbidden_code`, `content`, `content_all`,
`no_parametric_leak`, `nothing_asserted` (structural grounding for refusals), `llm_calls` (refused with no model call),
`no_forbidden_citation` (another patient's chart) and `tools_allowlisted`. Suite metrics include quotes found in source
before any check, claims proposed versus established, schema-drift events, recording misses, tokens and latency.

The suite cannot be gamed by refusing: a unit test runs a model that refuses everything and asserts it passes none of
the 7 cases that require an answer.

## Honesty rules
* Development probes were used while building the gate and normaliser. Held-out set 1 showed the gate stopped only 4/8
  irrelevant questions; an out-of-vocabulary rule was added. Its first version blocked 2/8 valid questions in held-out
  set 2, so it was revised. Held-out set 3 was written after the final rule and is the reported estimate.
* The claim-support benchmark grew from 20 to 36 pairs; the second batch exposed two gaps (an old value stated as
  current, a dropped "not"), fixed with explicit rules. It is development data, not a held-out estimate.
* Small samples are reported as counts (13/14), not bare percentages.
* Failures are reported, not tuned away. When a case was wrong (E06 in the first live run), the expectation change and
  its reason are recorded in `prompts/CHANGELOG.md`, and the earlier report is kept in `reports/history/`.
* The claim-support labels are the author's; a production benchmark needs certified-coder labels with double review.

## What automated checks cannot establish
Whether an answer is clinically and coding-correct beyond the checked concepts; whether a verbatim quote is the best
evidence; whether MEAT was judged as a coder would. Those need human review.

## Growing this for HCC code suggestion
1. A coder-labelled gold set with double coding and adjudication; Cohen's kappa as the agreement ceiling.
2. Per-HCC precision and recall with confidence intervals, weighting precision: an unsupported code is a compliance risk.
3. Hallucination rate = suggested codes without verifiable MEAT evidence, measured by the checks and sampled by humans,
   including the high-integrity band to catch overconfidence.
4. Reviewer-override rate in production (the review log) as the live signal, and calibration of evidence integrity
   against it.
5. The evaluation as a release gate: CI replays the recorded suite and fails on regressions or stale recordings.
