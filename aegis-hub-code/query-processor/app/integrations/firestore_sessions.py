"""Firestore session read/update for Query Processor.

Query Processor reads and appends to sessions created by Incident Analyzer.
It never creates sessions — that is Incident Analyzer's responsibility.
"""
from datetime import datetime, timedelta, timezone

from google.cloud import firestore

from app.config import get_settings

_client: firestore.Client | None = None


def _get_client() -> firestore.Client:
    global _client
    if _client is None:
        s = get_settings()
        _client = firestore.Client(
            project=s.gcp_project,
            database=s.firestore_database,
        )
    return _client


def get_session(incident_id: str) -> dict | None:
    """Return the session document for incident_id, or None if not found."""
    db = _get_client()
    doc = db.collection("sessions").document(incident_id).get()
    return doc.to_dict() if doc.exists else None


def stamp_messages(new_messages: list[dict], created_at: str) -> list[dict]:
    """Return messages with a per-append timestamp for Firestore history."""
    return [{**message, "created_at": created_at} for message in new_messages]


def append_messages(incident_id: str, new_messages: list[dict]) -> None:
    """Append new messages to the session and extend the TTL.

    new_messages should be dicts like {"role": "user"|"model", "content": "..."}.
    Firestore ArrayUnion deduplicates identical map values, so each appended
    message receives created_at to preserve repeated questions/replies.
    """
    db = _get_client()
    s = get_settings()
    now = datetime.now(tz=timezone.utc)
    now_iso = now.isoformat()
    ttl = now + timedelta(hours=s.session_ttl_hours)

    doc_ref = db.collection("sessions").document(incident_id)
    doc_ref.update(
        {
            "messages": firestore.ArrayUnion(stamp_messages(new_messages, now_iso)),
            "updated_at": now_iso,
            "ttl": ttl,
        }
    )
