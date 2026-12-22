"""The sales reconciliation: books against the GSTR-1 on the portal, and that against the GSTR-3B. Thin over ``gst.sales_recon``."""

from __future__ import annotations

from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from api.throttles import enforce
from api.views.gst import _ERRORS, _RULE, CorrectionWaySerializer, _FilingBase, _responses
from gst import gstr1_return, sales_recon, sales_workbook
from gst.models import SalesDecisionKind

_KINDS = [(k.value, k.label) for k in SalesDecisionKind if k != SalesDecisionKind.SIGN_OFF]


class SalesSideSerializer(serializers.Serializer):
    """One side's figures, in paise; a credit note is negative."""

    taxable = serializers.IntegerField()
    igst = serializers.IntegerField()
    cgst = serializers.IntegerField()
    sgst = serializers.IntegerField()
    cess = serializers.IntegerField()
    number = serializers.CharField(required=False)
    date = serializers.DateField(required=False, allow_null=True)
    gstin = serializers.CharField(required=False, allow_blank=True)
    pos = serializers.CharField(required=False, allow_blank=True, help_text="State of supply, as a two-digit code.")
    supply = serializers.CharField(required=False, allow_blank=True, help_text="The portal's supply type: R, SEWP, SEWOP, DE, EXP.")
    count = serializers.IntegerField(required=False, help_text="For documents issued, in place of amounts.")


class SalesDecisionSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=_KINDS)
    note = serializers.CharField(allow_blank=True)
    at = serializers.DateTimeField()


class SalesLineSerializer(serializers.Serializer):
    id = serializers.CharField()
    group = serializers.ChoiceField(choices=["document", "total", "gstr3b", "info"], help_text="In a `gstr3b` line, `ours` is what the GSTR-1 comes to and `portal` the GSTR-3B as filed.")
    what = serializers.CharField()
    party = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=list(sales_recon.STATUSES))
    ours = SalesSideSerializer(allow_null=True)
    portal = SalesSideSerializer(allow_null=True)
    differences = serializers.ListField(child=serializers.CharField())
    cause = serializers.CharField(allow_blank=True)
    action = serializers.CharField(allow_blank=True)
    edit = CorrectionWaySerializer(allow_null=True, help_text="How our side is corrected: the sale's own bill, or a new one.")
    kinds = serializers.ListField(child=serializers.ChoiceField(choices=_KINDS), help_text="The decisions that apply.")
    decision = SalesDecisionSerializer(allow_null=True)
    decision_stale = serializers.BooleanField(help_text="It was decided before, but the figures have changed since.")
    remark = serializers.CharField(allow_blank=True)
    einvoice = serializers.BooleanField(default=False, help_text="The sale's e-invoice stands.")
    needs_decision = serializers.BooleanField()


class SalesTotalSerializer(serializers.Serializer):
    taxable = serializers.IntegerField()
    tax = serializers.IntegerField()


class SalesTotalsSerializer(serializers.Serializer):
    ours = SalesTotalSerializer()
    gstr1 = SalesTotalSerializer(allow_null=True)
    gstr1_for_3b = SalesTotalSerializer(allow_null=True, help_text="What the GSTR-1 comes to in GSTR-3B table 3.1.")
    gstr3b = SalesTotalSerializer(allow_null=True, help_text="Table 3.1 as filed; null until it is.")


class FiledSerializer(serializers.Serializer):
    ack_num = serializers.CharField(allow_blank=True)
    filed_on = serializers.DateField(allow_null=True)


class RegistrationRefSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    gstin = serializers.CharField()


class Gstr3bRowSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    books = SalesSideSerializer()
    gstr1 = SalesSideSerializer()
    filed = SalesSideSerializer(allow_null=True)


