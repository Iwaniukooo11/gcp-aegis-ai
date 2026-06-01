"""Deterministic incident context helpers for Query Processor Slack replies."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

WARSAW_TZ = ZoneInfo("Europe/Warsaw")


def _parse_timestamp(raw: object) -> datetime | None:
    if isinstance(raw, datetime):
        ts = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _fmt_dt(ts: datetime | None) -> tuple[str, str]:
    if ts is None:
        return "unknown", "unknown"
    utc_text = ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    warsaw_text = ts.astimezone(WARSAW_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")
    return utc_text, warsaw_text


def build_incident_context(session: dict) -> dict:
    """Build deterministic incident context from Firestore session fields."""
    happened_at = _parse_timestamp(session.get("log_timestamp") or session.get("created_at"))
    created_at = _parse_timestamp(session.get("created_at"))
    happened_utc, happened_warsaw = _fmt_dt(happened_at)
    created_utc, created_warsaw = _fmt_dt(created_at)
    return {
        "incident_id": session.get("incident_id", ""),
        "client_project_id": session.get("client_project_id", ""),
        "service_name": session.get("service_name", ""),
        "scenario": session.get("scenario", ""),
        "incident_scope": session.get("incident_scope", ""),
        "severity": session.get("severity", ""),
        "error_type": session.get("error_type", ""),
        "short_message": session.get("short_message", ""),
        "upstream_service": session.get("upstream_service", ""),
        "http_method": session.get("http_method", ""),
        "path": session.get("path", ""),
        "status_code": session.get("status_code"),
        "correlation_id": session.get("correlation_id", ""),
        "demo_run_id": session.get("demo_run_id", ""),
        "cluster_name": session.get("cluster_name", ""),
        "namespace": session.get("namespace", ""),
        "pod_name": session.get("pod_name", ""),
        "happened_at_utc": happened_utc,
        "happened_at_warsaw": happened_warsaw,
        "session_created_at_utc": created_utc,
        "session_created_at_warsaw": created_warsaw,
    }


def classify_question_intent(question: str) -> str:
    """Classify question intent before invoking Gemini."""
    q = question.lower()
    if any(term in q for term in ("cpu", "memory", "mem", "metric", "resource", "restart", "utilization")):
        return "metrics"
    if any(term in q for term in ("what time", "exact time", "timestamp", "when did", "when was")):
        return "time"
    if "when" in q and any(term in q for term in ("happen", "occur", "start", "incident")):
        return "time"
    if any(term in q for term in ("context", "details", "what do you know", "which pod", "correlation")):
        return "context"
    return "general"


def format_context_block(context: dict) -> str:
    """Format a concise Slack context block."""
    path = context.get("path") or "unknown path"
    method = context.get("http_method") or "?"
    status_code = context.get("status_code")
    status = f" -> HTTP {status_code}" if status_code is not None else ""
    upstream = context.get("upstream_service") or "none"
    pod = context.get("pod_name") or "unknown pod"
    namespace = context.get("namespace") or "unknown namespace"
    cluster = context.get("cluster_name") or "unknown cluster"
    return "\n".join(
        [
            f"*Incident:* `{context.get('incident_id')}` | *Service:* `{context.get('service_name') or 'unknown'}` | *Scenario:* `{context.get('scenario') or 'unknown'}`",
            f"*Time:* {context.get('happened_at_utc')} / {context.get('happened_at_warsaw')}",
            f"*Request:* `{method} {path}`{status} | *Upstream:* `{upstream}`",
            f"*Pod:* `{pod}` in `{namespace}` / `{cluster}` | *Correlation:* `{context.get('correlation_id') or 'unknown'}`",
        ]
    )


def format_time_answer(context: dict) -> str:
    """Format a direct answer for timestamp questions."""
    return "\n".join(
        [
            format_context_block(context),
            "",
            f"The incident happened at *{context.get('happened_at_utc')}* (*{context.get('happened_at_warsaw')}*).",
        ]
    )


def format_context_answer(context: dict) -> str:
    """Format a direct answer for incident context questions."""
    lines = [format_context_block(context)]
    if context.get("short_message"):
        lines.append(f"*Signal:* {context['short_message']}")
    if context.get("error_type"):
        lines.append(f"*Error type:* `{context['error_type']}`")
    return "\n".join(lines)


def format_degraded_monitoring_answer(context: dict, reason: str) -> str:
    """Format a deterministic answer when Monitoring cannot provide metrics."""
    lines = [
        format_context_block(context),
        "",
        f"*Metrics:* {reason}",
    ]
    if context.get("short_message"):
        lines.extend(["", f"*Likely cause from incident context:* {context['short_message']}"])
    if context.get("scenario") == "PYTHON_CHECKOUT_CALCULATION_BUG":
        lines.append("*Next action:* inspect `python-api` checkout calculation and discount logic.")
    elif context.get("scenario") == "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION":
        lines.append("*Next action:* inspect the `java-api` pricing response contract and recent schema changes.")
    elif context.get("upstream_service"):
        lines.append(f"*Next action:* inspect `{context['upstream_service']}` health, logs, and recent changes.")
    return "\n".join(lines)
