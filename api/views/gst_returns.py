"""The GSTR-3B and the GSTR-9 on the portal: complete, save, compare, pay (GSTR-3B), file."""

from __future__ import annotations

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from api.fields import PaiseField
from api.views.gst import (
    _ERRORS,
    _RULE,
    FileGstr1Serializer,
    PanSerializer,
    _FilingBase,
    _responses,
    enforce,
)
from gst.portal_return import PortalReturn
from gst.return_3b import ThreeB
from gst.return_9 import Nine

FORMS = {"gstr3b": ThreeB, "gstr9": Nine}


class AmountsField(serializers.DictField):
    child = PaiseField()


class SheetRowSerializer(serializers.Serializer):
    key = serializers.CharField()
    table = serializers.CharField(help_text="The return's own number for the row, such as 3.1(a).")
    label = serializers.CharField()
    values = AmountsField(help_text="By the portal's column names: `txval`, `iamt`, `camt`, `samt`, `csamt`, and others where a row has them.")
    editable = serializers.ListField(child=serializers.CharField(), help_text="The columns a person may type.")


class SplitSerializer(serializers.Serializer):
    head = serializers.CharField()
    paise = PaiseField()


class CreditUseSerializer(SplitSerializer):
    vars()["from"] = serializers.CharField(help_text="The credit it is paid from.")


class CashUseSerializer(SplitSerializer):
    kind = serializers.CharField(help_text="tax, interest or late fee.")
    reverse_charge = serializers.BooleanField()


class ShortSerializer(serializers.Serializer):
    head = serializers.CharField()
    kind = serializers.CharField()
    short_paise = PaiseField()


class PaymentSerializer(serializers.Serializer):
    approve = serializers.CharField(required=False, help_text="Send this back to pay exactly this split.")
    due = CashUseSerializer(many=True, required=False)
    credit = CreditUseSerializer(many=True, required=False)
    cash = CashUseSerializer(many=True, required=False)
    carried = CashUseSerializer(many=True, required=False, help_text="Below nothing this period: it goes to the portal's negative liability statement, against the same tax later.")
    from_earlier = CashUseSerializer(many=True, required=False, help_text="Met from an earlier return's negative liability.")
    credit_available = SplitSerializer(many=True, required=False)
    short = ShortSerializer(many=True, required=False, help_text="What must be deposited on the portal first.")
    rule_86b = serializers.BooleanField(required=False)
    rule_86b_may_apply = serializers.BooleanField(required=False)


class PeriodTaxSerializer(serializers.Serializer):
    month = serializers.RegexField(r"^20\d\d-(0[1-9]|1[0-2])$")
    igst, cgst, sgst, cess = (PaiseField(default=0) for _ in range(4))


class BreakupSerializer(serializers.Serializer):
    confirmed_at = serializers.DateTimeField(allow_null=True)
    from_portal = serializers.BooleanField(help_text="The portal filled it from the dates in the GSTR-1. Otherwise all of it is shown as this period's.")
    rows = PeriodTaxSerializer(many=True)


