"""Running work that an HTTP request should not sit and wait for.

One function, :func:`run_job`, and the whole point of it is that callers never
learn where the work happened. Today it happens inline, in the request that
asked for it. When Celery workers land it happens on a worker, and nothing
above this module changes -- not the API, not the URLs, not a frontend.

That is worth the indirection because the alternative is the version of this
project where parsing is a blocking call for six months and then every call
site has to be rewritten at once.

Errors are recorded rather than swallowed. The domain's exception messages are
written for people -- "Balance chain broke at row 30 (26-07-2025, 'NEFT/MB/...'):
expected a balance of ..." -- so they are stored verbatim and handed back, with
a stable machine-readable code beside them for clients that want to branch.
"""

from __future__ import annotations

import functools
import logging
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Job, JobStatus

logger = logging.getLogger("autoca.jobs")

#: Domain exception class name -> the code a client sees. Anything not listed
#: is reported as ``internal_error`` and logged with a traceback, because an
#: unrecognised exception is a bug rather than a user-facing outcome.
ERROR_CODES = {
    "PdfExtractionError": "unreadable_file",
    "PdfTruncationError": "pages_missing",
    "PdfPasswordRequired": "password_required",
    "PdfPasswordIncorrect": "password_incorrect",
    "NoTextLayerError": "no_text_layer",
    "ScanServiceError": "scan_service_unavailable",
    "UnsupportedBankError": "unsupported_bank",
    "BalanceChainError": "balance_chain_broken",
    "StatementGapsError": "statement_rows_repeated_or_missing",
    "ColumnInferenceError": "columns_not_inferred",
    "StatementParseError": "statement_unreadable",
    "StatementContinuityError": "statement_period_missing",
    "StatementConflictError": "statement_conflicts_with_another",
    "StatementElsewhereError": "statement_elsewhere",
    "StatementOverlapsTallyError": "statement_overlaps_tally_import",
    "AlreadyPostedError": "already_posted",
    "NotApprovableError": "not_approvable",
    "NoStatementError": "no_statement_for_date",
    "MoneyError": "bad_amount",
    "PermissionDenied": "forbidden",
    "TallyParseError": "tally_file_unreadable",
    "TallyTooLargeError": "tally_file_too_large",
    "TallyImportError": "tally_rule",
    "TallyOverlapError": "tally_overlap",
    "TallyRunStaleError": "tally_run_stale",
    "EntryLockedError": "entry_locked",
}

class JobFailed(RuntimeError):
    """Raised by :func:`run_job_sync` when the caller wants the failure inline."""

    def __init__(self, job: Job):
        self.job = job
        super().__init__(job.error or "job failed")


@dataclass(frozen=True)
class JobResult:
    job: Job
    #: True when an existing job was returned instead of a new one being run.
    reused: bool = False


def run_job(
    *, firm_id, kind: str, work, user=None, idempotency_key: str = "", message: str = ""
) -> JobResult:
    """Record a job, do the work, and record what happened.

    ``work`` is called with no arguments and returns anything JSON-serialisable,
    which becomes ``job.result``.

    A repeat of a job that already succeeded returns the original rather than
    doing the work again -- that is what the idempotency key is for, and it is
    what makes a retried upload or a double-clicked button harmless.
    """
    if idempotency_key:
        existing = Job.objects.filter(firm_id=firm_id, idempotency_key=idempotency_key).first()
        if existing is not None and existing.status == JobStatus.SUCCEEDED:
            return JobResult(job=existing, reused=True)
        if existing is not None:
            existing.delete()  # a previous failure; let this attempt replace it

    try:
        # A savepoint of its own: two requests carrying the same key race on the unique
        # constraint, and the loser must not poison the transaction it is running in.
        with transaction.atomic():
            job = Job.objects.create(
                firm_id=firm_id,
                kind=kind,
                idempotency_key=idempotency_key,
                status=JobStatus.RUNNING,
                message=message,
                started_at=timezone.now(),
                created_by=user,
            )
    except IntegrityError:
        existing = (
            Job.objects.filter(firm_id=firm_id, idempotency_key=idempotency_key).first()
            if idempotency_key
            else None
        )
        if existing is None:
            raise
        return JobResult(job=existing, reused=True)

    try:
        # A failure must not roll the Job row back along with the work, or the
        # caller is handed a job id that no longer exists. The work gets its own
        # savepoint; the record of it surviving is the point.
        with transaction.atomic():
            result = work()
    except expected_exceptions() as exc:
        return JobResult(job=_fail(job, exc, expected=True))
    except Exception as exc:  # noqa: BLE001 -- recorded, then re-raised context
        logger.exception("job %s (%s) failed unexpectedly", job.pk, kind)
        return JobResult(job=_fail(job, exc, expected=False))

    job.status = JobStatus.SUCCEEDED
    job.progress = 100
    job.result = result if isinstance(result, dict) else {"value": result}
    # Work that finished but could not do all of what was asked (the model was unreachable,
    # say) still succeeded, and says so here, where a person looking at the job will see it.
    warning = result.get("warning") if isinstance(result, dict) else None
    job.message = warning or message or "done"
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "progress", "result", "message", "finished_at"])
    return JobResult(job=job)


#: A job still waiting for its file to reach storage this long after it was made belongs to a request that died, not to one in progress.
STALLED_STAGING_SECONDS = 120


