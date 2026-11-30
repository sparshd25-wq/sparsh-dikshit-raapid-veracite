"""Deterministic verification of the model's draft. Three separate checks, never conflated:

  1. Receipt       the quote occurs in a chunk that was in this request's context (exact, normalized via an index map,
                   or fuzzy >= 0.92 with every number, negation and meaning-critical word preserved).
  2. Support       the verified evidence establishes the claim. A conservative rule-based check: numbers must agree,
                   a relative's history cannot support a claim about the patient, negated or uncertain evidence cannot
                   support an affirmative claim, the claim's key terms must appear in the evidence, and any code must
                   match a tool result. It does not understand clinical meaning; ambiguous cases fail closed.
  3. Applicability a cited policy must be in force on the encounter date in question.

The final answer is rendered from claims that pass all three. The model's own wording is kept as `draft_answer` for audit
but never shown as the answer, so text the checks did not verify cannot reach the reviewer.

NegEx reference: Chapman et al., J Biomed Inform 2001. Our cue list is deliberately small and documented as a limitation.
"""
from __future__ import annotations

import re
from datetime import date
from difflib import SequenceMatcher

from .ingest import Chunk
from .schema import (ANSWERING, Conflict, Evidence, LLMDraft, MeatRow, Status, VerifiedClaim, VerifiedCode, VerifiedEvidence)

CUES = {
    "negated": re.compile(r"\b(denies|denied|negative for|no evidence of|without|absence of|free of|not present|no longer)\b", re.I),
    "family_history": re.compile(r"\b(mother|father|sister|brother|sibling|family history|grandmother|grandfather|daughter|son)\b", re.I),
    "historical": re.compile(r"\b(history of|quit|former|resolved|in remission|previously|prior)\b", re.I),
    "uncertain": re.compile(r"\b(rule out|ruled out|r/o|probable|suspected|possible|likely|consider|questionable|cannot exclude)\b", re.I),
    "patient_reported": re.compile(r"\bpatient[- ]reported\b", re.I),
}
DISQUALIFYING_FOR_MEAT = {"negated", "family_history", "uncertain", "policy_not_applicable", "patient_authored"}
# Sections written by the patient (portal messages, patient statements) are not provider documentation and cannot establish
# a clinical claim about the patient. This also contains prompt injection that arrives through patient-authored text, with or
# without the ingestion detector.
PATIENT_AUTHORED = re.compile(r"portal|patient message|message from patient|patient statement|patient-submitted", re.I)
MARKER = re.compile(r"\[([A-Z0-9][A-Z0-9\-]*#[a-z0-9\-]+)\]")
ICD = re.compile(r"\b[A-TV-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?\b")
HCC = re.compile(r"\bHCC\s?(\d{1,3})\b", re.I)
NUM = re.compile(r"(?<![A-Za-z#-])\d+(?:\.\d+)?")
CRITICAL = re.compile(
    r"\d+(?:\.\d+)?|\b(?:no|not|denies|denied|without|negative|never|none|left|right|above|below|"
    r"increase[sd]?|decrease[sd]?|reduced|improv\w*|worsen\w*|stable|unstable|controlled|uncontrolled|"
    r"eligible|ineligible|acceptable|unacceptable|active|superseded|current|must|may|one|two|three|four|start|stop|"
    r"continue|discontinue|up|down|normal|abnormal|elevated|low|high|mother|father|sister|brother|family|patient|"
    r"history|resolved|remission|former|inpatient|outpatient|audio|video|physician|nurse|acute|chronic)\b", re.I)

# words that say "this claim is about a relative / is negated / is uncertain / is historical"
FAMILY_WORDS = re.compile(r"\b(mother|father|sister|brother|sibling|family|relative|grandmother|grandfather|daughter|son)\b", re.I)
NEG_WORDS = re.compile(r"\b(no|not|denies|denied|without|absent|negative|none|never|no longer|does not|did not|is not)\b", re.I)
UNCERTAIN_WORDS = re.compile(r"\b(rule[- ]out|ruled[- ]out|r/o|unconfirmed|not confirmed|suspected|possible|probable|uncertain|being evaluated|pending|ordered)\b", re.I)
POLARITY = re.compile(r"\b(not|no|never|cannot|denies|denied|without|none)\b|n't\b", re.I)
HIST_WORDS = re.compile(r"\b(history|former|formerly|previous|previously|prior|past|quit|resolved|remission|in 20\d\d)\b", re.I)
GENERIC = set("""patient patients provider physician clinician note notes documented documents document documentation record
records chart shows showed states stated recorded noted found reported reports indicates indicated includes included
there their which with from that this were have been being also only both each into about under over after before
during should would could while where when what visit encounter section policy""".split())
V1_QUERY_FILLER = {"meat", "evidence", "support", "supports", "supported", "supporting", "adequate", "adequately"}


