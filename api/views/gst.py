"""GST reconciliation endpoints. Thin over ``gst.services``, which holds the rules.

Every route is under ``clients/{id}/gst/`` and resolves the client through
``get_visible_client``, so a client the caller cannot see is a 404 here as
everywhere. Runs, rows and decisions are then looked up *within that client*: an
id from another client, or another firm, is simply not found.
"""

from __future__ import annotations

import datetime
import json

from django.conf import settings
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status, viewsets
from rest_framework.exceptions import NotFound
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from api.pagination import DefaultPagination
from api.permissions import HasFirmPermission
from api.throttles import enforce
from classify.models import Party
from core.access import get_visible_client
from gst import books, corrections, filing, report, return_file, services, verify
from gst.lines import STATUSES as LINE_STATUSES
from gst.matching import ItcStatus, MatchKind, Section
from gst.models import (
    DecisionKind,
    FilingFrequency,
    GstRegistration,
    ReconMatch,
    ReconRun,
    RegistrationType,
    RunStatus,
)


class RegistrationSerializer(serializers.Serializer):
    id = serializers.UUIDField(read_only=True)
    gstin = serializers.CharField(max_length=15)
    state_code = serializers.CharField(read_only=True)
    portal_connected = serializers.BooleanField(read_only=True, help_text="The taxpayer has signed in to the GST portal and the session is still live.")
    portal_username = serializers.CharField(read_only=True, help_text="The portal username given at sign-in; empty when never connected.")
    portal_session_expires = serializers.DateTimeField(read_only=True, allow_null=True)
    registration_type = serializers.ChoiceField(
        choices=RegistrationType.choices, default=RegistrationType.REGULAR
    )
    filing_frequency = serializers.ChoiceField(
        choices=FilingFrequency.choices,
        default=FilingFrequency.MONTHLY,
        help_text="`quarterly` for a QRMP filer: GSTR-2B comes only for the last month of each quarter and covers all three.",
    )


class RegistrationUpdateSerializer(serializers.Serializer):
    filing_frequency = serializers.ChoiceField(choices=FilingFrequency.choices)


class RunCreateSerializer(serializers.Serializer):
    registration = serializers.UUIDField()
    period = serializers.RegexField(
        r"^\d{4}-(0[1-9]|1[0-2])$", help_text="Return month, e.g. 2026-08."
    )


class UploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    mapping = serializers.CharField(
        required=False,
        allow_blank=True,
        help_text='Optional JSON mapping a field to a header, e.g. {"gstin": "Vendor GST"}.',
    )

    def validate_file(self, upload):
        limit = settings.MAX_STATEMENT_UPLOAD_BYTES
        if upload.size == 0:
            raise serializers.ValidationError("The file is empty.")
        if upload.size > limit:
            raise serializers.ValidationError(f"The file is too large; the limit is {limit} bytes.")
        return upload


class RegisterRowSerializer(serializers.Serializer):
    """One bill of an uploaded register as it should read. Amounts in paise, positive for a credit note too."""

    supplier_name = serializers.CharField(max_length=255, allow_blank=True)
    gstin = serializers.CharField(max_length=15, allow_blank=True)
    invoice_no = serializers.CharField(max_length=64)
    invoice_date = serializers.DateField()
    taxable_paise = serializers.IntegerField(min_value=0, max_value=10**15)
    igst_paise = serializers.IntegerField(min_value=0, max_value=10**15)
    cgst_paise = serializers.IntegerField(min_value=0, max_value=10**15)
    sgst_paise = serializers.IntegerField(min_value=0, max_value=10**15)
    cess_paise = serializers.IntegerField(min_value=0, max_value=10**15)


class RegisterRowAddSerializer(RegisterRowSerializer):
    credit_note = serializers.BooleanField(required=False, default=False)
    rcm = serializers.BooleanField(required=False, default=False, help_text="Reverse charge: we pay the tax.")


class DecisionSerializer(serializers.Serializer):
    match = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=DecisionKind.choices)
    note = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)

    def validate_kind(self, value):
        if value == DecisionKind.EDIT:
            raise serializers.ValidationError("A correction has its own endpoint.")
        if value == DecisionKind.SIGN_OFF:
            raise serializers.ValidationError("Sign-off has its own endpoint.")
        return value


# ---------------------------------------------------------------------------
# Response shapes. Documentation only: the views return plain dictionaries
# (``gst.report.run_report``) and these describe exactly those, so the generated
# types match what is on the wire.
# ---------------------------------------------------------------------------

_KINDS = [k.value for k in MatchKind]
_ITC = [i.value for i in ItcStatus]
_SECTIONS = [s.value for s in Section]
_DECISIONS = [d.value for d in DecisionKind if d not in (DecisionKind.SIGN_OFF, DecisionKind.EDIT)]


class GstErrorSerializer(serializers.Serializer):
    code = serializers.CharField(
        help_text="Stable code: gst_rule (409), gst_file_unreadable (422), invalid (400), "
        "not_found (404), forbidden (403)."
    )
    detail = serializers.CharField(help_text="A sentence for a person; show it as it is.")


def _responses(ok, *, created=False, rule=False, unreadable=False) -> dict:
    out = {
        201 if created else 200: ok,
        400: GstErrorSerializer,
        403: GstErrorSerializer,
        404: GstErrorSerializer,
    }
    if rule:
        out[409] = GstErrorSerializer
    if unreadable:
        out[422] = GstErrorSerializer
    return out


