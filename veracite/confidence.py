"""Evidence integrity (returned as `confidence`) and review routing.

Confidence here is a transparent, heuristic *evidence-strength* score built from observable factors. It is not a
calibrated probability that the answer is clinically correct, and the response says so (`calibrated: false`).
Calibrating it would require a labelled set of reviewer judgements (see docs/DESIGN.md#confidence).
Hard caps encode domain rules: e.g. conflicting documentation can never be "high" confidence.
"""
from __future__ import annotations

from .schema import Confidence, ConfidenceFactor, Review, Status

W_RETRIEVAL, W_CITATION, W_SUPPORT, W_MEAT, W_CONSISTENCY = 0.15, 0.25, 0.25, 0.15, 0.20


def compute_confidence(status: Status, retrieval: dict, verified: dict, tool_calls: list[dict], warnings: list[str],
                       errors: list) -> Confidence:
    cov = retrieval.get("query_term_coverage", 0.0)
    dense = retrieval.get("top_dense_cosine", 0.0)
    r = min(1.0, 0.5 * cov + 0.5 * min(1.0, dense / 0.6))

    evs = [e for c in verified.get("claims", []) for e in c.evidence] + [e for m in verified.get("meat", []) for e in m.evidence]
    cit = (sum(e.verified for e in evs) / len(evs)) if evs else 0.0

    claims = verified.get("claims", [])
    n_est = sum(c.supported for c in claims)
    sup = n_est / len(claims) if claims else 0.0
    meat = verified.get("meat", [])
    meat_v = (sum(m.found for m in meat) / 4) if meat else None

    flagged = {f for e in evs if e.verified for f in e.flags}
    issues = len(verified.get("unsupported", [])) + (1 if status == Status.CONFLICTING_EVIDENCE else 0) \
        + (1 if "policy_not_applicable" in flagged else 0)
    cons = 1.0 if issues == 0 else max(0.0, 1.0 - 0.4 * issues)

    factors = [
        ConfidenceFactor(name="retrieval_strength", value=round(r, 3), weight=W_RETRIEVAL,
                         detail=f"{cov:.0%} of query terms found; best semantic match {dense:.2f}"),
        ConfidenceFactor(name="receipt_integrity", value=round(cit, 3), weight=W_CITATION,
                         detail=f"{sum(e.verified for e in evs)}/{len(evs)} quotes found in the cited source" if evs else "no quotes provided"),
        ConfidenceFactor(name="claim_support", value=round(sup, 3), weight=W_SUPPORT,
                         detail=f"{n_est}/{len(claims)} claims established by their evidence" if claims else "no claims"),
        ConfidenceFactor(name="consistency", value=round(cons, 3), weight=W_CONSISTENCY,
                         detail="no conflicts, inapplicable policies or withheld claims" if issues == 0 else f"{issues} consistency issue(s)"),
    ]
    weights = W_RETRIEVAL + W_CITATION + W_SUPPORT + W_CONSISTENCY
    score = W_RETRIEVAL * r + W_CITATION * cit + W_SUPPORT * sup + W_CONSISTENCY * cons
    if meat_v is not None:
        factors.append(ConfidenceFactor(name="meat_coverage", value=round(meat_v, 3), weight=W_MEAT,
                                        detail=f"{sum(m.found for m in meat)}/4 MEAT elements with qualifying evidence"))
        score += W_MEAT * meat_v
        weights += W_MEAT
    score /= weights

    caps = []
    band = "high" if score >= 0.75 else "medium" if score >= 0.5 else "low"

    def cap(to: str, why: str):
        nonlocal band
        order = ["low", "medium", "high"]
        if order.index(band) > order.index(to):
            band = to
            caps.append(why)

    if status == Status.EVIDENCE_ONLY:
        cap("medium", "passages were extracted by relevance, not interpreted by a model")
    if status in (Status.INSUFFICIENT_EVIDENCE, Status.OUT_OF_SCOPE, Status.ERROR):
        cap("low", f"status is {status.value}")
    if status == Status.CONFLICTING_EVIDENCE:
        cap("medium", "documents conflict")
    if verified.get("unsupported"):
        cap("medium", "claims were withheld by the receipt or support check")
    if any(not e.verified for e in evs):
        cap("medium", "a quoted receipt failed verification")
    if any(t["status"] != "ok" for t in tool_calls):
        cap("medium", "a tool call failed")
    if any(not c.tool_verified for c in verified.get("codes", [])):
        cap("medium", "a code was not confirmed by the lookup tool")
    if errors:
        cap("medium", "a recoverable error occurred during processing")
    return Confidence(band=band, score=round(score, 3), factors=factors, caps_applied=caps)


def route_review(status: Status, conf: Confidence, verified: dict, tool_calls: list[dict], warnings: list[str]) -> Review:
    reasons: list[str] = []
    codes = verified.get("codes", [])
    if codes:
        reasons.append("Code suggestions must be confirmed by a certified coder before any submission (POL-RA-001-V2, human review).")
    if status == Status.CONFLICTING_EVIDENCE:
        reasons.append("Documentation conflicts across encounters; escalate to clinical documentation specialist.")
    if verified.get("unsupported"):
        reasons.append(f"{len(verified['unsupported'])} drafted statement(s) were withheld: their evidence did not pass the receipt or support check.")
    if any(t["status"] != "ok" for t in tool_calls):
        reasons.append("A tool call failed; code information is incomplete.")
    if status in (Status.INSUFFICIENT_EVIDENCE, Status.OUT_OF_SCOPE):
        reasons.append("The corpus does not support an answer; a human must locate additional documentation or decide.")
    if status == Status.ERROR:
        reasons.append("Processing error; no answer was produced.")
    all_evs = [e for c in verified.get("claims", []) for e in c.evidence] + [e for m in verified.get("meat", []) for e in m.evidence]
    failed = sum(not e.verified for e in all_evs)
    if failed and not verified.get("unsupported"):
        reasons.append(f"{failed} quoted receipt(s) failed verification; the related findings were not counted.")
    injected = any("Instruction-like text" in w for w in warnings)
    if injected:
        reasons.append("A source document contains instruction-like text (possible prompt injection); confirm the answer ignores it.")
    if conf.band != "high":
        reasons.append(f"Confidence is {conf.band}.")
    if not reasons:
        reasons.append("High-confidence, fully verified answer; routine spot-check before use in any chart or submission.")

    if status in (Status.ERROR, Status.CONFLICTING_EVIDENCE) or verified.get("unsupported") or any(t["status"] != "ok" for t in tool_calls):
        priority = "blocking"
    elif conf.band == "high" and status == Status.SUPPORTED and not injected and not failed:
        priority = "routine"
    else:
        priority = "elevated"
    route = ("Clinical documentation specialist" if status == Status.CONFLICTING_EVIDENCE
             else "Certified coder" if codes else "Risk adjustment reviewer")
    return Review(required=True, priority=priority, reasons=reasons, route_to=route)
