"""Posting the rows an opening balance was holding back, once it has been moved to an earlier date.

An earlier year can be hundreds of rows, each posted in a savepoint of its own: more than a web request may take, and one cut off would
undo the move of the opening with it. So the move is saved at once and the worker posts, as it does the uploads.
"""

from __future__ import annotations

import uuid

from django.conf import settings

from core import jobqueue
from core.db.session import firm_context
from core.jobs import enqueue_job, mark_staged
from core.models import Client, Job

KIND = "statement.post_held"


def post_held_rows(client, user) -> None:
    """Post what a rule is sure of and only the old opening date was holding: in the background where a worker is running, else now."""
    if settings.STATEMENT_UPLOAD_MODE != "background":
        from ledger.approval import auto_post_client

        auto_post_client(client)
        return
    outcome = enqueue_job(
        firm_id=client.firm_id,
        kind=KIND,
        idempotency_key=f"post-held:{uuid.uuid4()}",
        user=user,
        message="Waiting to post the earlier rows",
        payload={"client": str(client.pk)},
    )
    mark_staged(outcome.job)


def run(ctx: jobqueue.JobContext) -> None:
    """The worker's half. Nothing here depends on who asked: these are the rows the upload itself would have posted."""
    from ledger.approval import auto_post_client

    with firm_context(ctx.claim.firm_id):
        client = Client.objects.get(pk=Job.objects.get(pk=ctx.claim.job_id).payload["client"])
        ctx.hold()  # about to write: only if the job is still this worker's
        posted = auto_post_client(client)
        ctx.complete({"posted": posted}, message=f"Posted {posted} earlier row{'' if posted == 1 else 's'}")


jobqueue.register(KIND, run)