_ERRORS = (
    "\n\nErrors are `{code, detail}`: `403 forbidden` (the role lacks the permission), "
    "`404 not_found` (no such client, run or row for the caller), `400 invalid` (the body has a "
    "`fields` object naming what is wrong)"
)
_RULE = (
    "; `409 gst_rule` (a reconciliation rule refused the step: the run is already signed off, "
    "or the message says what is missing or mismatched)"
)
_UNREADABLE = "; `422 gst_file_unreadable` (the file could not be read as a register or GSTR-2B)"


class RunListItemSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    registration = serializers.UUIDField(help_text="The GST registration (GSTIN) this run is for.")
    gstin = serializers.CharField()
    period_start = serializers.DateField(help_text="First day of the return month.")
    covers_from = serializers.DateField(help_text="First day the return covers: the month, or a quarterly filer's whole quarter.")
    covers_to = serializers.DateField(help_text="Last day the return covers.")
    status = serializers.ChoiceField(choices=RunStatus.choices)


class ReportRegistrationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    gstin = serializers.CharField()
    state_code = serializers.CharField(help_text="The first two digits of the GSTIN.")
    filing_frequency = serializers.ChoiceField(choices=FilingFrequency.choices)


class ReportInvoiceSerializer(serializers.Serializer):
    """One invoice as it stands in the purchase register (`book`) or GSTR-2B (`portal`)."""

    gstin = serializers.CharField(help_text="The supplier's GSTIN; may be blank or invalid.")
    invoice_no = serializers.CharField()
    invoice_date = serializers.DateField(allow_null=True)
    supplier_name = serializers.CharField()
    hsn = serializers.CharField()
    section = serializers.ChoiceField(
        choices=_SECTIONS,
        help_text="B2B invoice; CDN credit note (reduces credit); DN debit note (adds credit); "
        "IMPG import of goods; ISD credit from an Input Service Distributor.",
    )
    taxable_paise = serializers.IntegerField()
    igst_paise = serializers.IntegerField()
    cgst_paise = serializers.IntegerField()
    sgst_paise = serializers.IntegerField()
    cess_paise = serializers.IntegerField()
    rcm = serializers.BooleanField(help_text="Reverse charge.")


class ReportDecisionSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=_DECISIONS)
    note = serializers.CharField(allow_blank=True)
    at = serializers.DateTimeField(help_text="When the decision was recorded.")


class CorrectionWaySerializer(serializers.Serializer):
    how = serializers.ChoiceField(
        choices=corrections.HOWS,
        help_text="row: change the uploaded register's row (`id`); add_row: add it to that register; bill: change the booked bill (`id`); "
        "new_bill: book it; entry: booked as a journal or payment, changed there; changed: the bill has changed in the books since the "
        "register was taken from them.",
    )
    id = serializers.UUIDField(allow_null=True)
    run = serializers.UUIDField(allow_null=True, help_text="The reconciliation whose register it is.")
    twin = serializers.UUIDField(allow_null=True, required=False, help_text="The `match` of the line that is most likely the other half of this bill, kept apart by the supplier's GSTIN.")


class ReportEditSerializer(serializers.Serializer):
    note = serializers.CharField(help_text="What was corrected.")
    at = serializers.DateTimeField()


class ReportRowSerializer(serializers.Serializer):
    id = serializers.UUIDField(help_text="The match id; send it as `match` when recording a decision.")
    itc_status = serializers.ChoiceField(
        choices=_ITC,
        help_text="eligible; blocked (a section 17(5) category); not_eligible (not claimable on "
        "this evidence yet); rcm_on_payment (reverse charge, claimable after the tax is paid).",
    )
    eligible_paise = serializers.IntegerField(
        help_text="Credit claimable on this row with the latest decision applied; negative for a credit note."
    )
    ineligible_paise = serializers.IntegerField(
        help_text="Credit this row carries that is not claimable, with the latest decision applied."
    )
    cause = serializers.CharField(allow_blank=True, help_text="Why the row is in this group.")
    action = serializers.CharField(allow_blank=True, help_text="What the preparer should do about it.")
    timing = serializers.BooleanField(
        help_text="The difference is one of month, not an error (for example the supplier has not filed yet)."
    )
    differences = serializers.DictField(
        child=serializers.IntegerField(),
        help_text="Books minus GSTR-2B in paise, keyed by `taxable_paise`, `igst_paise`, "
        "`cgst_paise`, `sgst_paise`, `cess_paise`; only the heads that differ beyond rounding.",
    )
    book = ReportInvoiceSerializer(allow_null=True, help_text="Null when the invoice is only in GSTR-2B.")
    portal = ReportInvoiceSerializer(allow_null=True, help_text="Null when the invoice is only in the books.")
    decision = ReportDecisionSerializer(
        allow_null=True, help_text="The latest decision on this invoice; null if none. Notes do not count."
    )
    edits = ReportEditSerializer(many=True, help_text="Corrections made to the books' side here, oldest first.")


class ReportGroupSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=_KINDS)
    title = serializers.CharField(help_text="Show as sent. Groups arrive in the order a person should work them.")
    count = serializers.IntegerField()
    rows = ReportRowSerializer(many=True)


class ReportActionSerializer(serializers.Serializer):
    match = serializers.UUIDField(help_text="The row this action is about (a `rows[].id`).")
    text = serializers.CharField()


