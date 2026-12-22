"""E-invoices and e-way bills: the NIC logins, and what is made, changed and cancelled for one bill."""

from __future__ import annotations

import re

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from api.fields import PaiseField
from api.serializers.einvoice import EDocumentDetailsSerializer
from api.views.base import get_visible_client
from api.views.gst import _ERRORS, _RULE, _FilingBase, _responses, enforce
from gst import e_documents as docs
from gst import trip_sheets as trips
from gst.models import NicService
from ledger.gst_states import STATES
from ledger.models import Bill


class NicLoginSerializer(serializers.Serializer):
    service = serializers.ChoiceField(choices=NicService.choices)
    username = serializers.CharField(max_length=100)
    password = serializers.CharField(max_length=200, trim_whitespace=False, write_only=True, style={"input_type": "password"}, help_text="Kept encrypted and never shown again.")


class NicServiceSerializer(serializers.Serializer):
    service = serializers.ChoiceField(choices=NicService.choices)


class NicStateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField(help_text="Whether this server makes e-invoices and e-way bills at all.")
    logins = serializers.DictField(child=serializers.BooleanField(), help_text="`EINVOICE` and `EWAYBILL`: whether a login is kept.")


class AppliesSerializer(serializers.Serializer):
    applies = serializers.BooleanField()
    years_over = serializers.ListField(child=serializers.CharField())
    unknown = serializers.ListField(child=serializers.CharField(), help_text="Years the portal has no turnover for.")


class IrnSerializer(serializers.Serializer):
    irn = serializers.RegexField(r"^[0-9a-fA-F]{64}$", help_text="The 64 characters printed on the e-invoice.")


class FoundInvoiceSerializer(serializers.Serializer):
    irn = serializers.CharField()
    status = serializers.CharField(help_text="active or cancelled")
    ack_no = serializers.CharField()
    sold = serializers.BooleanField(help_text="True when this GSTIN is the seller.")
    kind = serializers.CharField()
    number = serializers.CharField()
    date = serializers.CharField()
    party = serializers.CharField()
    gstin = serializers.CharField()
    taxable_paise = PaiseField()
    igst_paise = PaiseField()
    cgst_paise = PaiseField()
    sgst_paise = PaiseField()
    cess_paise = PaiseField()
    total_paise = PaiseField()
    bill = serializers.UUIDField(allow_null=True, help_text="The bill in the books with this number and party.")
    agrees = serializers.BooleanField(help_text="That bill is for the same total.")


class EDocumentStateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    can_issue = serializers.BooleanField(help_text="Whether it can be registered as an e-invoice.")
    can_travel = serializers.BooleanField(help_text="Whether an e-way bill can be made for it.")
    going = serializers.ChoiceField(choices=["to_customer", "from_customer", "to_supplier"], help_text="Which way the goods go: the other party's address is under `buyer_` whichever it is.")
    registration = serializers.UUIDField(allow_null=True)
    logins = serializers.DictField(child=serializers.BooleanField())
    irn = serializers.CharField(allow_blank=True)
    irn_ack_no = serializers.CharField(allow_blank=True)
    irn_at = serializers.DateTimeField(allow_null=True)
    irn_cancelled_at = serializers.DateTimeField(allow_null=True)
    irn_cancellable = serializers.BooleanField(help_text="Made within the last 24 hours.")
    ewb_no = serializers.CharField(allow_blank=True)
    ewb_at = serializers.DateTimeField(allow_null=True)
    ewb_valid_until = serializers.DateTimeField(allow_null=True, help_text="Empty until a vehicle is given.")
    ewb_cancelled_at = serializers.DateTimeField(allow_null=True)
    ewb_cancellable = serializers.BooleanField()
    details = serializers.DictField(help_text="Addresses and transport given before, for this bill, this client or this buyer.")


class LinkSerializer(serializers.Serializer):
    url = serializers.URLField(help_text="Good for a short while.")


class _ReasonSerializer(serializers.Serializer):
    remark = serializers.CharField(max_length=50)


class CancelIrnSerializer(_ReasonSerializer):
    reason = serializers.ChoiceField(choices=list(docs.IRN_REASONS.items()))


class CancelEwaySerializer(_ReasonSerializer):
    reason = serializers.ChoiceField(choices=list(docs.EWAY_REASONS.items()))


