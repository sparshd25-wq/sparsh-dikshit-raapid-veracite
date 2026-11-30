"""Tools the model can call. Each tool is a real Python function, declared to the model with a JSON schema,
executed by *our* code with a timeout, and its result is fed back into the model's context.

The ICD-10/HCC table is a MOCK service. Mappings are illustrative, labelled as such in every response, and
must be verified against the official CMS ICD-10-CM to CMS-HCC mapping file before any real use.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass
from typing import Any, Callable

from .config import settings

import re

CODE_RX = re.compile(r"^[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$", re.I)
DOC_RX = re.compile(r"^[A-Z0-9][A-Z0-9\-]{2,40}$")

MOCK_DISCLAIMER = "MOCK service for a synthetic prototype. Illustrative mapping; verify against the official CMS mapping file."

# code -> (description, mock_hcc_label or None, payment_relevant_in_mock_v28)
_ICD10 = {
    "E11.42": ("Type 2 diabetes mellitus with diabetic polyneuropathy", "HCC 37 - Diabetes with chronic complications", True),
    "E11.40": ("Type 2 diabetes mellitus with diabetic neuropathy, unspecified", "HCC 37 - Diabetes with chronic complications", True),
    "E11.9": ("Type 2 diabetes mellitus without complications", "HCC 38 - Diabetes with glycemic, unspecified, or no complications", True),
    "I10": ("Essential (primary) hypertension", None, False),
    "N18.4": ("Chronic kidney disease, stage 4 (severe)", "HCC 327 - Chronic kidney disease, severe (stage 4)", True),
    "J44.9": ("Chronic obstructive pulmonary disease, unspecified", "HCC 280 - Chronic obstructive pulmonary disease and related disorders", True),
    "I50.22": ("Chronic systolic (congestive) heart failure", "HCC 226 - Heart failure, except end-stage and acute", True),
    "I50.9": ("Heart failure, unspecified", "HCC 226 - Heart failure, except end-stage and acute", True),
    "F32.1": ("Major depressive disorder, single episode, moderate", "HCC 155 - Major depression, moderate or severe, without psychosis", True),
    "F32.5": ("Major depressive disorder, single episode, in full remission", None, False),
    "E66.01": ("Morbid (severe) obesity due to excess calories", "HCC 48 - Morbid obesity", True),
    "Z68.41": ("Body mass index 40.0-44.9, adult", "HCC 48 - Morbid obesity", True),
    "R06.02": ("Shortness of breath", None, False),
    "R60.0": ("Localized edema", None, False),
    "Z87.891": ("Personal history of nicotine dependence", None, False),
}
_KEYWORDS = {
    "polyneuropathy": ["E11.42"], "neuropathy": ["E11.42", "E11.40"], "diabetes": ["E11.42", "E11.40", "E11.9"],
    "hypertension": ["I10"], "kidney": ["N18.4"], "ckd": ["N18.4"], "copd": ["J44.9"], "heart failure": ["I50.22", "I50.9"],
    "depress": ["F32.1", "F32.5"], "obesity": ["E66.01", "Z68.41"], "shortness of breath": ["R06.02"], "edema": ["R60.0"],
    "tobacco": ["Z87.891"], "nicotine": ["Z87.891"],
}


class ToolError(Exception):
    pass


class ToolTimeout(ToolError):
    pass


def lookup_icd10(code: str | None = None, term: str | None = None) -> dict:
    """Look up an ICD-10-CM code (exact) or search by clinical term. Returns description and mock HCC mapping."""
    if code:
        c = code.strip().upper()
        if c not in _ICD10:
            return {"found": False, "code": c, "message": "Code not in mock table.", "source": MOCK_DISCLAIMER}
        d, hcc, pay = _ICD10[c]
        return {"found": True, "code": c, "description": d, "mock_hcc": hcc, "payment_relevant_mock_v28": pay, "source": MOCK_DISCLAIMER}
    if term:
        t = term.lower()
        codes = sorted({c for k, v in _KEYWORDS.items() if k in t for c in v})
        return {"found": bool(codes), "term": term,
                "candidates": [{"code": c, "description": _ICD10[c][0], "mock_hcc": _ICD10[c][1]} for c in codes],
                "source": MOCK_DISCLAIMER}
    raise ToolError("Provide 'code' or 'term'.")


def make_check_policy_status(docs_by_id: dict) -> Callable[..., dict]:
    def check_policy_status(doc_id: str) -> dict:
        """Return effective date and active/superseded status for a policy document in the corpus."""
        d = docs_by_id.get(doc_id)
        if not d or d.doc_type != "payer_policy":
            return {"found": False, "doc_id": doc_id}
        m = d.meta
        return {"found": True, "doc_id": doc_id, "title": d.title, "status": m.get("status"), "version": m.get("version"),
                "effective_date": m.get("effective_date"), "superseded_by": m.get("superseded_by"), "supersedes": m.get("supersedes")}
    return check_policy_status


TOOL_DECLARATIONS = [
    {
        "name": "lookup_icd10",
        "description": ("Mock ICD-10-CM lookup. Use it to confirm a code's description and its (mock) CMS-HCC V28 "
                        "category before naming any code or HCC in your answer. Never state a code or HCC from memory."),
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "ICD-10-CM code, e.g. E11.42"},
            "term": {"type": "string", "description": "Clinical term to search when the code is unknown, e.g. 'diabetic polyneuropathy'"}}},
    },
    {
        "name": "check_policy_status",
        "description": "Check whether a payer policy document in the corpus is active or superseded, and its effective date.",
        "parameters": {"type": "object", "properties": {"doc_id": {"type": "string", "description": "Policy doc_id, e.g. POL-RA-001-V2"}},
                       "required": ["doc_id"]},
    },
]


@dataclass
class ToolCallRecord:
    name: str
    arguments: dict
    status: str            # ok | error | timeout | unknown_tool | rejected
    result: Any
    latency_ms: float

    def to_dict(self) -> dict:
        return {"name": self.name, "arguments": self.arguments, "status": self.status, "result": self.result,
                "latency_ms": round(self.latency_ms, 1)}


class ToolExecutor:
    def __init__(self, docs_by_id: dict, chaos: set[str] | None = None, timeout_s: float | None = None):
        self.registry: dict[str, Callable[..., dict]] = {"lookup_icd10": lookup_icd10,
                                                          "check_policy_status": make_check_policy_status(docs_by_id)}
        self.chaos = chaos if chaos is not None else settings.chaos
        self.timeout_s = timeout_s or settings.tool_timeout_s
        # Bounded pool. A timed-out call is abandoned (its thread finishes in the background), not killed: Python cannot
        # cancel a running thread. A real HTTP tool would use a transport-level timeout and a circuit breaker.
        self._pool = ThreadPoolExecutor(max_workers=4)

    def _run(self, fn: Callable, args: dict) -> dict:
        if "tool_timeout" in self.chaos:
            time.sleep(self.timeout_s + 1.0)        # simulate a hung downstream service
        if "tool_error" in self.chaos:
            raise ToolError("Injected failure: mock terminology service returned HTTP 503.")
        return fn(**args)

    def _validate(self, name: str, args: dict) -> str | None:
        """Tool inputs are untrusted (they come from the model, which reads untrusted documents)."""
        allowed = {d["name"]: set(d["parameters"]["properties"]) for d in TOOL_DECLARATIONS}
        extra = set(args) - allowed[name]
        if extra:
            return f"Unexpected argument(s): {sorted(extra)}"
        if name == "lookup_icd10":
            if bool(args.get("code")) == bool(args.get("term")):
                return "Provide exactly one of 'code' or 'term'"
            if args.get("code") and not CODE_RX.match(str(args["code"]).strip()):
                return "Invalid ICD-10-CM code format"
            if args.get("term") and len(str(args["term"])) > 80:
                return "Search term too long"
        if name == "check_policy_status" and not DOC_RX.match(str(args.get("doc_id", ""))):
            return "Invalid doc_id format"
        return None

    def execute(self, name: str, args: dict) -> ToolCallRecord:
        t0 = time.perf_counter()
        fn = self.registry.get(name)
        if fn is None:
            # Allowlist: a model steered by injected text cannot reach anything outside the registry.
            return ToolCallRecord(name, args, "unknown_tool", {"error": f"Tool '{name}' does not exist. Only lookup_icd10 and check_policy_status are available."}, 0.0)
        problem = self._validate(name, args)
        if problem:
            return ToolCallRecord(name, args, "rejected", {"error": f"{problem}. Do not guess the value; report it as unavailable."}, 0.0)
        try:
            result = self._pool.submit(self._run, fn, dict(args)).result(timeout=self.timeout_s)
            status = "ok"
        except FuturesTimeout:
            result, status = {"error": f"Tool timed out after {self.timeout_s:.1f}s. Do not guess the value; report it as unavailable."}, "timeout"
        except (ToolError, TypeError) as e:
            result, status = {"error": f"{e}. Do not guess the value; report it as unavailable."}, "error"
        return ToolCallRecord(name, args, status, result, (time.perf_counter() - t0) * 1000)
