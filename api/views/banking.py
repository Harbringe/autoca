"""Uploading statements, and reading what came out of them."""

from __future__ import annotations

import hashlib
import logging
import time

from django.conf import settings
from django.db.models import Count
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import MethodNotAllowed, NotFound
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from api.pagination import DefaultPagination
from api.permissions import HasFirmPermission
from api.serializers.banking import (
    BankAccountDetailSerializer,
    BankAccountSerializer,
    LayoutPreviewSerializer,
    MergeAccountSerializer,
    OpeningBalanceSerializer,
    OpeningSuggestionSerializer,
    StatementGapSerializer,
    StatementSerializer,
    StatementTransactionSerializer,
    StatementUploadSerializer,
)
from api.serializers.core import JobSerializer
from api.throttles import enforce
from api.views.base import ClientScopedMixin, FirmScopedViewSet
from banking import openings
from banking.accounts import merge_account, remove_account
from banking.coverage import coverage
from banking.ingest import confirm_opening_balance, ingest_statement
from banking.models import BankAccount, Statement, StatementTransaction
from banking.preview import preview as layout_preview
from banking.removal import remove_statement
from banking.upload_jobs import enqueue_statement_upload
from classify.engine import classify_statement
from classify.queue import mark_waiting
from classify.seeds import rename_account_ledger, seed_client
from core.access import get_visible_client, visible_client_ids
from core.jobs import run_job
from core.models import Job, JobStatus
from core.money import format_inr
from integrations import files


@extend_schema(tags=["statements"])
# On dispatch, where the request is still Django's: this decorator refuses DRF's wrapper of it.
@method_decorator(sensitive_post_parameters("password"), name="dispatch")
class StatementUploadView(viewsets.GenericViewSet):
    """Upload a bank statement for a client."""

    serializer_class = StatementUploadSerializer
    permission_classes = [HasFirmPermission]
    parser_classes = [MultiPartParser, FormParser]
    required_permission = "document.upload"

    @extend_schema(
        summary="Upload a statement",
        description=(
            "Accepts the PDF and returns **202 Accepted** with a job. Poll "
            "`/api/v1/jobs/{id}/` or subscribe to its events.\n\n"
            "The bank is not asked for and cannot be supplied: it is read from the "
            "file. The statement itself is the authority on which account it "
            "belongs to, and a dropdown is one more way to file one against the "
            "wrong account.\n\n"
            "On success the job result carries `statement`, `rows_created`, "
            "`rows_already_present`, `needs_opening_confirmation` and the outcome "
            "of the first classification pass. Re-uploading the same file returns "
            "the original statement rather than a duplicate.\n\n"
            "Failures that are about the *file* rather than the request come back "
            "on the job with a code: `no_text_layer` (a scan -- OCR is not wired), "
            "`unsupported_bank`, `balance_chain_broken`, `statement_period_missing`, "
            "`statement_rows_repeated_or_missing` (the job's `result.problems` then lists each place, with `kind` and `message`)."
        ),
        request=StatementUploadSerializer,
        responses={202: JobSerializer},
    )
    def create(self, request, client_id=None):
        enforce(request, self, "upload")
        client = get_visible_client(request, client_id)
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)

        upload = payload.validated_data["file"]
        data = upload.read()
        key = _upload_key(client, data)
        _drop_job_for_removed_statement(request.firm.pk, key)

        password = payload.validated_data.get("password") or None
        # Read by the reader process when it is on: the request only records the file and answers. A password is never kept anywhere
        # a worker could find it, so an upload that carries one is read here, in the request, as it always was.
        if settings.STATEMENT_UPLOAD_MODE == "background" and password is None:
            outcome = enqueue_statement_upload(
                client=client,
                data=data,
                filename=upload.name,
                user=request.user,
                allow_gap=payload.validated_data["allow_gap"],
                layout=payload.validated_data.get("layout"),
                key=key,
            )
            return Response(
                JobSerializer(outcome.job).data,
                status=status.HTTP_200_OK if outcome.reused else status.HTTP_202_ACCEPTED,
            )

        outcome = run_job(
            firm_id=request.firm.pk,
            kind="statement.ingest",
            user=request.user,
            idempotency_key=key,
            message=f"Reading {upload.name}",
            work=lambda: _ingest(
                client=client,
                data=data,
                filename=upload.name,
                user=request.user,
                allow_gap=payload.validated_data["allow_gap"],
                layout=payload.validated_data.get("layout"),
                # Used to open this one file and then let go: it is not in the job, the key, a message or the database.
                password=password,
            ),
        )
        return Response(
            JobSerializer(outcome.job).data,
            status=status.HTTP_200_OK if outcome.reused else status.HTTP_202_ACCEPTED,
        )


    @extend_schema(
        summary="See how a statement's table was read",
        description=(
            "Nothing is stored. Returns the first rows of the transaction table the reader found, which column it believes "
            "is which when it got that far (`proposed`, counting from 0), and why it stopped (`error`), so a person can "
            "name the columns and upload again with `layout`. Needs `document.upload`."
        ),
        request=StatementUploadSerializer,
        responses={200: LayoutPreviewSerializer},
    )
    def preview(self, request, client_id=None):
        enforce(request, self, "upload")
        get_visible_client(request, client_id)
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        upload = payload.validated_data["file"]
        document = files.load(upload.read(), upload.name).document
        return Response(LayoutPreviewSerializer(layout_preview(document).__dict__).data)


