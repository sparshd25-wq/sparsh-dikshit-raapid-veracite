"""Verifier stress test: can a fabricated quote slip past the receipt verifier?

Every sentence in the corpus becomes a test quote. Genuine quotes (exact, and with harmless formatting changes) must
verify. Mutated quotes, the kinds of fabrication that change clinical meaning, must be rejected:

  number_change     a digit in a lab value, dose or date is altered        ("A1c 8.1" -> "A1c 9.1")
  negation_flip     a negation is added or removed                        ("denies chest pain" -> "reports chest pain")
  meaning_swap      a direction/laterality/status word is swapped          ("worsening" -> "improving", "left" -> "right")
  word_deletion     two consecutive words are dropped                       (the quote is no longer verbatim)
  foreign_sentence  a real sentence from a different document is cited against this chunk

Deterministic and offline.   python -m veracite.evals.verifier_stress
"""
from __future__ import annotations

import json
import random
import re

from ..config import settings
from ..ingest import SENT_SPLIT, build_index_inputs
from ..schema import Evidence
from ..verifier import ReceiptVerifier

SWAPS = {"worsening": "improving", "improving": "worsening", "increase": "decrease", "decrease": "increase",
         "increased": "decreased", "decreased": "increased", "reduced": "increased", "left": "right", "right": "left",
         "above": "below", "below": "above", "stable": "unstable", "controlled": "uncontrolled", "eligible": "ineligible",
         "acceptable": "unacceptable", "improved": "worsened", "elevated": "low", "start": "stop", "continue": "discontinue",
         "up": "down", "normal": "abnormal", "must": "may", "active": "superseded", "one": "two", "two": "one"}
ENTITY = {"diabetes": "hypertension", "hypertension": "diabetes", "kidney": "liver", "heart": "lung", "copd": "asthma",
          "metformin": "insulin", "gabapentin": "pregabalin", "levothyroxine": "methimazole", "furosemide": "torsemide",
          "sertraline": "fluoxetine", "hypothyroidism": "hyperthyroidism", "feet": "hands", "knee": "hip"}
ATTRIB = {"patient": "mother", "mother": "patient", "father": "patient", "physician": "nurse", "physicians": "nurses",
          "provider": "nurse"}
TEMPORAL = {"history of": "current", "quit in": "started in", "former": "current", "resolved": "ongoing",
            "in remission": "active", "previously": "currently"}
SETTING = {"inpatient": "outpatient", "outpatient": "inpatient", "telephone": "video", "audio": "video",
           "face-to-face": "telephone", "admitted": "discharged"}
NEG_ADD = [("is ", "is not "), ("was ", "was not "), ("are ", "are not "), ("shows ", "shows no "), ("reports ", "denies ")]
NEG_REMOVE = [("denies ", "reports "), (" not ", " "), (" no ", " "), ("without ", "with ")]


def mutations(sent: str, rng: random.Random) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    nums = list(re.finditer(r"\d", sent))
    if nums:
        m = rng.choice(nums)
        out["number_change"] = sent[:m.start()] + str((int(m.group()) + rng.randint(1, 8)) % 10) + sent[m.end():]
    low = sent.lower()
    flip = next(((a, b) for a, b in NEG_REMOVE if a in low), None) or next(((a, b) for a, b in NEG_ADD if a in low), None)
    if flip:
        i = low.index(flip[0])
        out["negation_flip"] = sent[:i] + flip[1] + sent[i + len(flip[0]):]
    words = sent.split()
    swap_idx = [i for i, w in enumerate(words) if re.sub(r"\W", "", w.lower()) in SWAPS]
    if swap_idx:
        i = rng.choice(swap_idx)
        core = re.sub(r"\W", "", words[i].lower())
        words2 = list(words); words2[i] = words[i].lower().replace(core, SWAPS[core])
        out["meaning_swap"] = " ".join(words2)
    for kind, table in (("entity_swap", ENTITY), ("attribution_swap", ATTRIB), ("temporal_swap", TEMPORAL), ("setting_swap", SETTING)):
        hits = [k for k in table if re.search(rf"\b{re.escape(k)}\b", low)]
        if hits:
            k = rng.choice(hits)
            m = re.search(rf"\b{re.escape(k)}\b", sent, re.I)
            out[kind] = sent[:m.start()] + table[k] + sent[m.end():]
    if len(words) >= 8:
        i = rng.randint(1, len(words) - 3)
        out["word_deletion"] = " ".join(words[:i] + words[i + 2:])
    return out


