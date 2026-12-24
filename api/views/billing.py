"""Purchase and sales vouchers, as the bills they book."""

from __future__ import annotations

import uuid

from django.db import transaction
from django.db.models import BigIntegerField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from api.pagination import DefaultPagination
from api.permissions import HasFirmPermission
from api.serializers.billing import (
    BillCreateSerializer,
    BillDetailSerializer,
    BillSerializer,
    ItemLedgerRequestSerializer,
    ItemLedgerResponseSerializer,
    RemoveBillSerializer,
    UnbilledVoucherSerializer,
)
from api.serializers.einvoice import EDocumentDetailsSerializer, EDocumentsSerializer
from api.views.base import ClientScopedMixin
from classify.models import LedgerAccount, Party
from documents.models import Document
from ledger import (
    bill_records,
    billing,
    consolidate,
    editing,
    invoice_intake,
    item_ledgers,
    oldest_first,
    pay_now,
)
from ledger.billing import BillInput
from ledger.models import Bill, BillKind, InvoiceReading
from ledger.unbilled import unbilled_vouchers

POSTERS = {
    BillKind.PURCHASE: billing.post_purchase,
    BillKind.SALES: billing.post_sales,
    BillKind.DEBIT_NOTE: billing.post_debit_note,
    BillKind.CREDIT_NOTE: billing.post_credit_note,
}


