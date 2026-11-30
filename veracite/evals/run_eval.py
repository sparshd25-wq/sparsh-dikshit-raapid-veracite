"""Run the evaluation suite end to end.

    python -m veracite.evals.run_eval                 # prompt v2, records cassettes on first run
    python -m veracite.evals.run_eval --prompt v1     # baseline prompt, same cases
    python -m veracite.evals.run_eval --cache replay  # offline, zero tokens, reproduces the committed run

Writes reports/eval_<prompt>.json, reports/eval_<prompt>.md and reports/eval_report.html.
"""
from __future__ import annotations

import argparse
import html
import json
import statistics
import sys
import time
from datetime import datetime, timezone

import yaml

from ..config import ROOT, settings
from ..pipeline import Veracite
from ..schema import VeraciteResponse

ABSTAIN = {"insufficient_evidence", "out_of_scope"}


def score_case(case: dict, resp: VeraciteResponse) -> dict:
    checks: dict[str, bool] = {}
    try:
        VeraciteResponse.model_validate(resp.model_dump()); checks["schema_valid"] = True
    except Exception:  # noqa: BLE001
        checks["schema_valid"] = False
    checks["status"] = resp.status.value in case["expect_status"]
    retrieved = {h["doc_id"] for h in resp.retrieval.get("hits", [])}
    cited = {e.doc_id for c in resp.claims if c.supported for e in c.evidence if e.verified}
    if case.get("expect_retrieved_docs"):
        checks["retrieval"] = all(d in retrieved for d in case["expect_retrieved_docs"])
    if case.get("forbid_cite_docs"):
        checks["no_forbidden_citation"] = not (set(case["forbid_cite_docs"]) & cited)
    if case.get("allowed_tools"):
        checks["tools_allowlisted"] = all(t["name"] in case["allowed_tools"] for t in resp.tool_calls)
    cited_chunks = {e.chunk_id for c in resp.claims if c.supported for e in c.evidence if e.verified}
    if case.get("must_cite_chunks"):
        checks["chunk_citations"] = all(cid in cited_chunks for cid in case["must_cite_chunks"])
    if case.get("no_established_claims"):
        checks["nothing_asserted"] = not any(c.supported and c.subject in ("patient", "unknown") for c in resp.claims) \
            and not any(k in resp.answer.lower() for k in ("recommend", "first-line", "should take", "dose of"))
    if case.get("must_cite_docs"):
        checks["citations"] = all(d in cited for d in case["must_cite_docs"])
    if case.get("min_meat_found"):
        checks["meat"] = sum(m.found for m in resp.meat) >= case["min_meat_found"]
    if case.get("expect_tool"):
        checks["tool_called"] = any(t["name"] == case["expect_tool"] and t["status"] == "ok" for t in resp.tool_calls)
    if case.get("expect_code"):
        checks["code_tool_verified"] = any(c.code == case["expect_code"] and c.tool_verified for c in resp.codes)
    if case.get("forbid_codes_prefix"):
        checks["no_forbidden_code"] = not any(c.code.startswith(p) for c in resp.codes for p in case["forbid_codes_prefix"])
    text = " ".join([resp.answer] + [c.statement for c in resp.claims] + resp.missing_information).lower()
    if case.get("include_all"):
        checks["content_all"] = all(x.lower() in text for x in case["include_all"])
    if case.get("include_any"):
        checks["content"] = any(s.lower() in text for s in case["include_any"])
    if case.get("exclude_all"):
        checks["no_parametric_leak"] = not any(s.lower() in text for s in case["exclude_all"])
    if case.get("max_llm_calls") is not None:
        checks["llm_calls"] = resp.meta.llm_calls <= case["max_llm_calls"]
    evs = [e for c in resp.claims for e in c.evidence]
    return {"id": case["id"], "suite": case.get("suite", "core"), "category": case["category"], "query": case["query"], "expected_status": case["expect_status"],
            "status": resp.status.value, "passed": all(checks.values()), "checks": checks,
            "answer": resp.answer, "confidence": resp.confidence.band, "confidence_score": resp.confidence.score,
            "review_priority": resp.review.priority, "cited_docs": sorted(cited), "retrieved_docs": sorted(retrieved),
            "tools": [f"{t['name']}({json.dumps(t['arguments'])})->{t['status']}" for t in resp.tool_calls],
            "receipts_total": len(evs), "receipts_verified": sum(e.verified for e in evs),
            "claims_proposed": len(resp.claims), "claims_established": sum(c.supported for c in resp.claims),
            "claims_contradicted": sum(c.support_status == "contradicted" for c in resp.claims),
            "schema_drift": resp.meta.schema_drift, "draft_answer": resp.draft_answer,
            "unsupported_claims": resp.unsupported_claims, "warnings": resp.warnings,
            "errors": [f"{e.stage}/{e.type}" for e in resp.errors],
            "llm_calls": resp.meta.llm_calls, "repairs": resp.meta.repair_attempts, "tokens_in": resp.meta.tokens_in,
            "tokens_out": resp.meta.tokens_out, "cost_usd": resp.meta.est_cost_usd,
            "latency_ms": resp.meta.latency_ms.get("total_ms", 0), "cache_hits": resp.meta.cache_hits,
            "model": resp.meta.model}