def _upload_key(client, data: bytes) -> str:
    """The same file for the same client is the same job, however many times it is sent."""
    return "statement.ingest:" + hashlib.sha256(str(client.pk).encode() + b"|" + data).hexdigest()


def _drop_job_for_removed_statement(firm_id, key: str) -> None:
    """A finished job whose statement has since been removed must not stop a fresh upload."""
    job = Job.objects.filter(firm_id=firm_id, idempotency_key=key, status=JobStatus.SUCCEEDED).first()
    if job is None:
        return
    result = job.result or {}
    ids = {s["id"] for s in result.get("statements") or []} or {result.get("statement")} - {None, ""}
    if not ids or Statement.objects.filter(firm_id=firm_id, pk__in=ids).count() < len(ids):
        job.delete()


def _ingest(*, client, data, filename, user, allow_gap, layout=None, password=None, read=None, on_stage=None) -> dict:
    """Ingest, seed the client's baseline ledgers, classify by rules, and queue what is left.

    Seeding on every upload rather than at client creation is deliberate: a
    client created before the seeds existed would otherwise never get them, and
    the operation is idempotent.
    """
    started = laps = time.monotonic()
    timings: dict[str, float] = {}
    stage = on_stage or (lambda _words: None)  # a worker tells the person where it is, at stage boundaries only

    def lap(stage: str) -> None:
        nonlocal laps
        now = time.monotonic()
        timings[stage] = round(now - laps, 1)
        laps = now

    result = ingest_statement(
        client=client,
        data=data,
        filename=filename,
        uploaded_by=user,
        allow_gap=allow_gap,
        layout=layout,
        password=password,
        read=read,
    )
    lap("read_and_save")
    stage("Sorting the rows into ledgers")
    seed_client(client, created_by=user)
    statements = result.statements or (result.statement,)
    placed = queued = 0
    for statement in statements:
        classified = classify_statement(statement)
        placed += classified.placed
        queued += classified.queued
    lap("classify")

    # Money moved between the client's own accounts shows as a withdrawal in one statement and a deposit in the other. Pairing the two
    # sides places both in each other's account, instead of one looking like a payment and the other like a sale. A failure here must
    # never lose an upload, so it is logged and the rows simply stay as they were.
    try:
        from classify.transfers import pair_own_transfers

        pair_own_transfers(client)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Pairing own-account transfers failed after a statement upload")
    lap("pair_transfers")

    # Clear names (a person or a business named more than once, resembling nothing the client has) get their own account under
    # Sundry Creditors or Sundry Debtors now, so the next step can place rows on them. Never loses an upload either.
    try:
        from classify.engine import reclassify_cash
        from classify.party_discovery import auto_open_parties, place_on_party_accounts

        reclassify_cash(client)
        auto_open_parties(client)
        place_on_party_accounts(client)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("Opening party accounts failed after a statement upload")
    lap("open_parties")
    stage("Matching payments to invoices")

    # A row that is plainly the payment of an invoice already on the books is settled against it here, before it is
    # sent anywhere to be guessed at.
    from ledger.matching import match_client

    matched = match_client(client)
    lap("match_invoices")

    # Whatever the rules left waits for the assistant, which reads it a few rows at a
    # time through the next-batch endpoint. The model is never asked from here: a
    # rate limit part-way through used to abandon the rest, and the wait sat inside
    # this request.
    waiting = mark_waiting(_unresolved_in(statements).filter(model_state__isnull=True))

    # What a rule is very sure of goes straight into the books, as a working
    # draft: nothing is permanent until a senior signs off, and each of these is
    # marked so a CA can find what nobody has yet looked at. The assistant's own
    # suggestions are posted the same way when its batch is applied.
    from ledger.approval import auto_post_client

    stage("Posting what the rules are sure of")
    auto_posted = auto_post_client(client)
    lap("auto_post")
    # Where an upload's time went, so a slow one can be explained from the log (rows, then seconds per stage).
    logging.getLogger("autoca.upload").info(
        "statement upload: %d rows, %.1fs in all: %s", sum(s.transaction_count for s in statements), time.monotonic() - started, timings
    )

    return {
        "statement": str(result.statement.pk),
        "bank_account": str(result.bank_account.pk),
        "is_new": result.is_new,
        "rows_created": result.rows_created,
        "rows_already_present": result.rows_already_present,
        "needs_opening_confirmation": result.needs_opening_confirmation,
        "opening_inferred": result.opening_inferred,
        # The books disagree with where this statement starts (see banking.ingest._books_disagree); None when they agree.
        "cut_short": list(result.cut_short),
        # One file can hold several statements: each stretch of it that proves out, any part that could not be read, and how many rows
        # it printed twice.
        "statements": [
            {
                "id": str(s.pk),
                "bank_account": str(s.bank_account_id),
                "bank_account_label": str(s.bank_account),
                "period_start": s.period_start.isoformat(),
                "period_end": s.period_end.isoformat(),
                "rows": s.transaction_count,
                "opening_balance_display": format_inr(s.opening_balance_paise),
                "closing_balance_display": format_inr(s.closing_balance_paise),
            }
            for s in statements
        ],
        "unread_parts": list(result.unread),
        "repeated_in_file": result.repeated_in_file,
        # What is still missing from the accounts this file belongs to, now that it is in.
        "missing_periods": [
            {"bank_account_label": str(account), **StatementGapSerializer(gap).data}
            for account in {s.bank_account_id: s.bank_account for s in statements}.values()
            for gap in coverage(account).gaps
        ],
        "books_balance_before_paise": result.books_balance_before_paise,
        "books_balance_before_display": format_inr(result.books_balance_before_paise) if result.books_balance_before_paise is not None else None,
        "opening_check": opening_check_body(result.opening),
        "suggested": placed,
        "queued_for_review": queued,
        "waiting_for_assistant": waiting,
        "auto_posted": auto_posted,
        "matched_to_invoices": matched,
        # Where this statement's own rows stand now, after rules and auto-posting.
        # The three always add up to the rows in the statement; the counters above are the
        # steps' own tallies, which overlap and are not for showing a person.
        **_where_rows_stand(statements),
    }


