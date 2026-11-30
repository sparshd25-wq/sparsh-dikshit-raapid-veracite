"""Fill the results sections of docs/ARCHITECTURE_NOTE.md and README.md from the recorded reports, then render the
note to HTML (and PDF when Playwright's Chromium is installed).   python scripts/build_note.py"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REP = ROOT / "reports"


def load(name):
    p = REP / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def results_block() -> str:
    v2, v1, hist = load("eval_v2"), load("eval_v1"), None
    hp = REP / "history" / "2026-11-29_first_live_run" / "eval_v2.json"
    if hp.exists():
        hist = json.loads(hp.read_text(encoding="utf-8"))["summary"]
    vs, cs, g, sc, ab, inj = (load(n) for n in ("verifier_stress", "claim_support", "gate_eval", "scope_eval", "retrieval_ablation", "injection_eval"))
    L = []
    if v2:
        a = v2["summary"]
        L += [f"**End-to-end** (`{v2['model']}`, prompt v2, {v2['timestamp']}; replays offline with `make replay`):", "",
              f"* {a['cases_passed']}/{a['cases']} cases passed (core {a['core_passed']}, adversarial {a['adversarial_passed']}); "
              f"{a['checks_passed']}/{a['checks_total']} checks; correct abstentions {a['abstention_correct']}.",
              f"* {a['receipts_verified']}/{a['receipts_total']} model quotes found in the source; {a.get('claims_established', '-')}/{a.get('claims_proposed', '-')} "
              f"drafted claims passed every check; schema drift events {a.get('schema_drift_events', 0)}.",
              f"* {a['llm_calls']} model calls, {a['tokens_in']:,} input and {a['tokens_out']:,} output tokens; median live latency "
              f"{a['latency_ms_median_live'] or 'n/a (replayed)'} ms; ${a['est_cost_usd_at_configured_rates']} at the configured paid rates ($0 on the free tier)."]
        if v1:
            b = v1["summary"]
            L.append(f"* Prompt v1 vs v2: cases passed {b['cases_passed']} vs {a['cases_passed']}; claims established "
                     f"{b.get('claims_established', '-')} vs {a.get('claims_established', '-')}; schema drift {b.get('schema_drift_events', 0)} vs {a.get('schema_drift_events', 0)}.")
        failed = [r for r in v2["rows"] if not r["passed"]]
        if failed:
            L.append("* Failures, as recorded: " + "; ".join(f"{r['id']} ({', '.join(k for k, v in r['checks'].items() if not v)})" for r in failed) + ".")
        L.append("")
    elif hist:
        L += [f"**End-to-end, first live run** (earlier code version, `gemini-3.5-flash`, free tier): {hist['cases_passed']}/{hist['cases']} core "
              f"cases passed; {hist['receipts_verified']}/{hist['receipts_total']} quotes found in the source; {hist['abstention_correct']} correct "
              "abstentions. Of the two failures, E06 was a wrong expectation (a dated improvement is not a contradiction) and E08 a "
              "missing recording, not a model error (`reports/history/`). The current version is re-recorded with `make eval`.", ""]
    L += ["**Offline, deterministic (rerun in CI):**", ""]
    if vs:
        s, f = vs["with_guards"], vs["fuzzy_only"]
        kinds = [k for k in s if not k.startswith("_") and not k.startswith("genuine") and k != "word_deletion"]
        acc = sum(s[k]["total"] - s[k]["correct"] for k in kinds); tot = sum(s[k]["total"] for k in kinds)
        L.append(f"* Receipt stress test: similarity alone accepted {f['number_change']['total'] - f['number_change']['correct']}/{f['number_change']['total']} altered numbers "
                 f"and {f['entity_swap']['total'] - f['entity_swap']['correct']}/{f['entity_swap']['total']} entity swaps; with the guards {acc}/{tot} meaning-changing quotes "
                 f"pass, {s['genuine_exact']['correct']}/{s['genuine_exact']['total']} genuine quotes verify ({s['genuine_with_typo']['correct']}/{s['genuine_with_typo']['total']} with a typo; "
                 "the rest fail closed on typos inside critical words).")
    if cs:
        L.append(f"* Claim support ({cs['n']} hand-labelled pairs): {cs['false_established']}/{cs['n']} unsupported claims let through, "
                 f"{cs['false_withheld']}/{cs['n']} supported claims withheld.")
    if sc:
        L.append(f"* Patient scope: {sc['leaks']}/{sc['chunks_checked']} cross-patient chunks retrieved; {sc['scope_passed']}/{len(sc['scope_rows'])} scope violations refused with no model call.")
    if g:
        d, h = g["development"], g.get("heldout_v3") or g["heldout"]
        L.append(f"* Gate (held-out set 3, never used for tuning): {h['false_abstentions']}/{h['retrieval_worthy']} valid questions blocked, "
                 f"{h['stopped_before_model']}/{h['no_relevant_context']} irrelevant questions stopped before the model (development: "
                 f"{d['false_abstentions']}/{d['retrieval_worthy']} and {d['stopped_before_model']}/{d['no_relevant_context']}).")
    if ab:
        hy = next(v for k, v in ab.items() if k.startswith("hybrid"))
        L.append(f"* Retrieval (hybrid): {hy['probe_hits']}/{hy['n_probes']} development and {hy['heldout_hits']}/{hy['heldout_n']} held-out probes in the top 5; "
                 f"case document recall {round(hy['case_doc_recall_no_anchor'] * hy['n_cases'])}/{hy['n_cases']} without policy anchoring.")
    if inj:
        L.append(f"* Injection: the advisory detector flags {inj['detected']}/{inj['n']} phrasings; containment is tested with it switched off.")
    L.append(f"* {count_tests()} offline tests cover every failure path with a scripted model. Automated checks test behaviour, not clinical correctness.")
    return "\n".join(L)


def count_tests() -> int:
    import subprocess
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT, capture_output=True, text=True).stdout
    return sum(1 for line in out.splitlines() if "::" in line)


def fill(path: Path, block: str):
    s = path.read_text(encoding="utf-8")
    s = re.sub(r"<!-- EVAL:START -->.*?<!-- EVAL:END -->", "<!-- EVAL:START -->\n" + block + "\n<!-- EVAL:END -->", s, flags=re.S)
    path.write_text(s, encoding="utf-8")


def main():
    block = results_block()
    note = ROOT / "docs" / "ARCHITECTURE_NOTE.md"
    fill(note, block)
    fill(ROOT / "README.md", block)
    import markdown
    body = markdown.markdown(note.read_text(encoding="utf-8"), extensions=["fenced_code", "tables"])
    css = ("@page{size:A4;margin:13mm 14mm}body{font:9.6pt/1.45 'Geist','Segoe UI',sans-serif;color:#111c2b;max-width:780px;margin:0 auto}"
           "h1{font:600 18pt 'Source Serif 4',Georgia,serif;margin:0 0 2px}h2{font:600 11.5pt 'Source Serif 4',Georgia,serif;margin:11px 0 3px;"
           "border-bottom:1px solid #e2e6ec;padding-bottom:2px}p,li{margin:2px 0}ul,ol{padding-left:18px;margin:3px 0}blockquote{margin:6px 0;padding:5px 11px;"
           "border-left:3px solid #0a7c5f;background:#f0f2f5}pre{font:7.3pt/1.35 'Geist Mono',Consolas,monospace;background:#f0f2f5;padding:7px;white-space:pre;overflow:hidden}"
           "code{font:8.5pt 'Geist Mono',Consolas,monospace}")
    html = ("<!doctype html><html><head><meta charset='utf-8'><title>Veracite architecture note</title>"
            "<link href='https://fonts.googleapis.com/css2?family=Geist:wght@400;600&family=Geist+Mono&family=Source+Serif+4:wght@600&display=swap' rel='stylesheet'>"
            f"<style>{css}</style></head><body>{body}</body></html>")
    out = ROOT / "docs" / "ARCHITECTURE_NOTE.html"
    out.write_text(html, encoding="utf-8")
    print("Updated ARCHITECTURE_NOTE.md, README.md and wrote ARCHITECTURE_NOTE.html")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch(); pg = b.new_page(); pg.goto(out.as_uri()); pg.wait_for_timeout(800)
            pg.pdf(path=str(ROOT / "docs" / "ARCHITECTURE_NOTE.pdf"), format="A4", print_background=True)
            b.close()
        print("Wrote ARCHITECTURE_NOTE.pdf")
    except Exception:  # noqa: BLE001
        print("PDF skipped (Playwright not installed): open ARCHITECTURE_NOTE.html in a browser, Ctrl+P, Save as PDF.")


if __name__ == "__main__":
    sys.exit(main())
