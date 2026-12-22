"""The stock summary: one block per item, a row per month."""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from api.fields import PaiseField
from api.serializers.ledger import ReportFooterSerializer
from ledger.models import ECommerceRole, SupplyType


def _qty(value) -> str:
    """A quantity as text without trailing zeros: 60, 6.5."""
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


class InventoryMonthSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="YYYY-MM.")
    in_qty = serializers.CharField()
    in_value_paise = PaiseField()
    out_qty = serializers.CharField()
    out_value_paise = PaiseField()
    closing_qty = serializers.CharField(help_text="Negative when more was sold than was bought.")
    closing_value_paise = PaiseField()


class InventoryMovementSerializer(serializers.Serializer):
    date = serializers.DateField()
    direction = serializers.ChoiceField(choices=["IN", "OUT"])
    quantity = serializers.CharField()
    value_paise = PaiseField()
    source = serializers.CharField(allow_blank=True, help_text="Where it came from: the invoice, or the opening or adjustment entry.")


class InventoryItemSerializer(serializers.Serializer):
    name = serializers.CharField()
    unit = serializers.CharField(allow_blank=True)
    opening_qty = serializers.CharField()
    opening_value_paise = PaiseField()
    closing_qty = serializers.CharField()
    closing_value_paise = PaiseField()
    in_qty = serializers.CharField(help_text="Over the year.")
    in_value_paise = PaiseField()
    out_qty = serializers.CharField()
    out_value_paise = PaiseField()
    months = InventoryMonthSerializer(many=True)
    movements = InventoryMovementSerializer(many=True, help_text="The year's movements, oldest first.")
    reorder_level = serializers.CharField(allow_null=True, help_text="From the stock item master; null when none is set.")
    below_reorder = serializers.BooleanField(help_text="Closing quantity at or below the reorder level.")


class InventorySerializer(serializers.Serializer):
    footer = ReportFooterSerializer()
    items = InventoryItemSerializer(many=True)
    below_reorder = serializers.IntegerField(help_text="How many items are at or below their reorder level.")
    quantities_only = serializers.BooleanField(help_text="True for one godown: transfers carry no cost, so the figures are quantities only.")
    bills_counted = serializers.IntegerField(help_text="Purchases and sales whose invoice lines are in this report.")
    bills_left_out = serializers.IntegerField(help_text="Purchases and sales this year with no invoice lines, so no stock movement.")
    left_out_examples = serializers.ListField(child=serializers.CharField())
    lines_without_value = serializers.IntegerField(help_text="Lines with a quantity but no amount: they move stock and carry no value.")


def inventory_payload(report, footer) -> dict:
    items = []
    for item in report.items:
        in_qty = sum((m.in_qty for m in item.months), Decimal(0))
        out_qty = sum((m.out_qty for m in item.months), Decimal(0))
        items.append(
            {
                "name": item.name,
                "unit": item.unit,
                "opening_qty": _qty(item.opening_qty),
                "opening_value_paise": item.opening_value_paise,
                "closing_qty": _qty(item.closing_qty),
                "closing_value_paise": item.closing_value_paise,
                "in_qty": _qty(in_qty),
                "in_value_paise": sum(m.in_value_paise for m in item.months),
                "out_qty": _qty(out_qty),
                "out_value_paise": sum(m.out_value_paise for m in item.months),
                "reorder_level": None if item.reorder_level is None else _qty(item.reorder_level),
                "below_reorder": item.below_reorder,
                "movements": [
                    {"date": mv.date, "direction": mv.direction, "quantity": _qty(mv.quantity), "value_paise": mv.value_paise, "source": mv.source}
                    for mv in item.movements
                ],
                "months": [
                    {
                        "month": m.month,
                        "in_qty": _qty(m.in_qty),
                        "in_value_paise": m.in_value_paise,
                        "out_qty": _qty(m.out_qty),
                        "out_value_paise": m.out_value_paise,
                        "closing_qty": _qty(m.closing_qty),
                        "closing_value_paise": m.closing_value_paise,
                    }
                    for m in item.months
                ],
            }
        )
    return {
        "footer": footer,
        "items": items,
        "below_reorder": sum(1 for i in items if i["below_reorder"]),
        "quantities_only": report.quantities_only,
        "bills_counted": report.bills_counted,
        "bills_left_out": report.bills_left_out,
        "left_out_examples": report.left_out_examples,
        "lines_without_value": report.lines_without_value,
    }


class StockCheckSerializer(serializers.Serializer):
    key = serializers.CharField()
    title = serializers.CharField()
    status = serializers.ChoiceField(choices=["ok", "attention", "info"])
    message = serializers.CharField()
    examples = serializers.ListField(child=serializers.CharField())


