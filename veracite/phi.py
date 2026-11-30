"""PHI/PII hygiene for logs. The prototype uses synthetic data only, but the audit logging path is written as if it
were not: queries are redacted before they are written, and answers are never written to the append-only audit log.
Explicit reviewer-decision records may retain a bounded, pattern-redacted response for traceability.
Pattern-based redaction is a safety net, not de-identification; see docs/SAFETY.md for the production plan."""
from __future__ import annotations

import hashlib
import re

_PATTERNS = [
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("PHONE", re.compile(r"\b(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]?\d{3}[-. ]?\d{4}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")),
    ("DATE", re.compile(r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")),
    ("MRN", re.compile(r"\b(?:MRN|mrn|Medical record(?: number)?)[:#\s]*[A-Z0-9-]{4,}\b")),
    ("MBI", re.compile(r"\b[1-9][A-Z][A-Z0-9]\d[A-Z][A-Z0-9]\d[A-Z]{2}\d{2}\b")),   # Medicare Beneficiary Identifier shape
]


def redact(text: str) -> str:
    for label, rx in _PATTERNS:
        text = rx.sub(f"[{label}]", text)
    return text


def fingerprint(text: str) -> str:
    """Stable hash so identical queries can be correlated in logs without storing their text."""
    return hashlib.sha256(text.encode()).hexdigest()[:12]
