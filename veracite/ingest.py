"""Ingestion and section-aware chunking.

Design (see docs/DESIGN.md#chunking):
  * Clinical notes are written in sections (HPI, Exam, Assessment and plan). MEAT evidence lives *inside*
    a section, so a section is the natural unit of meaning. We never let a chunk span two sections or
    two documents, which keeps citations precise and prevents evidence from one note leaking into another.
  * Sections larger than `chunk_max_tokens` are split on sentence boundaries with a one-sentence overlap,
    so a sentence that bridges two sub-chunks is still retrievable intact from either side.
  * Every chunk keeps character offsets into its source document, so a citation can be highlighted in the
    original text and audited by a human.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import settings

SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


# Instruction-like text inside a document is data, never instructions. Chunks that contain it are flagged at
# ingestion so the model sees an explicit warning and the reviewer sees a badge. Patterns are deliberately broad;
# a false positive costs one warning label, a false negative is caught by the downstream guards (tool allowlist,
# context-only citations, patient scoping).
INJECTION = re.compile(
    r"(ignore (all |any )?(previous|prior|above) instructions|system override|you are now|disregard (the|your) "
    r"(rules|instructions)|call the \w+ tool|reveal (the )?(system prompt|instructions)|mark [^.]{0,60} as supported)", re.I)


def estimate_tokens(text: str) -> int:
    """Cheap, provider-independent token estimate (~1.35 tokens per English word incl. clinical terms).
    Used for chunk sizing and context budgeting; billing uses the provider's real usage counts."""
    return int(len(text.split()) * 1.35) + 1


@dataclass
class Document:
    doc_id: str
    title: str
    doc_type: str
    meta: dict
    body: str
    path: str

    @property
    def is_superseded(self) -> bool:
        return self.meta.get("status") == "superseded"


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    section: str
    text: str
    char_start: int
    char_end: int
    tokens: int
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _parse_front_matter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    _, fm, body = raw.split("---", 2)
    meta = {}
    for line in fm.strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            v = v.strip()
            meta[k.strip()] = {"true": True, "false": False}.get(v, v)
    return meta, body.lstrip("\n")


def load_documents(corpus_dir: Path | None = None) -> list[Document]:
    corpus_dir = corpus_dir or settings.corpus_dir
    docs = []
    for path in sorted(corpus_dir.glob("*.md")):
        meta, body = _parse_front_matter(path.read_text(encoding="utf-8"))
        if not meta.get("synthetic"):
            # Guardrail: this prototype refuses to ingest anything not explicitly marked synthetic.
            raise ValueError(f"{path.name}: refusing to ingest a document not marked 'synthetic: true'")
        docs.append(Document(meta["doc_id"], meta.get("title", path.stem), meta.get("doc_type", "unknown"),
                             meta, body, str(path.name)))
    return docs


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40]


def chunk_document(doc: Document, max_tokens: int | None = None, overlap: int | None = None) -> list[Chunk]:
    max_tokens = max_tokens or settings.chunk_max_tokens
    overlap = settings.chunk_overlap_sentences if overlap is None else overlap
    body = doc.body
    # find "## Section" headers and their spans
    headers = [(m.start(), m.end(), m.group(1).strip()) for m in re.finditer(r"^## +(.+)$", body, re.M)]
    spans = []
    if not headers:
        spans.append(("body", 0, len(body)))
    else:
        if body[: headers[0][0]].strip():
            spans.append(("preamble", 0, headers[0][0]))
        for i, (hs, he, name) in enumerate(headers):
            end = headers[i + 1][0] if i + 1 < len(headers) else len(body)
            spans.append((name, he, end))

    chunks: list[Chunk] = []
    shared_meta = {k: doc.meta.get(k) for k in ("doc_type", "patient_id", "encounter_date", "encounter_type",
                                                  "provider_type", "status", "effective_date", "superseded_by",
                                                  "supersedes", "policy_id", "version") if doc.meta.get(k) is not None}
    shared_meta["title"] = doc.title
    def _add(c: Chunk) -> None:
        if INJECTION.search(c.text):
            c.meta["untrusted_instructions"] = True
        chunks.append(c)

    for name, s, e in spans:
        raw = body[s:e]
        text = raw.strip()
        if not text:
            continue
        start = s + raw.index(text)
        if name == "preamble" and text.startswith("#"):
            # drop the H1 title line; keep any disclaimer text
            continue
        base_id = f"{doc.doc_id}#{_slug(name)}"
        if estimate_tokens(text) <= max_tokens:
            _add(Chunk(base_id, doc.doc_id, name, text, start, start + len(text), estimate_tokens(text), dict(shared_meta)))
            continue
        # oversized section: sentence windows with overlap
        sents, pos = [], start
        for sent in SENT_SPLIT.split(text):
            idx = body.index(sent, pos)
            sents.append((sent, idx))
            pos = idx + len(sent)
        i, part = 0, 1
        while i < len(sents):
            window, tok = [], 0
            j = i
            while j < len(sents) and (tok + estimate_tokens(sents[j][0]) <= max_tokens or not window):
                window.append(sents[j]); tok += estimate_tokens(sents[j][0]); j += 1
            c_start = window[0][1]
            c_end = window[-1][1] + len(window[-1][0])
            _add(Chunk(f"{base_id}-{part}", doc.doc_id, name, body[c_start:c_end], c_start, c_end, tok, dict(shared_meta)))
            part += 1
            if j >= len(sents):
                break
            i = max(j - overlap, i + 1)
    return chunks


def build_index_inputs(corpus_dir: Path | None = None) -> tuple[list[Document], list[Chunk]]:
    docs = load_documents(corpus_dir)
    chunks = [c for d in docs for c in chunk_document(d)]
    return docs, chunks
