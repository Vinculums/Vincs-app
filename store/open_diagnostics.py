from contextvars import ContextVar

emit_open_failure = ContextVar("emit_store_open_failure", default=True)