class ReportSummarySerializer(serializers.Serializer):
    counts = serializers.DictField(
        child=serializers.IntegerField(), help_text="Rows per group `kind`; groups with no rows are absent."
    )
    eligible_paise = serializers.IntegerField(help_text="Total eligible ITC, decisions applied.")
    blocked_paise = serializers.IntegerField(help_text="Credit in blocked categories (section 17(5)).")
    ineligible_paise = serializers.IntegerField(help_text="Other credit that is not claimable.")
    rcm_liability_paise = serializers.IntegerField(help_text="Reverse-charge tax payable on rows from the books.")
    unclaimed_in_2b_paise = serializers.IntegerField(
        help_text="Tax on invoices in GSTR-2B that are not in the books."
    )
    unresolved = serializers.IntegerField(
        help_text="Amount differences, tax-head differences and possible matches with no decision. "
        "Sign-off is refused while this is not 0."
    )


class ReportGstr3bLineSerializer(serializers.Serializer):
    code = serializers.CharField(help_text="GSTR-3B table 4 line: 4A(1), 4A(3), 4A(4), 4A(5), 4B(1) or 4D(2).")
    label = serializers.CharField()
    igst_paise = serializers.IntegerField()
    cgst_paise = serializers.IntegerField()
    sgst_paise = serializers.IntegerField()
    cess_paise = serializers.IntegerField()


class ReportLineSerializer(serializers.Serializer):
    """One document as the Excel working paper lists it. Amounts are negative for a credit note."""

    match = serializers.UUIDField(help_text="The match id; the same as a group row's `id`.")
    status = serializers.ChoiceField(choices=LINE_STATUSES)
    note = serializers.BooleanField(help_text="A credit note (or a debit note we raised), not an invoice.")
    supplier = serializers.CharField()
    supplier_key = serializers.CharField(help_text="One name per supplier, for supplier-wise totals.")
    gstin = serializers.CharField(allow_blank=True)
    number = serializers.CharField(allow_blank=True)
    portal_date = serializers.DateField(allow_null=True)
    books_date = serializers.DateField(allow_null=True)
    portal_taxable_paise = serializers.IntegerField(allow_null=True)
    portal_tax_paise = serializers.IntegerField(allow_null=True)
    books_taxable_paise = serializers.IntegerField(allow_null=True)
    books_tax_paise = serializers.IntegerField(allow_null=True)
    remarks = serializers.CharField(allow_blank=True, help_text="The accountant's own note where there is one.")
    source = serializers.CharField(allow_blank=True, help_text="Where in the books the row came from.")
    portal_rcm = serializers.BooleanField(allow_null=True)
    decision = serializers.CharField(allow_null=True, help_text="The kind of the latest decision, or null.")
    needs_decision = serializers.BooleanField(help_text="Sign-off is waiting for a decision on this line.")
    edit = CorrectionWaySerializer(allow_null=True, help_text="How the books' side is corrected; null when it is not.")


class RunReportSerializer(serializers.Serializer):
    """The reconciliation as data. The Excel working paper is laid out from this same dictionary."""

    id = serializers.UUIDField()
    registration = ReportRegistrationSerializer()
    period_start = serializers.DateField(help_text="First day of the return month.")
    covers_from = serializers.DateField(help_text="First day the return covers: the month, or a quarterly filer's whole quarter.")
    covers_to = serializers.DateField(help_text="Last day the return covers.")
    status = serializers.ChoiceField(choices=RunStatus.choices)
    signed_off_at = serializers.DateTimeField(allow_null=True)
    has_register = serializers.BooleanField(help_text="The purchase register has been uploaded, or taken from the books.")
    register_from_books = serializers.BooleanField(help_text="The register is the books' own purchase bills, not a file.")
    register_note = serializers.CharField(allow_blank=True, help_text="A warning when no invoice in the register falls in the run's period; empty otherwise.")
    register_rows = serializers.IntegerField(help_text="Invoices in the register.")
    has_portal = serializers.BooleanField(help_text="GSTR-2B is here, uploaded or fetched.")
    portal_rows = serializers.IntegerField(help_text="Invoices in the GSTR-2B.")
    portal_fetched = serializers.BooleanField(help_text="It was fetched from the GST portal, not uploaded.")
    summary = ReportSummarySerializer()
    gstr3b = ReportGstr3bLineSerializer(
        many=True, help_text="Indicative GSTR-3B table 4, not the return. Always all six lines, in order."
    )
    groups = ReportGroupSerializer(many=True)
    actions = ReportActionSerializer(
        many=True, help_text="Rows with an action and no decision, matched rows excluded."
    )
    lines = ReportLineSerializer(many=True, help_text="Every document of the run, as the Excel working paper lists them.")


class UploadResultSerializer(serializers.Serializer):
    rows = serializers.IntegerField(help_text="Rows read from the file; they replace any earlier upload.")
    run = RunReportSerializer()


class BooksLoadResultSerializer(serializers.Serializer):
    rows = serializers.IntegerField(help_text="Bills of the month taken into the register; they replace any earlier register.")
    unassigned = serializers.IntegerField(
        help_text="Bills of the month booked with no GSTIN of the client's, left out because the client has several registrations."
    )
    run = RunReportSerializer()


def _run_of(client, run_id) -> ReconRun:
    run = (
        ReconRun.objects.filter(client=client, pk=run_id)
        .select_related("registration", "client")
        .first()
    )
    if run is None:
        raise NotFound("No such reconciliation.")
    return run


def _registration_data(reg: GstRegistration) -> dict:
    return {
        "id": str(reg.pk),
        "gstin": reg.gstin,
        "state_code": reg.state_code,
        "registration_type": reg.registration_type,
        "filing_frequency": reg.filing_frequency,
        "portal_connected": services.portal_connected(reg),
        "portal_username": reg.portal_username,
        "portal_session_expires": reg.portal_session_expires,
    }


