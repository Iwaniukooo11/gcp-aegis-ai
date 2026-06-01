"""Query Processor incident routes.

GET  /v1/incidents/latest           — recent incidents from BigQuery (no Vertex)
POST /v1/incidents/{incident_id}/query  — Firestore-backed 3x Gemini pipeline
"""
import logging
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.integrations import (
    bigquery_incidents,
    firestore_sessions,
    incident_context,
    metric_plan,
    monitoring,
    vertex,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1")


class QueryRequest(BaseModel):
    text: str


def _append_query_event(
    event_type: str,
    incident_id: str,
    session: dict,
    details: dict | None = None,
) -> None:
    try:
        row = bigquery_incidents.build_incident_event(
            incident_id=incident_id,
            event_type=event_type,
            session=session,
            details=details,
        )
        bigquery_incidents.insert_event(row)
    except Exception as exc:
        logger.warning("BigQuery query event %s failed for %s: %s", event_type, incident_id, exc)


def _metric_failure_reason(client_project_id: str, metric_results: dict, failed_metrics: list[str]) -> str:
    payload = str(metric_results)
    if "403" in payload or "Permission denied" in payload:
        return (
            f"Cloud Monitoring access to `{client_project_id}` is unavailable. "
            "Restore/apply the client-agent Terraform IAM before metric analysis."
        )
    if failed_metrics:
        return f"No usable Cloud Monitoring points were returned for: `{', '.join(failed_metrics)}`."
    return "No Cloud Monitoring metrics were requested for this question."


def _fallback_root_cause_candidates(context: dict) -> list[str]:
    scenario = context.get("scenario") or ""
    upstream = context.get("upstream_service") or "upstream dependency"
    service = context.get("service_name") or "service"
    short_message = context.get("short_message") or "Incident context indicates the reported failure."
    if scenario == "PYTHON_DOWNSTREAM_TIMEOUT":
        return [
            f"`{upstream}` latency or unavailability caused `{service}` to exceed its checkout timeout.",
            f"The timeout configured in `{service}` for `{upstream}` may be too aggressive for current latency.",
            f"Connectivity between `{service}` and `{upstream}` may be degraded.",
        ]
    if scenario in ("PYTHON_DOWNSTREAM_5XX", "JAVA_PRICING_5XX"):
        return [
            f"`{upstream if upstream != 'upstream dependency' else service}` returned HTTP 5xx errors.",
            "Recent dependency rollout, configuration, or health changes may have introduced the failure.",
        ]
    if scenario == "PYTHON_DOWNSTREAM_CONTRACT_REGRESSION":
        return [
            f"`{upstream}` returned a response that `{service}` could not parse or validate.",
            "Recent schema or serialization changes are the most likely source.",
        ]
    if scenario == "PYTHON_CHECKOUT_CALCULATION_BUG":
        return [
            f"`{service}` checkout calculation or discount logic produced an invalid total.",
            "Recent application logic or configuration changes are the most likely source.",
        ]
    return [short_message]


def _format_analysis_fallback_answer(
    context: dict,
    metric_facts: str | None,
    resource_interpretation: str | None,
    *,
    include_next_actions: bool,
) -> str:
    lines = [incident_context.format_context_block(context)]
    if metric_facts:
        lines.extend(["", metric_facts])
    lines.extend(["", "*Root cause candidates:*"])
    lines.extend(f"* {candidate}" for candidate in _fallback_root_cause_candidates(context))
    if resource_interpretation:
        lines.extend(["", resource_interpretation])
    if include_next_actions:
        lines.extend(["", incident_context.format_next_actions(context)])
    return "\n".join(lines)


def _finish_answer(
    incident_id: str,
    session: dict,
    slack_text: str,
    start_ms: int,
    *,
    metrics_fetched: bool,
    details: dict | None = None,
    context: dict | None = None,
) -> dict:
    firestore_sessions.append_messages(incident_id, [{"role": "model", "content": slack_text}])
    elapsed_ms = int(time.time() * 1000) - start_ms
    event_details = {"processing_ms": elapsed_ms, "metrics_fetched": metrics_fetched}
    if details:
        event_details.update(details)
    _append_query_event("USER_QUERY_ANSWERED", incident_id, session, event_details)
    return {
        "incident_id": incident_id,
        "slack_text": slack_text,
        "timestamp": datetime.now(tz=timezone.utc).isoformat(),
        "session_updated": True,
        "metrics_fetched": metrics_fetched,
        "processing_ms": elapsed_ms,
        "incident_context": context or {},
    }


@router.get("/incidents/latest")
async def get_latest_incidents(limit: int = 10) -> dict:
    """Return the most recent successfully processed incidents from BigQuery."""
    if limit < 1 or limit > 50:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 50")
    try:
        rows = bigquery_incidents.get_latest_incidents(limit=limit)
    except Exception as exc:
        logger.error("BigQuery latest incidents query failed: %s", exc)
        raise HTTPException(status_code=500, detail="bigquery_query_failed") from exc

    now = datetime.now(tz=timezone.utc)

    def minutes_ago(created_at: object) -> int | None:
        if created_at is None:
            return None
        if isinstance(created_at, str):
            try:
                ts = datetime.fromisoformat(created_at)
            except ValueError:
                return None
        else:
            ts = created_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return max(0, int((now - ts).total_seconds() / 60))

    incidents = [
        {
            "incident_id": r["incident_id"],
            "service_name": r.get("service_name"),
            "client_project_id": r.get("client_project_id"),
            "severity": r.get("severity"),
            "scenario": r.get("scenario"),
            "incident_scope": r.get("incident_scope"),
            "error_type": r.get("error_type"),
            "short_message": r.get("short_message"),
            "ai_summary": r.get("ai_summary"),
            "upstream_service": r.get("upstream_service"),
            "path": r.get("path"),
            "status_code": r.get("status_code"),
            "demo_run_id": r.get("demo_run_id"),
            "created_at": str(r.get("created_at")),
            "minutes_ago": minutes_ago(r.get("created_at")),
        }
        for r in rows
    ]
    return {"limit": limit, "count": len(incidents), "incidents": incidents}


@router.post("/incidents/{incident_id}/query")
async def query_incident(incident_id: str, body: QueryRequest) -> dict:
    """Answer an operator question about an incident.

    Steps:
      1. Load Firestore session (404 if missing)
      2. Append user turn to messages
      3. Answer timestamp/context questions from deterministic session data
      4. For metric/general questions, plan and execute Cloud Monitoring queries
      5. Run Gemini only after deterministic incident context and metric facts exist
      6. Append model turn and interaction event
    """
    start_ms = int(time.time() * 1000)

    session = firestore_sessions.get_session(incident_id)
    if session is None:
        raise HTTPException(
            status_code=404,
            detail={"error_code": "SESSION_NOT_FOUND", "incident_id": incident_id},
        )

    user_message = {"role": "user", "content": body.text}
    firestore_sessions.append_messages(incident_id, [user_message])

    messages_with_user = list(session.get("messages", [])) + [user_message]
    context = incident_context.build_incident_context(session)
    intents = incident_context.classify_question_intents(body.text)
    intent = incident_context.classify_question_intent(body.text)
    intent_labels = incident_context.intent_labels(intents)
    _append_query_event(
        "USER_QUERY_RECEIVED",
        incident_id,
        session,
        {
            "question_length": len(body.text),
            "question_intent": intent,
            "question_intents": intent_labels,
        },
    )

    if intents["is_off_topic"]:
        slack_text = incident_context.format_off_topic_answer(context)
        return _finish_answer(
            incident_id,
            session,
            slack_text,
            start_ms,
            metrics_fetched=False,
            details={"question_intent": intent, "deterministic_intent": "off_topic"},
            context=context,
        )

    if intents["wants_time"] and not any(
        (intents["wants_metrics"], intents["wants_context"], intents["wants_cause"], intents["wants_fix"])
    ):
        slack_text = incident_context.format_time_answer(context)
        return _finish_answer(
            incident_id,
            session,
            slack_text,
            start_ms,
            metrics_fetched=False,
            details={"question_intent": intent, "deterministic_intent": "time"},
            context=context,
        )

    if intents["wants_context"] and not any(
        (intents["wants_metrics"], intents["wants_time"], intents["wants_cause"], intents["wants_fix"])
    ):
        slack_text = incident_context.format_context_answer(context)
        return _finish_answer(
            incident_id,
            session,
            slack_text,
            start_ms,
            metrics_fetched=False,
            details={"question_intent": intent, "deterministic_intent": "context"},
            context=context,
        )

    try:
        planned = vertex.plan_metrics(session, messages_with_user, body.text)
        metric_plan_body = metric_plan.supplement_metric_plan_for_question(
            planned, body.text, session
        )
    except Exception as exc:
        logger.error("Gemini metric plan failed for %s: %s", incident_id, exc)
        _append_query_event(
            "USER_QUERY_FAILED",
            incident_id,
            session,
            {"stage": "metric_plan", "error": type(exc).__name__},
        )
        raise HTTPException(status_code=500, detail="gemini_metric_plan_failed") from exc

    metric_results: dict = {}
    metrics_fetched = False
    client_project_id = session.get("client_project_id", "")
    anchor_time = metric_plan.parse_session_anchor(session)
    if metric_plan_body.get("metrics") and client_project_id:
        try:
            metric_results = monitoring.execute_plan(
                client_project_id,
                metric_plan_body,
                anchor_time=anchor_time,
            )
            metrics_fetched = True
        except Exception as exc:
            logger.warning("Monitoring query failed for %s: %s", incident_id, exc)
            metric_results = {
                metric.get("type") or "unknown_metric": {"error": str(exc)}
                for metric in metric_plan_body.get("metrics", [])
            }

    metric_summary = metric_plan.summarize_metric_results(metric_results, anchor_time=anchor_time)
    metrics_fetched = metric_plan.has_successful_metric(metric_summary)
    failed_metrics = metric_plan.failed_metric_types(metric_summary)
    metric_facts = metric_plan.format_metric_facts_line(body.text, metric_summary)
    resource_interpretation = metric_plan.format_resource_interpretation(metric_summary)

    if metric_plan_body.get("metrics") and not metrics_fetched:
        reason = _metric_failure_reason(client_project_id, metric_results, failed_metrics)
        slack_text = incident_context.format_degraded_monitoring_answer(context, reason)
        if intents["wants_fix"]:
            next_actions = incident_context.format_next_actions(context)
            if next_actions not in slack_text:
                slack_text = f"{slack_text}\n\n{next_actions}"
        return _finish_answer(
            incident_id,
            session,
            slack_text,
            start_ms,
            metrics_fetched=False,
            details={
                "question_intent": intent,
                "monitoring_degraded": True,
                "failed_metrics": failed_metrics,
                "metric_count": len(metric_plan_body.get("metrics", [])),
            },
            context=context,
        )

    try:
        analysis = vertex.analyze_metrics(
            session, messages_with_user, metric_plan_body, metric_results
        )
        analysis = metric_plan.remove_unsupported_resource_pressure_candidates(
            analysis, metric_summary
        )
    except Exception as exc:
        logger.error("Gemini analysis failed for %s: %s", incident_id, exc)
        slack_text = _format_analysis_fallback_answer(
            context,
            metric_facts,
            resource_interpretation,
            include_next_actions=intents["wants_fix"],
        )
        return _finish_answer(
            incident_id,
            session,
            slack_text,
            start_ms,
            metrics_fetched=metrics_fetched,
            details={
                "question_intent": intent,
                "analysis_fallback": True,
                "error": type(exc).__name__,
                "failed_metrics": failed_metrics,
                "metric_count": len(metric_plan_body.get("metrics", [])),
            },
            context=context,
        )

    try:
        slack_body = vertex.format_slack_response(
            incident_id, body.text, analysis, metric_summary, metric_facts
        )
        if metric_facts and metric_facts not in slack_body:
            slack_body = f"{metric_facts}\n\n{slack_body}"
        additions = []
        if resource_interpretation and resource_interpretation not in slack_body:
            additions.append(resource_interpretation)
        if intents["wants_fix"]:
            additions.append(incident_context.format_next_actions(context))
        if additions:
            slack_body = f"{slack_body}\n\n" + "\n\n".join(additions)
        slack_text = f"{incident_context.format_context_block(context)}\n\n{slack_body}"
    except Exception as exc:
        logger.error("Gemini Slack format failed for %s: %s", incident_id, exc)
        slack_text = _format_analysis_fallback_answer(
            context,
            metric_facts,
            resource_interpretation,
            include_next_actions=intents["wants_fix"],
        )
        return _finish_answer(
            incident_id,
            session,
            slack_text,
            start_ms,
            metrics_fetched=metrics_fetched,
            details={
                "question_intent": intent,
                "format_fallback": True,
                "error": type(exc).__name__,
                "failed_metrics": failed_metrics,
                "metric_count": len(metric_plan_body.get("metrics", [])),
            },
            context=context,
        )

    return _finish_answer(
        incident_id,
        session,
        slack_text,
        start_ms,
        metrics_fetched=metrics_fetched,
        details={
            "question_intent": intent,
            "failed_metrics": failed_metrics,
            "metric_count": len(metric_plan_body.get("metrics", [])),
        },
        context=context,
    )