class TransporterSerializer(serializers.Serializer):
    transporter_id = serializers.RegexField(r"^[0-9A-Z]{15}$")


class _MovingSerializer(_ReasonSerializer):
    mode = serializers.ChoiceField(choices=list(docs.MODES), default="ROAD")
    vehicle_no = serializers.CharField(required=False, allow_blank=True, max_length=15, default="")
    vehicle_type = serializers.ChoiceField(choices=["R", "O"], default="R")
    transport_doc_no = serializers.CharField(required=False, allow_blank=True, max_length=15, default="")
    transport_doc_date = serializers.DateField(required=False, allow_null=True, default=None)
    place = serializers.CharField(max_length=50, help_text="Where the goods are now.")
    state = serializers.ChoiceField(choices=list(STATES.items()))

    def validate(self, data):
        if data["mode"] == "ROAD" and not data["vehicle_no"]:
            raise serializers.ValidationError({"vehicle_no": "Give the vehicle number."})
        if data["mode"] != "ROAD" and not (data["transport_doc_no"] and data["transport_doc_date"]):
            raise serializers.ValidationError({"transport_doc_no": "Give the transport document's number and date."})
        return data


class VehicleSerializer(_MovingSerializer):
    reason = serializers.ChoiceField(choices=list(docs.VEHICLE_REASONS.items()))


class ExtendSerializer(_MovingSerializer):
    reason = serializers.ChoiceField(choices=list(docs.EXTEND_REASONS.items()))
    distance_km = serializers.IntegerField(min_value=1, max_value=4000, help_text="Still to go.")
    pin = serializers.RegexField(re.compile(r"^[1-9][0-9]{5}$"))
    in_transit = serializers.BooleanField(default=False, help_text="Halted on the way, not on a vehicle.")


_NUMBER = re.compile(r"^\d{12}$")


class TripSerializer(_MovingSerializer):
    remark = None
    eways = serializers.ListField(child=serializers.RegexField(_NUMBER), min_length=2, max_length=200, help_text="The e-way bills' 12-digit numbers.")


class TripChangeSerializer(_MovingSerializer):
    reason = serializers.ChoiceField(choices=list(docs.VEHICLE_REASONS.items())[:3])


class TripNumberSerializer(serializers.Serializer):
    number = serializers.RegexField(re.compile(r"^\d{10,12}$"))


class CanGoSerializer(serializers.Serializer):
    ewb_no = serializers.CharField()
    reference = serializers.CharField()
    party = serializers.CharField()
    total_paise = PaiseField()
    valid_until = serializers.DateTimeField(allow_null=True)


class TripMadeSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    number = serializers.CharField()
    made_at = serializers.DateTimeField()
    eways = serializers.ListField(child=serializers.CharField())
    vehicle_no = serializers.CharField(allow_blank=True)
    place = serializers.CharField(allow_blank=True)
    replaced_by = serializers.CharField(allow_blank=True, help_text="The number made in place of this one, when the goods changed vehicle.")


class TripSheetsSerializer(serializers.Serializer):
    can_go = CanGoSerializer(many=True, help_text="E-way bills made here that are in force.")
    made = TripMadeSerializer(many=True)


class TripBillSerializer(serializers.Serializer):
    ewb_no = serializers.CharField()
    reference = serializers.CharField(allow_blank=True)
    from_name = serializers.CharField(allow_blank=True)
    to_name = serializers.CharField(allow_blank=True)
    total_paise = PaiseField()
    valid_until = serializers.DateTimeField(allow_null=True)
    active = serializers.BooleanField()


class TripFoundSerializer(serializers.Serializer):
    number = serializers.CharField()
    status = serializers.CharField(help_text="active or cancelled")
    vehicle_no = serializers.CharField(allow_blank=True)
    place = serializers.CharField(allow_blank=True)
    bills = TripBillSerializer(many=True)


class PdfSerializer(serializers.Serializer):
    which = serializers.ChoiceField(choices=["einvoice", "eway"])


def _body(kind, request) -> dict:
    body = kind(data=request.data)
    body.is_valid(raise_exception=True)
    return dict(body.validated_data)