@extend_schema(tags=["gst"])
class RegistrationViewSet(viewsets.GenericViewSet):
    """The GSTINs a client holds. Each is reconciled and reported separately."""

    serializer_class = RegistrationSerializer
    permission_classes = [HasFirmPermission]
    pagination_class = DefaultPagination
    required_permission = {"GET": "gst.view", "POST": "gst.prepare", "PATCH": "gst.prepare", "DELETE": "gst.prepare"}

    @extend_schema(
        summary="List the client's GSTINs",
        description="Active registrations, paginated. Requires `gst.view`." + _ERRORS + ".",
        responses={200: RegistrationSerializer, 403: GstErrorSerializer, 404: GstErrorSerializer},
    )
    def list(self, request, client_id=None):
        client = get_visible_client(request, client_id)
        regs = GstRegistration.objects.filter(client=client, is_active=True)
        page = self.paginate_queryset(regs)
        return self.get_paginated_response([_registration_data(r) for r in page])

    @extend_schema(
        summary="Add a GSTIN for the client",
        description=(
            "The state code is read from the GSTIN. Requires `gst.prepare`." + _ERRORS + _RULE
            + " (not a valid GSTIN, or already registered for this client)."
        ),
        request=RegistrationSerializer,
        responses=_responses(RegistrationSerializer, created=True, rule=True),
    )
    def create(self, request, client_id=None):
        client = get_visible_client(request, client_id)
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        reg = services.add_registration(
            client,
            payload.validated_data["gstin"],
            payload.validated_data["registration_type"],
            payload.validated_data["filing_frequency"],
        )
        return Response(_registration_data(reg), status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Change how often a GSTIN files",
        description=(
            "Monthly or quarterly (QRMP). A quarterly filer's runs are for the last month of a quarter and read the books over the "
            "whole quarter. Runs already started keep their rows until their register is loaded again. Requires `gst.prepare`."
            + _ERRORS + "."
        ),
        request=RegistrationUpdateSerializer,
        responses={200: RegistrationSerializer, 400: GstErrorSerializer, 403: GstErrorSerializer, 404: GstErrorSerializer},
    )
    def partial_update(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        reg = GstRegistration.objects.filter(client=client, is_active=True, pk=pk).first()
        if reg is None:
            raise NotFound("No such GST registration for this client.")
        payload = RegistrationUpdateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        return Response(_registration_data(services.set_filing_frequency(reg, payload.validated_data["filing_frequency"])))

    @extend_schema(
        summary="Remove a GSTIN from the client",
        description=(
            "The GSTIN is hidden, not erased: its reconciliations stay on file and return if the same GSTIN is added again. "
            "Refused (409) while a reconciliation for it is signed off. Requires `gst.prepare`." + _ERRORS + _RULE + "."
        ),
        responses={204: None, 403: GstErrorSerializer, 404: GstErrorSerializer, 409: GstErrorSerializer},
    )
    def destroy(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        reg = GstRegistration.objects.filter(client=client, is_active=True, pk=pk).first()
        if reg is None:
            raise NotFound("No such GST registration for this client.")
        services.remove_registration(reg)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=["gst"])
class RunViewSet(viewsets.GenericViewSet):
    """One GSTIN's reconciliation for one return month."""

    serializer_class = RunCreateSerializer
    pagination_class = None
    permission_classes = [HasFirmPermission]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    required_permission = {"GET": "gst.view", "POST": "gst.prepare", "PUT": "gst.prepare", "DELETE": "gst.prepare"}

    @extend_schema(
        summary="List a client's reconciliation runs",
        description=(
            "A plain array, not paginated; `registration` narrows it to one GSTIN. Requires "
            "`gst.view`." + _ERRORS + "."
        ),
        parameters=[
            OpenApiParameter("registration", OpenApiTypes.UUID, description="Only this registration's runs.")
        ],
        responses={200: RunListItemSerializer(many=True), 403: GstErrorSerializer, 404: GstErrorSerializer},
    )
    def list(self, request, client_id=None):
        client = get_visible_client(request, client_id)
        # The runs of a GSTIN that has been removed are not listed; they come back with it.
        runs = ReconRun.objects.filter(client=client, registration__is_active=True).select_related("registration")
        if reg := request.query_params.get("registration"):
            runs = runs.filter(registration_id=reg)
        return Response(
            [
                {
                    "id": str(r.pk),
                    "registration": str(r.registration_id),
                    "gstin": r.registration.gstin,
                    "period_start": r.period_start.isoformat(),
                    "covers_from": r.covers[0].isoformat(),
                    "covers_to": (r.covers[1] - datetime.timedelta(days=1)).isoformat(),
                    "status": r.status,
                }
                for r in runs
            ]
        )

    @extend_schema(
        summary="Start (or open) the reconciliation for one GSTIN and month",
        description=(
            "Idempotent: asking again for the same registration and month returns the existing "
            "run's report. Requires `gst.prepare`." + _ERRORS + "."
        ),
        request=RunCreateSerializer,
        responses={
            201: RunReportSerializer,
            400: GstErrorSerializer,
            403: GstErrorSerializer,
            404: GstErrorSerializer,
        },
    )
    def create(self, request, client_id=None):
        client = get_visible_client(request, client_id)
        payload = self.get_serializer(data=request.data)
        payload.is_valid(raise_exception=True)
        reg = GstRegistration.objects.filter(
            client=client, pk=payload.validated_data["registration"]
        ).first()
        if reg is None:
            raise NotFound("No such GST registration for this client.")
        year, month = payload.validated_data["period"].split("-")
        run = services.get_or_create_run(reg, datetime.date(int(year), int(month), 1), request.user)
        return Response(report.run_report(_run_of(client, run.pk)), status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="The reconciliation report",
        description=(
            "The whole run as data: headline figures, GSTR-3B table 4, the groups of invoices "
            "and what to do next. The Excel working paper is built from this same report. "
            "Requires `gst.view`." + _ERRORS + "."
        ),
        responses={200: RunReportSerializer, 403: GstErrorSerializer, 404: GstErrorSerializer},
    )
    def retrieve(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        return Response(report.run_report(_run_of(client, pk)))

    @extend_schema(
        summary="Delete a reconciliation",
        description=(
            "For a run started by mistake or for the wrong month. Its rows and matches go with it, and so do the files it was "
            "built from unless another reconciliation uses the same file. `409 gst_rule` when the run is signed off or has any "
            "decision recorded (decisions are kept for good). Requires `gst.prepare`." + _ERRORS + _RULE + "."
        ),
        responses={204: None, 403: GstErrorSerializer, 404: GstErrorSerializer, 409: GstErrorSerializer},
    )
    def destroy(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        services.delete_run(_run_of(client, pk))
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _upload(self, request, client_id, pk, loader):
        enforce(request, self, "upload")
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        payload = UploadSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        upload = payload.validated_data["file"]
        kwargs = {}
        if loader is services.load_register and payload.validated_data.get("mapping"):
            try:
                kwargs["mapping"] = json.loads(payload.validated_data["mapping"])
            except ValueError as exc:
                raise serializers.ValidationError({"mapping": "Not valid JSON."}) from exc
        count = loader(run, upload.read(), upload.name, request.user, **kwargs)
        return Response({"rows": count, "run": report.run_report(run)})

    @extend_schema(
        request={"multipart/form-data": UploadSerializer},
        summary="Upload the purchase register",
        description=(
            "Replaces the run's register rows. `file` is Excel or CSV; `mapping` is optional JSON "
            "naming which header holds which field. Requires `gst.prepare`." + _ERRORS + _RULE + _UNREADABLE
            + "."
        ),
        responses=_responses(UploadResultSerializer, rule=True, unreadable=True),
    )
    def register(self, request, client_id=None, pk=None):
        return self._upload(request, client_id, pk, services.load_register)

    @extend_schema(
        request=None,
        summary="Take the purchase register from the books",
        description=(
            "Builds the run's register from the month's purchase bills and the debit notes that reverse purchases, "
            "instead of an uploaded file, so what is matched against GSTR-2B is exactly what the books hold. Bills "
            "belong to the registration they were booked under; with one registration, bills booked with none belong "
            "to it. Replaces any earlier register. Requires `gst.prepare`." + _ERRORS + _RULE + "."
        ),
        responses=_responses(BooksLoadResultSerializer, rule=True),
    )
    def register_from_books(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        loaded = books.load_register_from_books(run, request.user)
        run.refresh_from_db()
        return Response({"rows": loaded.rows, "unassigned": loaded.unassigned, "run": report.run_report(run)})

    @extend_schema(
        request={"multipart/form-data": UploadSerializer},
        summary="Upload GSTR-2B (JSON or Excel)",
        description=(
            "Replaces the run's GSTR-2B rows. A JSON file must be this GSTIN's and this month's "
            "return (`409 gst_rule` otherwise). Requires `gst.prepare`." + _ERRORS + _RULE + _UNREADABLE + "."
        ),
        responses=_responses(UploadResultSerializer, rule=True, unreadable=True),
    )
    def portal(self, request, client_id=None, pk=None):
        return self._upload(request, client_id, pk, services.load_portal)

    @extend_schema(
        request=None,
        summary="Fetch GSTR-2B from the GST portal",
        description=(
            "Downloads this return's GSTR-2B through the taxpayer's portal session and loads it as an uploaded file would be, "
            "replacing any earlier GSTR-2B. `409 gst_rule` when the taxpayer has not connected or the session has ended (sign in "
            "again), the portal has no GSTR-2B for the month yet, or the run is signed off. Requires `gst.prepare`." + _ERRORS + _RULE + "."
        ),
        responses=_responses(UploadResultSerializer, rule=True),
    )
    def portal_fetch(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        enforce(request, self, "gstportal")
        count = services.fetch_portal(run, request.user)
        run.refresh_from_db()
        return Response({"rows": count, "run": report.run_report(run)})

    @extend_schema(
        request=None,
        summary="Match the register against GSTR-2B",
        description=(
            "Rebuilds the matches from the two uploads; earlier decisions are kept because they "
            "follow the invoice, not the row. Requires `gst.prepare`." + _ERRORS + _RULE
            + " (either upload is missing, or the run is signed off)."
        ),
        responses=_responses(RunReportSerializer, rule=True),
    )
    def reconcile(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        services.reconcile_run(run)
        return Response(report.run_report(run))

    @extend_schema(
        request=RegisterRowSerializer,
        summary="Correct a bill in the uploaded register",
        description=(
            "Changes one row of the register uploaded to this run, writes down what it was, and matches again. The file it came from is "
            "not changed, and uploading a register again replaces the correction. A decision made on the old figures ends. Requires "
            "`gst.prepare`." + _ERRORS + _RULE + " (the register comes from the books, the GSTIN is not valid, or nothing was changed)."
        ),
        responses=_responses(RunReportSerializer, rule=True),
    )
    def change_row(self, request, client_id=None, pk=None, row_id=None):
        run = _run_of(get_visible_client(request, client_id), pk)
        payload = RegisterRowSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        corrections.change_row(run, row_id, dict(payload.validated_data), request.user)
        return Response(report.run_report(run))

    @extend_schema(
        request=RegisterRowAddSerializer,
        summary="Add a bill to the uploaded register",
        description="For a bill in GSTR-2B that the uploaded register left out. Matches again. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        responses=_responses(RunReportSerializer, rule=True),
    )
    def add_row(self, request, client_id=None, pk=None):
        run = _run_of(get_visible_client(request, client_id), pk)
        payload = RegisterRowAddSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        values = dict(payload.validated_data)
        corrections.add_row(run, values, request.user, credit_note=values.pop("credit_note"))
        return Response(report.run_report(run))

    @extend_schema(
        request=DecisionSerializer,
        summary="Record a decision about one invoice",
        description=(
            "Appends a decision; the latest one on an invoice stands. `kind` is one of "
            "`accept_match`, `claim_itc`, `disallow_itc`, `defer`, `note` (`sign_off` is refused "
            "with `400 invalid`; signing off has its own endpoint). Requires `gst.prepare`."
            + _ERRORS + _RULE + " (the kind does not apply to that row's group, or the run is signed off)."
        ),
        responses=_responses(RunReportSerializer, rule=True),
    )
    def decide(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        payload = DecisionSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        match = ReconMatch.objects.filter(run=run, pk=payload.validated_data["match"]).first()
        if match is None:
            raise NotFound("No such row in this reconciliation.")
        services.decide(
            run, match, payload.validated_data["kind"], payload.validated_data["note"], request.user
        )
        return Response(report.run_report(run))

    @extend_schema(
        summary="Download the Excel working paper",
        description="An .xlsx built from the run report. Requires `gst.view`." + _ERRORS + ".",
        responses={
            (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): OpenApiTypes.BINARY,
            403: GstErrorSerializer,
            404: GstErrorSerializer,
        },
    )
    def export(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        response = HttpResponse(
            report.working_paper(run),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="gst-reconciliation-{run.period_start:%Y-%m}.xlsx"'
        )
        return response


@extend_schema(tags=["gst"])
class RunSignOffView(viewsets.GenericViewSet):
    """Signing a reconciliation off. The lead's or an administrator's act."""

    serializer_class = RunReportSerializer
    permission_classes = [HasFirmPermission]
    required_permission = "gst.sign_off"

    @extend_schema(
        request=None,
        summary="Sign the reconciliation off",
        description=(
            "Locks the run. Requires `gst.sign_off` and, beyond the permission, being the client's "
            "lead or a firm administrator: a role that holds the permission can still get "
            "`403 forbidden`." + _ERRORS + _RULE
            + " (nothing has been matched yet, rows still need a decision, or already signed off)."
        ),
        responses=_responses(RunReportSerializer, rule=True),
    )
    def create(self, request, client_id=None, pk=None):
        client = get_visible_client(request, client_id)
        run = _run_of(client, pk)
        services.sign_off_run(run, request.user, request.membership)
        return Response(report.run_report(run))


class GstinCheckRequestSerializer(serializers.Serializer):
    party = serializers.UUIDField(required=False, help_text="Check this party's GSTIN and compare the portal's names with the party.")
    gstin = serializers.CharField(required=False, max_length=15, help_text="Or a GSTIN typed in.")
    refresh = serializers.BooleanField(required=False, default=False, help_text="Ask the portal again instead of reusing an answer under 30 days old.")

    def validate(self, data):
        if not data.get("party") and not data.get("gstin"):
            raise serializers.ValidationError("Give a party or a GSTIN.")
        return data


class GstinCheckSerializer(serializers.Serializer):
    gstin = serializers.CharField()
    outcome = serializers.ChoiceField(choices=["found", "not_found", "unavailable"])
    status = serializers.CharField(help_text="The portal's registration status, lower-cased: active, cancelled, suspended...")
    details = serializers.DictField(help_text="legal_name, trade_name, registration_type, address, state, pincode, registered_on, cancelled_on.")
    checked_at = serializers.DateTimeField(allow_null=True)
    from_cache = serializers.BooleanField(help_text="True when this is an earlier answer, reused or the last known after a failed attempt.")
    provider = serializers.CharField()
    message = serializers.CharField(help_text="A sentence for a person when the check could not be made or found nothing; else empty.")
    party_name = serializers.CharField(allow_blank=True, help_text="The party's name in the books (empty when a GSTIN was typed).")
    name_matches = serializers.BooleanField(allow_null=True, help_text="Whether the portal's names fit the party's; null when there was nothing to compare.")
    cancelled = serializers.BooleanField(help_text="The portal shows the registration cancelled or suspended.")


@extend_schema(tags=["gst"])
class GstinCheckView(viewsets.GenericViewSet):
    """Ask the GST portal (through the configured provider) about a GSTIN. Informs; changes nothing."""

    serializer_class = GstinCheckSerializer
    permission_classes = [HasFirmPermission]
    pagination_class = None
    # A check is a live, paid call to the provider that spends the firm's monthly allowance and writes the cache: preparing, not viewing.
    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}

    @extend_schema(
        request=GstinCheckRequestSerializer,
        summary="Check a GSTIN against the GST portal",
        description=(
            "Returns what the portal says (names, status, address) beside the party's name in the books. An answer under 30 days old "
            "is reused unless `refresh`; a firm has a monthly allowance of live checks. Nothing in the books changes. When the portal "
            "cannot be reached the last answer is returned with `from_cache` and a `message`. Requires `gst.prepare`: a check is a live, paid call." + _ERRORS + _RULE
            + " (not a valid GSTIN, or the month's allowance is used up)."
        ),
        responses=_responses(GstinCheckSerializer, rule=True),
    )
    def create(self, request, client_id=None):
        client = get_visible_client(request, client_id)
        payload = GstinCheckRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        enforce(request, self, "gstverify")
        party = None
        gstin = data.get("gstin", "")
        if data.get("party"):
            party = Party.objects.filter(client=client, pk=data["party"]).first()
            if party is None:
                raise NotFound("No such party for this client.")
            gstin = party.gstin
            if not gstin:
                raise services.GstError(f"{party.canonical_name} has no GSTIN to check.")
        try:
            result = verify.check_gstin(client.firm_id, gstin, refresh=data["refresh"])
        except verify.GstinCheckRefused as exc:
            raise services.GstError(str(exc)) from exc
        compared = verify.compare_with_party(result, party.canonical_name) if party else {
            "name_matches": None, "cancelled": result.status in ("cancelled", "suspended"),
        }
        return Response({
            "gstin": result.gstin, "outcome": result.outcome, "status": result.status, "details": result.details,
            "checked_at": result.checked_at, "from_cache": result.from_cache, "provider": result.provider,
            "message": result.message, "party_name": party.canonical_name if party else "", **compared,
        })


class PortalOtpRequestSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=100, help_text="The username the taxpayer uses on the GST portal (never the password).")


class PortalVerifySerializer(PortalOtpRequestSerializer):
    otp = serializers.RegexField(r"^\d{4,8}$", help_text="The OTP the portal sent to the taxpayer.")


@extend_schema(tags=["gst"])
class PortalConnectViewSet(viewsets.GenericViewSet):
    """Signing a GSTIN in to the GST portal through the provider: an OTP to the taxpayer, then a session of some hours."""

    serializer_class = RegistrationSerializer
    permission_classes = [HasFirmPermission]
    pagination_class = None
    required_permission = {"POST": "gst.prepare", "DELETE": "gst.prepare"}

    def _reg(self, request, client_id, pk) -> GstRegistration:
        client = get_visible_client(request, client_id)
        reg = GstRegistration.objects.filter(client=client, is_active=True, pk=pk).first()
        if reg is None:
            raise NotFound("No such GST registration for this client.")
        return reg

    @extend_schema(
        request=PortalOtpRequestSerializer,
        summary="Send the taxpayer an OTP from the GST portal",
        description=(
            "Step one of connecting. The taxpayer must have enabled API access on the portal (View Profile, Manage API Access). "
            "Requires `gst.prepare`." + _ERRORS + _RULE + " (the portal or provider refused)."
        ),
        responses={204: None, 400: GstErrorSerializer, 403: GstErrorSerializer, 404: GstErrorSerializer, 409: GstErrorSerializer},
    )
    def otp(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        payload = PortalOtpRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        services.portal_start(reg, payload.validated_data["username"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=PortalVerifySerializer,
        summary="Finish connecting with the OTP",
        description="Step two. The session is kept encrypted and renewed when used. Requires `gst.prepare`." + _ERRORS + _RULE + " (wrong OTP, or refused).",
        responses=_responses(RegistrationSerializer, rule=True),
    )
    def verify(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        payload = PortalVerifySerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        services.portal_finish(reg, payload.validated_data["username"], payload.validated_data["otp"])
        return Response(_registration_data(reg))

    @extend_schema(
        summary="Disconnect from the GST portal",
        description="Forgets the stored session and username. Requires `gst.prepare`." + _ERRORS + ".",
        responses={204: None, 403: GstErrorSerializer, 404: GstErrorSerializer},
    )
    def destroy(self, request, client_id=None, pk=None):
        services.portal_disconnect(self._reg(request, client_id, pk))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ReturnFileSerializer(serializers.Serializer):
    filename = serializers.CharField()
    added_at = serializers.DateTimeField()
    sales = serializers.IntegerField(help_text="Invoices, notes and rate-wise totals in it.")
    books_empty = serializers.BooleanField(help_text="The books hold no sales for the period, so there was nothing to compare.")
    differences = serializers.ListField(child=serializers.CharField(), help_text="Where the file and the books disagree. Does not stop an upload.")
    extra_tables = serializers.ListField(child=serializers.CharField(), help_text="Tables the books cannot fill, such as exports.")


class AttachFileSerializer(serializers.Serializer):
    file = serializers.FileField(help_text="The GSTR-1 JSON exported from Tally.")


class Gstr1FilingSerializer(serializers.Serializer):
    file = ReturnFileSerializer(allow_null=True, help_text="The Tally return file that is sent instead of the books' return, if one is attached.")
    enabled = serializers.BooleanField(help_text="Whether this server writes returns to the portal at all.")
    status = serializers.CharField(allow_blank=True, help_text="Blank before anything is sent; then UPLOADED, PROCEEDED, FILED; CLEARED after the portal's copy was thrown away.")
    uploaded_at = serializers.DateTimeField(allow_null=True)
    filed_at = serializers.DateTimeField(allow_null=True)
    ack_num = serializers.CharField(allow_blank=True)
    is_nil = serializers.BooleanField(help_text="A nil return: nothing to report.")
    nil_possible = serializers.BooleanField(help_text="The books hold no sales for the period, so it can be filed as a nil return.")
    books_changed = serializers.BooleanField(help_text="The books no longer match what was uploaded.")
    portal_state = serializers.CharField(required=False, help_text="`processed`, `pending` or `errors`, after a check.")
    errors = serializers.ListField(child=serializers.CharField(), required=False)
    is_iff = serializers.BooleanField(help_text="A quarterly filer's first or second month: what is sent is an IFF, of sales to registered buyers only.")
    carried = serializers.ListField(child=serializers.DictField(), help_text="What this return amends or adds of earlier periods: `what`, `month`, `how`.")
    remarks = serializers.ListField(child=serializers.CharField(), help_text="What could not be carried, and why.")
    differences = serializers.ListField(child=serializers.CharField(), required=False, help_text="Portal against books.")
    notes = serializers.ListField(child=serializers.CharField(), required=False, help_text="Tables 12 and 13 against the books. Does not stop filing.")
    summary = serializers.ListField(child=serializers.DictField(), required=False, help_text="The portal's section totals.")


class PanSerializer(serializers.Serializer):
    pan = serializers.RegexField(r"^[A-Z]{5}[0-9]{4}[A-Z]$", help_text="The authorised signatory's PAN. Not stored.")


class FileGstr1Serializer(PanSerializer):
    otp = serializers.RegexField(r"^\d{4,8}$", help_text="The EVC OTP the portal sent the signatory.")
    gstin = serializers.CharField(max_length=15, help_text="The GSTIN being filed, repeated to confirm it.")


class _FilingBase(viewsets.GenericViewSet):
    serializer_class = Gstr1FilingSerializer
    permission_classes = [HasFirmPermission]
    pagination_class = None

    def _reg(self, request, client_id, pk) -> GstRegistration:
        client = get_visible_client(request, client_id)
        reg = GstRegistration.objects.filter(client=client, is_active=True, pk=pk).first()
        if reg is None:
            raise NotFound("No such GST registration for this client.")
        return reg


_FILING = {"responses": _responses(Gstr1FilingSerializer, rule=True)}


@extend_schema(tags=["gst"])
class Gstr1UploadViewSet(_FilingBase):
    """Sending a month's GSTR-1 to the portal and seeing that the portal holds what the books hold. Files nothing."""

    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}

    @extend_schema(summary="How far the month's GSTR-1 has got", description="Requires `gst.view`." + _ERRORS + ".", **_FILING)
    def retrieve(self, request, client_id=None, pk=None, month=None):
        return Response(filing.state(self._reg(request, client_id, pk), month))

    @extend_schema(
        request=None, summary="Upload the month's GSTR-1 to the portal",
        description="Saves the invoices on the portal; files nothing. Refused while anything blocks it. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def upload(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(filing.upload(reg, month, request.user))

    @extend_schema(
        request=None, summary="Compare what the portal holds with the books",
        description="Whether the portal has processed the upload, and every invoice that differs. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def check(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(filing.check(reg, month, request.user))

    @extend_schema(
        request=None, summary="Have the portal make the GSTR-1 summary",
        description="Only when the portal agrees with the books. Returns the portal's section totals to read before filing. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def proceed(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(filing.proceed(reg, month, request.user))

    @extend_schema(
        request=None, summary="Make a nil GSTR-1 ready to file",
        description="For a period with no sales at all. Refused when the books or the portal hold any. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def nil(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(filing.prepare_nil(reg, month, request.user))


@extend_schema(tags=["gst"])
class Gstr1SourceViewSet(_FilingBase):
    """Which return is sent: the books' own, or a file Tally made."""

    parser_classes = [MultiPartParser, FormParser]
    required_permission = "gst.prepare"

    @extend_schema(
        request={"multipart/form-data": AttachFileSerializer}, summary="Send a GSTR-1 file made in Tally instead of the books' return",
        description="Keeps the JSON file for this GSTIN and period and compares it with the books. Sends nothing. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def attach(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "upload")
        body = AttachFileSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        upload = body.validated_data["file"]
        if upload.size > return_file.MAX_BYTES:
            raise services.GstError("The file is larger than 5 MB.")
        return Response(filing.attach_file(reg, month, upload.read(), upload.name, request.user))

    @extend_schema(
        request=None, summary="Go back to the books' return",
        description="Removes the attached file. Requires `gst.prepare`." + _ERRORS + _RULE + ".", responses=_responses(Gstr1FilingSerializer, rule=True),
    )
    def remove(self, request, client_id=None, pk=None, month=None):
        return Response(filing.remove_file(self._reg(request, client_id, pk), month, request.user))


@extend_schema(tags=["gst"])
class Gstr1FileViewSet(_FilingBase):
    """Filing: the signatory's OTP, then the return. The lead's or an administrator's act, and it cannot be undone."""

    required_permission = "gst.sign_off"

    @extend_schema(
        request=None, summary="Clear the portal's saved copy of the GSTR-1",
        description="Throws away everything saved and not filed on the portal for the period, including what was typed there. Requires `gst.sign_off` and being the client's lead or a firm administrator." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def clear(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(filing.clear(reg, month, request.user, request.membership))

    @extend_schema(
        request=PanSerializer, summary="Send the signatory the filing OTP",
        description="Requires `gst.sign_off` and being the client's lead or a firm administrator." + _ERRORS + _RULE + ".",
        responses={204: None, 400: GstErrorSerializer, 403: GstErrorSerializer, 404: GstErrorSerializer, 409: GstErrorSerializer},
    )
    def evc(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        body = PanSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        filing.request_evc(reg, month, body.validated_data["pan"], request.membership)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=FileGstr1Serializer, summary="File the GSTR-1",
        description="Files the return with the signatory's OTP. It cannot be undone. Requires `gst.sign_off` and being the client's lead or a firm administrator." + _ERRORS + _RULE + ".",
        **_FILING,
    )
    def file(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        body = FileGstr1Serializer(data=request.data)
        body.is_valid(raise_exception=True)
        return Response(filing.file(reg, month, user=request.user, membership=request.membership, **body.validated_data))