class StockReconciliationSerializer(serializers.Serializer):
    fy = serializers.IntegerField()
    as_at = serializers.DateField()
    register_value_paise = PaiseField()
    books_value_paise = PaiseField()
    difference_paise = PaiseField()
    agrees = serializers.BooleanField()
    checks = StockCheckSerializer(many=True)


class GstHeadSerializer(serializers.Serializer):
    side = serializers.ChoiceField(choices=["output", "input"])
    head = serializers.CharField()
    invoices_paise = PaiseField()
    books_paise = PaiseField()
    difference_paise = PaiseField()


class GstTieOutSerializer(serializers.Serializer):
    fy = serializers.IntegerField()
    agrees = serializers.BooleanField()
    heads = GstHeadSerializer(many=True)
    months = serializers.ListField(child=serializers.DictField(child=serializers.JSONField()))
    net = serializers.DictField(child=serializers.IntegerField())


class Gstr3bSerializer(serializers.Serializer):
    month = serializers.CharField()
    outward_taxable = serializers.DictField(child=serializers.IntegerField())
    zero_rated_paise = PaiseField()
    zero_rated_tax = serializers.DictField(child=serializers.IntegerField(), help_text="IGST and cess on exports and SEZ sales made with payment of tax.")
    adjustments = serializers.DictField(child=serializers.IntegerField(), help_text="Tax on advances and amendments of earlier months, already counted in the rows above.")
    buyer_pays_paise = PaiseField(help_text="Sales on which the buyer pays the tax (reverse charge): in no row of table 3.1.")
    as_operator = serializers.DictField(child=serializers.IntegerField(), help_text="3.1.1(i): tax the client owes as an e-commerce operator.")
    by_operator_paise = PaiseField(help_text="3.1.1(ii): sales on which an e-commerce operator pays the tax.")
    to_unregistered = serializers.ListField(child=serializers.DictField(), help_text="3.2: inter-state sales to unregistered buyers, by state.")
    exempt_nil_paise = PaiseField()
    non_gst_outward_paise = PaiseField()
    inward_reverse_charge = serializers.DictField(child=serializers.IntegerField())
    inward_exempt_paise = PaiseField()
    itc_all_other = serializers.DictField(child=serializers.IntegerField())
    itc_reverse_charge = serializers.DictField(child=serializers.IntegerField())
    itc_reversed = serializers.DictField(child=serializers.IntegerField())
    opening_credit = serializers.DictField(child=serializers.IntegerField())
    liability = serializers.DictField(child=serializers.IntegerField())
    paid_by_credit = serializers.DictField(child=serializers.IntegerField())
    paid_in_cash = serializers.DictField(child=serializers.IntegerField())
    interest = serializers.DictField(child=serializers.IntegerField())
    late_fee_paise = PaiseField()
    carry_forward = serializers.DictField(child=serializers.IntegerField())
    negative_used = serializers.DictField(child=serializers.IntegerField(), help_text="Tax met from earlier months of the year that came below nothing, head by head.")
    negative_carried = serializers.DictField(child=serializers.IntegerField(), help_text="What this month and those before it came below nothing by, not yet used.")
    untaxed_sales_paise = PaiseField()
    untaxed_unexplained_paise = PaiseField()
    counts = serializers.DictField(child=serializers.IntegerField())
    entries = serializers.DictField(child=serializers.IntegerField(allow_null=True))
    registration = serializers.DictField(allow_null=True, help_text="The GSTIN this working is for.")
    registrations = serializers.ListField(child=serializers.DictField())
    unassigned = serializers.IntegerField(help_text="Invoices and entries that name none of the client's GSTINs, so are in no return.")


class Gstr3bEntriesSerializer(serializers.Serializer):
    """What no invoice holds, for one month. Amounts are whole paise, zero or more; an opening credit left out is carried forward."""

    zero_rated_paise = PaiseField(required=False, min_value=0)
    exempt_paise = PaiseField(required=False, min_value=0)
    non_gst_paise = PaiseField(required=False, min_value=0)
    inward_exempt_paise = PaiseField(required=False, min_value=0)
    late_fee_paise = PaiseField(required=False, min_value=0)
    itc_reversed_igst_paise = PaiseField(required=False, min_value=0)
    itc_reversed_cgst_paise = PaiseField(required=False, min_value=0)
    itc_reversed_sgst_paise = PaiseField(required=False, min_value=0)
    itc_reversed_cess_paise = PaiseField(required=False, min_value=0)
    interest_igst_paise = PaiseField(required=False, min_value=0)
    interest_cgst_paise = PaiseField(required=False, min_value=0)
    interest_sgst_paise = PaiseField(required=False, min_value=0)
    interest_cess_paise = PaiseField(required=False, min_value=0)
    opening_credit_igst_paise = PaiseField(required=False, min_value=0, allow_null=True)
    opening_credit_cgst_paise = PaiseField(required=False, min_value=0, allow_null=True)
    opening_credit_sgst_paise = PaiseField(required=False, min_value=0, allow_null=True)
    opening_credit_cess_paise = PaiseField(required=False, min_value=0, allow_null=True)