# ---------------------------------------------------------------- text utilities
def _canon(ch: str) -> str:
    return {"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-"}.get(ch, ch).lower()


def norm_map(s: str) -> tuple[str, list[int]]:
    """Normalize (lowercase, canonical quotes/dashes, collapsed whitespace) and keep a map from each normalized
    character back to its index in the original string, so a normalized match can be highlighted exactly."""
    out, idx, prev_space = [], [], False
    for i, ch in enumerate(s):
        if ch.isspace():
            if prev_space or not out:
                continue
            out.append(" "); idx.append(i); prev_space = True
        else:
            out.append(_canon(ch)); idx.append(i); prev_space = False
    while out and out[-1] == " ":
        out.pop(); idx.pop()
    return "".join(out), idx


def normalize(s: str) -> str:
    return norm_map(s)[0].replace("...", " ").replace("\u2026", " ").strip(" \t\n\"'.,;:")


STOPWORDS = set("""a an and are as at be by for from has have in is it of on or that the this to was were with which while
not no up down""".split())


def _edit1(a: str, b: str) -> bool:
    """True if a and b differ by at most one insertion, deletion or substitution."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    return any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def fix_critical_typos(quote_n: str, window_n: str) -> str:
    """A one-letter typo inside a critical word ("contnue") is read as that word only if the source window contains
    exactly one critical word it could be. Numbers and words shorter than 5 letters are never corrected."""
    crit = {t.lower() for t in CRITICAL.findall(window_n) if not t[0].isdigit() and len(t) >= 5}
    out = []
    for w in re.findall(r"\S+", quote_n):
        core = w.strip(".,;:()\"'")
        if len(core) >= 5 and not any(ch.isdigit() for ch in core) and not CRITICAL.fullmatch(core):
            cands = [c for c in crit if _edit1(core, c)]
            if len(cands) == 1:
                w = w.replace(core, cands[0])
        out.append(w)
    return " ".join(out)


def content_preserved(quote_n: str, window_n: str) -> bool:
    """Fuzzy matching exists to tolerate typos, punctuation and filler words, never a different word. Every content word
    must appear in both, allowing a one-character typo in words of 6+ letters, and never a hyper/hypo switch."""
    def words(x: str) -> list[str]:
        return [w for w in re.findall(r"[a-z0-9][a-z0-9\-]*", x) if w not in STOPWORDS and len(w) >= 3]
    qa, wa = words(quote_n), words(window_n)

    def match(w: str, pool: list[str]) -> bool:
        for p in pool:
            if p == w:
                return True
            if len(w) >= 6 and _edit1(w, p) and w[:2] == p[:2] and not ({w[:5], p[:5]} == {"hyper", "hypot"}):
                return True
        return False
    return all(match(w, wa) for w in qa) and all(match(w, qa) for w in wa)


def _critical(s: str) -> list[str]:
    return sorted(t.lower() for t in CRITICAL.findall(s))


ABBR = {"dr", "mr", "mrs", "ms", "vs", "e.g", "i.e", "no", "approx", "st", "jr"}
_BOUND = re.compile(r"[.!?](?=\s+[A-Z0-9(])|\n")


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Sentence boundaries that survive 'Dr. Smith', decimals ('8.1') and numbered lists ('1. Type 2 ...')."""
    spans, start = [], 0
    for m in _BOUND.finditer(text):
        end = m.end() if m.group() != "\n" else m.start()
        if m.group() == ".":
            word = re.findall(r"[A-Za-z.]+$", text[start:m.start()])
            if word and word[-1].lower().strip(".") in ABBR:
                continue
            if re.fullmatch(r"\s*\d{1,2}", text[start:m.start()]):      # list number "2."
                continue
        if text[start:end].strip():
            spans.append((start, end))
        start = m.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


def sentence_around(text: str, s: int, e: int) -> str:
    parts = [text[a:b] for a, b in sentence_spans(text) if a < e and b > s]
    return " ".join(parts) if parts else text[s:e]


