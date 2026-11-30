"""Side-by-side comparison of prompt v1 and v2 on the same eval cases.  python -m veracite.evals.compare_prompts"""
from __future__ import annotations

import json

from ..config import settings


def main():
    runs = {}
    for pv in ("v1", "v2"):
        p = settings.reports_dir / f"eval_{pv}.json"
        if not p.exists():
            raise SystemExit(f"Missing {p.name}. Run: python -m veracite.evals.run_eval --prompt {pv}")
        runs[pv] = json.loads(p.read_text(encoding="utf-8"))
    a, b = runs["v1"], runs["v2"]
    L = ["# Prompt comparison: v1 vs v2", "", f"Same 10 cases, same retriever, same verifier, model `{b['model']}`.", "",
         "| Metric | v1 | v2 |", "|---|---|---|"]
    for k, label in [("cases_passed", "Cases passed"), ("checks_passed", "Checks passed"), ("status_accuracy", "Status accuracy"),
                     ("abstention_correct", "Correct abstentions"), ("receipts_verified", "Quotes verified"),
                     ("raw_quote_hallucination_rate", "Raw quote-hallucination rate"), ("claims_removed_by_verifier", "Claims removed by verifier"),
                     ("llm_calls", "LLM calls"), ("tokens_in", "Input tokens"), ("tokens_out", "Output tokens")]:
        L.append(f"| {label} | {a['summary'][k]} | {b['summary'][k]} |")
    L += ["", "| Case | Category | v1 status | v1 | v2 status | v2 |", "|---|---|---|---|---|---|"]
    for ra, rb in zip(a["rows"], b["rows"]):
        L.append(f"| {ra['id']} | {ra['category']} | {ra['status']} | {'PASS' if ra['passed'] else 'FAIL'} | {rb['status']} | {'PASS' if rb['passed'] else 'FAIL'} |")
    L += ["", "Note: v1 runs under the same receipt verifier, so its fabricated quotes are removed rather than shown. "
          "The difference between versions therefore appears as lost answers and wrong statuses, not as unsafe output."]
    (settings.reports_dir / "prompt_comparison.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