class SalesReconSerializer(serializers.Serializer):
    month = serializers.CharField()
    registration = RegistrationRefSerializer()
    fetched = serializers.BooleanField(help_text="False until the returns are fetched; then nothing below is present.")
    source = serializers.ChoiceField(choices=["books", "file"], required=False, help_text="`file` when a Tally return file is attached to the period.")
    covers = serializers.ListField(child=serializers.CharField(), required=False)
    filed = FiledSerializer(allow_null=True, required=False)
    filed_3b = FiledSerializer(allow_null=True, required=False)
    gstr3b_unread = serializers.BooleanField(required=False, help_text="The portal would not give the GSTR-3B; the remarks say why.")
    iff = serializers.ListField(child=serializers.CharField(), required=False)
    fetched_at = serializers.DateTimeField(required=False)
    status = serializers.ChoiceField(choices=["draft", "signed_off"], required=False)
    signed_off_at = serializers.DateTimeField(allow_null=True, required=False)
    changed_since_sign_off = serializers.BooleanField(required=False)
    undecided = serializers.IntegerField(required=False)
    counts = serializers.DictField(child=serializers.IntegerField(), required=False)
    totals = SalesTotalsSerializer(required=False)
    lines = SalesLineSerializer(many=True, required=False)
    gstr3b = Gstr3bRowSerializer(many=True, required=False)
    gstr3b_basis = serializers.ChoiceField(choices=["portal", "tables"], required=False, help_text="Whether the GSTR-1's side of the GSTR-3B is the portal's own working or the tables added up.")
    remarks = serializers.ListField(child=serializers.CharField(), required=False)


class SalesPeriodSerializer(SalesTotalsSerializer):
    month = serializers.CharField()
    covers = serializers.ListField(child=serializers.CharField())
    fetched = serializers.BooleanField()
    fetched_at = serializers.DateTimeField(allow_null=True)
    source = serializers.ChoiceField(choices=["books", "file"])
    status = serializers.CharField(allow_blank=True)
    undecided = serializers.IntegerField()
    gstr1_filed = serializers.BooleanField()
    gstr3b_filed = serializers.BooleanField()
    gstr3b_unread = serializers.BooleanField()
    changed_since_sign_off = serializers.BooleanField()


class SalesYearSerializer(serializers.Serializer):
    start = serializers.IntegerField()
    registration = RegistrationRefSerializer()
    periods = SalesPeriodSerializer(many=True)


class SalesDecideSerializer(serializers.Serializer):
    line = serializers.CharField(max_length=64)
    kind = serializers.ChoiceField(choices=_KINDS)
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class Gstr1aItemSerializer(serializers.Serializer):
    what = serializers.CharField()
    month = serializers.CharField()
    how = serializers.CharField(help_text="added, amended or brought to nothing")


class Gstr1aTableSerializer(serializers.Serializer):
    table = serializers.CharField()
    rows = serializers.IntegerField()


class Gstr1aSerializer(serializers.Serializer):
    possible = serializers.BooleanField(help_text="The GSTR-1 is filed and the GSTR-3B is not, so a GSTR-1A can still be filed.")
    why = serializers.CharField(allow_blank=True, help_text="Why not.")
    items = Gstr1aItemSerializer(many=True, help_text="What was decided for this period and the portal does not have yet.")
    problems = serializers.ListField(child=serializers.CharField())
    payload = serializers.DictField(allow_null=True, help_text="The tables, in the GST portal's own shape.")
    on_portal = Gstr1aTableSerializer(many=True, help_text="What its GSTR-1A held when the period was last fetched.")


class FySerializer(serializers.Serializer):
    fy = serializers.IntegerField(min_value=2017, max_value=2099, help_text="The year the financial year begins in: 2025 for 2025-26.")