class PortalReturnSerializer(serializers.Serializer):
    form = serializers.CharField()
    period = serializers.CharField()
    enabled = serializers.BooleanField(help_text="Whether this server sends this return to the portal at all.")
    status = serializers.CharField(allow_blank=True, help_text="Blank, then SAVED, PAID (GSTR-3B) or PROCEEDED (GSTR-9), FILED.")
    is_nil = serializers.BooleanField()
    nil_possible = serializers.BooleanField()
    rows = SheetRowSerializer(many=True)
    typed = serializers.DictField(child=AmountsField(), help_text="What a person has typed, as it is sent back: `{row key: {column: paise}}`.")
    problems = serializers.ListField(child=serializers.CharField(), help_text="What stops a save.")
    remarks = serializers.ListField(child=serializers.CharField())
    books_changed = serializers.BooleanField(help_text="The figures are not those that were saved on the portal.")
    fetched_at = serializers.DateTimeField(allow_null=True, help_text="GSTR-9: when the portal's figures were brought.")
    saved_at = serializers.DateTimeField(allow_null=True)
    paid_at = serializers.DateTimeField(allow_null=True)
    payment = PaymentSerializer(allow_null=True, help_text="What was paid.")
    filed_at = serializers.DateTimeField(allow_null=True)
    ack_num = serializers.CharField(allow_blank=True)
    portal_state = serializers.CharField(required=False, help_text="After a check: `processed`, `pending` or `errors`.")
    errors = serializers.ListField(child=serializers.CharField(), required=False)
    differences = serializers.ListField(child=serializers.CharField(), required=False)
    warnings = serializers.ListField(child=serializers.CharField(), required=False, help_text="Where the portal worked out something else. Does not stop filing here.")
    breakup_needed = serializers.BooleanField(required=False, help_text="The tax is paid and which periods it belongs to is still to be confirmed (from February 2026).")
    breakup = BreakupSerializer(required=False, allow_null=True)
    to_pay = PaymentSerializer(required=False, allow_null=True)
    nothing_to_pay = serializers.BooleanField(required=False)


class FiguresSerializer(serializers.Serializer):
    rows = serializers.DictField(child=serializers.DictField(child=PaiseField(min_value=0)), help_text="`{row key: {column: paise}}`. Replaces everything typed before.")


class CheckSerializer(serializers.Serializer):
    rule_86b = serializers.BooleanField(default=False, help_text="Work the payment out with a hundredth of the tax in cash.")


class BreakupRowsSerializer(serializers.Serializer):
    rows = PeriodTaxSerializer(many=True, allow_empty=False)


class PaySerializer(CheckSerializer):
    approve = serializers.RegexField(r"^[0-9a-f]{64}$", help_text="`to_pay.approve` from the last check: the split the person saw.")


class FileReturnSerializer(FileGstr1Serializer):
    approve = serializers.RegexField(r"^[0-9a-f]{64}$", required=False, help_text="GSTR-9 with a late fee: `to_pay.approve` from the last check. Filing pays it from the cash ledger.")


_WHERE = [
    OpenApiParameter("form", str, OpenApiParameter.PATH, enum=list(FORMS)),
    OpenApiParameter("period", str, OpenApiParameter.PATH, description="GSTR-3B: YYYY-MM. GSTR-9: a year such as 2024-25."),
]
_OK = {"responses": _responses(PortalReturnSerializer, rule=True), "parameters": _WHERE}
_SENIOR = "Requires `gst.sign_off` and being the client's lead or a firm administrator."


class _Base(_FilingBase):
    serializer_class = PortalReturnSerializer

    def _return(self, request, client_id, pk, form, period, *, portal: bool = True) -> PortalReturn:
        reg = self._reg(request, client_id, pk)
        if form not in FORMS:
            raise NotFound("No such return.")
        if portal:
            enforce(request, self, "gstportal")
        return FORMS[form](reg, period)

    def _only(self, made: PortalReturn, step: str):
        call = getattr(made, step, None)
        if call is None:
            raise NotFound(f"A {made.title} has no such step.")
        return call

    def _body(self, kind, request) -> dict:
        body = kind(data=request.data)
        body.is_valid(raise_exception=True)
        return body.validated_data


