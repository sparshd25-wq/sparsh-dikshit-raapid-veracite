"""Hybrid retrieval: BM25 (lexical) + LSA (latent-semantic dense vectors), fused with Reciprocal Rank Fusion.

Why hybrid for this domain:
  * Lexical (BM25) wins on exact tokens that carry the meaning in coding work: "E11.42", "eGFR", "PHQ-9",
    "audio-only". Dense embeddings routinely blur such tokens.
  * Dense wins on paraphrase: "kidney function" vs "eGFR", "heart pumping" vs "ejection fraction".
  * RRF (Cormack et al., SIGIR 2009) fuses *ranks*, not raw scores, so we never have to calibrate BM25 scores
    against cosine similarities. Each list contributes 1/(k + rank).

Dense backend: LSA (TF-IDF + truncated SVD) runs fully offline, deterministic, zero cost and zero model
download. The `DenseBackend` interface is pluggable; in production this slot takes a clinical embedding model
(see docs/DESIGN.md). The retrieval ablation (`python -m veracite.evals.retrieval_ablation`) measures all three.

Metadata scoping: a query that names a synthetic patient (SYN-###) is restricted to that patient's notes plus
policy documents. Evidence from another patient's chart is never retrievable for that query.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

from .config import settings
from .ingest import Chunk

TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
CODING_INTENT = re.compile(r"\b(support(?:ed|s)?|cod(?:e|ed|ing)|submi(?:t|tted|ssion)|eligib\w*|meat|risk adjustment|hcc|capture)\b", re.I)
# Governing rules that every coding-support question must be checked against (active policy only).
ANCHOR_SECTIONS = ("required-evidence", "problem-lists-and-history-sections", "uncertain-diagnoses")
PATIENT = re.compile(r"\bSYN-\d{3}\b", re.I)
STOP = set("""a an and are as at be been but by can could did do does for from had has have he her his how i if in
into is it its may me might my no not of on or our she should so than that the their them then there these they
this to was we were what when where which who whom why will with would you your patient patients please tell
show give find documented document documentation note chart any about today now current""".split())


# Deterministic clinical abbreviation expansion (query side). Small and explicit; every rewrite is reported.
ABBREV = {"ckd": "chronic kidney disease", "copd": "chronic obstructive pulmonary disease copd", "chf": "congestive heart failure",
          "hf": "heart failure", "hfref": "heart failure reduced ejection fraction", "ef": "ejection fraction",
          "lvef": "left ventricular ejection fraction", "dm": "diabetes mellitus", "t2dm": "type 2 diabetes mellitus",
          "htn": "hypertension", "mdd": "major depressive disorder", "bp": "blood pressure", "hba1c": "hemoglobin a1c",
          "dx": "diagnosis", "hx": "history", "tx": "treatment", "rx": "medication", "pmh": "past medical history",
          "np": "nurse practitioner", "ra": "risk adjustment", "tele": "telehealth", "phone": "telephone audio-only"}


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def content_terms(text: str) -> list[str]:
    return [t for t in tokenize(text) if t not in STOP and len(t) > 1]


@dataclass
class Hit:
    chunk: Chunk
    rank: int
    rrf: float
    bm25: float
    dense: float
    bm25_rank: int | None
    dense_rank: int | None
    via: str = "retrieval"          # retrieval | policy_anchor
    coverage: float = 0.0           # share of the query's content terms found in this passage

    def to_dict(self) -> dict:
        return {"chunk_id": self.chunk.chunk_id, "doc_id": self.chunk.doc_id, "section": self.chunk.section,
                "rank": self.rank, "rrf_score": round(self.rrf, 5), "bm25_score": round(self.bm25, 3),
                "dense_cosine": round(self.dense, 3), "bm25_rank": self.bm25_rank, "dense_rank": self.dense_rank,
                "superseded": self.chunk.meta.get("status") == "superseded",
                "superseded_by": self.chunk.meta.get("superseded_by"), "via": self.via,
                "term_coverage": round(self.coverage, 2)}


@dataclass
class RetrievalResult:
    query: str
    hits: list[Hit]
    retriever: str
    patient_scope: str | None
    coverage: float              # share of query content terms found in the retrieved chunks
    top_dense: float
    gate_passed: bool
    gate_reason: str
    scope_empty: bool = False
    dropped_for_budget: list[str] = field(default_factory=list)
    rewrites: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"retriever": self.retriever, "dense_backend": getattr(self, "dense_backend", "lsa"), "query_rewrites": self.rewrites, "patient_scope": self.patient_scope, "query_term_coverage": round(self.coverage, 3),
                "top_dense_cosine": round(self.top_dense, 3), "gate_passed": self.gate_passed, "gate_reason": self.gate_reason,
                "dropped_for_context_budget": self.dropped_for_budget, "hits": [h.to_dict() for h in self.hits]}


class LSADense:
    """Latent Semantic Analysis embeddings: TF-IDF (word 1-2 grams) projected to a low-rank space."""

    def __init__(self, texts: list[str], dims: int = 96):
        # Stop words removed: otherwise "what is the best..." matches every chunk on function words alone.
        self.vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words=sorted(ENGLISH_STOP_WORDS | STOP),
                                   token_pattern=r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
        X = self.vec.fit_transform([t.lower() for t in texts])
        n = min(dims, X.shape[1] - 1, X.shape[0] - 1)
        self.svd = TruncatedSVD(n_components=n, random_state=7)
        self.M = self._norm(self.svd.fit_transform(X))

    @staticmethod
    def _norm(M: np.ndarray) -> np.ndarray:
        return M / np.clip(np.linalg.norm(M, axis=1, keepdims=True), 1e-9, None)

    def scores(self, query: str) -> np.ndarray:
        q = self._norm(self.svd.transform(self.vec.transform([query.lower()])))
        return (self.M @ q.T).ravel()


class GeminiDense:
    """Optional neural embedding backend (Gemini embeddings, free tier). Embeddings are cached on disk keyed by a
    hash of the corpus, so the corpus is embedded once. Any failure falls back to LSA with a warning."""

    def __init__(self, texts: list[str], model: str | None = None):
        import hashlib
        import os
        from google import genai
        from google.genai import types
        self.types = types
        self.model = model or os.getenv("VERACITE_EMBED_MODEL", "gemini-embedding-001")
        self.client = genai.Client(api_key=settings.gemini_api_key)
        key = hashlib.sha256(("\n".join(texts) + self.model).encode()).hexdigest()[:16]
        path = settings.cassette_dir / f"embeddings_{key}.npy"
        if path.exists():
            self.M = np.load(path)
        else:
            vecs = []
            for i in range(0, len(texts), 90):
                r = self.client.models.embed_content(model=self.model, contents=texts[i:i + 90],
                                                     config=types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT"))
                vecs += [e.values for e in r.embeddings]
            self.M = LSADense._norm(np.array(vecs, dtype=np.float32))
            settings.cassette_dir.mkdir(parents=True, exist_ok=True)
            np.save(path, self.M)
        self._qcache: dict[str, np.ndarray] = {}

    def scores(self, query: str) -> np.ndarray:
        if query not in self._qcache:
            r = self.client.models.embed_content(model=self.model, contents=[query],
                                                 config=self.types.EmbedContentConfig(task_type="RETRIEVAL_QUERY"))
            self._qcache[query] = LSADense._norm(np.array([r.embeddings[0].values], dtype=np.float32))
        return (self.M @ self._qcache[query].T).ravel()


def make_dense(texts: list[str], backend: str | None = None):
    import os
    import warnings
    backend = backend or os.getenv("VERACITE_DENSE", "lsa")
    if backend == "gemini":
        try:
            return GeminiDense(texts), "gemini"
        except Exception as e:  # noqa: BLE001 - any failure must fall back, never crash retrieval
            warnings.warn(f"Gemini embeddings unavailable ({type(e).__name__}: {e}); falling back to LSA.")
    return LSADense(texts), "lsa"


class HybridRetriever:
    def __init__(self, chunks: list[Chunk], dense_backend: str | None = None):
        self.chunks = chunks
        # Index the section title + document title with the text: "Family history" is meaningful context.
        self._index_texts = [f"{c.meta.get('title','')} | {c.section} | {c.text}" for c in chunks]
        self.bm25 = BM25Okapi([tokenize(t) for t in self._index_texts])
        self.dense, self.dense_backend = make_dense(self._index_texts, dense_backend)
        self.patients = {c.meta.get("patient_id") for c in chunks if c.meta.get("patient_id")}
        self.vocab = sorted({t for txt in self._index_texts for t in tokenize(txt) if len(t) >= 5 and not t[0].isdigit()})
        self._vocab_all = {t for txt in self._index_texts for t in tokenize(txt)}

    def _known(self, term: str) -> bool:
        if term in ABBREV or term in self._vocab_all:
            return True
        return len(term) >= 5 and any(v.startswith(term[:5]) for v in self._vocab_all)

    def normalize_query(self, query: str) -> tuple[str, list[str]]:
        """Expand clinical abbreviations and correct misspellings against the corpus vocabulary."""
        from difflib import get_close_matches
        vocab = set(self.vocab)
        extra, notes = [], []
        for tok in dict.fromkeys(tokenize(query)):
            if tok in ABBREV:
                extra.append(ABBREV[tok]); notes.append(f"expanded '{tok.upper()}' to '{ABBREV[tok]}'")
            elif len(tok) >= 6 and tok not in vocab and not PATIENT.fullmatch(tok) and not any(ch.isdigit() for ch in tok):
                m = get_close_matches(tok, self.vocab, n=1, cutoff=0.85)
                if m:
                    extra.append(m[0]); notes.append(f"corrected '{tok}' to '{m[0]}'")
        return (query + " " + " ".join(extra)).strip(), notes

    def _scope_mask(self, patient: str | None) -> np.ndarray:
        if not patient:
            return np.ones(len(self.chunks), dtype=bool)
        return np.array([(c.meta.get("patient_id") == patient) or c.meta.get("doc_type") == "payer_policy" for c in self.chunks])

    def search(self, query: str, top_k: int | None = None, mode: str | None = None, patient: str | None = None,
               anchors: bool = True) -> RetrievalResult:
        top_k = top_k or settings.top_k
        mode = mode or settings.retriever
        if patient is None:
            m = PATIENT.search(query)
            patient = m.group(0).upper() if m else None

        # Empty-scope failure mode: the patient named in the query has no documents in the corpus.
        if patient and patient not in self.patients:
            return RetrievalResult(query, [], mode, patient, 0.0, 0.0, False,
                                   f"No documents for patient {patient} exist in the corpus.", scope_empty=True)

        original = query
        query, rewrites = self.normalize_query(query)
        mask = self._scope_mask(patient)
        idx = np.where(mask)[0]
        bm = np.asarray(self.bm25.get_scores(tokenize(query)))
        de = self.dense.scores(query)

        bm_order = [i for i in np.argsort(-bm) if mask[i] and bm[i] > 0]
        de_order = [i for i in np.argsort(-de) if mask[i]]
        bm_rank = {i: r + 1 for r, i in enumerate(bm_order)}
        de_rank = {i: r + 1 for r, i in enumerate(de_order)}

        k = settings.rrf_k
        if mode == "bm25":
            fused = {i: 1 / (k + bm_rank[i]) for i in bm_rank}
        elif mode == "dense":
            fused = {i: 1 / (k + de_rank[i]) for i in de_rank}
        else:
            fused = {i: (1 / (k + bm_rank[i]) if i in bm_rank else 0) + (1 / (k + de_rank[i]) if i in de_rank else 0) for i in idx}
        # Superseded documents stay retrievable (an auditor may need to see them) but rank below active ones.
        for i in fused:
            if self.chunks[i].meta.get("status") == "superseded":
                fused[i] *= 0.8
        ranked = sorted(fused, key=lambda i: -fused[i])
        if patient:
            # Stratified retrieval for chart review: the patient's own chart sections and the governing policies are
            # retrieved as separate quotas, so policy text cannot crowd out the chart evidence (or vice versa).
            notes = [i for i in ranked if self.chunks[i].meta.get("doc_type") != "payer_policy"][:settings.top_k_chart]
            pols = [i for i in ranked if self.chunks[i].meta.get("doc_type") == "payer_policy"][:settings.top_k_policy]
            order = sorted(notes + pols, key=lambda i: -fused[i])
        else:
            order = ranked[:top_k]
        hits = [Hit(self.chunks[i], r + 1, fused[i], float(bm[i]), float(de[i]), bm_rank.get(i), de_rank.get(i))
                for r, i in enumerate(order)]

        # --- policy anchoring: coding-support questions always carry the active governing rules
        if anchors and CODING_INTENT.search(query):
            have = {h.chunk.chunk_id for h in hits}
            for i, c in enumerate(self.chunks):
                if (c.meta.get("policy_id") == "POL-RA-001" and c.meta.get("status") == "active"
                        and any(c.chunk_id.endswith(a) for a in ANCHOR_SECTIONS) and c.chunk_id not in have):
                    hits.append(Hit(c, len(hits) + 1, 0.0, float(bm[i]), float(de[i]), bm_rank.get(i), de_rank.get(i), via="policy_anchor"))
            # For a patient-specific coding question, also retrieve the most
            # relevant active policy passage for details present in that patient's
            # chart (for example, an audio-only note and the policy's ineligible
            # encounter rule). This is a two-stage lexical join; it never adds
            # another patient's chart or invents evidence.
            if patient:
                have = {h.chunk.chunk_id for h in hits}
                chart_text = " ".join(h.chunk.text for h in hits if h.chunk.meta.get("doc_type") != "payer_policy")
                chart_terms = {t for t in content_terms(chart_text) if not PATIENT.fullmatch(t)}
                for term in tuple(chart_terms):
                    chart_terms.update(term.split("-"))
                query_terms = {t for t in content_terms(original) if not PATIENT.fullmatch(t)}
                contextual = []
                for i, c in enumerate(self.chunks):
                    if c.meta.get("doc_type") != "payer_policy" or c.meta.get("status") != "active" or c.chunk_id in have:
                        continue
                    terms = set(content_terms(c.text + " " + c.section.lower()))
                    for term in tuple(terms):
                        terms.update(term.split("-"))
                    chart_overlap = len(chart_terms & terms)
                    query_overlap = len(query_terms & terms)
                    if chart_overlap >= 2 and query_overlap >= 2:
                        contextual.append((query_overlap, chart_overlap, float(bm[i]), i))
                if contextual:
                    _, _, _, i = max(contextual)
                    c = self.chunks[i]
                    hits.append(Hit(c, len(hits) + 1, 0.0, float(bm[i]), float(de[i]), bm_rank.get(i), de_rank.get(i), via="policy_anchor"))

        # --- evidence gate (deterministic, runs before any LLM call)
        # Concept coverage is measured per passage, not over the union of passages: "chest pain" is only covered by a
        # passage that mentions both words, so a note about knee pain no longer counts as evidence for chest pain.
        terms = {t for t in content_terms(query) if not PATIENT.fullmatch(t)}
        for h in hits:
            toks = set(tokenize(self._index_texts[self.chunks.index(h.chunk)]))
            h.coverage = (sum(any(tk == t or (len(t) >= 5 and tk.startswith(t[:5])) for tk in toks) for t in terms) / len(terms)) if terms else 0.0
        coverage = max((h.coverage for h in hits if h.via == "retrieval"), default=0.0)
        top_dense = max((h.dense for h in hits if h.via == "retrieval"), default=0.0)
        # Out-of-vocabulary rule: if most of the question's key terms appear nowhere in the corpus, the corpus cannot answer
        # it ("vaccines", "mechanism of action"). Coding questions are exempt because codes come from the lookup tool.
        raw_terms = [t for t in dict.fromkeys(content_terms(original)) if not PATIENT.fullmatch(t)]
        unknown = [t for t in raw_terms if not self._known(t)]
        oov_share = len(unknown) / len(raw_terms) if raw_terms else 0.0
        if not hits:
            passed, reason = False, "Retrieval returned no chunks."
        elif oov_share >= 0.5 and coverage < 0.5 and not CODING_INTENT.search(original):
            passed, reason = False, (f"Most of the question's key terms ({', '.join(unknown[:4])}) do not appear anywhere in the documents.")
        elif coverage < settings.gate_min_coverage and top_dense < settings.gate_min_dense:
            passed, reason = False, (f"Evidence too weak: only {coverage:.0%} of query terms appear in the corpus "
                                     f"and the best semantic match is {top_dense:.2f} (< {settings.gate_min_dense}).")
        else:
            passed, reason = True, f"Coverage {coverage:.0%}, best semantic match {top_dense:.2f}."
        out = RetrievalResult(original, hits, mode, patient, coverage, top_dense, passed, reason, rewrites=rewrites)
        out.dense_backend = self.dense_backend
        return out


def pack_context(result: RetrievalResult, budget_tokens: int | None = None) -> list[Hit]:
    """Context-window guard. Adds chunks in rank order until the token budget is reached.
    Whole documents are never sent to the model; only ranked chunks are, so a 500-page chart costs the same
    per query as a 1-page note. Chunks that do not fit are recorded (not silently lost) and lower confidence."""
    budget = budget_tokens or settings.context_token_budget
    used, kept = 0, []
    for h in result.hits:
        if used + h.chunk.tokens > budget and kept:
            result.dropped_for_budget.append(h.chunk.chunk_id)
            continue
        kept.append(h); used += h.chunk.tokens
    return kept
