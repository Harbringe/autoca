"""The year's purchases against GSTR-2B. Thin over ``gst.purchase_year``."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from api.throttles import enforce
from api.views.gst import (
    _ERRORS,
    _RULE,
    CorrectionWaySerializer,
    ReportInvoiceSerializer,
    _FilingBase,
    _responses,
)
from api.views.gst_sales import _FY, _XLSX, FySerializer, SalesTotalSerializer, _xlsx
from gst import purchase_year, purchase_year_workbook

_STATUS = list(purchase_year.STATUSES)


class PurchaseYearPeriodSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="The return month, 2025-06; a quarterly filer's is the quarter's last.")
    covers = serializers.ListField(child=serializers.CharField())
    after_year = serializers.BooleanField(help_text="A return after the year ended, read only for the year's bills reported late.")
    ready = serializers.BooleanField(help_text="The portal has made this GSTR-2B: it does on the 14th of the next month.")
    fetched = serializers.BooleanField(help_text="Its GSTR-2B is here, fetched or uploaded.")
    signed_off = serializers.BooleanField()
    run = serializers.UUIDField(allow_null=True, help_text="The period's own reconciliation.")
    source = serializers.ChoiceField(choices=["books", "file"])
    books = SalesTotalSerializer(allow_null=True)
    portal = SalesTotalSerializer(allow_null=True)
    timing = serializers.IntegerField(help_text="GST in the difference that is only a bill falling in one month here and another there. Nil over the year.")
    open = serializers.IntegerField(help_text="Differences still open.")


class PurchaseYearTotalSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=_STATUS)
    label = serializers.CharField()
    open = serializers.BooleanField()
    count = serializers.IntegerField()
    books_tax = serializers.IntegerField()
    portal_tax = serializers.IntegerField()


class PurchaseYearEditSerializer(CorrectionWaySerializer):
    book = ReportInvoiceSerializer(allow_null=True)
    portal = ReportInvoiceSerializer(allow_null=True)


class PurchaseYearLineSerializer(serializers.Serializer):
    """One document; amounts in paise, a credit note's negative."""

    id = serializers.CharField()
    status = serializers.ChoiceField(choices=_STATUS)
    open = serializers.BooleanField()
    supplier = serializers.CharField()
    gstin = serializers.CharField(allow_blank=True)
    number = serializers.CharField(allow_blank=True)
    note = serializers.BooleanField(help_text="A credit note.")
    month = serializers.CharField(help_text="The return period it is counted in: the books' where they have it.")
    books_month = serializers.CharField(allow_null=True)
    portal_month = serializers.CharField(allow_null=True, help_text="The GSTR-2B it was found in.")
    books_date = serializers.DateField(allow_null=True)
    portal_date = serializers.DateField(allow_null=True)
    books_taxable = serializers.IntegerField(allow_null=True)
    books_tax = serializers.IntegerField(allow_null=True)
    portal_taxable = serializers.IntegerField(allow_null=True)
    portal_tax = serializers.IntegerField(allow_null=True)
    remark = serializers.CharField(allow_blank=True)
    run = serializers.UUIDField(allow_null=True, help_text="The monthly reconciliation to open for it.")
    edit = PurchaseYearEditSerializer(allow_null=True, help_text="For an open difference: how the books' side is corrected, with both sides' figures.")


class PurchaseYearRegistrationSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    gstin = serializers.CharField()


class PurchaseYearSerializer(serializers.Serializer):
    start = serializers.IntegerField()
    registration = PurchaseYearRegistrationSerializer()
    periods = PurchaseYearPeriodSerializer(many=True)
    missing = serializers.ListField(child=serializers.CharField(), help_text="Periods that are over whose GSTR-2B is not here: until then the differences are incomplete.")
    last_month = serializers.CharField(help_text="The last return the year's credit can be claimed in.")
    unassigned = serializers.IntegerField(help_text="Purchases that name none of the client's GSTINs, left out.")
    totals = PurchaseYearTotalSerializer(many=True)
    lines = PurchaseYearLineSerializer(many=True, help_text="Every document except the plainly matched ones.")


class PurchaseYearFetchedSerializer(serializers.Serializer):
    month = serializers.CharField()
    rows = serializers.IntegerField()


@extend_schema(tags=["gst"])
class PurchaseYearViewSet(_FilingBase):
    serializer_class = PurchaseYearSerializer
    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}

    def _year(self, request, client_id, pk) -> tuple:
        query = FySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        reg = self._reg(request, client_id, pk)
        return reg, purchase_year.year_view(reg, query.validated_data["fy"])

    @extend_schema(
        operation_id="gst_purchase_year", summary="A year's purchases against GSTR-2B, matched once over the whole year", parameters=_FY,
        description="Reads the books and every GSTR-2B here that can carry the year's bills, and changes nothing. Requires `gst.view`." + _ERRORS + ".",
        responses=_responses(PurchaseYearSerializer),
    )
    def year(self, request, client_id=None, pk=None):
        data = self._year(request, client_id, pk)[1]
        data["lines"] = [x for x in data["lines"] if x["status"] != purchase_year.MATCHED]
        return Response(data)

    @extend_schema(
        operation_id="gst_purchase_year_export", summary="The year as Excel: month by month, and the differences still open", parameters=_FY,
        description="Requires `gst.view`." + _ERRORS + ".", responses=_XLSX,
    )
    def export(self, request, client_id=None, pk=None):
        reg, data = self._year(request, client_id, pk)
        return _xlsx(purchase_year_workbook.workbook(reg.client.name, data), f"gstr2b-reconciliation-FY{data['start']}")

    @extend_schema(
        operation_id="gst_purchase_year_fetch", request=None, summary="Fetch one return period's GSTR-2B from the portal",
        description="Loads it into that period's reconciliation, starting one if there is none. A signed-off period is refused. `409 gst_portal_sign_in` "
        "when the taxpayer has to sign in to the portal (again). Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        responses=_responses(PurchaseYearFetchedSerializer, rule=True),
    )
    def fetch(self, request, client_id=None, pk=None, month=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response({"month": month, "rows": purchase_year.fetch(reg, month, request.user)})