class Gstr1Serializer(serializers.Serializer):
    month = serializers.CharField()
    b2b = serializers.JSONField()
    b2cl = serializers.JSONField()
    b2cs = serializers.JSONField()
    credit_notes_registered = serializers.JSONField()
    credit_notes_unregistered = serializers.JSONField()
    checks = serializers.DictField(child=serializers.ListField(child=serializers.CharField()), help_text="`blocking` stops an upload; `warnings` are to read.")
    needs_place_of_supply = serializers.ListField(child=serializers.DictField(), help_text="Inter-state sales whose state nothing records.")
    place_of_supply_rows = serializers.ListField(child=serializers.DictField())
    place_of_supply_conflicts = serializers.ListField(child=serializers.CharField())
    covers = serializers.ListField(child=serializers.CharField(), help_text="The months the return holds: a quarter's three for a quarterly filer, else one.")
    quarterly = serializers.BooleanField()
    unassigned_bills = serializers.ListField(child=serializers.DictField(), help_text="Sales that name none of the client's GSTINs, to be put under one.")
    states = serializers.ListField(child=serializers.DictField())
    exports = serializers.JSONField(help_text="Table 6A.")
    nil_rated = serializers.JSONField(help_text="The sales marked nil-rated, exempt or non-GST.")
    nil_table = serializers.ListField(child=serializers.DictField(), help_text="Table 8: by whether the sale left the state and whether the buyer is registered.")
    through_operators = serializers.DictField(help_text="Table 14.")
    as_operator = serializers.JSONField(help_text="Table 15.")
    untold = serializers.SerializerMethodField(help_text="How many sales without GST nobody has said the supply type of: they are in no table.")
    exempt_nil_non_gst = serializers.JSONField()
    hsn = serializers.JSONField()
    hsn_bills_without_items = serializers.IntegerField()
    documents = serializers.JSONField()
    agrees_with_3b = serializers.BooleanField()
    taxable_in_tables_paise = PaiseField()
    taxable_in_3b_paise = PaiseField()
    registration = serializers.DictField(allow_null=True, help_text="The GSTIN this working is for.")
    registrations = serializers.ListField(child=serializers.DictField())
    unassigned = serializers.IntegerField(help_text="Invoices and entries that name none of the client's GSTINs, so are in no return.")


    def get_untold(self, work) -> int:
        return sum(1 for row in work["sales"] if not row["told"])


class SupplyTypeRowsSerializer(serializers.Serializer):
    rows = serializers.ListField(child=serializers.DictField())
    total = serializers.IntegerField(help_text="How many there are; `rows` holds at most 200.")
    untold = serializers.IntegerField()
    supply_types = serializers.ListField(child=serializers.DictField())
    ecommerce_roles = serializers.ListField(child=serializers.DictField())


class SupplyTypeSerializer(serializers.Serializer):
    """What these bills are, for the returns. Only what is sent is changed."""

    bills = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=500)
    supply_type = serializers.ChoiceField(choices=SupplyType.choices, required=False, allow_blank=True)
    is_debit_note = serializers.BooleanField(required=False)
    buyer_rate = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False, allow_null=True)
    shipping_bill_no = serializers.RegexField(r"^[0-9]{3,15}$", required=False, allow_blank=True)
    shipping_bill_date = serializers.DateField(required=False, allow_null=True)
    port_code = serializers.RegexField(r"^[A-Za-z0-9]{6}$", required=False, allow_blank=True)
    ecommerce = serializers.ChoiceField(choices=ECommerceRole.choices, required=False, allow_blank=True)
    ecommerce_gstin = serializers.CharField(max_length=15, required=False, allow_blank=True)

    def validate_port_code(self, value: str) -> str:
        return value.upper()

    def validate_ecommerce_gstin(self, value: str) -> str:
        return value.strip().upper()


class PlaceOfSupplySerializer(serializers.Serializer):
    bill = serializers.UUIDField()
    place_of_supply = serializers.CharField(max_length=2, help_text="The two-digit GST state code.")

    def validate_place_of_supply(self, value: str) -> str:
        from ledger.gst_states import STATES

        if value not in STATES:
            raise serializers.ValidationError("Not a GST state code.")
        return value


class BillsGstinSerializer(serializers.Serializer):
    bills = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=500)
    registration = serializers.UUIDField(help_text="The client's GSTIN these bills belong to.")


class Gstr1FileSerializer(serializers.Serializer):
    json = serializers.JSONField(help_text="The GSTR-1 as the GST offline tool reads it, as far as the books can fill it.")
    missing = serializers.ListField(child=serializers.CharField(), help_text="What a person must supply or check before filing.")