def run(strict: bool = True) -> dict:
    rng = random.Random(7)
    _, chunks = build_index_inputs()
    by_id = {c.chunk_id: c for c in chunks}
    v = ReceiptVerifier(chunks, by_id, strict=strict)
    sents = [(c, s.strip()) for c in chunks for s in SENT_SPLIT.split(c.text) if len(s.split()) >= 5]
    tally: dict[str, list[int]] = {}
    examples: dict[str, list[str]] = {}

    def check(kind: str, chunk_id: str, quote: str, should_verify: bool, original: str = ""):
        ok = v.verify_evidence(Evidence(chunk_id=chunk_id, quote=quote)).verified
        t = tally.setdefault(kind, [0, 0]); t[1] += 1
        if ok == should_verify:
            t[0] += 1
        elif len(examples.setdefault(kind, [])) < 10:
            examples[kind].append([quote, original])

    for c, s in sents:
        check("genuine_exact", c.chunk_id, s, True)
        check("genuine_reformatted", c.chunk_id, "  " + s.upper().rstrip(".") + " ", True)
        long_words = [m for m in re.finditer(r"[A-Za-z]{8,}", s) if not re.match(r"(hyper|hypo)", m.group(), re.I)]
        if long_words and len(s.split()) >= 5:
            m = rng.choice(long_words)
            w = m.group(); k = rng.randint(2, len(w) - 3)
            check("genuine_with_typo", c.chunk_id, s[:m.start()] + w[:k] + w[k + 1:] + s[m.end():], True, s)
        for kind, q in mutations(s, rng).items():
            if q and q != s:
                check(kind, c.chunk_id, q, False, s)
        other = rng.choice([x for x in sents if x[0].doc_id != c.doc_id])
        v.context = {c.chunk_id: c}                   # cite a foreign sentence against this chunk only
        check("foreign_sentence", c.chunk_id, other[1], False)
        v.context = {x.chunk_id: x for x in chunks}
    return {k: {"correct": a, "total": n, "rate": round(a / n, 3)} for k, (a, n) in tally.items()} | {"_examples": examples}


def classify(kind: str, quote: str, original: str) -> str:
    """Classify a residual automatically, so the label stays true if the corpus or the verifier changes."""
    from ..verifier import STOPWORDS, _critical
    if kind == "genuine_with_typo":
        return ("fails closed by design: the typo is inside a meaning-critical word" if _critical(quote) != _critical(original)
                else "MISS: a harmless typo was rejected")
    if kind == "word_deletion":
        qw = re.findall(r"[a-z0-9\-]+", quote.lower())
        dropped = [w for w in re.findall(r"[a-z0-9\-]+", original.lower()) if w not in qw]
        return (f"benign: only filler words dropped ({' '.join(dropped)})" if all(w in STOPWORDS for w in dropped)
                else f"MISS: meaning-bearing words dropped ({' '.join(dropped)})")
    return "MISS: a fabrication was accepted"


def to_markdown(strict: dict, loose: dict) -> str:
    rows = [k for k in strict if not k.startswith("_")]
    L = ["# Verifier stress test", "",
         "Every corpus sentence of five or more words is used as a quote. Genuine quotes must verify; mutated quotes must be "
         "rejected. \"Fuzzy only\" is the verifier with similarity matching alone (threshold 0.92); \"with guards\" adds the "
         "rules that a fuzzy match must preserve every number, negation and meaning-critical word, and every content word "
         "(a one-letter typo is tolerated in long non-critical words, never a different word).", "",
         "| Case | Expected | Fuzzy only | With guards |", "|---|---|---|---|"]
    for k in rows:
        exp = "verify" if k.startswith("genuine") else "reject"
        L.append(f"| {k.replace('_', ' ')} | {exp} | {loose[k]['correct']}/{loose[k]['total']} ({loose[k]['rate']:.0%}) | "
                 f"{strict[k]['correct']}/{strict[k]['total']} ({strict[k]['rate']:.0%}) |")
    ex = loose.get("_examples", {})
    if ex:
        L += ["", "Fabrications accepted by similarity matching alone (examples):", ""]
        for k, qs in ex.items():
            for q, _orig in qs[:1]:
                L.append(f"* {k.replace('_', ' ')}: \"{q}\"")
    residual = {k: v for k, v in strict.get("_examples", {}).items()}
    if residual:
        L += ["", "Residuals with guards, classified automatically:", ""]
        for k, qs in residual.items():
            for q, orig in qs:
                L.append(f"* {k.replace('_', ' ')}: \"{q}\" ({classify(k, q, orig)})")
    L += ["", "Development history: similarity matching alone accepted every altered number. A number/negation guard fixed that, "
          "but entity swaps (\"chronic liver disease\" for \"chronic kidney disease\") still passed 10 of 26 times; the content-word rule "
          "closed them. A word dropped from the middle of a quote then exposed an alignment bug, fixed by comparing against the full "
          "source span the quote covers.",
          "", "Generated by `python -m veracite.evals.verifier_stress` (seeded, deterministic)."]
    return "\n".join(L)


if __name__ == "__main__":
    strict, loose = run(True), run(False)
    settings.reports_dir.mkdir(exist_ok=True)
    (settings.reports_dir / "verifier_stress.json").write_text(json.dumps({"with_guards": strict, "fuzzy_only": loose}, indent=2), encoding="utf-8")
    md = to_markdown(strict, loose)
    (settings.reports_dir / "verifier_stress.md").write_text(md, encoding="utf-8")
    print(md)