@extend_schema(tags=["gst"])
class NicViewSet(_FilingBase):
    """A GSTIN's logins at NIC, and what can be asked about e-invoices without a bill."""

    required_permission = {"GET": "gst.view", "POST": "gst.prepare", "DELETE": "gst.prepare"}

    def _state(self, reg) -> Response:
        from django.conf import settings

        return Response(NicStateSerializer({"enabled": settings.GST_EINVOICE_ENABLED, "logins": docs.logins(reg)}).data)

    @extend_schema(summary="Which NIC logins are kept", description="Requires `gst.view`." + _ERRORS + ".", responses=_responses(NicStateSerializer))
    def list(self, request, client_id=None, pk=None):
        return self._state(self._reg(request, client_id, pk))

    @extend_schema(
        request=NicLoginSerializer, summary="Keep a NIC API login", responses=_responses(NicStateSerializer, rule=True),
        description="Tried with NIC first, and kept only if it is accepted. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
    )
    def create(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        said = _body(NicLoginSerializer, request)
        docs.save_login(reg, said["service"], said["username"], said["password"], request.user)
        return self._state(reg)

    @extend_schema(parameters=[NicServiceSerializer], summary="Forget a NIC login", description="Requires `gst.prepare`." + _ERRORS + ".", responses=_responses(NicStateSerializer))
    def destroy(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        said = NicServiceSerializer(data=request.query_params)
        said.is_valid(raise_exception=True)
        docs.remove_login(reg, said.validated_data["service"], request.user)
        return self._state(reg)

    @extend_schema(
        request=None, summary="Whether e-invoicing applies to this taxpayer", responses=_responses(AppliesSerializer, rule=True),
        description="From the turnover the portal holds for each year since 2017-18. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
    )
    def applies(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "gstportal")
        return Response(AppliesSerializer(docs.applies(reg)).data)

    @extend_schema(
        request=IrnSerializer, summary="Look up an e-invoice by its IRN", responses=_responses(FoundInvoiceSerializer, rule=True),
        description="One this GSTIN sold or bought on in the last six months, and the bill in the books it is for. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
    )
    def look_up(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "einvoice")
        return Response(FoundInvoiceSerializer(docs.look_up(reg, _body(IrnSerializer, request)["irn"].lower())).data)


_TRIP = {"responses": _responses(TripSheetsSerializer, rule=True)}


@extend_schema(tags=["gst"])
class TripSheetViewSet(_FilingBase):
    """Consolidated e-way bills: one paper for a vehicle carrying several."""

    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}
    serializer_class = TripSheetsSerializer

    @extend_schema(summary="Consolidated e-way bills, and the e-way bills that can go on one", description="Requires `gst.view`." + _ERRORS + ".", **_TRIP)
    def list(self, request, client_id=None, pk=None):
        return Response(TripSheetsSerializer(trips.state(self._reg(request, client_id, pk))).data)

    @extend_schema(request=TripSerializer, summary="Put several e-way bills on one", description="It changes none of them and cannot be cancelled. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_TRIP)
    def create(self, request, client_id=None, pk=None):
        reg, said = self._reg(request, client_id, pk), _body(TripSerializer, request)
        enforce(request, self, "einvoice")
        return Response(TripSheetsSerializer(trips.make(reg, said["eways"], said, request.user)).data)

    @extend_schema(request=TripChangeSerializer, summary="The goods go on in another vehicle", description="NIC gives a new number for the same e-way bills. Requires `gst.prepare`." + _ERRORS + _RULE + ".", **_TRIP)
    def vehicle(self, request, client_id=None, pk=None, trip_id=None):
        reg, said = self._reg(request, client_id, pk), _body(TripChangeSerializer, request)
        enforce(request, self, "einvoice")
        return Response(TripSheetsSerializer(trips.change_vehicle(reg, trip_id, said, request.user)).data)

    @extend_schema(
        request=TripNumberSerializer, summary="Look up a consolidated e-way bill", description="Made here or on NIC's site. Requires `gst.prepare`." + _ERRORS + _RULE + ".",
        responses=_responses(TripFoundSerializer, rule=True),
    )
    def look_up(self, request, client_id=None, pk=None):
        reg = self._reg(request, client_id, pk)
        enforce(request, self, "einvoice")
        return Response(TripFoundSerializer(trips.look(reg, _body(TripNumberSerializer, request)["number"])).data)


_OK = {"responses": _responses(EDocumentStateSerializer, rule=True)}
_WHO = "Requires `gst.prepare`." + _ERRORS + _RULE + "."


@extend_schema(tags=["gst"])
class BillEDocumentViewSet(_FilingBase):
    """One bill's e-invoice and e-way bill. Each call that changes something reaches NIC at once."""

    required_permission = {"GET": "gst.view", "POST": "gst.prepare"}

    def _bill(self, request, client_id, pk) -> Bill:
        bill = Bill.objects.filter(client=get_visible_client(request, client_id), pk=pk).select_related("party", "client").first()
        if bill is None:
            raise NotFound("No such bill for this client.")
        return bill

    def _do(self, request, client_id, pk, call, kind=None) -> Response:
        bill = self._bill(request, client_id, pk)
        enforce(request, self, "einvoice")
        said = _body(kind, request) if kind else None
        return Response(EDocumentStateSerializer(call(bill, said) if kind else call(bill)).data)

    @extend_schema(summary="A bill's e-invoice and e-way bill", description="Requires `gst.view`." + _ERRORS + ".", responses=_responses(EDocumentStateSerializer))
    def retrieve(self, request, client_id=None, pk=None):
        return Response(EDocumentStateSerializer(docs.state(self._bill(request, client_id, pk))).data)

    @extend_schema(request=EDocumentDetailsSerializer, summary="Register the e-invoice", description="It can be cancelled for 24 hours and never changed. " + _WHO, **_OK)
    def register(self, request, client_id=None, pk=None):
        return self._do(request, client_id, pk, lambda bill, said: docs.register(bill, _plain(said), request.user), EDocumentDetailsSerializer)

    @extend_schema(request=CancelIrnSerializer, summary="Cancel the e-invoice", description="Within 24 hours. The number can never be registered again. " + _WHO, **_OK)
    def cancel_irn(self, request, client_id=None, pk=None):
        return self._do(request, client_id, pk, lambda bill, said: docs.cancel_irn(bill, said["reason"], said["remark"], request.user), CancelIrnSerializer)

    @extend_schema(request=EDocumentDetailsSerializer, summary="Make the e-way bill", description=_WHO, **_OK)
    def make_eway(self, request, client_id=None, pk=None):
        return self._do(request, client_id, pk, lambda bill, said: docs.make_eway(bill, _plain(said), request.user), EDocumentDetailsSerializer)

    def _change(self, request, client_id, pk, what, kind) -> Response:
        return self._do(request, client_id, pk, lambda bill, said: docs.change_eway(bill, what, said, request.user), kind)

    @extend_schema(request=CancelEwaySerializer, summary="Cancel the e-way bill", description="Within 24 hours. " + _WHO, **_OK)
    def cancel_eway(self, request, client_id=None, pk=None):
        return self._change(request, client_id, pk, "cancel", CancelEwaySerializer)

    @extend_schema(request=VehicleSerializer, summary="Give or change the vehicle (Part B)", description=_WHO, **_OK)
    def vehicle(self, request, client_id=None, pk=None):
        return self._change(request, client_id, pk, "vehicle", VehicleSerializer)

    @extend_schema(request=TransporterSerializer, summary="Give the e-way bill to another transporter", description=_WHO, **_OK)
    def transporter(self, request, client_id=None, pk=None):
        return self._change(request, client_id, pk, "transporter", TransporterSerializer)

    @extend_schema(request=ExtendSerializer, summary="Extend the e-way bill's validity", description="From 8 hours before it ends to 8 hours after. " + _WHO, **_OK)
    def extend(self, request, client_id=None, pk=None):
        return self._change(request, client_id, pk, "extend", ExtendSerializer)

    @extend_schema(request=None, summary="Ask NIC how the documents stand", description=_WHO, **_OK)
    def refresh(self, request, client_id=None, pk=None):
        return self._do(request, client_id, pk, lambda bill: docs.refresh(bill, request.user))

    @extend_schema(request=PdfSerializer, summary="A link to the printed e-invoice or e-way bill", description=_WHO, responses=_responses(LinkSerializer, rule=True))
    def pdf(self, request, client_id=None, pk=None):
        bill = self._bill(request, client_id, pk)
        enforce(request, self, "einvoice")
        return Response({"url": docs.pdf(bill, _body(PdfSerializer, request)["which"])})


def _plain(said: dict) -> dict:
    """The details as they are kept: dates as text."""
    return {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in said.items()}
