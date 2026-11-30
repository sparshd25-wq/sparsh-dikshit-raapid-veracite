"""Durable local storage for explicit human review decisions."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


class ReviewStore:
    """SQLite-backed store. A fresh connection per operation supports app restarts and worker threads."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def initialize(self) -> None:
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS review_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    patient_id TEXT,
                    document_refs TEXT NOT NULL DEFAULT '[]',
                    query TEXT NOT NULL DEFAULT '',
                    answer TEXT NOT NULL DEFAULT '',
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    status TEXT,
                    evidence_sources TEXT NOT NULL DEFAULT '[]',
                    model TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_review_decisions_ts ON review_decisions(ts DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_review_decisions_decision ON review_decisions(decision)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_review_decisions_patient ON review_decisions(patient_id)")

    def insert(self, record: dict[str, Any]) -> dict[str, Any]:
        self.initialize()
        with self._connect() as conn:
            cursor = conn.execute("""
                INSERT INTO review_decisions
                    (ts, request_id, patient_id, document_refs, query, answer, decision, reason, status, evidence_sources, model)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                record["ts"], record["request_id"], record.get("patient_id"),
                json.dumps(record.get("document_refs", [])), record.get("query", ""), record.get("answer", ""),
                record["decision"], record.get("reason", ""), record.get("status"),
                json.dumps(record.get("evidence_sources", [])), record.get("model", ""),
            ))
            record["id"] = cursor.lastrowid
        return record

    def list(self, *, limit: int = 200, offset: int = 0, q: str = "", decision: str = "", patient_id: str = "") -> list[dict[str, Any]]:
        self.initialize()
        clauses: list[str] = []
        params: list[Any] = []
        if decision:
            clauses.append("decision = ?")
            params.append(decision)
        if patient_id:
            clauses.append("patient_id = ?")
            params.append(patient_id)
        if q:
            clauses.append("(request_id LIKE ? OR query LIKE ? OR patient_id LIKE ? OR document_refs LIKE ? OR evidence_sources LIKE ? OR answer LIKE ? OR reason LIKE ? OR model LIKE ?)")
            term = f"%{q}%"
            params.extend([term] * 8)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([limit, offset])
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM review_decisions {where} ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?", params
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["document_refs"] = json.loads(item.pop("document_refs"))
            item["evidence_sources"] = json.loads(item.pop("evidence_sources"))
            item["reviewer"] = "demo-reviewer"
            out.append(item)
        return out
