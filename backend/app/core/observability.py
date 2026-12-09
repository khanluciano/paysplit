"""Structured JSON logging, request ids and optional Sentry. Never logs bodies, headers or query strings (PII/secrets)."""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextvars import ContextVar

from fastapi import FastAPI, Request

from app.core.config import get_settings

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        for key in ("method", "path", "status", "duration_ms"):
            if hasattr(record, key):
                data[key] = getattr(record, key)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def configure_logging() -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return  # already configured (reload / tests)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    root.setLevel(get_settings().log_level.upper())


def init_sentry() -> bool:
    dsn = get_settings().sentry_dsn.strip()
    if not dsn:
        return False
    try:
        import sentry_sdk
    except ImportError:  # optional dependency: the app must run without it
        logging.getLogger(__name__).warning("SENTRY_DSN is set but sentry-sdk is not installed")
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=get_settings().app_env,
        send_default_pii=False,
        traces_sample_rate=get_settings().sentry_traces_sample_rate,
        max_request_body_size="never",  # request bodies carry passwords, codes and account numbers
        before_send=scrub_event,
    )
    return True


_SENSITIVE = {"authorization", "cookie", "x-paystack-signature", "x-signature-v2", "set-cookie", "api-key"}


def scrub_event(event: dict, hint: dict | None = None) -> dict | None:
    """Last line of defence before an error report leaves the building: no headers that carry secrets, no bodies, no query strings."""
    request = event.get("request") or {}
    request.pop("data", None)
    request.pop("cookies", None)
    request.pop("query_string", None)
    if isinstance(request.get("headers"), dict):
        request["headers"] = {k: ("[Filtered]" if k.lower() in _SENSITIVE else v) for k, v in request["headers"].items()}
    event.pop("user", None)
    return event


def install_request_logging(app: FastAPI) -> None:
    log = logging.getLogger("paysplit.request")

    @app.middleware("http")
    async def _log_requests(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")[:64] or uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            log.info(
                "request", extra={"method": request.method, "path": request.url.path, "status": response.status_code,
                                  "duration_ms": round((time.perf_counter() - started) * 1000, 1)},
            )
        except Exception:
            log.exception("unhandled error", extra={"method": request.method, "path": request.url.path})
            raise
        finally:
            request_id_var.reset(token)
        return response
