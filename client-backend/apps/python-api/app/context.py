from contextvars import ContextVar


correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
demo_run_id_var: ContextVar[str | None] = ContextVar("demo_run_id", default=None)
