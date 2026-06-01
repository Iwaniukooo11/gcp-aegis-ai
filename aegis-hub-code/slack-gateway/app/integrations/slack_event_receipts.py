"""Firestore-backed Slack Events API idempotency receipts."""

import hashlib
from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

from app.config import get_settings

_client: firestore.Client | None = None


def _get_client() -> firestore.Client:
    global _client
    if _client is None:
        s = get_settings()
        _client = firestore.Client(project=s.gcp_project, database=s.firestore_database)
    return _client


def build_question_hash(question: str) -> str:
    """Return a stable hash for logging without storing duplicate raw text."""
    normalized = " ".join(question.split()).strip().lower()
    return hashlib.sha256(normalized.encode()).hexdigest()


def build_fallback_event_key(
    *,
    channel: str,
    thread_ts: str | None,
    event_ts: str | None,
    user: str,
    text: str,
) -> str:
    """Build a deterministic key for malformed events without Slack event_id."""
    raw = f"{channel}:{thread_ts or ''}:{event_ts or ''}:{user}:{text}"
    return "fallback-" + hashlib.sha256(raw.encode()).hexdigest()


def claim_event(event_key: str, metadata: dict) -> bool:
    """Create an event receipt and return True when this request claimed it."""
    db = _get_client()
    s = get_settings()
    now = datetime.now(tz=timezone.utc)
    ttl = now + timedelta(hours=s.slack_event_receipt_ttl_hours)
    try:
        db.collection("slack_event_receipts").document(event_key).create(
            {
                "event_key": event_key,
                "status": "processing",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "ttl": ttl,
                **metadata,
            }
        )
        return True
    except AlreadyExists:
        return False


def update_event(event_key: str, updates: dict) -> None:
    """Update an existing Slack event receipt."""
    db = _get_client()
    db.collection("slack_event_receipts").document(event_key).update(
        {**updates, "updated_at": datetime.now(tz=timezone.utc).isoformat()}
    )