@extend_schema(tags=["gst"])
class PortalReturnViewSet(_Base):
    """Getting the return right on the portal. Files and pays nothing."""

    required_permission = {"GET": "gst.view", "POST": "gst.prepare", "PUT": "gst.prepare"}

    @extend_schema(summary="A GSTR-3B or GSTR-9 and how far it has got", description="Requires `gst.view`." + _ERRORS + ".", **_OK)
    def retrieve(self, request, client_id=None, pk=None, form=None, period=None):
        return Response(self._return(request, client_id, pk, form, period, portal=False).state())

    @extend_schema(request=FiguresSerializer, summary="Type figures into the return", description="Sends nothing and changes no books. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK)
    def figures(self, request, client_id=None, pk=None, form=None, period=None):
        made = self._return(request, client_id, pk, form, period, portal=False)
        return Response(made.type_in(self._body(FiguresSerializer, request)["rows"], request.user))

    @extend_schema(request=None, summary="Bring the portal's figures for the year (GSTR-9)", description="Reads only. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK)
    def fetch(self, request, client_id=None, pk=None, form=None, period=None):
        return Response(self._only(self._return(request, client_id, pk, form, period), "fetch")(request.user))

    @extend_schema(request=None, summary="Save the return on the portal", description="Files nothing. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK)
    def save(self, request, client_id=None, pk=None, form=None, period=None):
        return Response(self._return(request, client_id, pk, form, period).save(request.user))

    @extend_schema(request=None, summary="Make a nil return ready to file", description="Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK)
    def nil(self, request, client_id=None, pk=None, form=None, period=None):
        return Response(self._only(self._return(request, client_id, pk, form, period), "prepare_nil")(request.user))

    @extend_schema(
        request=CheckSerializer, summary="Compare the portal with what is here, and see what is to be paid",
        description="For a GSTR-3B, `to_pay` is the split between credit and cash to approve; for a GSTR-9 made ready, the late fee. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK,
    )
    def check(self, request, client_id=None, pk=None, form=None, period=None):
        made = self._return(request, client_id, pk, form, period)
        return Response(made.check(request.user, **self._body(CheckSerializer, request)))

    @extend_schema(
        request=BreakupRowsSerializer, summary="Save which periods a GSTR-3B's tax belongs to",
        description="After the tax is paid, for periods from February 2026. The portal works interest out from it. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK,
    )
    def breakup(self, request, client_id=None, pk=None, form=None, period=None):
        call = self._only(self._return(request, client_id, pk, form, period), "breakup")
        return Response(call(user=request.user, rows=[dict(r) for r in self._body(BreakupRowsSerializer, request)["rows"]]))

    @extend_schema(request=None, summary="Make a GSTR-9 ready to file", description="Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_OK)
    def proceed(self, request, client_id=None, pk=None, form=None, period=None):
        return Response(self._only(self._return(request, client_id, pk, form, period), "proceed")(request.user))


@extend_schema(tags=["gst"])
class PortalReturnFileViewSet(_Base):
    """Paying the tax and filing: the lead's or an administrator's acts. Neither can be undone."""

    required_permission = "gst.sign_off"

    @extend_schema(
        request=PaySerializer, summary="Pay a GSTR-3B's tax from the portal's ledgers",
        description="Uses the taxpayer's credit and cash exactly as approved, and locks the return. It cannot be undone. " + _SENIOR + _ERRORS + _RULE + ".", **_OK,
    )
    def pay(self, request, client_id=None, pk=None, form=None, period=None):
        call = self._only(self._return(request, client_id, pk, form, period), "pay")
        return Response(call(user=request.user, membership=request.membership, **self._body(PaySerializer, request)))

    @extend_schema(request=PanSerializer, summary="Send the signatory the filing OTP", description=_SENIOR + _ERRORS + _RULE + ".", parameters=_WHERE, responses={**_responses(None, rule=True), 200: None, 204: None})
    def evc(self, request, client_id=None, pk=None, form=None, period=None):
        self._return(request, client_id, pk, form, period).request_evc(self._body(PanSerializer, request)["pan"], request.membership)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=FileReturnSerializer, summary="File the return",
        description="Files it with the signatory's OTP. It cannot be undone, and a GSTR-9 cannot be revised. " + _SENIOR + _ERRORS + _RULE + ".", **_OK,
    )
    def file(self, request, client_id=None, pk=None, form=None, period=None):
        made = self._return(request, client_id, pk, form, period)
        return Response(made.file(user=request.user, membership=request.membership, **self._body(FileReturnSerializer, request)))