def enqueue_job(
    *, firm_id, kind: str, idempotency_key: str, user=None, message: str = "", payload: dict | None = None, staged_key: str = ""
) -> JobResult:
    """Record a job for a worker to do (``core.jobqueue``) and return at once. The caller then puts the file in storage and calls :func:`mark_staged`.

    The same key is the same job: a finished one is handed back, one still waiting or running is handed back too, and a failed one is
    replaced, as in :func:`run_job`. ``JobResult.reused`` says the caller did not make this job and must not stage a file for it.
    """
    existing = Job.objects.filter(firm_id=firm_id, idempotency_key=idempotency_key).first()
    if existing is not None:
        waiting_for_file = existing.status == JobStatus.PENDING and existing.staged_at is None
        stalled = waiting_for_file and (timezone.now() - existing.created_at).total_seconds() > STALLED_STAGING_SECONDS
        if existing.status == JobStatus.SUCCEEDED or (not existing.is_finished and not stalled):
            return JobResult(job=existing, reused=True)
        existing.delete()  # a failure, or a request that died before its file arrived: this attempt replaces it
    try:
        with transaction.atomic():
            job = Job.objects.create(
                firm_id=firm_id,
                kind=kind,
                idempotency_key=idempotency_key,
                status=JobStatus.PENDING,
                message=message,
                created_by=user,
                payload=payload or {},
                staged_key=staged_key,
            )
    except IntegrityError:
        existing = Job.objects.filter(firm_id=firm_id, idempotency_key=idempotency_key).first()
        if existing is None:
            raise
        return JobResult(job=existing, reused=True)
    return JobResult(job=job)


def mark_staged(job: Job) -> None:
    """The file is in storage: a worker may now claim the job."""
    Job.objects.filter(pk=job.pk).update(staged_at=timezone.now())
    job.refresh_from_db()


def run_job_sync(**kwargs) -> Job:
    """As :func:`run_job`, but raise on failure instead of returning a failed job.

    For management commands and tests, where an exception is the more useful
    shape and there is nobody to poll a job id.
    """
    outcome = run_job(**kwargs)
    if outcome.job.status == JobStatus.FAILED:
        raise JobFailed(outcome.job)
    return outcome.job


def describe_failure(exc: Exception, job_id, *, expected: bool) -> tuple[str, str]:
    """The words and the code a failed job carries.

    An expected failure carries the domain's own message, which was written for the person who will read it. An unexpected one does
    not: a stray exception from a driver or a library quotes whatever it was holding -- a SQL statement, a file path, a narration --
    and none of that belongs in an API response. The traceback is in the log under the job id, which is what the message points at.
    """
    error = str(exc) if expected else f"Something went wrong while running this job. It has been logged (job {job_id})."
    return error, ERROR_CODES.get(type(exc).__name__, "internal_error")


def failure_result(exc: Exception) -> dict:
    """What a failed job keeps for the screen besides its words: the list of problems found in the file, when there is one."""
    problems = getattr(exc, "problems", None)
    return {"problems": problems} if isinstance(problems, list) and problems else {}


def _fail(job: Job, exc: Exception, *, expected: bool) -> Job:
    """Record the failure on the job."""
    job.status = JobStatus.FAILED
    job.error, job.error_code = describe_failure(exc, job.pk, expected=expected)
    job.result = failure_result(exc) if expected else {}
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "error", "error_code", "result", "finished_at"])
    return job


@functools.cache
def expected_exceptions() -> tuple[type[Exception], ...]:
    """The exceptions that mean "cannot be done" rather than "is broken".

    Resolved on first use rather than at import: these live in ``banking``,
    ``ledger`` and ``classify``, all of which import ``core``, so naming them at
    module scope would be a circular import.
    """
    from django.core.exceptions import PermissionDenied

    from banking.ingest import (
        StatementConflictError,
        StatementContinuityError,
        StatementElsewhereError,
        StatementOverlapsTallyError,
    )
    from banking.parsers.base import (
        BalanceChainError,
        NoTextLayerError,
        StatementParseError,
        UnsupportedBankError,
    )
    from banking.parsers.columns import ColumnInferenceError
    from core.money import MoneyError
    from integrations.pdf.base import PdfExtractionError
    from ledger.approval import AlreadyPostedError, NotApprovableError
    from ledger.editing import EntryLockedError
    from ledger.reconciliation import NoStatementError
    from ledger.tally_import import TallyImportError, TallyOverlapError, TallyRunStaleError
    from ledger.tally_parse import TallyParseError, TallyTooLargeError

    return (
        StatementParseError,  # covers the parse family by inheritance
        BalanceChainError,
        NoTextLayerError,
        UnsupportedBankError,
        ColumnInferenceError,
        # A corrupt or non-PDF upload is an outcome, not a bug. PdfTruncationError
        # subclasses this one.
        PdfExtractionError,
        StatementConflictError,
        StatementContinuityError,
        StatementElsewhereError,
        StatementOverlapsTallyError,
        NotApprovableError,
        AlreadyPostedError,
        NoStatementError,
        MoneyError,
        PermissionDenied,
        # A Tally file that cannot be read or posted says why, in words written for the person.
        TallyParseError,
        TallyTooLargeError,
        TallyImportError,
        TallyOverlapError,
        TallyRunStaleError,
        EntryLockedError,
    )
