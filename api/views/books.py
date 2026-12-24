"""The books' review workflow: request approval, return, sign off, reopen.

Thin over ``ledger.books``, which holds the rules. This module only turns a
request into a call, and the outcome into JSON.
"""

from __future__ import annotations

import datetime

from django.db import transaction
from django.db.models import Count, Max, Min
from django.db.models.functions import TruncMonth
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status, viewsets
from rest_framework.response import Response

from api.permissions import HasFirmPermission
from classify.engine import review_queue
from core.access import can_post, can_sign_off, get_visible_client
from core.rbac import has_permission
from ledger import books
from ledger.editing import locked_through
from ledger.models import BooksEvent, EntryMarker, JournalEntry, TallyVoucher


class NoteSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=1000)


class RequiredNoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=1000, help_text="Why -- shown to whoever reads the history.")


class SignOffSerializer(serializers.Serializer):
    through = serializers.DateField(
        required=False,
        help_text=(
            "Seal everything dated on or before this, which must be a date the client's schedule names and that has "
            "passed. Defaults to the latest such date the approval covers."
        ),
    )
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=1000)

    def to_internal_value(self, data):
        # A misspelt date must not fall back to "through the latest entry" and lock more than asked.
        unknown = sorted(set(data) - set(self.fields))
        if unknown:
            raise serializers.ValidationError(
                dict.fromkeys(unknown, "Not a field this request accepts. Send `through` and `note`.")
            )
        return super().to_internal_value(data)


class ApproveSerializer(SignOffSerializer):
    through = serializers.DateField(
        required=False,
        help_text="The senior has looked at everything dated on or before this. Defaults to the latest entry.",
    )


class MarkReviewedSerializer(serializers.Serializer):
    marker = serializers.ChoiceField(
        choices=[EntryMarker.AI_POSTED, EntryMarker.AI_REVISED],
        required=False,
        help_text="Clear only this kind of marker. Omit to clear both.",
    )
    entries = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        allow_empty=False,
        max_length=500,
        help_text="Clear the marker on only these entries. Omit to clear every entry's.",
    )


class BooksEventSerializer(serializers.ModelSerializer):
    action_display = serializers.CharField(source="get_action_display", read_only=True)
    actor_email = serializers.CharField(source="actor.email", read_only=True, allow_null=True)

    class Meta:
        model = BooksEvent
        fields = ["id", "action", "action_display", "through_date", "note", "actor_email", "created_at"]
        read_only_fields = fields


class TallyVouchersInBooksSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    date_from = serializers.DateField(allow_null=True)
    date_to = serializers.DateField(allow_null=True)
    months = serializers.ListField(child=serializers.DateField(), help_text="The first day of each month that has any of them.")


class BooksStatusSerializer(serializers.Serializer):
    signed_off_through = serializers.DateField(allow_null=True)
    review_pending = serializers.BooleanField()
    requested_by = serializers.CharField(allow_blank=True)
    requested_at = serializers.DateTimeField(allow_null=True)
    returned_note = serializers.CharField(allow_blank=True)
    approved_through = serializers.DateField(
        allow_null=True, help_text="The senior has approved the books through this date. Locks nothing."
    )
    approved_by = serializers.CharField(allow_blank=True)
    approved_at = serializers.DateTimeField(allow_null=True)
    changed_since_approval = serializers.IntegerField(
        help_text="Entries inside the approved period added, changed or removed since the approval. Sealing waits for zero."
    )
    close_period = serializers.CharField(help_text="How often the books are sealed: QUARTERLY, HALF_YEARLY or YEARLY.")
    sealable_dates = serializers.ListField(
        child=serializers.DateField(), help_text="Dates the books could be sealed through now: scheduled, passed, and covered by the approval."
    )
    next_seal_date = serializers.DateField(allow_null=True, help_text="The next date on the client's schedule after the last seal.")
    waiting = serializers.IntegerField(help_text="Rows still needing a decision or a posting.")
    ai_posted = serializers.IntegerField(help_text="Entries the AI posted that nobody has yet looked at.")
    ai_revised = serializers.IntegerField(help_text="Entries the AI changed after a correction, unlooked-at.")
    tally_vouchers = TallyVouchersInBooksSerializer(help_text="The vouchers in the books that were imported from Tally, and the dates they run between.")
    can_request = serializers.BooleanField()
    can_sign_off = serializers.BooleanField()
    history = BooksEventSerializer(many=True)


