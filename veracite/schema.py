"""The output contract.

Two layers:
  * `LLMDraft` is what the model must produce. It is strict: unknown or renamed fields are rejected (`extra="forbid"`),
    so schema drift surfaces as a validation error and goes through the repair path instead of silently turning into an
    empty answer.
  * `VeraciteResponse` is what the service returns. It adds fields the model is not allowed to set: receipt and
    support verification, the rendered answer, evidence integrity, review routing, tool trace, retrieval diagnostics,
    cost and latency. The model cannot grade its own work.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Status(str, Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    OUT_OF_SCOPE = "out_of_scope"
    ERROR = "error"
    EVIDENCE_ONLY = "evidence_only"     # no model available: relevant passages extracted, not interpreted


ANSWERING = {"supported", "partially_supported", "conflicting_evidence"}
STRICT = ConfigDict(extra="forbid")


# ---------------- model-facing draft (strict) ----------------

class Evidence(BaseModel):
    model_config = STRICT
    chunk_id: str = Field(description="Exact chunk_id from the provided context")
    quote: str = Field(min_length=3, description="Verbatim span copied from that chunk")


class Claim(BaseModel):
    model_config = STRICT
    statement: str = Field(min_length=3)
    subject: Literal["patient", "family_member", "other", "policy", "unknown"] = "unknown"
    temporal: Literal["current", "historical", "planned", "unknown"] = "unknown"
    evidence: list[Evidence] = Field(min_length=1)


class MeatElement(BaseModel):
    model_config = STRICT
    element: Literal["monitor", "evaluate", "assess", "treat"]
    found: bool
    evidence: list[Evidence] = Field(default_factory=list)


class CodeMention(BaseModel):
    model_config = STRICT
    code: str
    description: str = ""
    hcc: Optional[str] = None


class ConflictValue(BaseModel):
    model_config = STRICT
    value: str
    chunk_id: str
    date: Optional[str] = None


class Conflict(BaseModel):
    model_config = STRICT
    attribute: str
    kind: Literal["contradiction", "change_over_time", "unresolved"]
    values: list[ConflictValue] = Field(default_factory=list)
    note: str = ""


class LLMDraft(BaseModel):
    model_config = STRICT
    status: Literal["supported", "partially_supported", "insufficient_evidence", "conflicting_evidence", "out_of_scope"]
    answer: str = Field(min_length=1)
    claims: list[Claim] = Field(default_factory=list)
    meat: list[MeatElement] = Field(default_factory=list)
    codes: list[CodeMention] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    conflicts: list[Union[Conflict, str]] = Field(default_factory=list)

    @field_validator("meat")
    @classmethod
    def _unique_meat(cls, v: list[MeatElement]) -> list[MeatElement]:
        seen = [m.element for m in v]
        if len(seen) != len(set(seen)):
            raise ValueError("each MEAT element may appear at most once")
        return v

    @model_validator(mode="after")
    def _answers_need_claims(self) -> "LLMDraft":
        if self.status in ANSWERING and not self.claims:
            raise ValueError(f"status '{self.status}' requires at least one claim with evidence")
        return self


# ---------------- service response (the public contract) ----------------

class VerifiedEvidence(BaseModel):
    chunk_id: str
    doc_id: Optional[str] = None
    quote: str
    verified: bool
    match: Literal["exact", "normalized", "fuzzy", "none"]
    location: Literal["exact", "mapped", "approximate", "unavailable"] = "unavailable"
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    source_role: str = ""          # current_note | applicable_policy | superseded_policy | ...
    flags: list[str] = Field(default_factory=list)


class VerifiedClaim(BaseModel):
    statement: str
    subject: str = "unknown"
    temporal: str = "unknown"
    receipt_status: Literal["verified", "failed"]
    support_status: Literal["established", "not_established", "contradicted"]
    support_reasons: list[str] = Field(default_factory=list)
    supported: bool                 # receipt verified AND support established
    evidence: list[VerifiedEvidence]


class MeatRow(BaseModel):
    element: Literal["monitor", "evaluate", "assess", "treat"]
    found: bool
    evidence: list[VerifiedEvidence] = Field(default_factory=list)


class VerifiedCode(BaseModel):
    code: str
    description: str = ""
    hcc: Optional[str] = None
    tool_verified: bool
    note: str = ""


class ConfidenceFactor(BaseModel):
    name: str
    value: float
    weight: float
    detail: str


class Confidence(BaseModel):
    """Evidence integrity: a transparent heuristic over the checks, not a probability that a conclusion is correct."""
    band: Literal["high", "medium", "low"]
    score: float = Field(ge=0, le=1)
    calibrated: bool = False
    label: str = "Evidence integrity (heuristic, not a probability of correctness)"
    factors: list[ConfidenceFactor]
    caps_applied: list[str] = Field(default_factory=list)


class Review(BaseModel):
    required: bool = True
    priority: Literal["routine", "elevated", "blocking"]
    reasons: list[str]
    route_to: str
    decision: Literal["pending"] = "pending"   # set by a person through /v1/reviews, never by the service


class ErrorInfo(BaseModel):
    stage: str
    type: str
    message: str
    recovered: bool


class Meta(BaseModel):
    request_id: str
    prompt_version: str
    provider: str
    model: str
    llm_calls: int
    repair_attempts: int
    schema_drift: int = 0
    tokens_in: int
    tokens_out: int
    est_cost_usd: float
    latency_ms: dict[str, float]
    cache_hits: int = 0
    response_source: Literal["live", "demo_cache", "cassette_cache", "mixed", "evidence_only"] = "live"


class TraceEvent(BaseModel):
    stage: Literal["scope", "retrieve", "gate", "prompt", "draft", "tool", "validate", "verify", "route"]
    status: Literal["running", "ok", "warn", "fail", "skipped"]
    title: str
    detail: str = ""
    ms: float = 0.0
    data: dict = Field(default_factory=dict)


class VeraciteResponse(BaseModel):
    schema_version: str = "2.0"
    query: str
    status: Status
    answer: str
    draft_answer: str = ""          # the model's own wording, kept for audit, never shown as the answer
    claims: list[VerifiedClaim] = Field(default_factory=list)
    unsupported_claims: list[str] = Field(default_factory=list)
    meat: list[MeatRow] = Field(default_factory=list)
    codes: list[VerifiedCode] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    next_action: str = ""
    conflicts: list[Conflict] = Field(default_factory=list)
    confidence: Confidence
    review: Review
    tool_calls: list[dict] = Field(default_factory=list)
    retrieval: dict = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    errors: list[ErrorInfo] = Field(default_factory=list)
    trace: list[TraceEvent] = Field(default_factory=list)
    meta: Meta