def locate(quote: str, chunk: Chunk, strict: bool = True) -> tuple[str, int | None, int | None, str]:
    """Return (match, start, end, location) with offsets relative to chunk.text."""
    t = chunk.text
    q = quote.strip()
    i = t.find(q)
    if i != -1 and q:
        return "exact", i, i + len(q), "exact"
    nq = normalize(q)
    nt, mp = norm_map(t)
    if nq:
        j = nt.find(nq)
        if j != -1:
            return "normalized", mp[j], mp[j + len(nq) - 1] + 1, "mapped"
    qw = nq.split()
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", nt)]
    if len(qw) >= 4 and len(words) >= len(qw):
        best = (0.0, 0)
        for k in range(len(words) - len(qw) + 1):
            r = SequenceMatcher(None, nq, nt[words[k][0]:words[k + len(qw) - 1][1]]).ratio()
            if r > best[0]:
                best = (r, k)
        if best[0] >= 0.92:
            k = best[1]
            # Align word by word over a slightly wider window, then compare the quote against the full source span it
            # covers, so a word dropped from the middle of the quote is still seen in the source.
            cand = words[max(0, k - 2): min(len(words), k + len(qw) + 3)]
            strip = lambda w: w.strip(".,;:()\"'")  # noqa: E731
            sm = SequenceMatcher(None, [strip(w) for w in qw], [strip(nt[x:y]) for x, y in cand], autojunk=False)
            blocks = [blk for blk in sm.get_matching_blocks() if blk.size]
            if blocks:
                # extend the span by the quote words left unmatched at either end (e.g. a typo in the first word)
                i0 = max(0, blocks[0].b - blocks[0].a)
                lead_tail = len(qw) - (blocks[-1].a + blocks[-1].size)
                i1 = min(len(cand) - 1, blocks[-1].b + blocks[-1].size - 1 + lead_tail)
                a, b = cand[i0][0], cand[i1][1]
            else:
                a, b = words[k][0], words[k + len(qw) - 1][1]
            fixed = fix_critical_typos(nq, nt[a:b])
            if not strict or (_critical(fixed) == _critical(nt[a:b]) and content_preserved(fixed, nt[a:b])):
                return "fuzzy", mp[a], mp[b - 1] + 1, "approximate"
    return "none", None, None, "unavailable"


PRE_HIST = re.compile(r"\b(history of|former|prior|previously)\b", re.I)
POST_HIST = re.compile(r"\b(resolved|in remission|quit)\b", re.I)


def _historical_in_scope(quote: str, claim: str) -> bool:
    """NegEx-style scope. A leading cue ("history of", "former") covers what follows it. A trailing cue ("resolved",
    "in remission", "quit") covers only the two words just before it, and counts only if the claim mentions them:
    in "heart failure ... with acute exacerbation now resolved", what resolved is the exacerbation, not the heart failure."""
    if PRE_HIST.search(quote):
        return True
    claim_l = claim.lower()
    for m in POST_HIST.finditer(quote):
        before = [w for w in re.findall(r"[a-z]{4,}", quote[:m.start()].lower()) if w not in ("with", "now", "since")][-2:]
        if any(w[:5] in claim_l for w in before):
            return True
    return False


def _terms(s: str) -> list[str]:
    s = MARKER.sub(" ", ICD.sub(" ", re.sub(r"\bSYN-\d{3}\b", " ", s, flags=re.I)))
    return [w for w in re.findall(r"[a-z][a-z\-]{3,}", s.lower()) if w not in GENERIC]


def _covered(term: str, text_tokens: set[str]) -> bool:
    p = term[:5]
    return any(tok.startswith(p) or p.startswith(tok[:5]) and len(tok) >= 4 for tok in text_tokens)


