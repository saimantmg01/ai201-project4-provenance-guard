"""SQLite persistence: content records (mutable status) + append-only audit log.

Two tables:
  contents  — one row per submission; `status` is updated by appeals
  audit_log — append-only structured events (classification, appeal_filed);
              each row stores the full event as JSON
"""
import json
import sqlite3
import uuid
from datetime import datetime, timezone

import config


def _conn():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contents (
                content_id TEXT PRIMARY KEY,
                creator_id TEXT NOT NULL,
                text TEXT NOT NULL,
                attribution TEXT NOT NULL,
                confidence REAL NOT NULL,
                llm_score REAL,
                stylo_score REAL NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                appeal_reasoning TEXT,
                appealed_at TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                content_id TEXT NOT NULL,
                entry_json TEXT NOT NULL
            )""")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _append_audit(conn, event_type: str, content_id: str, entry: dict):
    entry = {"event_type": event_type, "timestamp": _now(), **entry}
    conn.execute(
        "INSERT INTO audit_log (timestamp, event_type, content_id, entry_json) VALUES (?,?,?,?)",
        (entry["timestamp"], event_type, content_id, json.dumps(entry)),
    )


def record_classification(creator_id: str, text: str, result: dict) -> str:
    """Persist a new classification; returns the generated content_id."""
    content_id = str(uuid.uuid4())
    with _conn() as conn:
        conn.execute(
            """INSERT INTO contents
               (content_id, creator_id, text, attribution, confidence,
                llm_score, stylo_score, status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (content_id, creator_id, text, result["attribution"],
             result["confidence"], result["llm_score"], result["stylo_score"],
             "classified", _now()),
        )
        _append_audit(conn, "classification", content_id, {
            "content_id": content_id,
            "creator_id": creator_id,
            "attribution": result["attribution"],
            "confidence": result["confidence"],
            "llm_score": result["llm_score"],
            "llm_rationale": result.get("llm_rationale"),
            "stylo_score": result["stylo_score"],
            "stylo_metrics": result.get("stylo_metrics"),
            "scoring_notes": result.get("notes", []),
            "label": result["label"],
            "status": "classified",
        })
    return content_id


def get_content(content_id: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM contents WHERE content_id = ?", (content_id,)
        ).fetchone()
    return dict(row) if row else None


def file_appeal(content_id: str, creator_reasoning: str) -> dict:
    """Set status to under_review and log the appeal beside the original decision."""
    original = get_content(content_id)
    if original is None:
        raise KeyError(content_id)
    if original["status"] == "under_review":
        raise ValueError("already under review")

    with _conn() as conn:
        conn.execute(
            "UPDATE contents SET status='under_review', appeal_reasoning=?, appealed_at=? "
            "WHERE content_id=?",
            (creator_reasoning, _now(), content_id),
        )
        _append_audit(conn, "appeal_filed", content_id, {
            "content_id": content_id,
            "creator_id": original["creator_id"],
            "appeal_reasoning": creator_reasoning,
            "status": "under_review",
            "original_decision": {
                "attribution": original["attribution"],
                "confidence": original["confidence"],
                "llm_score": original["llm_score"],
                "stylo_score": original["stylo_score"],
                "classified_at": original["created_at"],
            },
        })
    return get_content(content_id)


def get_log(limit: int = 20) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT entry_json FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [json.loads(r["entry_json"]) for r in rows]
