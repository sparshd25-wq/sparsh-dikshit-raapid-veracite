import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("VERACITE_CACHE", "off")

from veracite.pipeline import Veracite  # noqa: E402
from veracite.providers import ProviderResponse  # noqa: E402

A_P = "SYN-001-PN-0312#assessment-and-plan"
EXAM = "SYN-001-PN-0312#physical-examination"
RES = "SYN-001-PN-0312#review-of-results"
FAM = "SYN-001-PN-0312#family-history"


def final(obj) -> ProviderResponse:
    return ProviderResponse(text=json.dumps(obj), tokens_in=900, tokens_out=250)


def tool_call(name, args) -> ProviderResponse:
    return ProviderResponse(tool_calls=[{"id": "call_0", "name": name, "args": args}], tokens_in=800, tokens_out=20)


GOOD_DRAFT = {
    "status": "supported",
    "answer": f"Diabetic polyneuropathy is documented with all four MEAT elements [{A_P}] [{EXAM}].",
    "claims": [
        {"statement": "The provider assessed type 2 diabetes with diabetic polyneuropathy as worsening.",
         "evidence": [{"chunk_id": A_P, "quote": "Type 2 diabetes mellitus with diabetic polyneuropathy, worsening"}]},
        {"statement": "Monofilament exam showed decreased sensation in both feet.",
         "evidence": [{"chunk_id": EXAM, "quote": "Monofilament examination shows decreased sensation in both feet up to the ankles"}]},
    ],
    "meat": [
        {"element": "monitor", "found": True, "evidence": [{"chunk_id": RES, "quote": "Hemoglobin A1c on 2026-03-01 was 8.1 percent"}]},
        {"element": "evaluate", "found": True, "evidence": [{"chunk_id": EXAM, "quote": "Vibration sense reduced at both great toes"}]},
        {"element": "assess", "found": True, "evidence": [{"chunk_id": A_P, "quote": "Type 2 diabetes mellitus with diabetic polyneuropathy, worsening"}]},
        {"element": "treat", "found": True, "evidence": [{"chunk_id": A_P, "quote": "Start gabapentin 300 mg at bedtime for neuropathic pain"}]},
    ],
    "codes": [{"code": "E11.42", "description": "x", "hcc": "HCC 37"}],
    "missing_information": [],
    "conflicts": [],
}

Q = "What MEAT evidence supports diabetic polyneuropathy for patient SYN-001?"


@pytest.fixture(scope="session")
def engine_factory():
    def make(responses):
        from veracite.providers import ScriptedProvider
        sp = ScriptedProvider(responses)
        return Veracite(provider=sp, cache_mode="off"), sp
    return make