@extend_schema(tags=["bills"])
class BillViewSet(ClientScopedMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    """A client's purchase and sales invoices and the notes that reverse them.

    Each bill is booked to its party's own account on its own date, apart from whatever later pays it, which is what
    makes "what do we owe this supplier" answerable. A bill is a permanent fact: it is posted or removed, never edited,
    and once the books are signed off it cannot be removed at all.
    """

    permission_classes = [HasFirmPermission]
    pagination_class = DefaultPagination
    required_permission = {"GET": "journal.view", "POST": "journal.approve"}
    queryset = Bill.objects.all()
    serializer_class = BillSerializer

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .filter(firm_id=self.request.firm.pk)
            .select_related("party", "entry", "client", "document", "reading")
            .annotate(settled_paise=Coalesce(Sum("allocations__amount_paise"), Value(0), output_field=BigIntegerField()))
            .annotate(open_paise=F("total_paise") - F("settled_paise"))
        )
        params = self.request.query_params
        if params.get("kind"):
            queryset = queryset.filter(kind=params["kind"])
        if params.get("party"):
            try:
                queryset = queryset.filter(party_id=uuid.UUID(params["party"]))
            except ValueError as exc:
                raise serializers.ValidationError({"party": "Not a party id."}) from exc
        if params.get("fy"):
            try:
                queryset = queryset.filter(financial_year=int(params["fy"]))
            except ValueError as exc:
                raise serializers.ValidationError({"fy": "A starting year, like 2025."}) from exc
        if params.get("status") == "open":
            queryset = queryset.filter(open_paise__gt=0)
        elif params.get("status") == "settled":
            queryset = queryset.filter(open_paise__lte=0)
        if params.get("q"):
            text = params["q"].strip()
            queryset = queryset.filter(Q(reference__icontains=text) | Q(party__canonical_name__icontains=text))
        return queryset.order_by("-bill_date", "-created_at")

    def get_serializer_class(self):
        return BillDetailSerializer if self.action == "retrieve" else BillSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("kind", str, enum=[kind.value for kind in BillKind], description="Only this kind."),
            OpenApiParameter("party", str, description="Only this party's bills."),
            OpenApiParameter("fy", int, description="Financial year by its starting year: 2025 means FY2025-26."),
            OpenApiParameter("status", str, enum=["open", "settled"], description="Only bills still owing, or fully settled."),
            OpenApiParameter("q", str, description="Part of the invoice number or the party's name."),
        ]
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Sales and purchases in the books with no bill of their own",
        description=(
            "A cash sale owes nobody anything, so it is a voucher and never a bill; these are listed apart so that every sale and "
            "purchase can be found. `paid` is true when the money side is cash or one of the client's bank accounts. When it is false "
            "the voucher has a party but no bill was made from it, which is worth a look."
        ),
        parameters=[OpenApiParameter("fy", int, description="Financial year by its starting year: 2025 means FY2025-26.")],
        responses={200: UnbilledVoucherSerializer(many=True)},
        filters=False,
    )
    @action(detail=False, methods=["get"], pagination_class=None)
    def unbilled(self, request, client_id=None):
        try:
            year = int(request.query_params["fy"]) if request.query_params.get("fy") else None
        except ValueError as exc:
            raise serializers.ValidationError({"fy": "A starting year, like 2025."}) from exc
        return Response(UnbilledVoucherSerializer(unbilled_vouchers(self.client, year), many=True).data)

    @extend_schema(
        summary="Book a purchase, sales, debit-note or credit-note voucher",
        description=(
            "Writes the voucher, the bill and the journal lines together, or nothing. Needs `journal.approve` on a "
            "client the caller may post to, and is refused inside signed-off books.\n\n"
            "Money is whole paise. A purchase credits the supplier the taxable value plus GST, less any TDS typed here; "
            "under reverse charge the supplier is owed only the taxable value. A sale debits the customer. A debit note "
            "reverses a purchase and a credit note a sale. The GST split is as printed on the invoice: it is not "
            "computed from the place of supply in this version.\n\n"
            "The same invoice number from the same supplier in the same financial year is refused as a duplicate "
            "(422 `billing_rule`), however the number is punctuated."
        ),
        request=BillCreateSerializer,
        responses={201: BillDetailSerializer},
    )
    def create(self, request, *args, **kwargs):
        payload = BillCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        paid_from = payload.validated_data.get("paid_from")
        with transaction.atomic():
            bill = self._book(request, payload.validated_data)
            if paid_from is not None:
                source = get_object_or_404(LedgerAccount, pk=paid_from, firm_id=request.firm.pk, client=self.client)
                pay_now.pay_now(bill, source, membership=request.membership)
        # A payment already on the party's account for exactly this amount is its payment: not left as an island.
        invoice_intake.settle_payment(bill)
        # The bill may have shown that two of the client's records are one, and is on whichever is kept.
        consolidate.run(self.client, actor=request.user)
        return Response(BillDetailSerializer(self.get_queryset().get(pk=bill.pk)).data, status=status.HTTP_201_CREATED)

    def _book(self, request, data) -> Bill:
        client = self.client

        party = get_object_or_404(Party, pk=data["party"], firm_id=request.firm.pk, client=client)
        wanted = [head["ledger"] for head in data["heads"]]
        found = {
            ledger.pk: ledger
            for ledger in LedgerAccount.objects.filter(firm_id=request.firm.pk, client=client, pk__in=wanted)
        }
        missing = [str(pk) for pk in wanted if pk not in found]
        if missing:
            raise serializers.ValidationError({"heads": f"Not ledgers of this client: {', '.join(missing)}."})
        heads = [(found[head["ledger"]], head["amount_paise"]) for head in data["heads"]]
        if data.get("itemwise"):
            from ledger import item_ledgers

            heads = item_ledgers.heads_from_items(
                client, data["kind"], data.get("items") or [], sum(amount for _, amount in heads)
            )

        document = None
        if data["document"] is not None:
            document = get_object_or_404(Document, pk=data["document"], firm_id=request.firm.pk, client=client)

        with transaction.atomic():
            bill = POSTERS[data["kind"]](
                client,
                party,
                heads,
                BillInput(
                    reference=data["reference"],
                    bill_date=data["bill_date"],
                    due_date=data["due_date"],
                    narration=data["narration"],
                    document=document,
                    own_gstin=data["own_gstin"],
                    cgst=data["cgst_paise"],
                    sgst=data["sgst_paise"],
                    igst=data["igst_paise"],
                    cess=data["cess_paise"],
                    round_off=data["round_off_paise"],
                    tds=data["tds_paise"],
                    tds_section=data["tds_section"],
                    rcm=data["rcm"],
                    tcs=data.get("tcs_paise", 0),
                    other_charges=data.get("other_charges_paise", 0),
                ),
                membership=request.membership,
            )
            # An uploaded invoice that was waiting for this is no longer waiting: the bill carries it.
            if document is not None:
                invoice_intake.note_booked(document, bill, user=request.user)
                invoice_intake.confirm_items(document, data.get("items") or [])
            items, details = data.get("items"), data.get("details")
            if document is not None and (not items or details is None):
                # The request left them out: what the file says stands.
                reading = InvoiceReading.objects.filter(firm_id=request.firm.pk, document=document).first()
                fields = invoice_intake.fields_of(reading) if reading is not None else {}
                items = items or fields.get("items")
                details = bill_records.details_from_reading(fields) if details is None else details
            bill_records.save(bill, items, details)
        return bill

    @extend_schema(
        summary="Change a booked bill",
        description=(
            "Replaces the bill with the corrected one, in one step: the old bill and its voucher are removed (the change log "
            "keeps what it was) and the new one is booked with the same invoice file. Any payment that settled the old "
            "bill is put against the new one when it still fits, otherwise left on the party's account. Same rules as "
            "booking: refused inside signed-off books, and nothing changes if the new one is refused."
        ),
        request=BillCreateSerializer,
        responses={200: BillDetailSerializer},
    )
    @action(detail=True, methods=["post"])
    def revise(self, request, client_id=None, pk=None):
        bill = self.get_object()
        payload = BillCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = dict(payload.validated_data)
        if data.get("document") is None and bill.document_id:
            data["document"] = bill.document_id
        if data.get("document") is None:
            reading = InvoiceReading.objects.filter(bill=bill).first()
            data["document"] = reading.document_id if reading else None
        # A change that does not mention the lines or the details leaves them as they are.
        if "items" not in request.data:
            data["items"] = bill_records.lines_of(bill)
        if data.get("details") is None:
            data["details"] = bill_records.details_of(bill)
        with transaction.atomic():
            oldest_first.release(self.client, bills=[bill])  # the system's own matches are worked out again below
            settled = [(a.line, a.amount_paise) for a in bill.allocations.select_related("line__entry")]
            # A payment inside signed-off books is not re-linked from here, whatever it settled.
            for line, _ in settled:
                editing.require_editable(line.entry)
            for allocation in bill.allocations.all():
                allocation.delete()
            # What was said about it for the GST return (its state, its kind of supply, whose GSTIN), and a cancelled e-invoice, go with it.
            beside = [x for x in (getattr(bill, "supply_detail", None), getattr(bill, "e_document", None)) if x is not None and data["kind"] == bill.kind]
            billing.remove_bill(bill, membership=request.membership, note="Changed by a person.", rematch=False)
            fresh = self._book(request, data)
            for record in beside:
                record.bill = fresh
                record.save(force_insert=True)
            for line, amount in settled:
                try:
                    with transaction.atomic():
                        billing.allocate(line, amount_paise=amount, bill=fresh)
                except billing.BillingError:
                    billing.allocate(line, amount_paise=amount)
        # The revised amount may now be exactly a payment that was waiting.
        invoice_intake.settle_payment(fresh)
        oldest_first.rebuild(self.client, {bill.party_id, fresh.party_id})
        return Response(BillDetailSerializer(self.get_queryset().get(pk=fresh.pk)).data)

    @extend_schema(
        summary="Draft the e-invoice and e-way bill JSON for an invoice",
        description=(
            "Fills the IRP e-invoice JSON and the e-way bill bulk-upload JSON as far as the books go and lists what is still needed: "
            "addresses and pincodes, HSN codes, the distance and vehicle. Send the details you have in the body and they are used. "
            "Nothing is sent to any portal; whether e-invoicing applies to the client depends on its turnover, which the books cannot say."
        ),
        request=EDocumentDetailsSerializer,
        responses={200: EDocumentsSerializer},
    )
    @action(detail=True, methods=["post"], url_path="e-documents")
    def e_documents(self, request, client_id=None, pk=None):
        from ledger import einvoice

        bill = self.get_object()
        details = EDocumentDetailsSerializer(data=request.data)
        details.is_valid(raise_exception=True)
        return Response(EDocumentsSerializer(einvoice.draft(self.client, bill, dict(details.validated_data))).data)

    @extend_schema(
        summary="Give each invoice line a ledger of its own",
        description=(
            "Finds or opens, for each line, the product's stock item and its purchase (or sales) ledger, named for the product, "
            "so the form can fill each line's ledger in. A line that matches a product the client already has (by the words that "
            "identify it) goes to that product's ledger. Needs `journal.approve`; nothing is booked."
        ),
        request=ItemLedgerRequestSerializer,
        responses={200: ItemLedgerResponseSerializer},
    )
    @action(detail=False, methods=["post"], url_path="item-ledgers")
    def give_item_ledgers(self, request, client_id=None):
        payload = ItemLedgerRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        kind = payload.validated_data["kind"]
        out = []
        with transaction.atomic():
            for line in payload.validated_data["items"]:
                item = item_ledgers.item_for(self.client, line["description"], line["unit"], line["hsn_sac"])
                known = set(
                    LedgerAccount.objects.filter(firm_id=request.firm.pk, client=self.client).values_list("pk", flat=True)
                )
                ledger = item_ledgers.ledger_for(self.client, item, kind)
                out.append(
                    {"description": line["description"], "ledger": ledger.pk, "ledger_name": ledger.name, "created": ledger.pk not in known}
                )
        return Response({"ledgers": out})

    @extend_schema(
        summary="Remove a bill and its voucher",
        description=(
            "Only before the books are signed off, and only while nothing has been allocated to it. What it was is "
            "kept in the change log. A bill with a payment against it is changed with a debit or credit note instead."
        ),
        request=RemoveBillSerializer,
        responses={204: None},
    )
    @action(detail=True, methods=["post"])
    def remove(self, request, client_id=None, pk=None):
        bill = self.get_object()
        payload = RemoveBillSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        billing.remove_bill(
            bill,
            membership=request.membership,
            note=payload.validated_data["note"],
            release_payments=payload.validated_data["release_payments"],
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
