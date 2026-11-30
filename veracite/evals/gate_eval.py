"""Evidence-gate evaluation (offline, deterministic).   python -m veracite.evals.gate_eval

The gate decides whether a question is worth sending to the model with retrieved context. It does not decide whether the
question is answerable; that is the job of the model and the support check downstream. Labels: retrieval_worthy (the corpus
holds material that bears on the question) and no_relevant_context."""
from __future__ import annotations

import json

import yaml

from ..config import ROOT, settings
from ..ingest import build_index_inputs
from ..retrieval import HybridRetriever


def _score(r: HybridRetriever, probes: dict) -> dict:
    rows = []
    for label in ("retrieval_worthy", "no_relevant_context"):
        for q in probes[label]:
            res = r.search(q)
            rows.append({"query": q, "label": label, "gate_passed": res.gate_passed,
                         "coverage": round(res.coverage, 2), "top_dense": round(res.top_dense, 2)})
    pos = [x for x in rows if x["label"] == "retrieval_worthy"]
    neg = [x for x in rows if x["label"] == "no_relevant_context"]
    false_abst = sum(not x["gate_passed"] for x in pos)
    stopped = sum(not x["gate_passed"] for x in neg)
    return {"rows": rows, "retrieval_worthy": len(pos), "no_relevant_context": len(neg), "false_abstentions": false_abst,
            "stopped_before_model": stopped}


def run() -> dict:
    _, chunks = build_index_inputs()
    r = HybridRetriever(chunks)
    dev = yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text(encoding="utf-8"))["gate_probes"]
    held = yaml.safe_load((ROOT / "evals" / "heldout.yaml").read_text(encoding="utf-8"))
    return {"development": _score(r, dev), "heldout": _score(r, held["gate"]), "heldout_v2": _score(r, held["gate_v2"]), "heldout_v3": _score(r, held["gate_v3"])}


def to_markdown(r: dict) -> str:
    L = ["# Evidence-gate evaluation", "",
         "History: an out-of-vocabulary rule was added after held-out set 1 showed only 4/8 irrelevant questions stopped. Its first "
         "version blocked 2/8 valid questions in held-out set 2, so it was changed to also require that no passage covers half of "
         "the question. Held-out set 3 was written after that and is the honest estimate for the final gate.", "",
         "The gate stops a question before any model call when the corpus holds nothing worth reading for it. Blocking a "
         "retrieval-worthy question is the costly error; a question that passes the gate but cannot be answered is handled by "
         "the prompt and the support check downstream.", ""]
    for name, title in (("development", "Development probes (used to tune the gate; optimistic)"),
                        ("heldout", "Held-out set 1 (informed the out-of-vocabulary rule; no longer held-out for it)"),
                        ("heldout_v2", "Held-out set 2 (exposed false abstentions in the first version of that rule; informed the final rule)"),
                        ("heldout_v3", "Held-out set 3 (written after the final rule; never tuned on)")):
        d = r[name]
        L += [f"## {title}", "",
              f"* Retrieval-worthy questions wrongly blocked: **{d['false_abstentions']}/{d['retrieval_worthy']}**",
              f"* Questions with no relevant context stopped before the model: **{d['stopped_before_model']}/{d['no_relevant_context']}**", "",
              "| Question | Label | Gate | Term coverage | Best semantic match |", "|---|---|---|---|---|"]
        for x in d["rows"]:
            right = x["gate_passed"] == (x["label"] == "retrieval_worthy")
            L.append(f"| {x['query']} | {x['label'].replace('_', ' ')} | {'pass' if x['gate_passed'] else 'abstain'}{'' if right else ' (miss)'} | "
                     f"{x['coverage']:.0%} | {x['top_dense']:.2f} |")
        L.append("")
    return "\n".join(L)


if __name__ == "__main__":
    r = run()
    settings.reports_dir.mkdir(exist_ok=True)
    (settings.reports_dir / "gate_eval.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    md = to_markdown(r)
    (settings.reports_dir / "gate_eval.md").write_text(md, encoding="utf-8")
    print(md)
