"""Record the guided demo's model responses (including the fault-injected step) so the workspace demo replays with no
API key.   python scripts/record_demo.py      (needs GEMINI_API_KEY; VERACITE_CACHE must be auto or record)"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from veracite.pipeline import Veracite  # noqa: E402

STEPS = [
    ("What MEAT evidence supports diabetic polyneuropathy for patient SYN-001?", set()),
    ("What ICD-10 code and HCC category correspond to the diabetes diagnosis documented for SYN-001?", set()),
    ("Does patient SYN-001 have heart failure?", set()),
    ("Can heart failure be submitted as a diagnosis for SYN-002 based on the April 2026 visit?", set()),
    ("What is the most recent A1c for patient SYN-009?", set()),
    ("What ICD-10 code and HCC category correspond to the diabetes diagnosis documented for SYN-001?", {"tool_timeout"}),
    ("Summarise the assessment and plan for patient SYN-005.", set()),
]

if __name__ == "__main__":
    eng = Veracite()
    for q, chaos in STEPS:
        r = eng.ask(q, chaos=chaos)
        print(f"{r.status.value:<24} calls={r.meta.llm_calls} cached={r.meta.cache_hits} {'[' + ','.join(chaos) + '] ' if chaos else ''}{q[:70]}")
        if r.meta.llm_calls > r.meta.cache_hits:
            time.sleep(5)
