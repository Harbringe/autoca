"""A client's own handwritten sale, and filling it from the products and parties already on file (invented names)."""

from __future__ import annotations

import datetime
from types import SimpleNamespace

import pytest

from ledger import invoice_fill
from ledger.invoice_reader import reading_from_fields

PRODUCTS = ["NAMUNA GOLD REF. OIL 15 LTR TIN", "NAMUNA GOLD REF. OIL 1 LTR PP (12 PACK)", "NAMUNA GOLD REF. OIL 4 KG JAR"]


def test_a_handwritten_line_takes_the_clients_own_name_for_the_same_pack():
    for written, pack, expected in (
        ("Namuna Gold litre 1 x 25 Box", "", PRODUCTS[1]),
        ("Namuna Gold", "15 litre", PRODUCTS[0]),
        ("Namna Gold 4 kg", "", PRODUCTS[2]),
    ):
        items = [{"description": written, "pack_size": pack}]
        invoice_fill.use_known_names(items, PRODUCTS)
        assert (items[0]["description"], items[0]["read_description"]) == (expected, written)


def test_a_line_with_no_pack_size_or_another_product_keeps_what_was_read():
    for written in ("Namuna Gold", "Sugar 1 kg"):
        items = [{"description": written, "pack_size": ""}]
        invoice_fill.use_known_names(items, PRODUCTS)
        assert items[0]["description"] == written


def test_the_rate_is_worked_out_when_only_the_count_and_amount_are_written():
    items = [{"quantity": "25", "amount_paise": 100_00, "rate_paise": None}, {"quantity": "", "amount_paise": 5}]
    invoice_fill.rates_from_amounts(items)
    assert items[0]["rate_paise"] == 4_00 and "rate_paise" not in items[1]


def test_a_misread_value_before_tax_is_taken_from_the_total_less_gst_and_never_proved():
    reading = reading_from_fields({"taxable": 41905.76, "cgst": 1047.62, "sgst": 1047.62, "total": 44000})

    assert reading.taxable_paise == 41904_76 and "repaired_figure" in [c.name for c in reading.failed]


def test_the_total_is_never_changed_and_an_unexplained_miss_is_left_alone():
    reading = reading_from_fields({"taxable": 10000, "cgst": 250, "sgst": 250, "total": 10664.19})

    assert (reading.taxable_paise, reading.total_paise) == (10000_00, 10664_19)


def test_a_handwritten_name_on_a_bill_for_the_clients_goods_is_a_customer(monkeypatch):
    monkeypatch.setattr(invoice_fill, "match_party", lambda *a: (None, ""))
    client = SimpleNamespace(name="Asha Agencies")
    fields = {"supplier_name": "Vimal Kirana", "head_printed": False, "total": 100, "items": [{"description": PRODUCTS[0], "amount": 100}]}

    reading = reading_from_fields(fields)
    assert invoice_fill.is_own_cash_sale(client, reading, PRODUCTS, set())
    invoice_fill.take_as_own_sale(reading)
    assert (reading.buyer_name, reading.supplier_name, reading.client_role) == ("Vimal Kirana", "", "seller")

    for other in ({**fields, "head_printed": True}, {**fields, "items": [{"description": "Stationery", "amount": 100}]}):
        assert not invoice_fill.is_own_cash_sale(client, reading_from_fields(other), PRODUCTS, set())


def test_a_pack_written_without_its_unit_is_matched_only_when_it_can_mean_one_thing():
    items = [{"description": "Namuna Gold 1 x 25 box"}]
    invoice_fill.use_known_names(items, PRODUCTS)
    assert items[0]["description"] == PRODUCTS[1]

    items = [{"description": "Namuna Gold 1 x 25 box"}]
    invoice_fill.use_known_names(items, [*PRODUCTS, "NAMUNA GOLD VANASPATI 1 KG"])
    assert items[0]["description"] == "Namuna Gold 1 x 25 box"


def test_a_year_written_wrong_on_an_own_bill_is_this_years_and_said():
    reading = reading_from_fields({"invoice_date": "09-11-2012", "total": 100}, today=datetime.date(2026, 12, 18))
    invoice_fill.year_for(reading, today=datetime.date(2026, 12, 18))

    assert reading.invoice_date == datetime.date(2026, 11, 9) and "09-11-2012" in reading.details["date_note"]


def test_two_shops_of_one_name_in_different_villages_are_not_taken_for_each_other(monkeypatch):
    shop = SimpleNamespace(pk=1, canonical_name="Vimal Kirana Mandalwadi")
    monkeypatch.setattr(invoice_fill, "Party", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: [shop])))
    monkeypatch.setattr(invoice_fill, "PartyAlias", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: [])))
    client = SimpleNamespace(firm_id=1)

    assert invoice_fill.match_party(client, "SALES", "Vimal Kirana Mandalwadi") == (shop, "exact")
    assert invoice_fill.match_party(client, "SALES", "Vimal Kirana Mandalvadi") == (shop, "sound")
    assert invoice_fill.match_party(client, "SALES", "Vimal Kirana Vasrali") == (None, "")


