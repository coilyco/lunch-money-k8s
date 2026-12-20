"""Crash and MCP request trace reporting to Sentry.

Every integration stays on so a crash is fully annotated, and the keys that
hold financial data are scrubbed wherever they appear. A trace is cut to timing:
the MCP integration records tool arguments with PII off, and HTTP spans name API
paths and queries. Off unless SENTRY_DSN is set.
"""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration
from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber

if TYPE_CHECKING:
    from sentry_sdk.types import Event

TRACES_SAMPLE_RATE_ENV = "LUNCH_MONEY_SENTRY_TRACES_SAMPLE_RATE"
DEFAULT_TRACES_SAMPLE_RATE = 1.0
# What a span may say about an MCP call. An allowlist, so a new SDK field stays out.
_SPAN_DATA_KEYS = frozenset(
    {"mcp.method.name", "mcp.tool.name", "mcp.transport", "network.transport"}
)
# Frame locals and request bodies stay on, because they make a crash readable.
# These keys hold financial or account data and are scrubbed wherever they appear.
USER_DATA_KEYS = [
    "transactions",
    "transaction",
    "payee",
    "amount",
    "to_base",
    "price",
    "balance",
    "notes",
    "note",
    "account",
    "accounts",
    "plaid_accounts",
    "institution_name",
    "display_name",
    "name",
    "original_name",
    "description",
    "merchant",
    "category",
    "categories",
    "budget",
    "budgets",
    "splits",
    "payload",
    "fields",
    "body",
    # FastMCP's frames hold tool arguments as a model repr no key reaches inside.
    "arguments",
    "arguments_parsed_model",
    "arguments_parsed_dict",
    "arguments_to_validate",
    "arguments_to_pass_directly",
]
_SCRUBBED = {key.lower() for key in USER_DATA_KEYS}
_MCP_ARGUMENT = "mcp.request.argument."
_log = logging.getLogger(__name__)
_initialized = False
_active = False


def traces_sample_rate() -> float:
    """The share of requests traced. A value outside 0 to 1 falls back to the default."""
    raw = os.environ.get(TRACES_SAMPLE_RATE_ENV, "").strip()
    try:
        rate = float(raw) if raw else DEFAULT_TRACES_SAMPLE_RATE
    except ValueError:
        rate = -1.0
    if not 0.0 <= rate <= 1.0:
        _log.warning("%s is not a number from 0 to 1; using the default", TRACES_SAMPLE_RATE_ENV)
        return DEFAULT_TRACES_SAMPLE_RATE
    return rate


def _scrub_mcp_arguments(event: Event) -> None:
    """The MCP integration puts tool arguments on the trace context, which the
    EventScrubber never visits, so the user-data ones are filtered here."""
    data = event.get("contexts", {}).get("trace", {}).get("data")
    if not isinstance(data, dict):
        return
    for key in list(data):
        if key.startswith(_MCP_ARGUMENT) and key[len(_MCP_ARGUMENT) :].lower() in _SCRUBBED:
            data[key] = "[Filtered]"


def _before_send(event: Event, _hint: dict[str, Any]) -> Event | None:
    _scrub_mcp_arguments(event)
    return event


def _timing_only(span: dict[str, Any]) -> dict[str, Any]:
    data = span.get("data") or {}
    return {**span, "data": {k: v for k, v in data.items() if k in _SPAN_DATA_KEYS}}


def _before_send_transaction(event: Event, _hint: dict[str, Any]) -> Event | None:
    """Keep MCP calls only, so health probes send nothing, and cut them to timing."""
    sent: dict[str, Any] = dict(event)
    spans = [s for s in sent.get("spans") or [] if str(s.get("op", "")).startswith("mcp.")]
    contexts = sent.get("contexts") or {}
    trace = contexts.get("trace") or {}
    # Over stdio there is no HTTP transaction, and the MCP call is the root.
    if not spans and not str(trace.get("op", "")).startswith("mcp."):
        return None
    sent["spans"] = [_timing_only(s) for s in spans]
    sent["contexts"] = {"trace": _timing_only(trace)}
    for key in ("breadcrumbs", "extra", "user"):
        sent.pop(key, None)
    request = sent.get("request")
    if isinstance(request, dict):
        sent["request"] = {key: request[key] for key in ("method", "url") if key in request}
    return sent  # type: ignore[return-value]


def init_error_tracking() -> bool:
    """Turn crash reporting and tracing on once, when SENTRY_DSN is set."""
    global _active, _initialized
    if _initialized:
        return _active
    _initialized = True
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    try:
        sentry_sdk.init(
            dsn=dsn,
            traces_sample_rate=traces_sample_rate(),
            before_send_transaction=_before_send_transaction,
            # No sentry-trace headers on calls to Lunch Money.
            trace_propagation_targets=[],
            environment=os.environ.get("SENTRY_ENVIRONMENT", "homelab"),
            before_send=_before_send,
            send_default_pii=False,
            event_scrubber=EventScrubber(
                denylist=DEFAULT_DENYLIST + USER_DATA_KEYS, recursive=True
            ),
            integrations=[
                # Breadcrumbs only: an ERROR log is a handled error.
                LoggingIntegration(event_level=None),
                # Only uncaught exceptions, never a 5xx the app returned on purpose.
                StarletteIntegration(failed_request_status_codes=set()),
            ],
        )
    except Exception as exc:
        # The class only: a BadDsn message can carry the DSN itself.
        _log.warning("Sentry initialization failed (%s); continuing", type(exc).__name__)
        return False
    _active = True
    return True


def report_crash(exc: BaseException) -> None:
    """Send the exception that is about to end the process, and wait for it."""
    if init_error_tracking():
        sentry_sdk.capture_exception(exc)
        sentry_sdk.flush(timeout=2.0)
