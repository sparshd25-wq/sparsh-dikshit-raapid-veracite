"""FastAPI service and reviewer workspace.

    uvicorn veracite.api:app --reload      ->  http://localhost:8000  (workspace)   /docs  (OpenAPI)
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import threading
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from . import __version__
from .config import ROOT, settings
from .phi import redact
from .pipeline import Veracite
from .providers import openai_compat_ready
from .retrieval import PATIENT, content_terms
from .review_store import ReviewStore
from .schema import VeraciteResponse

app = FastAPI(title="Veracite", version=__version__,
              description="Grounded, verifiable evidence retrieval for risk adjustment review. Synthetic data only. "
                          "Every response requires human review before use in any chart or payer submission.")

ALLOWED_CHAOS = {"malformed_json", "schema_violation", "rate_limit", "provider_timeout", "tool_timeout", "tool_error"}
def chaos_enabled() -> bool:
    return os.getenv("VERACITE_ENV", settings.env) == "demo"


def llm_ready() -> tuple[bool, str]:
    """Readiness for the configured provider, not for whatever credential happens to be present."""
    cassettes = any(settings.cassette_dir.glob("*.json"))
    if settings.cache_mode == "replay":
        return cassettes, "replay: recorded responses" if cassettes else "replay mode but no recordings"
    if settings.provider == "gemini":
        if not settings.model.strip():
            return False, "VERACITE_MODEL must name a Gemini model"
        if settings.gemini_api_key:
            return True, "live + demo cache" if settings.cache_mode == "demo" else "live"
        return cassettes, "no API key; replaying recordings where available" if cassettes else "no API key"
    if settings.provider == "openai_compat":
        return openai_compat_ready()
    return False, f"unknown provider {settings.provider}"


@lru_cache(maxsize=1)
def engine() -> Veracite:
    return Veracite()


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000, examples=["What MEAT evidence supports diabetic polyneuropathy for patient SYN-001?"])
    patient_id: str | None = Field(default=None, pattern=r"^SYN-\d{3}$")
    prompt_version: str | None = Field(default=None, pattern=r"^v\d+$")
    retriever: str | None = Field(default=None, pattern=r"^(bm25|dense|hybrid)$")
    chaos: list[str] = Field(default_factory=list, description="Fault injection for demos; disabled when VERACITE_ENV=production")


def _chaos(req: QueryRequest) -> set[str]:
    return set(req.chaos) & ALLOWED_CHAOS if chaos_enabled() else set()


@app.get("/", include_in_schema=False)
def workspace():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/v1/health")
def health():
    e = engine()
    return {"status": "ok", "version": __version__, "documents": len(e.docs), "chunks": len(e.chunks),
            "provider": settings.provider, "model": settings.model, "prompt_version": settings.prompt_version,
            "llm_ready": llm_ready()[0], "llm_mode": llm_ready()[1], "thinking_level": settings.thinking_level,
            "cache_mode": settings.cache_mode, "llm_budget_s": settings.llm_budget_s,
            "fault_injection": chaos_enabled()}


@app.get("/v1/documents")
def documents():
    e = engine()
    out = []
    for d in e.docs:
        cs = [c for c in e.chunks if c.doc_id == d.doc_id]
        out.append({"doc_id": d.doc_id, "title": d.title, "doc_type": d.doc_type, "chunks": len(cs),
                    "untrusted": any(c.meta.get("untrusted_instructions") for c in cs),
                    **{k: d.meta.get(k) for k in ("patient_id", "encounter_date", "encounter_type", "provider_type",
                                                  "status", "effective_date", "version", "superseded_by")}})
    return out


@app.get("/v1/documents/{doc_id}")
def document(doc_id: str):
    e = engine()
    d = e.docs_by_id.get(doc_id)
    if not d:
        raise HTTPException(404, f"Unknown doc_id {doc_id}")
    chunks = [{"chunk_id": c.chunk_id, "section": c.section, "char_start": c.char_start, "char_end": c.char_end,
               "tokens": c.tokens, "untrusted": bool(c.meta.get("untrusted_instructions"))} for c in e.chunks if c.doc_id == doc_id]
    return {"doc_id": d.doc_id, "title": d.title, "doc_type": d.doc_type, "meta": d.meta, "body": d.body, "chunks": chunks}


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    patient_id: str | None = Field(default=None, pattern=r"^SYN-\d{3}$")
    doc_type: Literal["all", "clinical_note", "payer_policy"] = "all"
    top_k: int = Field(default=10, ge=1, le=25)


@app.post("/v1/search")
def search(req: SearchRequest):
    """Document search (retrieval only, no model): ranked passages for a query, optionally scoped to one patient."""
    e = engine()
    res = e.retriever.search(req.query, top_k=max(req.top_k, 20), patient=req.patient_id, anchors=False)
    n_terms = len([t for t in content_terms(e.retriever.normalize_query(req.query)[0]) if not PATIENT.fullmatch(t)])
    hits = []
    for h in res.hits:
        m = h.chunk.meta
        if req.doc_type != "all" and m.get("doc_type") != req.doc_type:
            continue
        if h.bm25 <= 0 and h.dense < 0.12:
            continue
        # concept match: short queries must match every term ("chest pain" never returns "knee pain"); longer ones half
        if h.coverage < (1.0 if n_terms <= 3 else 0.5):
            continue
        hits.append({"chunk_id": h.chunk.chunk_id, "doc_id": h.chunk.doc_id, "title": m.get("title"), "section": h.chunk.section,
                     "doc_type": m.get("doc_type"), "patient_id": m.get("patient_id"), "date": m.get("encounter_date") or m.get("effective_date"),
                     "status": m.get("status"), "text": h.chunk.text, "char_start": h.chunk.char_start, "score": round(h.rrf, 5),
                     "bm25": round(h.bm25, 2), "semantic": round(h.dense, 2), "term_coverage": round(h.coverage, 2)})
    hits = hits[:req.top_k]
    return {"query": req.query, "patient_scope": res.patient_scope, "scope_empty": res.scope_empty, "rewrites": res.rewrites, "hits": hits}


@app.get("/v1/tools/icd10")
def tool_icd10(code: str | None = None, term: str | None = None):
    """The mock ICD-10/HCC lookup that the model calls as a tool, exposed for inspection. Same validation as in the loop."""
    from .tools import ToolExecutor
    args = {k: v for k, v in (("code", code), ("term", term)) if v}
    rec = ToolExecutor(engine().docs_by_id, chaos=set()).execute("lookup_icd10", args)
    if rec.status != "ok":
        raise HTTPException(422, rec.result.get("error", rec.status))
    return rec.result


@app.get("/v1/chunks/{chunk_id:path}")
def chunk(chunk_id: str):
    c = engine().chunk_by_id.get(chunk_id)
    if not c:
        raise HTTPException(404, f"Unknown chunk_id {chunk_id}")
    return c.to_dict()


@app.get("/v1/reports")
def reports():
    out = {}
    for name in ("eval_v1", "eval_v2", "retrieval_ablation", "gate_eval", "verifier_stress", "claim_support", "scope_eval",
                 "injection_eval"):
        p = settings.reports_dir / f"{name}.json"
        out[name] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    h = settings.reports_dir / "history" / "2026-11-29_first_live_run" / "eval_v2.json"
    out["history_first_run"] = json.loads(h.read_text(encoding="utf-8"))["summary"] if h.exists() else None
    return out


def _check_scope(req: QueryRequest) -> None:
    ids = {m.upper() for m in PATIENT.findall(req.query)}
    if req.patient_id and ids and req.patient_id.upper() not in ids:
        raise HTTPException(422, f"patient_id {req.patient_id} does not match the patient named in the query ({', '.join(sorted(ids))}).")


class ReviewDecision(BaseModel):
    request_id: str = Field(pattern=r"^[a-f0-9]{12}$")
    decision: Literal["accept", "reject", "request_documentation", "request_correction", "escalate"]
    reason: str = Field(default="", max_length=500)
    status: str | None = Field(default=None, max_length=40)
    query: str | None = Field(default=None, max_length=1000)
    patient_id: str | None = Field(default=None, pattern=r"^SYN-\d{3}$")
    answer: str = Field(default="", max_length=2000)
    evidence_sources: list[Annotated[str, Field(max_length=240)]] = Field(default_factory=list, max_length=30)
    document_refs: list[Annotated[str, Field(max_length=120)]] = Field(default_factory=list, max_length=30)
    model: str = Field(default="", max_length=120)

    @field_validator("evidence_sources")
    @classmethod
    def valid_evidence_sources(cls, sources):
        # Source identifiers are traceability metadata, never excerpts or free-form content.
        if any(not re.fullmatch(r"[A-Z0-9-]+#[a-z0-9-]+", source) for source in sources):
            raise ValueError("evidence_sources must contain document chunk identifiers")
        return list(dict.fromkeys(sources))

    @field_validator("document_refs")
    @classmethod
    def valid_document_refs(cls, refs):
        if any(not re.fullmatch(r"[A-Z0-9-]+", ref) for ref in refs):
            raise ValueError("document_refs must contain document identifiers")
        return list(dict.fromkeys(refs))


@app.post("/v1/reviews")
def add_review(d: ReviewDecision):
    """Persist an explicit human decision in local SQLite storage."""
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "request_id": d.request_id, "decision": d.decision,
           "reason": redact(d.reason), "status": d.status, "query": redact(d.query or "")[:200],
           "patient_id": d.patient_id, "answer": redact(d.answer)[:2000],
           "evidence_sources": list(dict.fromkeys(d.evidence_sources)),
           "document_refs": list(dict.fromkeys(d.document_refs or [x.split("#", 1)[0] for x in d.evidence_sources])),
           "model": d.model, "reviewer": "demo-reviewer"}
    try:
        return ReviewStore(settings.review_db_path).insert(rec)
    except Exception as exc:
        # Log only error type and request ID; never include submitted clinical text.
        import logging
        logging.getLogger(__name__).error("Review decision persistence failed (request_id=%s, error=%s)", d.request_id, type(exc).__name__)
        raise HTTPException(500, "Could not persist the review decision.") from exc


@app.get("/v1/reviews")
def list_reviews(limit: int = 200, offset: int = 0, q: str = "", decision: str = "", patient_id: str = ""):
    if limit < 1 or limit > 1000 or offset < 0:
        raise HTTPException(422, "limit must be 1–1000 and offset must be non-negative")
    allowed = {"accept", "reject", "request_documentation", "request_correction", "escalate"}
    if decision and decision not in allowed:
        raise HTTPException(422, "Unknown review decision filter")
    if patient_id and not re.fullmatch(r"SYN-\d{3}", patient_id):
        raise HTTPException(422, "Invalid patient_id filter")
    try:
        return ReviewStore(settings.review_db_path).list(limit=limit, offset=offset, q=q[:200], decision=decision, patient_id=patient_id)
    except Exception as exc:
        import logging
        logging.getLogger(__name__).error("Review log read failed (error=%s)", type(exc).__name__)
        raise HTTPException(500, "Could not read the review log.") from exc


@app.post("/v1/query", response_model=VeraciteResponse)
def query(req: QueryRequest) -> VeraciteResponse:
    _check_scope(req)
    return engine().ask(req.query, prompt_version=req.prompt_version, chaos=_chaos(req), patient=req.patient_id, retriever=req.retriever)


@app.post("/v1/query/stream")
async def query_stream(req: QueryRequest):
    """Stage-event streaming (Server-Sent Events): one `stage` event per pipeline step as it happens, then a `result`
    event with the full response. The model's answer itself is not token-streamed; it is verified before it is shown."""
    _check_scope(req)
    q: queue.Queue = queue.Queue()

    def work():
        try:
            resp = engine().ask(req.query, prompt_version=req.prompt_version, chaos=_chaos(req), patient=req.patient_id,
                                retriever=req.retriever, emit=lambda e: q.put(("stage", e.model_dump(mode="json"))))
            q.put(("result", resp.model_dump(mode="json")))
        except Exception as e:  # noqa: BLE001 - surfaced to the client as an event, never a dropped stream
            q.put(("error", {"message": f"{type(e).__name__}: {e}"}))
        q.put(None)

    threading.Thread(target=work, daemon=True).start()

    async def gen():
        loop = asyncio.get_running_loop()
        while True:
            item = await loop.run_in_executor(None, q.get)
            if item is None:
                break
            yield f"event: {item[0]}\ndata: {json.dumps(item[1])}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