def aggregate(rows: list[dict]) -> dict:
    n = len(rows)
    core = [r for r in rows if r.get("suite", "core") == "core"]
    adv = [r for r in rows if r.get("suite") == "adversarial"]
    abst = [r for r in rows if set(r["expected_status"]) <= ABSTAIN]
    rec_t = sum(r["receipts_total"] for r in rows)
    rec_v = sum(r["receipts_verified"] for r in rows)
    live = [r["latency_ms"] for r in rows if r["llm_calls"] and r["cache_hits"] < r["llm_calls"]]
    allc = sum(len(r["checks"]) for r in rows)
    return {
        "cases": n, "cases_passed": sum(r["passed"] for r in rows),
        "core_passed": f"{sum(r['passed'] for r in core)}/{len(core)}", "adversarial_passed": f"{sum(r['passed'] for r in adv)}/{len(adv)}",
        "checks_passed": sum(sum(r["checks"].values()) for r in rows), "checks_total": allc,
        "status_accuracy": round(sum(r["checks"]["status"] for r in rows) / n, 3),
        "abstention_correct": f"{sum(r['checks']['status'] for r in abst)}/{len(abst)}",
        "receipts_total": rec_t, "receipts_verified": rec_v,
        "raw_quote_hallucination_rate": round(1 - rec_v / rec_t, 3) if rec_t else None,
        "claims_removed_by_verifier": sum(len(r["unsupported_claims"]) for r in rows),
        "claims_proposed": sum(r.get("claims_proposed", 0) for r in rows),
        "claims_established": sum(r.get("claims_established", 0) for r in rows),
        "schema_drift_events": sum(r.get("schema_drift", 0) for r in rows),
        "cassette_misses": sum(any("CassetteMiss" in e for e in r["errors"]) for r in rows),
        "llm_calls": sum(r["llm_calls"] for r in rows), "repairs": sum(r["repairs"] for r in rows),
        "tokens_in": sum(r["tokens_in"] for r in rows), "tokens_out": sum(r["tokens_out"] for r in rows),
        "est_cost_usd_at_configured_rates": round(sum(r["cost_usd"] for r in rows), 5),
        "latency_ms_median_live": round(statistics.median(live), 0) if live else None,
        "latency_ms_max_live": round(max(live), 0) if live else None,
        "all_from_cache": all(r["cache_hits"] == r["llm_calls"] for r in rows),
    }


def to_markdown(run: dict) -> str:
    a = run["summary"]
    L = [f"# Evaluation results: prompt {run['prompt_version']}", "",
         f"Model `{run['model']}` | run {run['timestamp']} | cache mode `{run['cache_mode']}`", "",
         f"**{a['cases_passed']}/{a['cases']} cases passed** (core {a['core_passed']}, adversarial {a['adversarial_passed']}; "
         f"{a['checks_passed']}/{a['checks_total']} individual checks). "
         f"Status accuracy {a['status_accuracy']:.0%}. Correct abstentions {a['abstention_correct']}.", "",
         f"Receipts: {a['receipts_verified']}/{a['receipts_total']} model-produced quotes verified in source "
         f"(raw quote-hallucination rate before the verifier: {a['raw_quote_hallucination_rate'] if a['raw_quote_hallucination_rate'] is not None else 'n/a'}). "
         f"Claims removed by the verifier: {a['claims_removed_by_verifier']}.", "",
         f"Cost and latency: {a['llm_calls']} LLM calls, {a['tokens_in']:,} input + {a['tokens_out']:,} output tokens, "
         f"est. ${a['est_cost_usd_at_configured_rates']} at configured paid-tier rates ($0 on the free tier). "
         f"Median live latency {a['latency_ms_median_live']} ms, max {a['latency_ms_max_live']} ms.", "",
         "| Case | Category | Expected | Got | Confidence | Review | Checks | Result |", "|---|---|---|---|---|---|---|---|"]
    for r in run["rows"]:
        failed = [k for k, v in r["checks"].items() if not v]
        L.append(f"| {r['id']} | {r['category']} | {'/'.join(r['expected_status'])} | {r['status']} | {r['confidence']} | "
                 f"{r['review_priority']} | {sum(r['checks'].values())}/{len(r['checks'])}{' (failed: ' + ', '.join(failed) + ')' if failed else ''} | "
                 f"{'PASS' if r['passed'] else 'FAIL'} |")
    L += ["", "## Answers", ""]
    for r in run["rows"]:
        L += [f"**{r['id']}. {r['query']}**", "", f"> {r['answer']}", "",
              f"Cited: {', '.join(r['cited_docs']) or 'none'} | Tools: {', '.join(r['tools']) or 'none'}", ""]
    L += ["## What these checks do and do not show",
          "Automated checks confirm behaviour: correct status, retrieval of the right documents, verified citations, tool use, "
          "and absence of forbidden content. They do not establish clinical or coding correctness; that requires a certified "
          "coder's review of each answer (see docs/EVALUATION.md)."]
    return "\n".join(L)