def _has_v1_query_answer(established: list[VerifiedClaim], query: str | None) -> bool:
    """A supported V1 answer needs a verified claim about the query's actual subject.

    V1 drafts sometimes include extra claims that are correctly withheld by support checks. Those
    omissions should not demote an independently verified answer to partially supported. Conversely,
    a grounded but unrelated claim must not make an unsupported answer look supported.
    """
    if not query:
        return False
    query_terms = [term for term in _terms(query) if term not in V1_QUERY_FILLER]
    if not query_terms:
        return False
    required_overlap = min(2, len(query_terms))
    aligned = []
    for claim in established:
        claim_terms = set(_terms(claim.statement))
        overlap = sum(_covered(term, claim_terms) for term in query_terms)
        if overlap >= required_overlap:
            aligned.append(claim)
    patient_match = re.search(r"\bSYN-\d{3}\b", query, re.I)
    if not patient_match:
        return bool(aligned)

    # A patient-specific policy conclusion requires both the rule and a verified fact from that
    # patient's chart. A matching policy quote alone must not answer a patient-specific question.
    patient_id = patient_match.group(0).upper()
    scoped_claims = [claim for claim in established
                     if claim.subject in ("patient", "unknown")
                     and any(e.verified and e.doc_id and e.doc_id.upper().startswith(patient_id + "-")
                             for e in claim.evidence)]
    if not scoped_claims:
        return False
    if any(claim in scoped_claims for claim in aligned):
        return True
    policy_answers = [claim for claim in aligned if claim.subject == "policy"
                      and any(e.verified and e.source_role == "applicable_policy" for e in claim.evidence)]
    for policy_claim in policy_answers:
        policy_terms = set(_terms(policy_claim.statement))
        if any(any(_covered(term, policy_terms) for term in _terms(patient_claim.statement))
               for patient_claim in scoped_claims):
            return True
    return False


def _cue_applies(statement: str, text: str, cue: re.Pattern) -> bool:
    """Check a negation/uncertainty cue only when its local predicate concerns this claim."""
    claim_terms = set(_terms(statement))
    if not claim_terms:
        return False
    for clause in re.split(r"[,;.!?]\s*", text):
        match = cue.search(clause)
        if not match:
            continue
        predicate_terms = set(_terms(clause[match.end():]))
        if predicate_terms and any(_covered(term, predicate_terms) for term in claim_terms):
            return True
    return False


def _asks_if_condition_present(query: str) -> bool:
    return bool(re.search(r"\b(?:does|do)\s+(?:the\s+)?(?:patient|member|person)(?:\s+SYN-\d{3})?\s+(?:currently\s+)?(?:have|has|show|experience|report)\b", query, re.I))


def _asks_submission(query: str) -> bool:
    return bool(re.search(r"\b(?:submit|submitted|submission)\b", query, re.I))


_QUERY_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+20\d{2}\b"
    r"|\b20\d{2}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/-]\d{1,2}[/-]20\d{2}\b", re.I,
)


_MONTH_DATE = re.compile(
    r"\b(?P<month>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?:(?P<day>\d{1,2})(?:st|nd|rd|th)?[,]?\s+)?(?P<year>20\d{2})\b", re.I,
)
_MONTH_NUMBER = {name.lower(): number for number, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)}


def _date_month_year(value: str) -> tuple[int, int] | None:
    match = _MONTH_DATE.search(value)
    if match:
        return _MONTH_NUMBER[match.group("month").lower()], int(match.group("year"))
    match = re.search(r"\b(?P<year>20\d{2})-(?P<month>\d{1,2})-\d{1,2}\b", value)
    if match:
        return int(match.group("month")), int(match.group("year"))
    match = re.search(r"\b(?P<month>\d{1,2})[/-]\d{1,2}[/-](?P<year>20\d{2})\b", value)
    if match:
        return int(match.group("month")), int(match.group("year"))
    return None


def _drop_unquoted_query_dates(statement: str, query: str, quotes: str, *, expand_query_dates: bool = False) -> str:
    """Remove date detail copied from a query when the cited quote does not establish it."""
    query_dates = list(_QUERY_DATE.finditer(query))
    for match in query_dates:
        date_text = match.group(0)
        if not re.search(re.escape(date_text), quotes, re.I):
            statement = re.sub(re.escape(date_text), " ", statement, flags=re.I)
    if expand_query_dates:
        query_month_years = {_date_month_year(match.group(0)) for match in query_dates}
        query_month_years.discard(None)
        for match in list(_MONTH_DATE.finditer(statement)):
            date_text = match.group(0)
            if (_date_month_year(date_text) in query_month_years
                    and not re.search(re.escape(date_text), quotes, re.I)):
                statement = statement.replace(date_text, " ", 1)
    statement = re.sub(r"\s+([,.;:])", r"\1", statement)
    statement = re.sub(r"\s{2,}", " ", statement).strip()
    return statement