_FY = [OpenApiParameter("fy", OpenApiTypes.INT, required=True, description="The year the financial year begins in: 2025 for 2025-26.")]
_ONE = {"responses": _responses(SalesReconSerializer, rule=True)}
_XLSX = {(200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"): OpenApiTypes.BINARY}


def _xlsx(data: bytes, name: str) -> HttpResponse:
    response = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{name}.xlsx"'
    return response


@extend_schema(tags=["gst"])
class SalesReconViewSet(_FilingBase):
    serializer_class = SalesReconSerializer
    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}

    def _year(self, request, client_id, pk) -> tuple:
        query = FySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        reg = self._reg(request, client_id, pk)
        return reg, sales_recon.year_view(reg, query.validated_data["fy"])

    @extend_schema(
        operation_id="gst_sales_recon_year", summary="A year's sales: books, GSTR-1 and GSTR-3B, period by period", parameters=_FY,
        description="Periods that are over. The portal's side is what was last fetched. Requires `gst.view`." + _ERRORS + ".", responses=_responses(SalesYearSerializer),
    )
    def year(self, request, client_id=None, pk=None):
        return Response(self._year(request, client_id, pk)[1])

    @extend_schema(
        operation_id="gst_sales_recon_year_export", summary="The year as Excel", parameters=_FY,
        description="Requires `gst.view`." + _ERRORS + ".", responses=_XLSX,
    )
    def year_export(self, request, client_id=None, pk=None):
        reg, data = self._year(request, client_id, pk)
        return _xlsx(sales_workbook.year(reg.client.name, data), f"gstr1-reconciliation-FY{data['start']}")

    @extend_schema(summary="One period's sales against the GSTR-1 and the GSTR-3B", description="Requires `gst.view`." + _ERRORS + _RULE + ".", **_ONE)
    def retrieve(self, request, client_id=None, pk=None, month=None):
        return Response(sales_recon.report(self._reg(request, client_id, pk), month))

    @extend_schema(summary="One period as Excel", description="Requires `gst.view`." + _ERRORS + _RULE + " (not fetched yet).", responses=_XLSX)
    def export(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        data = sales_recon.report(reg, month)
        if not data["fetched"]:
            raise sales_recon.GstError("Fetch the return from the portal first.")
        for key in ("fetched_at", "signed_off_at"):
            data[key] = data[key] and timezone.localtime(data[key])
        return _xlsx(sales_workbook.period(reg.client.name, data), f"gstr1-reconciliation-{month}")

    @extend_schema(
        request=None, summary="Fetch the period's GSTR-1 and GSTR-3B from the portal",
        description="Reads them, filed or not and however they were filed, and replaces the copy kept. Changes nothing on the portal. Requires `gst.prepare`." + _ERRORS + _RULE + " (not connected, or the portal refused).",
        **_ONE,
    )
    def fetch(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(sales_recon.fetch(reg, month, request.user))

    @extend_schema(
        request=SalesDecideSerializer, summary="Decide on a difference, or note something on a line",
        description="Kept for good; the latest decision counts, while the figures it was made on stand. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_ONE,
    )
    def decide(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        body = SalesDecideSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        got = body.validated_data
        return Response(sales_recon.decide(reg, month, got["line"], got["kind"], got["note"], request.user))

    @extend_schema(
        summary="What the period's GSTR-1A would carry", responses=_responses(Gstr1aSerializer, rule=True),
        description="For a person to file on the GST portal: no provider sends a GSTR-1A. Fetch the period again afterwards and it is read back. Requires `gst.view`." + _ERRORS + _RULE + ".",
    )
    def gstr1a(self, request, client_id=None, pk=None, month=None):
        return Response(gstr1_return.amended_now(self._reg(request, client_id, pk), month))


@extend_schema(tags=["gst"])
class SalesReconSignOffView(_FilingBase):
    """The lead's or an administrator's act."""

    serializer_class = SalesReconSerializer
    required_permission = "gst.sign_off"

    @extend_schema(
        request=None, summary="Sign the period's sales off",
        description="Keeps both sides as they are and locks the period. Requires `gst.sign_off` and being the client's lead or a firm administrator." + _ERRORS + _RULE + " (the GSTR-1 is not filed, or differences are open).",
        **_ONE,
    )
    def create(self, request, client_id=None, pk=None, month=None):
        return Response(sales_recon.sign_off(self._reg(request, client_id, pk), month, request.user, request.membership))