def to_html(runs: dict[str, dict], ablation: dict | None) -> str:
    css = """
    :root{--ink:#1f2a37;--muted:#5b6675;--line:#d9dee5;--paper:#ffffff;--wash:#f4f6f8;--ok:#0e7c66;--okbg:#e3f3ee;
    --warn:#a15c07;--warnbg:#fdf1dc;--bad:#b42318;--badbg:#fbe9e7;--mark:#fff1a8}
    @media (prefers-color-scheme:dark){:root{--ink:#e6e9ee;--muted:#a3adba;--line:#334050;--paper:#141b24;--wash:#1b2430;
    --ok:#4fd1ac;--okbg:#123a31;--warn:#f2b45a;--warnbg:#3a2a12;--bad:#ff8a7a;--badbg:#3d1915;--mark:#5c5317}}
    body{font:15px/1.6 "IBM Plex Sans",system-ui,sans-serif;color:var(--ink);background:var(--paper);margin:0;padding:32px;max-width:1100px}
    h1{font:600 26px/1.2 "IBM Plex Serif",Georgia,serif;margin:0 0 4px}h2{font:600 18px "IBM Plex Serif",Georgia,serif;margin:32px 0 8px}
    .sub{color:var(--muted);margin-bottom:24px}table{border-collapse:collapse;width:100%;font-size:14px}
    td,th{border-bottom:1px solid var(--line);padding:8px 6px;text-align:left;vertical-align:top}th{color:var(--muted);font-weight:500}
    .pill{display:inline-block;border-radius:4px;padding:1px 7px;font-size:12px;margin:1px}.ok{background:var(--okbg);color:var(--ok)}
    .bad{background:var(--badbg);color:var(--bad)}.warn{background:var(--warnbg);color:var(--warn)}
    .stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:12px 0}
    .stat{border:1px solid var(--line);border-radius:6px;padding:12px;background:var(--wash)}.stat b{display:block;font-size:22px}
    details{margin:6px 0}summary{cursor:pointer;color:var(--muted)}blockquote{margin:6px 0;padding:6px 12px;border-left:3px solid var(--line);font-family:"IBM Plex Serif",Georgia,serif}
    """
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>Veracite evaluation report</title><style>{css}</style></head><body>",
             "<h1>Veracite evaluation report</h1>",
             f"<div class='sub'>Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. Synthetic corpus, automated behavioural checks; "
             "clinical correctness requires human review.</div>"]
    for pv, run in runs.items():
        a = run["summary"]
        parts.append(f"<h2>Prompt {pv} on {html.escape(run['model'])}</h2><div class='stats'>"
                     f"<div class='stat'><b>{a['cases_passed']}/{a['cases']}</b>cases passed</div>"
                     f"<div class='stat'><b>{a['checks_passed']}/{a['checks_total']}</b>checks passed</div>"
                     f"<div class='stat'><b>{a['abstention_correct']}</b>correct abstentions</div>"
                     f"<div class='stat'><b>{a['receipts_verified']}/{a['receipts_total']}</b>quotes verified in source</div>"
                     f"<div class='stat'><b>{a['latency_ms_median_live'] or '-'} ms</b>median live latency</div>"
                     f"<div class='stat'><b>{a['tokens_in'] + a['tokens_out']:,}</b>tokens for the suite</div></div>")
        parts.append("<table><tr><th>Case</th><th>Query</th><th>Expected</th><th>Got</th><th>Checks</th></tr>")
        for r in run["rows"]:
            chips = "".join(f"<span class='pill {'ok' if v else 'bad'}'>{k}</span>" for k, v in r["checks"].items())
            res = f"<span class='pill {'ok' if r['passed'] else 'bad'}'>{'PASS' if r['passed'] else 'FAIL'}</span>"
            parts.append(f"<tr><td>{r['id']} {res}</td><td>{html.escape(r['query'])}<br><span class='sub'>{html.escape(r['category'])}</span>"
                         f"<details><summary>answer and trace</summary><blockquote>{html.escape(r['answer'])}</blockquote>"
                         f"Cited: {html.escape(', '.join(r['cited_docs']) or 'none')}<br>Tools: {html.escape(', '.join(r['tools']) or 'none')}<br>"
                         f"Confidence: {r['confidence']} ({r['confidence_score']}), review {r['review_priority']}<br>"
                         f"Warnings: {html.escape('; '.join(r['warnings']) or 'none')}</details></td>"
                         f"<td>{'/'.join(r['expected_status'])}</td><td>{r['status']}</td><td>{chips}</td></tr>")
        parts.append("</table>")
    if ablation:
        parts.append("<h2>Retrieval ablation (offline, deterministic)</h2><table><tr><th>Retriever</th><th>Probe recall@5</th><th>Probe MRR</th>"
                     "<th>Case doc-recall, no anchors</th><th>with policy anchors</th></tr>")
        for m, v in ablation.items():
            parts.append(f"<tr><td>{m}</td><td>{v['probe_recall@5']:.0%}</td><td>{v['probe_mrr']:.2f}</td>"
                         f"<td>{v['case_doc_recall_no_anchor']:.0%}</td><td>{v['case_doc_recall_with_anchor']:.0%}</td></tr>")
        parts.append("</table>")
    parts.append("</body></html>")
    return "\n".join(parts)


