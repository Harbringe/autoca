"""What AutoCA makes ready and a person finishes on the GST portal: a quarterly filer's monthly tax, and the GSTR-9C."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from api.fields import PaiseField
from api.throttles import enforce
from api.views.gst import _ERRORS, _RULE, _FilingBase, _responses
from api.views.gst_returns import AmountsField, SheetRowSerializer
from api.views.gst_sales import _XLSX, _xlsx
from gst import monthly_tax, return_9c


class HeadsSerializer(serializers.Serializer):
    igst, cgst, sgst, cess = (PaiseField() for _ in range(4))


class MonthlyWaySerializer(serializers.Serializer):
    available = serializers.BooleanField()
    why = serializers.CharField(help_text="How it is worked out, or why it is not available.")
    amounts = HeadsSerializer(allow_null=True)
    still = HeadsSerializer(allow_null=True, help_text="What is left to deposit: after the month's deposits (fixed sum), or after the cash balance (self-assessed).")


class DepositSerializer(HeadsSerializer):
    date = serializers.CharField(allow_blank=True)
    reference = serializers.CharField(allow_blank=True)


class MonthlyTaxSerializer(serializers.Serializer):
    month = serializers.CharField()
    applies = serializers.BooleanField(help_text="False for a monthly filer, and for the last month of a quarter.")
    why = serializers.CharField(allow_blank=True)
    due_on = serializers.DateField()
    fetched_at = serializers.DateTimeField(allow_null=True)
    method = serializers.CharField(allow_blank=True, help_text="fixed or self_assessed, once chosen.")
    remarks = serializers.ListField(child=serializers.CharField())
    nothing_needed = serializers.BooleanField(help_text="The ledgers already cover the quarter's tax so far.")
    cash_balance = HeadsSerializer(allow_null=True)
    fixed = MonthlyWaySerializer(allow_null=True)
    self_assessed = MonthlyWaySerializer(allow_null=True)
    deposits = DepositSerializer(many=True, help_text="What reached the cash ledger in the month after.")


class MonthlyMethodSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=[monthly_tax.FIXED, monthly_tax.SELF])


class NineCSerializer(serializers.Serializer):
    period = serializers.CharField()
    rows = SheetRowSerializer(many=True)
    typed = serializers.DictField(child=AmountsField())
    reasons = serializers.DictField(child=serializers.ListField(child=serializers.CharField()), help_text="Up to three for each of tables 6, 8, 10, 13 and 15.")
    problems = serializers.ListField(child=serializers.CharField(), help_text="What is still to be done. It does not stop the Excel.")
    remarks = serializers.ListField(child=serializers.CharField())
    gstr9_filed = serializers.BooleanField()
    filed_at = serializers.DateTimeField(allow_null=True)
    ack_num = serializers.CharField(allow_blank=True)


class NineCFiguresSerializer(serializers.Serializer):
    rows = serializers.DictField(child=serializers.DictField(child=PaiseField()), help_text="`{row key: {column: paise}}`. Replaces everything typed before.")
    reasons = serializers.DictField(child=serializers.ListField(child=serializers.CharField(max_length=500, allow_blank=True), max_length=3), required=False, default=dict)


class NineCFiledSerializer(serializers.Serializer):
    ack_num = serializers.RegexField(r"^[0-9A-Za-z]{15}$", help_text="The portal's 15-character acknowledgement number.")
    filed_on = serializers.DateField()


def _said(kind, request) -> dict:
    body = kind(data=request.data)
    body.is_valid(raise_exception=True)
    return body.validated_data


_MONTH = {"responses": _responses(MonthlyTaxSerializer, rule=True)}


@extend_schema(tags=["gst"])
class MonthlyTaxViewSet(_FilingBase):
    """The tax for the first two months of a quarter. The challan itself is made on the portal."""

    serializer_class = MonthlyTaxSerializer
    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}

    def _made(self, request, client_id, pk, month) -> monthly_tax.MonthlyTax:
        return monthly_tax.MonthlyTax(self._reg(request, client_id, pk), month)

    @extend_schema(summary="A quarterly filer's tax for a month", description="Both ways of working it out. Requires `gst.view`." + _ERRORS + _RULE + ".", **_MONTH)
    def retrieve(self, request, client_id=None, pk=None, month=None):
        return Response(MonthlyTaxSerializer(self._made(request, client_id, pk, month).state()).data)

    @extend_schema(request=None, summary="Read the ledgers and the last quarter's payment", description="Reads only. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_MONTH)
    def fetch(self, request, client_id=None, pk=None, month=None):
        made = self._made(request, client_id, pk, month)
        enforce(request, self, "gstportal")
        return Response(MonthlyTaxSerializer(made.fetch(request.user)).data)

    @extend_schema(request=MonthlyMethodSerializer, summary="Choose the way", description="Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_MONTH)
    def choose(self, request, client_id=None, pk=None, month=None):
        method = _said(MonthlyMethodSerializer, request)["method"]
        return Response(MonthlyTaxSerializer(self._made(request, client_id, pk, month).choose(method, request.user)).data)


_WHERE = [OpenApiParameter("period", OpenApiTypes.STR, OpenApiParameter.PATH, description="A year such as 2024-25.")]
_NINE_C = {"responses": _responses(NineCSerializer, rule=True), "parameters": _WHERE}


class _NineCBase(_FilingBase):
    serializer_class = NineCSerializer

    def _made(self, request, client_id, pk, period) -> return_9c.NineC:
        return return_9c.NineC(self._reg(request, client_id, pk), period)


@extend_schema(tags=["gst"])
class NineCViewSet(_NineCBase):
    """The GSTR-9C, made ready here and filed on the portal."""

    required_permission = {"GET": "gst.view", "PUT": "gst.prepare"}

    @extend_schema(summary="A year's GSTR-9C: the accounts against the GSTR-9", description="Requires `gst.view`." + _ERRORS + _RULE + ".", **_NINE_C)
    def retrieve(self, request, client_id=None, pk=None, period=None):
        return Response(self._made(request, client_id, pk, period).state())

    @extend_schema(request=NineCFiguresSerializer, summary="Type figures and reasons into it", description="Changes no books. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_NINE_C)
    def complete(self, request, client_id=None, pk=None, period=None):
        return Response(self._made(request, client_id, pk, period).complete(user=request.user, **_said(NineCFiguresSerializer, request)))

    @extend_schema(summary="The GSTR-9C as Excel", description="To enter in the portal's offline tool. Requires `gst.view`." + _ERRORS + _RULE + ".", parameters=_WHERE, responses=_XLSX)
    def export(self, request, client_id=None, pk=None, period=None):
        made = self._made(request, client_id, pk, period)
        return _xlsx(return_9c.workbook(made.reg.client.name, made.reg.gstin, made.state()), f"gstr9c-{period}")


@extend_schema(tags=["gst"])
class NineCFiledView(_NineCBase):
    """The lead's or an administrator's act."""

    required_permission = "gst.sign_off"

    @extend_schema(
        request=NineCFiledSerializer, summary="Write down that the GSTR-9C was filed on the portal",
        description="Requires `gst.sign_off` and being the client's lead or a firm administrator." + _ERRORS + _RULE + ".", **_NINE_C,
    )
    def create(self, request, client_id=None, pk=None, period=None):
        return Response(self._made(request, client_id, pk, period).filed(user=request.user, membership=request.membership, **_said(NineCFiledSerializer, request)))
