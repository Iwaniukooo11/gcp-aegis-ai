"""Deterministic incident context helpers for Query Processor Slack replies."""

from datetime import datetime, timezone
import unicodedata
from zoneinfo import ZoneInfo

WARSAW_TZ = ZoneInfo("Europe/Warsaw")


def _normalize_question_text(question: str) -> str:
    """Lowercase and strip accents so simple intent checks work for Polish text."""
    question = question.translate(str.maketrans({"ł": "l", "Ł": "L"}))
    normalized = unicodedata.normalize("NFKD", question)
    return normalized.encode("ascii", "ignore").decode("ascii").lower()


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
    intents = classify_question_intents(question)
    if intents["is_off_topic"]:
        return "off_topic"
    if intents["wants_metrics"]:
        return "metrics"
    if intents["wants_fix"]:
        return "fix"
    if intents["wants_cause"]:
        return "general"
    if intents["wants_time"]:
        return "time"
    if intents["wants_context"]:
        return "context"
    return "general"


def classify_question_intents(question: str) -> dict:
    """Return all user intents present in a Slack question."""
    q = _normalize_question_text(question)
    wants_metrics = any(
        term in q
        for term in (
            "cpu",
            "memory",
            "mem",
            "metric",
            "metrics",
            "resource",
            "resources",
            "restart",
            "utilization",
            "ram",
            "pamiec",
            "metryk",
            "zasob",
        )
    )
    wants_time = any(
        term in q
        for term in (
            "what time",
            "exact time",
            "timestamp",
            "when did",
            "when was",
            "kiedy",
            "czas",
            "godzin",
        )
    ) or ("when" in q and any(term in q for term in ("happen", "occur", "start", "incident")))
    wants_context = any(
        term in q
        for term in (
            "context",
            "details",
            "what do you know",
            "which pod",
            "correlation",
            "kontekst",
            "szczegol",
            "ktory pod",
            "korelac",
        )
    )
    wants_fix = any(
        term in q
        for term in (
            "how to fix",
            "fix this",
            "what should i do",
            "what to do",
            "recommend",
            "next action",
            "next step",
            "mitigate",
            "resolve",
            "remediate",
            "recover",
            "repair",
            "what should i check",
            "rollback",
            "roll back",
            "jak naprawic",
            "co zrobic",
            "napraw",
            "wycofac",
            "zrestartowac",
            "skalowac",
        )
    )
    wants_cause = any(
        term in q
        for term in (
            "why",
            "cause",
            "root cause",
            "what happened",
            "what is wrong",
            "happening",
            "explain",
            "analysis",
            "dlaczego",
            "czemu",
            "przyczyn",
            "co sie stalo",
            "awaria",
            "blad",
        )
    )
    is_off_topic = _is_clearly_off_topic(q)
    if is_off_topic:
        wants_metrics = False
        wants_time = False
        wants_context = False
        wants_fix = False
        wants_cause = False
    if not any((wants_metrics, wants_time, wants_context, wants_fix, wants_cause)):
        wants_cause = not is_off_topic
    return {
        "wants_metrics": wants_metrics,
        "wants_time": wants_time,
        "wants_context": wants_context,
        "wants_fix": wants_fix,
        "wants_cause": wants_cause,
        "is_off_topic": is_off_topic,
    }


def _is_clearly_off_topic(normalized_question: str) -> bool:
    """Return true only for obvious non-incident prompts.

    Unknown operational questions should continue through the incident-analysis
    path. This guard is intentionally narrow to avoid hiding real SRE questions.
    """
    off_topic_markers = (
        "ekstraklas",
        "kto wygra",
        "wygra sezon",
        "who will win",
        "nastepny sezon",
        "nadchodzacy sezon",
        "next season",
        "wielblad",
        "camel",
        "camels",
    )
    return any(marker in normalized_question for marker in off_topic_markers)


def intent_labels(intents: dict) -> list[str]:
    """Return stable labels for audit events."""
    labels = []
    for label, enabled in (
        ("off_topic", intents.get("is_off_topic")),
        ("time", intents.get("wants_time")),
        ("metrics", intents.get("wants_metrics")),
        ("context", intents.get("wants_context")),
        ("cause", intents.get("wants_cause")),
        ("fix", intents.get("wants_fix")),
    ):
        if enabled:
            labels.append(label)
    return labels or ["general"]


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


def format_off_topic_answer(context: dict) -> str:
    """Keep unrelated Slack prompts inside the incident-assistant boundary."""
    return "\n".join(
        [
            format_context_block(context),
            "",
            "I can answer questions about this incident only: impact, root cause, metrics, timestamp, and next actions.",
            "Please ask an incident-related follow-up, for example: `what was resource usage and how do we fix this?`",
        ]
    )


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


def format_next_actions(context: dict) -> str:
    """Return deterministic remediation steps for known incident scenarios."""
    scenario = context.get("scenario") or ""
    upstream = context.get("upstream_service") or "upstream service"
    service = context.get("service_name") or "service"
    path = context.get("path") or "the failing endpoint"

    if scenario == "PYTHON_DOWNSTREAM_TIMEOUT":
        actions = [
            f"Check `{upstream}` logs around the incident time for slow pricing requests.",
            f"Check `{upstream}` pod readiness, health, and recent rollout or config changes.",
            f"Verify `{service}` can reach `{upstream}` through the Kubernetes service.",
            f"If latency started after a rollout, roll back the recent `{upstream}` pricing change.",
            f"Re-run `{path}` and confirm no new timeout incident appears.",
        ]
    elif scenario in ("PYTHON_DOWNSTREAM_5XX", "JAVA_PRICING_5XX"):
        actions = [
            f"Check `{upstream if upstream != 'upstream service' else service}` logs for HTTP 5xx errors.",
            "Check recent deployment, config, and dependency-health changes.",
            "Restore or roll back the failing pricing dependency.",
            f"Re-run `{path}` and verify checkout succeeds.",
        ]
    elif scenario == "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION":
        actions = [
            f"Compare the `{upstream}` pricing response with the schema expected by `{service}`.",
            f"Check recent `{upstream}` schema or serialization changes.",
            f"Roll back the incompatible `{upstream}` response or update `{service}` parsing logic.",
            "Add or run a contract test for subtotal, tax, currency, and total fields.",
        ]
    elif scenario == "PYTHON_CHECKOUT_CALCULATION_BUG":
        actions = [
            f"Inspect `{service}` checkout calculation and discount logic.",
            "Check recent code, feature-flag, or configuration changes affecting totals.",
            "Roll back the calculation change or patch the invalid-total handling.",
            f"Re-run `{path}` and verify the response is HTTP 200.",
        ]
    elif context.get("upstream_service"):
        actions = [
            f"Check `{upstream}` health, logs, and recent rollout or config changes.",
            f"Verify connectivity from `{service}` to `{upstream}`.",
            f"Re-run `{path}` and confirm the incident stops reproducing.",
        ]
    else:
        actions = [
            f"Check `{service}` logs around the incident time.",
            "Check recent rollout and configuration changes.",
            "Verify pod health and Cloud Monitoring metrics.",
            f"Re-run `{path}` and confirm recovery.",
        ]

    lines = ["*Next actions:*"]
    lines.extend(f"{index}. {action}" for index, action in enumerate(actions, start=1))
    return "\n".join(lines)