def _numbers(s: str) -> set[str]:
    s = re.sub(r"\bSYN-\d{3}\b", " ", s)
    s = ICD.sub(" ", s)
    s = MARKER.sub(" ", s)
    out = set()
    for n in NUM.findall(s):
        out.add(n.lstrip("0") or "0")
    return out


# ---------------------------------------------------------------- verifier
class ReceiptVerifier:
    def __init__(self, context: list[Chunk], corpus: dict[str, Chunk], strict: bool = True, ref_date: str | None = None):
        self.strict = strict
        self.context = {c.chunk_id: c for c in context}
        self.corpus = corpus
        self.warnings: list[str] = []
        self.effective = {c.doc_id: c.meta.get("effective_date") for c in corpus.values() if c.meta.get("effective_date")}
        if ref_date is None:
            dates = [c.meta.get("encounter_date") for c in context if c.meta.get("encounter_date")]
            ref_date = max(dates) if dates else date.today().isoformat()
        self.ref_date = str(ref_date)

    # ---- applicability
    def _policy_role(self, chunk: Chunk) -> tuple[str, list[str]]:
        m = chunk.meta
        if m.get("doc_type") != "payer_policy":
            sec = chunk.section.lower()
            if sec.startswith("family history"):
                return "family_history", []
            if PATIENT_AUTHORED.search(sec):
                return "patient_authored", ["patient_authored"]
            return "current_note", []
        eff = str(m.get("effective_date") or "0000")
        nxt = self.effective.get(m.get("superseded_by")) if m.get("superseded_by") else None
        applicable = eff <= self.ref_date and (nxt is None or str(nxt) > self.ref_date)
        if applicable:
            return ("applicable_policy" if not m.get("superseded_by") else "superseded_policy_applicable_for_date"), []
        return "superseded_policy" if m.get("superseded_by") else "policy_not_yet_effective", ["policy_not_applicable"]

    # ---- receipt
    def verify_evidence(self, ev: Evidence) -> VerifiedEvidence:
        chunk = self.context.get(ev.chunk_id)
        flags: list[str] = []
        if chunk is None:
            for c in self.context.values():
                if locate(ev.quote, c, self.strict)[0] != "none":
                    flags.append(f"chunk_id_corrected_from:{ev.chunk_id}")
                    chunk = c
                    break
            if chunk is None:
                reason = "cited_chunk_not_in_context" if ev.chunk_id in self.corpus else "unknown_chunk_id"
                return VerifiedEvidence(chunk_id=ev.chunk_id, quote=ev.quote, verified=False, match="none", flags=[reason])
        match, s, e, loc = locate(ev.quote, chunk, self.strict)
        if match == "none":
            return VerifiedEvidence(chunk_id=chunk.chunk_id, doc_id=chunk.doc_id, quote=ev.quote, verified=False,
                                    match="none", flags=flags + ["quote_not_found_in_source"])
        window = sentence_around(chunk.text, s, e)
        role, pflags = self._policy_role(chunk)
        if role == "family_history":
            flags.append("family_history")
        for name, rx in CUES.items():
            if name not in flags and rx.search(window):
                flags.append(name)
        flags += pflags
        return VerifiedEvidence(chunk_id=chunk.chunk_id, doc_id=chunk.doc_id, quote=ev.quote, verified=True, match=match,
                                location=loc, char_start=chunk.char_start + s, char_end=chunk.char_start + e,
                                source_role=role, flags=flags)

    def _window(self, ev: VerifiedEvidence, *, include_plan_item: bool = False) -> str:
        c = self.context.get(ev.chunk_id)
        if not c or ev.char_start is None:
            return ev.quote
        start, end = ev.char_start - c.char_start, ev.char_end - c.char_start
        window = sentence_around(c.text, start, end)
        if not include_plan_item or not re.search(r"assessment\s*(?:and|&)\s*plan", c.section, re.I):
            return window

        # Numbered assessment/plan items attach short actions ("Refer to nephrology.") to the
        # diagnosis in the item's first sentence. Keep support context inside that same item.
        markers = list(re.finditer(r"(?m)^\s*\d{1,2}\.\s+", c.text))
        for i, marker in enumerate(markers):
            item_end = markers[i + 1].start() if i + 1 < len(markers) else len(c.text)
            if marker.start() <= start < item_end:
                paragraph_end = c.text.find("\n\n", marker.start(), item_end)
                if paragraph_end >= 0:
                    item_end = paragraph_end
                return c.text[marker.start():item_end].strip()
        return window

    # ---- support
    def support(self, statement: str, subject: str, evs: list[VerifiedEvidence], verified_codes: set[str],
                prompt_version: str | None = None, query: str | None = None) -> tuple[str, list[str]]:
        good = [e for e in evs if e.verified]
        if not good:
            return "not_established", ["no quote was found in the cited source"]
        expand_plan = prompt_version == "v1"
        local_windows = " ".join(self._window(e) for e in good)
        windows = " ".join(self._window(e, include_plan_item=expand_plan) for e in good)
        linked_plan_context = expand_plan and windows != local_windows
        quotes = " ".join(e.quote for e in good)
        flags = {f for e in good for f in e.flags}
        reasons, contradicted = [], False

        claim_nums = _numbers(statement)
        win_nums = _numbers(windows)
        missing = sorted(n for n in claim_nums if n not in win_nums)
        if missing:
            contradicted = bool(win_nums)
            reasons.append(f"number(s) {', '.join(missing)} in the claim do not appear in the evidence")
        # a number that appears only as a previous value ("improved from 30 percent") cannot support a current claim
        prior = {n.lstrip("0") or "0" for n in re.findall(r"\b(?:from|previously|prior)\s+(\d+(?:\.\d+)?)", windows, re.I)}
        current = win_nums - prior
        stale = sorted(n for n in claim_nums if n in prior and n not in current)
        if stale and not HIST_WORDS.search(statement) and not re.search(r"\b(from|previous|earlier|february|before)\b", statement, re.I):
            contradicted = True
            reasons.append(f"number(s) {', '.join(stale)} appear in the evidence only as a previous value")
        # polarity: "not eligible" in the quote cannot support "eligible" in the claim, and the reverse
        evidence_negated = _cue_applies(statement, windows, POLARITY)
        claim_negated = _cue_applies(statement, statement, POLARITY)
        if evidence_negated and not claim_negated:
            reasons.append("the evidence negates this claim but the claim is affirmative")
        elif claim_negated and not evidence_negated:
            reasons.append("the claim is negated but its cited evidence does not establish that negation")
        if "family_history" in flags and subject != "family_member" and not FAMILY_WORDS.search(statement):
            reasons.append("the evidence describes a relative, not the patient")
        evidence_uncertain = _cue_applies(statement, windows, CUES["uncertain"])
        claim_uncertain = bool(UNCERTAIN_WORDS.search(statement))
        if evidence_uncertain and not claim_uncertain:
            reasons.append("the evidence is uncertain (rule out, possible) but the claim states it as confirmed")
        if subject == "patient" and not HIST_WORDS.search(statement) and _historical_in_scope(quotes, statement):
            reasons.append("the quoted evidence is historical but the claim reads as current")
        if "patient_authored" in flags and subject in ("patient", "unknown") and not re.search(r"\b(wrote|writes|message|asks|asked|requests|requested|portal)\b", statement, re.I):
            reasons.append("the quote is patient-authored text (a portal message), not provider documentation")
        if "policy_not_applicable" in flags:
            reasons.append("the cited policy was not in force on the encounter date")
        terms = _terms(statement)
        toks = set(re.findall(r"[a-z][a-z\-]{2,}", windows.lower()))
        if terms:
            term_source = toks
            terms_to_check = terms
            min_coverage = 0.5
            if linked_plan_context and query:
                # The numbered assessment item may establish which diagnosis a short plan action
                # belongs to. Require the remaining action/detail terms in the cited sentence itself,
                # so broader item context cannot validate a substituted drug or intervention.
                query_terms = {t for t in _terms(query) if t not in V1_QUERY_FILLER}
                terms_to_check = [t for t in terms if not any(_covered(t, {q}) for q in query_terms)]
                term_source = set(re.findall(r"[a-z][a-z\-]{2,}", local_windows.lower()))
                min_coverage = 0.6
            if terms_to_check:
                hit = sum(_covered(t, term_source) for t in terms_to_check)
                if hit / len(terms_to_check) < min_coverage:
                    reasons.append(f"most of the claim's key terms are not in the evidence ({hit}/{len(terms_to_check)})")
        for code in {c.upper() for c in ICD.findall(statement)}:
            if code not in verified_codes:
                reasons.append(f"code {code} is not confirmed by a lookup tool result")
        for h in HCC.findall(statement):
            if h not in {re.sub(r"\D", "", x) for x in verified_codes if x.startswith("HCC")}:
                reasons.append(f"HCC {h} is not confirmed by a lookup tool result")
        if contradicted:
            return "contradicted", reasons
        return ("not_established", reasons) if reasons else ("established", [])

    # ---- full draft
    @staticmethod
    def lookups(tool_calls: list[dict]) -> dict[str, dict]:
        found = {}
        for t in tool_calls:
            if t["name"] == "lookup_icd10" and t["status"] == "ok" and isinstance(t["result"], dict):
                r = t["result"]
                if r.get("found") and r.get("code"):
                    found[r["code"]] = r
                for cand in r.get("candidates", []) or []:
                    found.setdefault(cand["code"], {"code": cand["code"], "description": cand["description"], "mock_hcc": cand["mock_hcc"]})
        return found

    def verify(self, draft: LLMDraft, tool_calls: list[dict], query: str | None = None,
               prompt_version: str | None = None) -> dict:
        looked = self.lookups(tool_calls)
        verified_codes = set(looked) | {f"HCC{re.sub(r'[^0-9]', '', (r.get('mock_hcc') or '').split('-')[0])}" for r in looked.values() if r.get("mock_hcc")}

        claims = []
        for c in draft.claims:
            evs = [self.verify_evidence(e) for e in c.evidence]
            receipt = "verified" if any(e.verified for e in evs) else "failed"
            statement = c.statement
            if query:
                scoped_statement = _drop_unquoted_query_dates(
                    statement, query, " ".join(e.quote for e in evs), expand_query_dates=prompt_version == "v1")
                if scoped_statement != statement:
                    self.warnings.append("Removed a query-derived date from a claim because its cited quote did not establish that date.")
                    statement = scoped_statement
            status, reasons = self.support(statement, c.subject, evs, verified_codes,
                                           prompt_version=prompt_version, query=query)
            claims.append(VerifiedClaim(statement=statement, subject=c.subject, temporal=c.temporal, receipt_status=receipt,
                                        support_status=status, support_reasons=reasons,
                                        supported=receipt == "verified" and status == "established", evidence=evs))
        unsupported = [c.statement for c in claims if not c.supported]

        meat_rows = []
        for m in draft.meat:
            evs = [self.verify_evidence(e) for e in m.evidence]
            qualifying = [e for e in evs if e.verified and not (set(e.flags) & DISQUALIFYING_FOR_MEAT)]
            found = bool(m.found and qualifying)
            if m.found and not found:
                why = "no verified quote" if not any(e.verified for e in evs) else "the evidence is negated, a relative's, uncertain or from a policy not in force"
                self.warnings.append(f"MEAT '{m.element}' downgraded to not found: {why}.")
            meat_rows.append(MeatRow(element=m.element, found=found, evidence=evs))

        codes = []
        mentioned = {cm.code.strip().upper() for cm in draft.codes if cm.code.strip()}
        mentioned |= {x.upper() for x in ICD.findall(" ".join([draft.answer] + [c.statement for c in draft.claims]))}
        for code in sorted(mentioned):
            if code in looked:
                r = looked[code]
                codes.append(VerifiedCode(code=code, description=r.get("description", ""), hcc=r.get("mock_hcc"), tool_verified=True,
                                          note="Confirmed by mock lookup_icd10 (illustrative mapping, not an authoritative reference)."))
            else:
                codes.append(VerifiedCode(code=code, tool_verified=False, note="Not confirmed by the lookup tool; removed from the answer."))
                self.warnings.append(f"Code {code} was named without a confirming tool result; it was removed from the answer.")

        conflicts = []
        for cf in draft.conflicts:
            if isinstance(cf, str):
                conflicts.append(Conflict(attribute="unspecified", kind="unresolved", note=cf))
                continue
            vals = [v for v in cf.values if v.chunk_id in self.context]
            if len(vals) < len(cf.values):
                self.warnings.append(f"Conflict on '{cf.attribute}': value(s) citing chunks outside the context were dropped.")
            conflicts.append(cf.model_copy(update={"values": vals}))

        status = Status(draft.status)
        established = [c for c in claims if c.supported]
        if status == Status.CONFLICTING_EVIDENCE:
            real = [c for c in conflicts if c.kind in ("contradiction", "unresolved")]
            docs = {e.doc_id for c in established for e in c.evidence if e.verified}
            if not real and established:
                status = Status.SUPPORTED
                self.warnings.append("Values differ across encounters but were classified as change over time, not a contradiction.")
            elif len(docs) < 2:
                self.warnings.append("A conflict was reported but the verified evidence comes from fewer than two documents.")
        answering = status in (Status.SUPPORTED, Status.PARTIALLY_SUPPORTED, Status.CONFLICTING_EVIDENCE)
        if answering and not established:
            status = Status.INSUFFICIENT_EVIDENCE
            self.warnings.append("No claim passed both the receipt and support checks; no answer is asserted.")
        elif status == Status.SUPPORTED and unsupported:
            if prompt_version == "v1" and _has_v1_query_answer(established, query):
                self.warnings.append("Unsupported supplemental claim(s) were withheld; the query-aligned verified answer remains supported.")
            elif prompt_version == "v1":
                status = Status.INSUFFICIENT_EVIDENCE
                self.warnings.append("No verified claim establishes the requested conclusion; unsupported claims were withheld.")
            else:
                status = Status.PARTIALLY_SUPPORTED
        elif status == Status.INSUFFICIENT_EVIDENCE and prompt_version == "v1" and _has_v1_query_answer(established, query):
            status = Status.SUPPORTED
            self.warnings.append("The draft abstained, but verified query-aligned evidence establishes an answer.")

        # A documented denial is a supported fact, but it does not establish the
        # presence of the condition asked about (e.g. a denial cannot support coding).
        if query and _asks_if_condition_present(query) and status in ANSWERING:
            qterms = set(_terms(query))
            relevant = [c for c in established if any(_covered(t, set(_terms(c.statement))) for t in qterms)]
            positive = [c for c in relevant if not _cue_applies(c.statement, c.statement, POLARITY)]
            if relevant and not positive:
                status = Status.INSUFFICIENT_EVIDENCE
                self.warnings.append("The verified evidence records only a negative finding for the condition asked about; condition presence is not established.")

        # A claim can accurately state that a diagnosis is a rule-out while the
        # question asks whether it can be submitted. Keep that fact and its
        # citations, but do not let the model's draft status imply the diagnosis
        # meets the submission standard.
        if query and _asks_submission(query) and re.search(r"\bSYN-\d{3}\b", query, re.I) and status in ANSWERING:
            qterms = set(_terms(query))
            condition_claims = [c for c in established if c.subject in ("patient", "unknown")
                                and any(_covered(t, set(_terms(c.statement))) for t in qterms)]
            uncertain_claims = [c for c in condition_claims
                                if any("uncertain" in e.flags for e in c.evidence)]
            affirmative = [c for c in condition_claims if c not in uncertain_claims]
            if uncertain_claims and not affirmative:
                status = Status.INSUFFICIENT_EVIDENCE
                self.warnings.append("The patient-specific diagnosis evidence is uncertain and does not establish a submit-ready diagnosis.")

        return {"status": status, "answer": self.render(status, established, unsupported, conflicts), "claims": claims,
                "unsupported": unsupported, "meat": meat_rows, "codes": codes, "conflicts": conflicts}

    @staticmethod
    def render(status: Status, established: list[VerifiedClaim], unsupported: list[str], conflicts: list[Conflict]) -> str:
        def cite(c: VerifiedClaim) -> str:
            ids = list(dict.fromkeys(e.chunk_id for e in c.evidence if e.verified))
            text = c.statement.rstrip(". ")
            return f"{text} " + " ".join(f"[{i}]" for i in ids) + "."
        body = " ".join(cite(c) for c in established)
        if status in (Status.SUPPORTED, Status.PARTIALLY_SUPPORTED, Status.CONFLICTING_EVIDENCE):
            out = body
            for cf in conflicts:
                if cf.values:
                    vals = "; ".join(f"{v.value}{' (' + v.date + ')' if v.date else ''} [{v.chunk_id}]" for v in cf.values)
                    label = "Changed over time" if cf.kind == "change_over_time" else "Conflict"
                    out += f" {label}, {cf.attribute}: {vals}."
            if unsupported:
                out += f" {len(unsupported)} drafted statement(s) were withheld because their evidence did not pass verification."
            return out.strip()
        lead = ("This request is outside evidence review (for example treatment, dosing or general medical advice). "
                "Veracite only locates documentation evidence." if status == Status.OUT_OF_SCOPE
                else "The documents do not establish an answer to this question.")
        return f"{lead} Related evidence: {body}" if body else lead
