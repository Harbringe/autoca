"""Tax on advances: what a person enters for tables 11A and 11B of the GSTR-1."""

from __future__ import annotations

import datetime
import uuid

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response

from api.fields import PaiseField
from api.views.gst import _ERRORS, _RULE, _FilingBase, _responses
from gst import filing
from gst.models import AdvanceKind, FilingStatus, GstAdvance, GstReturnFiling
from gst.services import GstError
from ledger import gst_advances
from ledger.audit import record_master_change
from ledger.gst_scope import scope_for
from ledger.gst_states import STATES
from ledger.gstr1 import covers
from ledger.gstr1_checks import SLABS
from ledger.models import AllocationKind, BillAllocation


class AdvanceInSerializer(serializers.Serializer):
    month = serializers.RegexField(r"^\d{4}-(0[1-9]|1[0-2])$", help_text="YYYY-MM: the month it was received, or set against an invoice.")
    kind = serializers.ChoiceField(choices=AdvanceKind.choices)
    place_of_supply = serializers.ChoiceField(choices=list(STATES.items()))
    rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    amount_paise = PaiseField(min_value=0, help_text="Without the tax in it.")
    cess_paise = PaiseField(min_value=0, required=False, default=0)
    corrects = serializers.RegexField(r"^\d{4}-(0[1-9]|1[0-2])$", required=False, allow_null=True, default=None, help_text="The earlier return period (YYYY-MM) whose figure for this state and rate this replaces.")
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")

    def validate_rate(self, value):
        if float(value) not in SLABS:
            raise serializers.ValidationError("Not a GST rate.")
        return value

    def validate(self, data):
        if data["corrects"] and data["corrects"] >= data["month"]:
            raise serializers.ValidationError({"corrects": "An earlier period than the one it is put right in."})
        if not data["corrects"] and not data["amount_paise"]:
            raise serializers.ValidationError({"amount_paise": "Enter the amount."})
        return data


class AdvanceSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    month = serializers.SerializerMethodField()
    kind = serializers.CharField()
    place_of_supply = serializers.CharField()
    rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    amount_paise = PaiseField()
    tax_paise = serializers.SerializerMethodField()
    corrects = serializers.SerializerMethodField()
    note = serializers.CharField()

    def get_month(self, a) -> str:
        return f"{a.month:%Y-%m}"

    def get_corrects(self, a) -> str | None:
        return f"{a.corrects:%Y-%m}" if a.corrects else None

    def get_tax_paise(self, a) -> int:
        row = gst_advances.amounts(a, a.registration.state_code)
        return sum(v for k, v in row.items() if k != "taxable_paise")


class AdvancesSerializer(serializers.Serializer):
    covers = serializers.ListField(child=serializers.CharField())
    rows = AdvanceSerializer(many=True)
    unapplied = serializers.ListField(child=serializers.DictField(), help_text="Receipts booked as advances in these months and not yet set against a bill: `party`, `date`, `amount_paise`.")


def _date(month: str) -> datetime.date:
    return datetime.date(int(month[:4]), int(month[5:]), 1)


@extend_schema(tags=["gst"])
class AdvancesViewSet(_FilingBase):
    required_permission = {"GET": "gst.view", "POST": "gst.prepare", "DELETE": "gst.prepare"}

    def _answer(self, reg, month: str, code: int = 200) -> Response:
        months = covers(scope_for(reg.client, str(reg.pk)), month)
        first, last = _date(months[0]), filing.add_months(_date(months[-1]), 1)
        waiting = (
            BillAllocation.objects.filter(
                firm_id=reg.firm_id, client=reg.client, kind=AllocationKind.ADVANCE, line__direction="CR",
                line__entry__entry_date__gte=first, line__entry__entry_date__lt=last,
            ).select_related("line__ledger_account", "line__entry").order_by("line__entry__entry_date")[:50]
        )
        return Response(AdvancesSerializer({
            "covers": months, "rows": gst_advances.listed(reg, months),
            "unapplied": [{"party": w.line.ledger_account.name, "date": w.line.entry.entry_date.isoformat(), "amount_paise": w.amount_paise} for w in waiting],
        }).data, status=code)

    def _open(self, reg, month: datetime.date) -> None:
        period = _date(covers(scope_for(reg.client, str(reg.pk)), f"{month:%Y-%m}")[-1])
        if reg.filing_frequency == "quarterly":
            period = filing.add_months(month, (3 - month.month % 3) % 3)
        if GstReturnFiling.objects.filter(registration=reg, period_start=period, status=FilingStatus.FILED).exists():
            raise GstError("That period's GSTR-1 is filed. Put it right in a later month, as a correction of this one.")

    @extend_schema(
        summary="The advances entered for a return period", parameters=[OpenApiParameter("month", str, required=True, description="YYYY-MM")],
        description="Requires `gst.view`." + _ERRORS + ".", responses=_responses(AdvancesSerializer),
    )
    def list(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        return self._answer(reg, f"{filing._period(request.query_params.get('month') or ''):%Y-%m}")

    @extend_schema(
        request=AdvanceInSerializer, summary="Enter an advance for the GSTR-1",
        description="Counts in table 11 and in the GSTR-3B. Changes no books. Requires `gst.prepare`." + _ERRORS + _RULE + ".", responses=_responses(AdvancesSerializer, rule=True, created=True),
    )
    def create(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        body = AdvanceInSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        said = body.validated_data
        self._open(reg, _date(said["month"]))
        row = GstAdvance.objects.create(
            **{**said, "month": _date(said["month"]), "corrects": _date(said["corrects"]) if said["corrects"] else None},
            firm_id=reg.firm_id, client=reg.client, registration=reg, entered_by=request.user,
        )
        self._audit(reg, row, "CREATED", request.user)
        return self._answer(reg, said["month"], status.HTTP_201_CREATED)

    @extend_schema(summary="Remove an advance", description="Requires `gst.prepare`." + _ERRORS + _RULE + ".", responses=_responses(AdvancesSerializer, rule=True))
    def destroy(self, request, client_id=None, pk=None, advance_id=None):
        reg = self._reg(request, client_id, pk)
        row = GstAdvance.objects.filter(registration=reg, pk=advance_id).first()
        if row is None:
            raise GstError("That advance is no longer there.")
        self._open(reg, row.month)
        month = f"{row.month:%Y-%m}"
        self._audit(reg, row, "DELETED", request.user)
        row.delete()
        return self._answer(reg, month)

    @staticmethod
    def _audit(reg, row, action: str, user) -> None:
        said = {"kind": row.kind, "state": row.place_of_supply, "rate": str(row.rate), "amount_paise": row.amount_paise, "corrects": str(row.corrects or "")}
        record_master_change(
            reg.client, "SETTING", uuid.uuid4(), "EDITED", label=f"GST on an advance, {row.month:%Y-%m}",
            before=said if action == "DELETED" else {}, after={} if action == "DELETED" else said, actor=user,
        )
