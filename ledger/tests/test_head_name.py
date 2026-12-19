"""A lone name at the head of a bill is who wrote it, unless the page addresses it with "To" or "M/s" (invented names)."""

from __future__ import annotations

from types import SimpleNamespace

from core.identifiers import gstin_check_character
from ledger import invoice_intake, invoice_vision
from ledger.invoice_intake import seat_the_head_name, suggest_kind
from ledger.invoice_reader import reading_from_fields

CLIENT = SimpleNamespace(name="Asha Deshpande", trade_name="Namuna Holidays")


def _read(**fields):
    base = {"buyer_name": "Vimal Traders", "buyer_address": "Sample Nagar", "buyer_name_original": "विमल ट्रेडर्स",
            "buyer_label": "", "total": 10}
    base.update(fields)
    parsed = reading_from_fields(base)
    seat_the_head_name(CLIENT, parsed)
    return parsed


def test_a_head_name_with_nothing_before_it_is_the_seller():
    parsed = _read(client_role="seller", unsure=["buyer_name"])

    assert (parsed.supplier_name, parsed.buyer_name) == ("Vimal Traders", "")
    assert (parsed.supplier_address, parsed.buyer_address) == ("Sample Nagar", "")
    assert parsed.details["supplier_name_original"] == "विमल ट्रेडर्स" and "buyer_name_original" not in parsed.details
    assert "supplier_name" in parsed.unsure and "buyer_name" not in parsed.unsure
    assert "head" in parsed.details["seller_note"] and parsed.client_role == ""


def test_a_name_the_page_addresses_stays_the_buyer():
    for label in ("To", "M/s", "श्री"):
        parsed = _read(buyer_label=label)
        assert (parsed.supplier_name, parsed.buyer_name) == ("", "Vimal Traders")


def test_the_clients_own_name_or_trade_name_is_never_moved_to_the_seller():
    for name in ("Asha Deshpande", "Namuna Holidays, Wada"):
        assert _read(buyer_name=name).buyer_name == name


def test_nothing_moves_when_the_page_names_a_seller_or_the_reader_did_not_say():
    assert _read(supplier_name="Sunil Stores").buyer_name == "Vimal Traders"
    assert _read(document_type="tax_invoice").supplier_name == ""
    parsed = reading_from_fields({"buyer_name": "Vimal Traders", "total": 10})  # an older reply with no buyer_label
    seat_the_head_name(CLIENT, parsed)
    assert parsed.buyer_name == "Vimal Traders"


def test_the_prompt_asks_for_what_the_page_writes_before_the_buyer():
    text = invoice_vision.INSTRUCTION

    assert "A lone name at the head" in text and "that is the seller" in text
    assert "put that name in buyer_name and leave supplier_name empty" not in text
    assert "buyer_label" in invoice_vision.INVOICE_SCHEMA["required"]


def test_the_trade_name_counts_as_the_client_when_saying_which_side_it_is_on():
    parsed = reading_from_fields({"buyer_name": "Namuna Holidays", "supplier_name": "Vimal Traders Depot", "total": 10})

    assert suggest_kind(CLIENT, parsed)["kind"] == "PURCHASE"


def test_a_bill_naming_only_an_addressed_customer_is_suggested_as_a_sale():
    parsed = reading_from_fields({"buyer_name": "Vimal Traders", "buyer_label": "M/s", "total": 10})
    seat_the_head_name(CLIENT, parsed)

    suggestion = suggest_kind(CLIENT, parsed)

    assert suggestion["kind"] == "SALES" and "M/s Vimal Traders" in suggestion["why"]


def test_no_sale_is_guessed_when_the_one_billed_is_the_client_or_nothing_was_written_before_the_name():
    ours = reading_from_fields({"buyer_name": "Namuna Holidays", "buyer_label": "To", "total": 10})
    assert suggest_kind(CLIENT, ours).get("kind") != "SALES"
    unsaid = reading_from_fields({"buyer_name": "Vimal Traders", "total": 10})
    assert suggest_kind(CLIENT, unsaid) == {}


def test_the_client_record_the_form_loads_carries_the_trade_name():
    # The form's "another name" warning reads it from here; the profile route is separate and audited.
    from api.serializers.core import ClientSerializer

    assert "trade_name" in ClientSerializer.Meta.fields and "trade_name" in ClientSerializer.Meta.read_only_fields


def test_a_moved_name_is_a_guess_so_the_reading_is_never_booked_on_its_own():
    parsed = _read()

    assert "seller_from_head" in [c.name for c in parsed.failed] and not parsed.proved


def test_a_bill_carrying_the_clients_own_gstin_as_seller_keeps_its_customer(monkeypatch):
    own = "27AABCR1234F1Z" + gstin_check_character("27AABCR1234F1Z")
    monkeypatch.setattr(invoice_intake, "own_gstins", lambda client: {own})

    parsed = _read(supplier_gstin=own)

    assert (parsed.supplier_name, parsed.buyer_name) == ("", "Vimal Traders")


def test_a_bill_between_two_other_businesses_is_said_to_be_so(monkeypatch):
    monkeypatch.setattr(invoice_intake, "own_gstins", lambda client: set())

    def whose(supplier, buyer, client=CLIENT):
        parsed = reading_from_fields({"supplier_name": supplier, "buyer_name": buyer, "client_role": "buyer", "total": 10})
        invoice_intake.check_whose(client, parsed)
        return [c.detail for c in parsed.checks if c.name == "other_client"], suggest_kind(client, parsed).get("kind")

    said, kind = whose("Vimal Oil Mills", "Sunil Agency")
    assert said == ["This bill is from Vimal Oil Mills to Sunil Agency, and neither is Asha Deshpande. Check it belongs to this client."] and not kind
    for buyer in ("ASHA DESHPANDE", "Namuna Holiday", "नमुना हॉटेल", ""):
        assert whose("Vimal Oil Mills", buyer) == ([], "PURCHASE")
    # A client whose name says nothing telling cannot be told apart by it.
    assert whose("Vimal Oil Mills", "Sunil Agency", SimpleNamespace(name="Kirana Stores", trade_name=""))[0] == []


def test_half_the_rate_printed_on_the_line_is_put_right():
    line = {"description": "Oil", "quantity": 25, "amount": 41904.76, "gst_rate": 2.5}
    parsed = reading_from_fields({"taxable": 41904.76, "cgst": 1047.62, "sgst": 1047.62, "total": 44000, "items": [line]})
    assert parsed.items[0]["gst_rate"] == 5


def test_the_client_is_known_by_its_one_telling_word():
    client = SimpleNamespace(name="Namuna Agencies", trade_name="")
    parsed = reading_from_fields({"supplier_name": "Vimal Oil Mills", "buyer_name": "NAMUNA AGENCY", "total": 10})
    assert suggest_kind(client, parsed)["kind"] == "PURCHASE"


def test_a_tax_that_is_no_rate_of_the_one_line_is_asked_about_again():
    from ledger.invoice_reader import doubts

    line = {"description": "Oil", "quantity": 10, "amount": 21990.48}
    wrong = reading_from_fields({"taxable": 21990.48, "cgst": 529.76, "sgst": 529.76, "total": 23050, "items": [line]})
    assert "gst_amount" in doubts(wrong) and any(c.name == "gst_amount" and not c.ok for c in wrong.checks)
    right = reading_from_fields({"taxable": 21190.48, "cgst": 529.76, "sgst": 529.76, "total": 22250, "items": [{**line, "amount": 21190.48}]})
    assert "gst_amount" not in doubts(right)
