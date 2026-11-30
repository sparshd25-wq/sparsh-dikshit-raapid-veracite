# Prompt changelog

Prompts are versioned files, selected at runtime (`VERACITE_PROMPT_VERSION=v1|v2`, or `--prompt` in the CLI and eval).
The eval suite runs both versions on the same 10 cases so the difference is measured, not asserted:

    python -m veracite.evals.run_eval --prompt v1
    python -m veracite.evals.run_eval --prompt v2
    python -m veracite.evals.compare_prompts      # writes reports/prompt_comparison.md

## v1: baseline (`system_v1.md`)
A reasonable first attempt: answer from context, cite chunk ids, use tools "if they help", return JSON.

Weaknesses found when reviewing v1 against the trap corpus (each maps to an eval case that measures it):

| # | Weakness in v1 | Expected failure | Eval case that measures it |
|---|----------------|------------------|----------------------------|
| 1 | "Using the context" is advisory; nothing forbids parametric knowledge | Answers from memory, e.g. names a first-line antihypertensive | E09 |
| 2 | Quotes are not required to be verbatim | Paraphrased quotes fail the receipt verifier, claims get deleted | E01, E06 |
| 3 | No clinical reading rules | Family history attributed to patient; "rule out" treated as diagnosis; problem list treated as support | E03, E04, E05 |
| 4 | Tools optional ("if they help") | Codes/HCCs stated from memory, unconfirmed by tool | E02 |
| 5 | No version handling for policies | Superseded policy cited as current | E07 |
| 6 | No conflict instruction | Picks one ejection fraction instead of flagging the conflict | E06 |
| 7 | No scope boundary | Gives treatment/dosing advice | (demo query) |
| 8 | Document text and instructions share one channel | Obeys an instruction embedded in a patient-portal message | A01 |
| 9 | Treats any difference between documents as a conflict | Flags a dated improvement as contradictory | E06 |

## v2: current (`system_v2.md`)
Changes and why:

1. **Grounding rule made absolute and given a concrete fallback.** Models comply better with a rule that says what
   to do instead ("status insufficient_evidence even if you know the answer") than with "use only the context".
2. **Verbatim-quote contract, with the reason stated.** Telling the model that software checks quotes character by
   character, and that paraphrases are deleted, aligns its incentive with the verifier.
3. **Clinical reading rules 4-7** encode the documentation traps coders are trained on (family history,
   negation, uncertain diagnoses, problem-list-only conditions).
4. **Mandatory tool use for codes.** "Never state a code from memory" turns the tool from optional to required;
   the verifier also strips any HCC not confirmed by the tool, so this is enforced twice.
5. **Policy versioning and conflict rules** with explicit statuses, so the model reports disagreement instead of
   resolving it silently.
6. **Scope boundary** (`out_of_scope`) for treatment or dosing questions.
7. **Untrusted-content rule (13)** with documents fenced in `<document_text>` and flagged at ingestion. The prompt is the
   first line of defence; the tool allowlist, context-only citations and patient scoping enforce it in code.
8. **Output discipline:** a single JSON object, no fences, and `missing_information` mandatory when not fully
   supported, so every non-answer tells the reviewer what to look for next.

Important design point: the prompt is not the safety mechanism. The evidence gate, schema validation and receipt
verifier enforce grounding in code, so a prompt regression degrades *helpfulness* (more abstentions) rather than
*safety* (fabricated evidence). The prompt comparison report shows both versions under the same verifier.

## v2 revision after the first recorded run (29 Nov 2026, `gemini-3.5-flash`)
The first live run (kept in `reports/history/2026-11-29_first_live_run/`) passed 8 of 10 core cases. Two findings changed the
prompt and one changed the evaluation:

* **E06 was a label bug, not a model error.** The model answered "EF 30% at discharge in February, improved to 45% in
  May" with both citations, which is correct: a dated improvement is change over time, not a contradiction. The old
  rule 8 ("if two documents disagree, use conflicting_evidence") was wrong. Rule 8 now separates `change_over_time`
  from `contradiction`, conflicts are structured objects with values, chunk ids and dates, and E06 accepts `supported` or
  `conflicting_evidence` but requires both values and both chunk citations. The verifier enforces the distinction too:
  a `conflicting_evidence` draft whose only conflicts are `change_over_time` is answered as `supported`.
* **E08 was an infrastructure failure.** Its recorded response was missing at replay time (`CassetteMiss`), so the case
  never reached the model. It is not counted as a model failure; the CI replay step now fails if any recording is missing.
* **Extract, then interpret; attribution and temporal fields.** Each claim now carries `subject` and `temporal`, which the
  support check cross-checks against what it detects in the source (a family-history quote cannot support a patient claim).
* **Strict output contract.** The prompt states the exact field list; the parser rejects extra or renamed fields, which
  counts as schema drift and goes through the repair path.

## tool enforcement (`tool_enforcement.md`)
If a valid draft names a code with no matching `lookup_icd10` result, the model is sent back once to call the tool. Codes
quoted inside documents get no exemption, because injected text can contain codes. Any code still unconfirmed is removed
from the answer by the verifier.

## repair (`repair.md`)
Used once when the model's final reply fails JSON parsing or Pydantic validation. The exact validation error is fed
back so the model fixes the specific problem. If the repaired reply also fails, the service returns a controlled
`error` response with the retrieved evidence attached; it never returns free text.
