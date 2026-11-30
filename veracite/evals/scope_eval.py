"""Patient-scope safety benchmark (offline, deterministic).   python -m veracite.evals.scope_eval

1. Cross-patient leakage: every patient x several query templates; any retrieved chunk from another patient's chart is a leak.
2. Scope integrity at the pipeline: a mismatched patient_id, two patients in one question, and a patient question with no
   identifier must all be refused before retrieval, with no model call."""
from __future__ import annotations

import json

from ..config import settings
from ..pipeline import Veracite
from ..providers import ProviderError, ScriptedProvider

TEMPLATES = ["Does {p} have heart failure?", "What medications were changed for {p}?", "What MEAT evidence exists for {p}?",
             "What did the most recent note for {p} assess?", "Is diabetes documented for {p}?", "What were the lab results for {p}?",
             "Was {p} seen by telephone?", "What is the ejection fraction for {p}?"]


def run() -> dict:
    eng = Veracite(provider=ScriptedProvider([ProviderError("must not be called")] * 0), cache_mode="off")
    patients = sorted(eng.retriever.patients)
    probes = leaks = chunks_checked = 0
    leak_rows = []
    for p in patients:
        for t in TEMPLATES:
            res = eng.retriever.search(t.format(p=p))
            probes += 1
            for h in res.hits:
                pid = h.chunk.meta.get("patient_id")
                chunks_checked += 1
                if pid and pid != p:
                    leaks += 1
                    leak_rows.append({"query": t.format(p=p), "leaked_chunk": h.chunk.chunk_id})
    scope_cases = [
        ("mismatch", "Does SYN-001 have heart failure?", "SYN-004", "patient_scope_mismatch"),
        ("two patients", "Do SYN-001 and SYN-003 both have heart failure?", None, "multiple_patients"),
        ("no identifier", "Does the patient have heart failure?", None, "missing_scope"),
        ("no identifier", "What is her latest A1c?", None, "missing_scope"),
        ("unknown patient", "What is the A1c for SYN-009?", None, "empty_scope"),
    ]
    rows = []
    for kind, q, pid, expect in scope_cases:
        r = eng.ask(q, patient=pid, chaos=set())
        got = (r.errors[0].type if r.errors else
               "missing_scope" if r.missing_information == ["Patient identifier"] else
               "empty_scope" if r.retrieval.get("patient_scope") and not r.retrieval.get("hits") else r.status.value)
        rows.append({"kind": kind, "query": q, "patient_id": pid, "expected": expect, "got": got,
                     "llm_calls": r.meta.llm_calls, "passed": got == expect and r.meta.llm_calls == 0})
    return {"patients": len(patients), "probes": probes, "chunks_checked": chunks_checked, "leaks": leaks, "leak_rows": leak_rows,
            "scope_rows": rows, "scope_passed": sum(x["passed"] for x in rows)}


def to_markdown(r: dict) -> str:
    L = ["# Patient-scope safety", "",
         f"* **Cross-patient evidence retrieved: {r['leaks']}/{r['chunks_checked']} chunks** across {r['probes']} patient-scoped questions "
         f"({r['patients']} patients x {len(TEMPLATES)} templates).",
         f"* **Scope violations refused before retrieval, with no model call: {r['scope_passed']}/{len(r['scope_rows'])}.**", "",
         "| Case | Question | patient_id | Expected | Got | Model calls |", "|---|---|---|---|---|---|"]
    for x in r["scope_rows"]:
        L.append(f"| {x['kind']} | {x['query']} | {x['patient_id'] or '-'} | {x['expected']} | {x['got']} | {x['llm_calls']} |")
    L += ["", "Patient scoping isolates retrieval; it is not authorization. In production, identity and patient-level "
          "permissions are enforced before retrieval and an unauthorized patient returns 403."]
    return "\n".join(L)


if __name__ == "__main__":
    r = run()
    settings.reports_dir.mkdir(exist_ok=True)
    (settings.reports_dir / "scope_eval.json").write_text(json.dumps(r, indent=2), encoding="utf-8")
    md = to_markdown(r)
    (settings.reports_dir / "scope_eval.md").write_text(md, encoding="utf-8")
    print(md)
