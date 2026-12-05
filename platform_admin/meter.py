"""Counting what each firm uses, from inside the firm app.

One row per firm, client, day and measure (``UsageDay``), never one per request: counts gather in this process and are
written out about once a minute, so a restart loses at most that. The firm app reaches this through two settings only
(``MIDDLEWARE`` and ``JOB_METER``), so removing the admin removes the meter. Nothing here may break the work it counts.

Measured per request: requests, errors, processor time of the handling thread, time and number of database queries, bytes in
and out. A change a person made also marks the client active for the day (``act.upload``, ``act.edit``, ``act.delete``),
which is what makes a client billable. Which clients a change touched comes from the address and from the rows it saved.
"""

from __future__ import annotations

import atexit
import contextlib
import contextvars
import logging
import threading
import time
import uuid

from django.conf import settings
from django.db import connection
from django.db.models.signals import post_delete, post_save
from django.utils import timezone

logger = logging.getLogger("autoca.meter")

NO_CLIENT = uuid.UUID(int=0)
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
#: Routes that send a POST but are not a person changing something: looking before saving, and the page keeping the assistant going.
_NOT_ACTIVITY = ("preview", "assistant")

_lock = threading.Lock()
_pending: dict[tuple, int] = {}
_flushed_at = 0.0
#: The clients whose rows the current request has saved or deleted; None outside a metered request.
_touched: contextvars.ContextVar[set | None] = contextvars.ContextVar("meter_touched", default=None)


def add(firm_id, client_id=None, **measures) -> None:
    day = timezone.localdate()
    with _lock:
        for name, value in measures.items():
            if value:
                key = (str(firm_id), str(client_id or NO_CLIENT), day, name.replace("act_", "act."))
                _pending[key] = _pending.get(key, 0) + int(value)


def reset() -> None:
    global _flushed_at
    with _lock:
        _pending.clear()
        _flushed_at = 0.0


def _write(rows) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO platform_usage_day (target_firm, target_client, day, measure, value) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (target_firm, target_client, day, measure) DO UPDATE SET value = platform_usage_day.value + EXCLUDED.value",
            rows,
        )


def flush(*, force: bool = False) -> None:
    global _flushed_at
    every = getattr(settings, "METER_FLUSH_SECONDS", 60)
    with _lock:
        if not _pending or (not force and time.monotonic() - _flushed_at < every):
            return
        # Sorted so two processes writing the same rows take their locks in the same order.
        rows = sorted((*key, value) for key, value in _pending.items())
        _pending.clear()
        _flushed_at = time.monotonic()
    try:
        _write(rows)
    except Exception:  # noqa: BLE001 -- the meter never breaks the work it counts
        logger.warning("usage counts could not be written; %d rows lost", len(rows), exc_info=True)


@atexit.register
def _last_words() -> None:  # pragma: no cover -- process shutdown
    with contextlib.suppress(Exception):
        flush(force=True)


def _note_row(sender, instance, **kwargs) -> None:
    touched = _touched.get()
    if touched is None:
        return
    client = getattr(instance, "client_id", None)
    if client is None and sender._meta.label == "core.Client":
        client = instance.pk
    if client is not None:
        touched.add(str(client))


post_save.connect(_note_row, dispatch_uid="platform_admin_meter_save")
post_delete.connect(_note_row, dispatch_uid="platform_admin_meter_delete")


class _Queries:
    def __init__(self):
        self.count, self.seconds = 0, 0.0

    def __call__(self, execute, sql, params, many, context):
        started = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            self.count += 1
            self.seconds += time.perf_counter() - started


class MeterMiddleware:
    """Sits outside the tenancy middleware, so it writes after the request's own transaction has ended."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        queries, cpu, started = _Queries(), time.thread_time(), time.perf_counter()
        token = _touched.set(set())
        try:
            with connection.execute_wrapper(queries):
                response = self.get_response(request)
            touched = _touched.get()
        finally:
            _touched.reset(token)
        try:
            self._count(request, response, queries, touched, time.thread_time() - cpu, time.perf_counter() - started)
            flush()
        except Exception:  # noqa: BLE001
            logger.warning("a request could not be counted", exc_info=True)
        return response

    def _count(self, request, response, queries, touched, cpu, wall) -> None:
        firm = getattr(request, "firm", None)
        if firm is None:
            return
        match = getattr(request, "resolver_match", None)
        kwargs = match.kwargs if match else {}
        name = (match.url_name or "") if match else ""
        client = kwargs.get("client_id") or (kwargs.get("pk") if name.startswith("client-detail") else None)
        add(
            firm.pk, client,
            requests=1, errors=response.status_code >= 500, cpu_ms=round(cpu * 1000), ms=round(wall * 1000),
            db_ms=round(queries.seconds * 1000), db_queries=queries.count,
            bytes_in=int(request.META.get("CONTENT_LENGTH") or 0),
            bytes_out=0 if response.streaming else len(response.content),
        )
        if request.method in _UNSAFE and response.status_code < 400 and not any(word in name for word in _NOT_ACTIVITY):
            kind = "delete" if request.method == "DELETE" else "upload" if (request.content_type or "").startswith("multipart") else "edit"
            for each in touched | ({str(client)} if client else set()):
                add(firm.pk, each, **{f"act_{kind}": 1})


@contextlib.contextmanager
def job(firm_id):
    """Time one background job. The caller says how it ended."""
    cpu, started, result = time.thread_time(), time.perf_counter(), []
    try:
        yield result.append
    finally:
        try:
            add(firm_id, None, jobs=1, jobs_failed=result[-1:] == ["failed"],
                job_ms=max(round((time.perf_counter() - started) * 1000), 1), job_cpu_ms=round((time.thread_time() - cpu) * 1000))
            flush(force=True)
        except Exception:  # noqa: BLE001
            logger.warning("a job could not be counted", exc_info=True)