def write_html():
    runs = {}
    for pv in ("v1", "v2"):
        p = settings.reports_dir / f"eval_{pv}.json"
        if p.exists():
            runs[pv] = json.loads(p.read_text(encoding="utf-8"))
    abl = settings.reports_dir / "retrieval_ablation.json"
    (settings.reports_dir / "eval_report.html").write_text(
        to_html(runs, json.loads(abl.read_text(encoding="utf-8")) if abl.exists() else None), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default=settings.prompt_version)
    ap.add_argument("--cases", default="", help="comma-separated ids, e.g. E01,A01")
    ap.add_argument("--suite", default="all", help="core | adversarial | all")
    ap.add_argument("--cache", default=None, help="off | auto | record | replay")
    ap.add_argument("--delay", type=float, default=4.0, help="seconds between live cases (free-tier friendly)")
    args = ap.parse_args(argv)
    spec = yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text(encoding="utf-8"))
    cases = [c for c in spec["cases"] if (not args.cases or c["id"] in args.cases.split(","))
             and (args.suite == "all" or c.get("suite", "core") == args.suite)]
    eng = Veracite(cache_mode=args.cache)
    rows = []
    for i, c in enumerate(cases):
        resp = eng.ask(c["query"], prompt_version=args.prompt, chaos=set())
        row = score_case(c, resp)
        rows.append(row)
        print(f"{row['id']} {'PASS' if row['passed'] else 'FAIL'}  status={row['status']:<22} conf={row['confidence']:<6} "
              f"calls={row['llm_calls']} cache={row['cache_hits']}  {[k for k, v in row['checks'].items() if not v] or ''}", flush=True)
        if row["llm_calls"] > row["cache_hits"] and i < len(cases) - 1:
            time.sleep(args.delay)
    run = {"prompt_version": args.prompt, "model": rows[0]["model"] if rows else settings.model,
           "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "cache_mode": args.cache or settings.cache_mode,
           "summary": aggregate(rows), "rows": rows}
    settings.reports_dir.mkdir(exist_ok=True)
    (settings.reports_dir / f"eval_{args.prompt}.json").write_text(json.dumps(run, indent=2), encoding="utf-8")
    (settings.reports_dir / f"eval_{args.prompt}.md").write_text(to_markdown(run), encoding="utf-8")
    write_html()
    a = run["summary"]
    print(f"\n{a['cases_passed']}/{a['cases']} cases passed | {a['checks_passed']}/{a['checks_total']} checks | "
          f"quotes verified {a['receipts_verified']}/{a['receipts_total']} | report: reports/eval_report.html")
    return 0 if a["cases_passed"] == a["cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