class MarkedStatusSerializer(BooksStatusSerializer):
    marked = serializers.IntegerField(help_text="How many entries had their marker cleared by this request.")


@extend_schema(tags=["books"])
class BooksView(viewsets.GenericViewSet):
    """Where a client's books stand, and the steps that move them along."""

    permission_classes = [HasFirmPermission]
    required_permission = {"GET": "report.view", "POST": "books.request"}
    serializer_class = BooksStatusSerializer

    def _client(self, request, client_id):
        return get_visible_client(request, client_id)

    def _status(self, request, client) -> dict:
        current = books.status(client)
        through = locked_through(client.pk)
        unsigned = JournalEntry.objects.filter(firm_id=client.firm_id, client=client)
        if through is not None:
            unsigned = unsigned.filter(entry_date__gt=through)
        waiting = review_queue(client).count()
        imported = TallyVoucher.objects.filter(firm_id=client.firm_id, client=client)
        return {
            "signed_off_through": current.signed_off_through,
            "review_pending": current.review_pending,
            "requested_by": current.requested_by,
            "requested_at": current.requested_at,
            "returned_note": current.returned_note,
            "approved_through": current.approved_through,
            "approved_by": current.approved_by,
            "approved_at": current.approved_at,
            "changed_since_approval": current.changed_since_approval,
            "close_period": client.close_period,
            "sealable_dates": (
                books.seal_dates(
                    client, upto=min(current.approved_through, datetime.date.today()), after=current.signed_off_through
                )
                if current.approved_through and not current.changed_since_approval
                else []
            ),
            "next_seal_date": next(
                iter(
                    books.seal_dates(
                        client, upto=datetime.date.today() + datetime.timedelta(days=400), after=current.signed_off_through
                    )
                ),
                None,
            ),
            "waiting": waiting,
            "ai_posted": unsigned.filter(marker=EntryMarker.AI_POSTED).count(),
            "ai_revised": unsigned.filter(marker=EntryMarker.AI_REVISED).count(),
            "tally_vouchers": {
                **imported.aggregate(count=Count("pk"), date_from=Min("entry__entry_date"), date_to=Max("entry__entry_date")),
                "months": imported.annotate(month=TruncMonth("entry__entry_date")).order_by("month").values_list("month", flat=True).distinct(),
            },
            "can_request": (
                has_permission(request.membership, "books.request")
                and can_post(request.membership, client)
                and not current.review_pending
                and waiting == 0
            ),
            "can_sign_off": (
                has_permission(request.membership, "books.sign_off")
                and can_sign_off(request.membership, client)
            ),
            "history": BooksEvent.objects.filter(firm_id=client.firm_id, client=client)
            .select_related("actor")
            .order_by("-created_at")[:20],
        }

    @extend_schema(summary="Where the books stand", responses={200: BooksStatusSerializer})
    def retrieve(self, request, client_id=None):
        client = self._client(request, client_id)
        return Response(BooksStatusSerializer(self._status(request, client)).data)

    def _respond(self, request, client, code=status.HTTP_200_OK):
        return Response(BooksStatusSerializer(self._status(request, client)).data, status=code)

    @extend_schema(
        summary="Request approval",
        description=(
            "A CA says the books are ready for a senior to look at. Refused while "
            "any transaction still needs a decision or has not been posted."
        ),
        request=NoteSerializer,
        responses={200: BooksStatusSerializer},
    )
    def request_approval(self, request, client_id=None):
        client = self._client(request, client_id)
        payload = NoteSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        books.request_review(client, request.membership, payload.validated_data["note"])
        return self._respond(request, client)

    @extend_schema(
        summary="Return the books for changes",
        request=RequiredNoteSerializer,
        responses={200: BooksStatusSerializer},
    )
    def return_books(self, request, client_id=None):
        client = self._client(request, client_id)
        payload = RequiredNoteSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        books.return_for_changes(client, request.membership, payload.validated_data["note"])
        return self._respond(request, client)

    @extend_schema(
        summary="Approve the books (locks nothing)",
        description=(
            "The senior says the books are good through a date. Entries stay editable; a change made afterwards inside that "
            "period is counted in `changed_since_approval`, and sealing waits until the books are approved again. Refused "
            "with the same readiness rules as sealing: nothing waiting, assistant entries checked, blocking open items "
            "fixed or explained. Needs `books.sign_off` on this client."
        ),
        request=ApproveSerializer,
        responses={200: BooksStatusSerializer},
    )
    def approve(self, request, client_id=None):
        client = self._client(request, client_id)
        payload = ApproveSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        books.approve(
            client, request.membership, through=payload.validated_data.get("through"), note=payload.validated_data["note"]
        )
        return self._respond(request, client)

    @extend_schema(
        summary="Seal the books: the permanent lock",
        description=(
            "Only on a date the client's schedule names (quarterly, half-yearly or yearly) that has passed, and only after "
            "a senior has approved the books with nothing changed since: refused with 409 `approval_needed` or "
            "`not_a_seal_date` otherwise.\n\n"
            "Locks everything up to the date sealed. Voucher numbers are made "
            "contiguous first. After this the database itself refuses to change "
            "any of it; a later fix is a correcting entry dated after the seal.\n\n"
            "Refused with 409 `ai_entries_unchecked` while any entry dated on or before "
            "the sign-off date is still marked as posted or changed by the assistant: a "
            "person checks them and uses `mark-reviewed` first. Unknown fields are "
            "refused with 400, so a misspelt `through` cannot sign off more than asked."
        ),
        request=SignOffSerializer,
        responses={200: BooksStatusSerializer},
    )
    def sign_off(self, request, client_id=None):
        client = self._client(request, client_id)
        payload = SignOffSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        books.sign_off(
            client,
            request.membership,
            through=payload.validated_data.get("through"),
            note=payload.validated_data["note"],
            strict=True,
        )
        return self._respond(request, client)

    @extend_schema(
        summary="Reopen signed-off books",
        request=RequiredNoteSerializer,
        responses={200: BooksStatusSerializer},
    )
    def reopen(self, request, client_id=None):
        client = self._client(request, client_id)
        payload = RequiredNoteSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        books.reopen(client, request.membership, note=payload.validated_data["note"])
        return self._respond(request, client)

    @extend_schema(
        summary="Mark the AI's entries as looked at",
        description=(
            "Clears the 'posted by the AI' / 'changed by the AI' markers on entries "
            "that are not yet signed off, once a CA has checked them."
        ),
        request=MarkReviewedSerializer,
        responses={200: MarkedStatusSerializer},
    )
    def mark_reviewed(self, request, client_id=None):
        client = self._client(request, client_id)
        if not has_permission(request.membership, "journal.correct") or not can_post(
            request.membership, client
        ):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("You cannot review this client's entries.")
        payload = MarkReviewedSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        wanted = payload.validated_data.get("marker")

        entries = JournalEntry.objects.filter(firm_id=client.firm_id, client=client).exclude(
            marker=EntryMarker.NONE
        )
        through = locked_through(client.pk)
        if through is not None:
            # Signed-off entries cannot be touched, and a marker on one is moot.
            entries = entries.filter(entry_date__gt=through)
        if wanted:
            entries = entries.filter(marker=wanted)
        only = payload.validated_data.get("entries")
        if only:
            entries = entries.filter(pk__in=only)
        with transaction.atomic():
            marked = entries.update(marker=EntryMarker.NONE)
            from classify.models import TransactionClassification

            if not only and wanted in (None, EntryMarker.AI_REVISED):
                TransactionClassification.objects.filter(
                    firm_id=client.firm_id,
                    transaction__bank_account__client=client,
                    ai_revised=True,
                ).update(ai_revised=False)
        return Response({**BooksStatusSerializer(self._status(request, client)).data, "marked": marked})
