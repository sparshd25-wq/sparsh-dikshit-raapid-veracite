"""Claim-support benchmark: does the deterministic support check agree with a human label?
Author-labelled, offline, deterministic.   python -m veracite.evals.claim_support"""
from __future__ import annotations

import json

import yaml

from ..config import ROOT, settings
from ..ingest import build_index_inputs
from ..schema import Evidence
from ..verifier import ReceiptVerifier


def run() -> dict:
    spec = yaml.safe_load((ROOT / "evals" / "claim_support.yaml").read_text(encoding="utf-8"))
    _, chunks = build_index_inputs()
    by_id = {c.chunk_id: c for c in chunks}
    v = ReceiptVerifier(chunks, by_id, ref_date=spec["ref_date"])
    rows = []
    for p in spec["pairs"]:
        ev = v.verify_evidence(Evidence(chunk_id=p["chunk"], quote=p["quote"]))
        status, reasons = v.support(p["claim"], p["subject"], [ev], set())
        rows.append({"claim": p["claim"], "chunk": p["chunk"], "receipt": ev.verified, "label": p["label"], "predicted": status,
                     "agree": status == p["label"], "agree_binary": (status == "established") == (p["label"] == "established"),
                     "reasons": reasons})
    n = len(rows)
    fp = sum(r["predicted"] == "established" and r["label"] != "established" for r in rows)
    fn = sum(r["predicted"] != "established" and r["label"] == "established" for r in rows)
    return {"rows": rows, "n": n, "receipts_verified": sum(r["receipt"] for r in rows),
            "agree_3way": sum(r["agree"] for r in rows), "agree_binary": sum(r["agree_binary"] for r in rows),
            "false_established": fp, "false_withheld": fn}


def to_markdown(r: dict) -> str:
    L = ["# Claim-support benchmark", "",
         f"{r['n']} author-labelled claim/quote pairs: genuine paraphrases, a relative's history attributed to the patient, negated "
         "findings, rule-out stated as confirmed, changed numbers, an unrelated but authentic quote, a superseded policy and a "
         "historical habit stated as current. Every quote is verbatim, so all of these pass the receipt check "
         f"({r['receipts_verified']}/{r['n']}); the question is whether the support check catches the ones that do not support their claim.", "",
         f"* **Unsupported claims let through (the dangerous error): {r['false_established']}/{r['n']}**",
         f"* Supported claims withheld (the cost of caution): {r['false_withheld']}/{r['n']}",
         f"* Agreement, supported vs not: {r['agree_binary']}/{r['n']}; exact three-way label: {r['agree_3way']}/{r['n']}", "",
         "| Claim | Label | Check | Reason |", "|---|---|---|---|"]
    for x in r["rows"]:
        mark = "" if x["agree"] else (" (miss)" if not x["agree_binary"] else " (label differs)")
        L.append(f"| {x['claim']} | {x['label']} | {x['predicted']}{mark} | {'; '.join(x['reasons']) or '-'} |")
    L += ["", "Development history: the first version of the check withheld the discharge-diagnosis claim, because the trailing "
          "\"now resolved\" (which refers to the acute exacerbation) was read as making the whole quote historical. A NegEx-style "
          "scope rule was added (a trailing cue covers only the words just before it). This benchmark was used to find that, so "
          "treat it as development data, not a held-out estimate. A second batch of 16 pairs then let 2 unsupported claims "
          "through: an old lab value stated as current (\"improved from 30 percent\") and a policy sentence whose \"not\" the claim "
          "dropped. A previous-value rule and a negation-polarity rule were added for those two cases.",
          "", "The check is conservative and rule-based: it fails closed, so its misses are supported claims withheld for review, "
          "not unsupported claims shown as fact. It does not understand clinical meaning. Labels are the author's; a production "
          "benchmark needs certified-coder labels with double review."]
    return "\n".join(L)


if __name__ == "__main__":
    r = run()
    settings.reports_dir.mkdir(exist_ok=True)
    (settings.reports_dir / "claim_support.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    md = to_markdown(r)
    (settings.reports_dir / "claim_support.md").write_text(md, encoding="utf-8")
    print(md)