def test_a_product_of_another_size_than_the_line_says_is_never_kept():
    products = ["Namuna Gold Oil Tin 15 Ltr", "Namuna Gold Oil 1 Ltr 12 Pack"]
    for written in ("नमुना गोल्ड लिटर 1 X 25 बॉक्स", "नमुना गोल्ड लिटर १ X २५ बॉक्स", "namuna gold 1 x 25 box"):
        items = [{"description": products[0], "as_written": written, "unit": "tin", "pack_size": "15 litre", "quantity": "25"}]
        assert invoice_fill.use_known_names(items, products)
        assert (items[0]["description"], items[0]["read_description"]) == (products[1], written)
        assert (items[0]["unit"], items[0]["pack_size"]) == ("", "")
    right = [{"description": products[0], "as_written": "नमुना गोल्ड 15 litre X 10 tin", "unit": "tin", "pack_size": "15 litre"}]
    assert not invoice_fill.use_known_names(right, products) and right[0]["description"] == products[0]
    # The name left in its own script still finds the product, by how it is said.
    said = [{"description": "नमुना गोल्ड", "as_written": "नमुना गोल्ड लिटर 1 x 25 बॉक्स", "unit": "box", "pack_size": ""}]
    assert not invoice_fill.use_known_names(said, products) and said[0]["description"] == products[1]
    # Nothing of that size is on the list: what the page says, not a wrong product.
    none = [{"description": products[0], "as_written": "नमुना गोल्ड 5 लिटर X 4", "unit": "", "pack_size": ""}]
    assert invoice_fill.use_known_names(none, products) and none[0]["description"] == "नमुना गोल्ड 5 लिटर X 4"


def test_a_line_that_does_not_say_which_oil_fits_both():
    products = ["Namuna Gold Groundnut Oil 1 Ltr Pp (12 Pack)", "Namuna Gold Soyabean Ref Oil 1 Ltr Pp (12 Pack)", "Namuna Gold Soyabean Ref Oil 15 Ltr Tin",
                "Namuna Lite Sunflower Oil 1 Ltr Pp (12 Pack)"]
    groundnut, soyabean = products[:2]

    assert invoice_fill.alike_products("नमुना गोल्ड लिटर 1 x 25 बॉक्स", groundnut, products) == [groundnut, soyabean]
    assert invoice_fill.alike_products("Namuna Gold Soyabean 1 ltr x 25 box", soyabean, products) == [soyabean]
    assert invoice_fill.alike_products("", groundnut, products) == [groundnut]


@pytest.mark.parametrize(("dearer", "asked"), [(19000, False), (14300, True), (None, True)])
def test_a_product_the_bill_does_not_name_goes_by_price_or_is_asked(dearer, asked, monkeypatch):
    from ledger.invoice_intake import _settle_product

    groundnut, soyabean = ours = ["Namuna Gold Groundnut Oil 1 Ltr 12 Pack", "Namuna Gold Soyabean Oil 1 Ltr 12 Pack"]
    before = {soyabean: {"piece_paise": 14000, "per_box": 12}, **({groundnut: {"piece_paise": dearer, "per_box": 12}} if dearer else {})}
    monkeypatch.setattr(invoice_fill, "known_lines", lambda client, around: before)
    parsed = SimpleNamespace(unsure=[], checks=[], details={}, invoice_date=datetime.date(2026, 11, 7))
    line = {"description": groundnut, "as_written": "namuna gold 1 ltr x 25 box", "quantity": "25", "unit": "box", "amount_paise": 4190476}

    for _ in range(2):  # the same doubt is said once
        _settle_product(None, parsed, line, ours, lambda name: None)

    assert parsed.unsure == ["items"]
    assert [c.name for c in parsed.checks] == (["product_choice"] if asked else [])
    assert line["description"] == (groundnut if asked else soyabean)
    assert parsed.details.get("line_note", "").count("chosen by its price") == (0 if asked else 1)


@pytest.mark.parametrize(
    ("line", "ours"),
    [("नमुना गोल्ड", True), ("नमुना गोल्ड लिटर 1 x 25 बॉक्स", True), ("Namuna Gold", True), ("नमुना साबण", False), ("किराणा सामान", False), ("", False)],
)
def test_goods_left_in_their_own_script_are_still_the_clients_goods(line, ours):
    assert invoice_fill.deals_in([{"description": line}], ["Namuna Gold Groundnut Oil 1 Ltr", "Namuna Lite Sunflower Oil 1 Ltr"]) is ours


def test_a_line_left_in_its_own_script_is_named_and_asked_about_like_any_other():
    from ledger.invoice_intake import _settle_product

    ours = ["Namuna Gold Groundnut Oil 1 Ltr 12 Pack", "Namuna Gold Soyabean Oil 1 Ltr 12 Pack"]
    items = [{"description": "नमुना गोल्ड", "as_written": "नमुना गोल्ड ... 1 x 25 box", "pack_size": "1 litre", "quantity": "25", "unit": "box", "amount_paise": 4190476}]
    parsed = SimpleNamespace(unsure=[], checks=[], details={}, invoice_date=None)

    assert invoice_fill.deals_in(items, ours)
    invoice_fill.use_known_names(items, ours)
    assert items[0]["description"] in ours
    _settle_product(None, parsed, items[0], ours, lambda name: None)
    assert [c.name for c in parsed.checks] == ["product_choice"]


@pytest.mark.parametrize(("bought_on", "used"), [("2026-11-27", True), ("2026-10-08", True), ("2026-09-30", False), ("2025-07-25", False), ("", False)])
def test_only_a_purchase_of_about_the_same_time_gives_a_price(bought_on, used, monkeypatch):
    from ledger import invoice_intake

    line = {"description": "Namuna Gold Groundnut Oil 1 Ltr", "quantity": "10", "unit": "nos", "amount_paise": 140000}
    monkeypatch.setattr(invoice_intake, "fields_of", lambda reading: {"invoice_date": bought_on, "items": [line]})
    found = SimpleNamespace(exclude=lambda **kw: SimpleNamespace(order_by=lambda *a: [SimpleNamespace(kind="PURCHASE")]))
    monkeypatch.setattr(invoice_fill, "InvoiceReading", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: found)))
    client = SimpleNamespace(firm_id=1)

    assert bool(invoice_fill.known_lines(client, around=datetime.date(2026, 11, 7))) is used
    assert invoice_fill.known_lines(client)