def _where_rows_stand(statements) -> dict:
    from classify.models import TransactionClassification

    rows = TransactionClassification.objects.filter(transaction__statement__in=[s.pk for s in statements]).prefetch_related(
        "transaction__journal_entries"
    )
    posted = ready = unplaced = 0
    for row in rows:
        live = row.mirrored_entry_id or any(not e.is_superseded for e in row.transaction.journal_entries.all())
        if live:
            posted += 1
        elif row.ledger_id:
            ready += 1
        else:
            unplaced += 1
    return {"rows_posted": posted, "rows_ready_to_post": ready, "rows_need_ledger": unplaced}


def _unresolved_in(statements):
    """The statements' own unresolved rows, for the model tier."""
    from classify.models import TransactionClassification

    return TransactionClassification.objects.filter(
        firm_id=statements[0].firm_id, transaction__statement__in=[s.pk for s in statements], ledger__isnull=True
    )


@extend_schema(tags=["statements"])
class BankAccountViewSet(ClientScopedMixin, FirmScopedViewSet):
    """A client's bank accounts.

    Created by uploading a statement, never by hand -- the account number comes
    from the file. Only the Tally ledger name is editable here.
    """

    queryset = BankAccount.objects.select_related("client").all()
    serializer_class = BankAccountSerializer
    http_method_names = ["get", "patch", "post", "head", "options"]
    required_permission = {"GET": "client.view", "PATCH": "ledger.manage", "POST": "ledger.manage"}

    def create(self, request, *args, **kwargs):
        # POST stays routable for the opening-balance action, but an account is made by uploading a statement.
        raise MethodNotAllowed("POST")

    def get_serializer_class(self):
        return BankAccountDetailSerializer if self.action == "retrieve" else self.serializer_class

    def partial_update(self, request, *args, **kwargs):
        """Renaming the Tally ledger moves the existing ledger, entries and all."""
        account = self.get_object()
        payload = self.get_serializer(account, data=request.data, partial=True)
        payload.is_valid(raise_exception=True)
        posted_lines = 0
        if "ledger_name" in payload.validated_data:
            posted_lines = rename_account_ledger(account, payload.validated_data["ledger_name"])
        account.refresh_from_db()
        return Response({**self.get_serializer(account).data, "posted_lines": posted_lines})

    @extend_schema(
        summary="Remove an account that holds nothing",
        description=(
            "For an account opened by mistake: refused (409 `account_in_use`) while it has a statement or anything is posted to its "
            "ledger. Its ledger goes with it when nothing else uses it. Logged in the masters' audit trail. Needs `ledger.manage`."
        ),
        request=None,
        responses={200: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT},
    )
    @action(detail=True, methods=["post"], url_path="remove")
    def remove(self, request, client_id=None, pk=None):
        return Response(remove_account(self.get_object(), actor=request.user))

    @extend_schema(
        summary="Merge a duplicate account into the account it should be",
        description=(
            "Moves this account's statements and rows onto `into` (another account of the same client and kind) and removes this one. "
            "Refused (409 `account_in_use`) while anything is posted to this account's ledger, while the two accounts' statements cover "
            "the same days, while a row is already on `into`, or while their confirmed opening balances differ. Posted entries are never "
            "moved. Logged in the masters' audit trail. Needs `ledger.manage`."
        ),
        request=MergeAccountSerializer,
        responses={200: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT},
    )
    @action(detail=True, methods=["post"], url_path="merge")
    def merge(self, request, client_id=None, pk=None):
        payload = MergeAccountSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        source = self.get_object()
        target = self.get_queryset().filter(pk=payload.validated_data["into"]).first()
        if target is None:
            raise NotFound("That account is not one of this client's.")
        return Response(merge_account(source, target, actor=request.user))

    @extend_schema(
        summary="Confirm the opening balance",
        description=(
            "What the client's books actually started from. Pre-filled from the "
            "first statement's own opening line, but confirmed rather than "
            "assumed: a client onboarding in October has six months of history "
            "this system never saw, and starting them at that statement's opening "
            "figure misstates every balance from then on.\n\n"
            "Month-end reconciliation is not meaningful until this is set.\n\n"
            "Once the client's books are signed off on or after the opening date, a "
            "change is refused with 409 `entry_locked`; the client's senior CA or a "
            "firm administrator must reopen the books first."
        ),
        request=OpeningBalanceSerializer,
        responses={200: BankAccountDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="opening-balance")
    def opening_balance(self, request, client_id=None, pk=None):
        account = self.get_object()
        payload = OpeningBalanceSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        opened = account.opening_as_of
        confirm_opening_balance(
            account,
            balance_paise=payload.validated_data["opening_balance_paise"],
            as_of=payload.validated_data["opening_as_of"],
            check_difference=not payload.validated_data["acknowledge_difference"],
        )
        if opened is not None and account.opening_as_of < opened:
            # Rows from before the old date were held back; those a rule is sure of go in now, as they would have at the upload.
            from ledger.approval import auto_post_client

            auto_post_client(account.client)
        return Response(BankAccountDetailSerializer(account).data)

    @extend_schema(
        summary="What the opening balance should be, as far as anyone can tell",
        description=(
            "The opening already set, or the best evidence for one: Tally's own opening for the account's ledger, else what its first "
            "statement opens at. With it, that statement's opening beside what the books held at the close of the day before. "
            "Nothing is changed. The figures are null when there is nothing to go on yet."
        ),
        responses={200: OpeningSuggestionSerializer},
    )
    @opening_balance.mapping.get
    def opening_suggestion(self, request, client_id=None, pk=None):
        account = self.get_object()
        found = openings.suggest(account) if account.opening_basis or not account.has_opening_balance else None
        statement = openings.first_statement(account)
        paise = found.balance_paise if found else account.opening_balance_paise
        return Response(
            {
                "opening_balance_paise": paise,
                "opening_balance_display": format_inr(paise) if paise is not None else None,
                "opening_as_of": found.as_of if found else account.opening_as_of,
                "basis": found.basis if found else "",
                "check": opening_check_body(openings.check(account, statement)) if statement else None,
            }
        )


def opening_check_body(check) -> dict | None:
    """A statement's opening beside the books' closing the day before, with each figure written out."""
    if check is None:
        return None
    shown = lambda paise: format_inr(paise) if paise is not None else None  # noqa: E731
    return {
        "status": check.status,
        "message": check.message,
        "closing_on": check.closing_on.isoformat(),  # kept with the upload job, as JSON
        "books_paise": check.books_paise,
        "books_display": shown(check.books_paise),
        "statement_paise": check.statement_paise,
        "statement_display": shown(check.statement_paise),
        "worked_back_paise": check.worked_back_paise,
        "worked_back_display": shown(check.worked_back_paise),
        "worked_back_as_of": check.worked_back_as_of.isoformat() if check.worked_back_as_of else None,
    }


@extend_schema(tags=["statements"])
class StatementViewSet(
    ClientScopedMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Statements on file for a client."""

    queryset = Statement.objects.select_related("bank_account", "document").all()
    serializer_class = StatementSerializer
    permission_classes = [HasFirmPermission]
    pagination_class = DefaultPagination
    required_permission = {
        "GET": "document.view",
        "HEAD": "document.view",
        "OPTIONS": "document.view",
        "DELETE": "statement.delete",
    }

    def get_queryset(self):
        return Statement.objects.filter(
            firm_id=self.request.firm.pk, bank_account__client=self.client
        ).select_related("bank_account", "document").annotate(held=Count("transactions"))

    @extend_schema(
        summary="Remove a statement uploaded by mistake",
        description=(
            "Removes the statement, its rows, the file, and every entry posted from it "
            "that is not yet signed off (each is kept in the change log). Refused with "
            "`entry_locked` if any of them is inside signed-off books. Rules and party "
            "names learned meanwhile are kept. Returns what was removed."
        ),
        responses={200: OpenApiTypes.OBJECT},
    )
    def destroy(self, request, client_id=None, pk=None):
        statement = self.get_object()
        removed = remove_statement(statement, actor=request.user)
        return Response(removed)

    @extend_schema(
        summary="The rows read out of a statement",
        description=(
            "Exactly as the bank printed them. Nothing here says what a "
            "transaction *means* -- that is a classification, and it points at "
            "these rows rather than changing them."
        ),
        parameters=[
            OpenApiParameter("page_size", int, description="Up to 500. Defaults to 50."),
        ],
        responses=StatementTransactionSerializer(many=True),
    )
    @action(detail=True, methods=["get"])
    def transactions(self, request, client_id=None, pk=None):
        statement = self.get_object()
        rows = statement.transactions.order_by("row_number")
        page = self.paginate_queryset(rows)
        serializer = StatementTransactionSerializer(page, many=True)
        return self.get_paginated_response(serializer.data)


@extend_schema(tags=["statements"])
class TransactionViewSet(
    mixins.RetrieveModelMixin, mixins.ListModelMixin, viewsets.GenericViewSet
):
    """Statement rows across every statement, for lookups by id."""

    queryset = StatementTransaction.objects.all()
    serializer_class = StatementTransactionSerializer
    permission_classes = [HasFirmPermission]
    pagination_class = DefaultPagination
    required_permission = "transaction.view"

    def get_queryset(self):
        return StatementTransaction.objects.filter(
            firm_id=self.request.firm.pk,
            bank_account__client__in=visible_client_ids(self.request.membership),
        )
