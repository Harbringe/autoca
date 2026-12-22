"""Handwritten bills in any script: something always fills in, and nothing is misread into a different figure.

The shapes here are the ones a notebook cash bill takes (invented names and figures): the shop's name in Marathi, ``=`` between
rupees and paise, a bare ``=`` or ``/-`` after whole rupees, a total with or without tax, and dates and digits in Devanagari.
"""

from __future__ import annotations

import datetime
import time

import pytest

from core.identifiers import gstin_check_character
from ledger import invoice_vision
from ledger.invoice_reader import _money_value, _parse_date, reading_from_fields

GSTIN = "27AABCR1234F1Z" + gstin_check_character("27AABCR1234F1Z")


@pytest.mark.parametrize(
    ("written", "paise"),
    [
        ("41,905=76", 41_905_76),
        ("1047=62", 1_047_62),
        ("44000=00", 44_000_00),
        ("41100 =", 41_100_00),
        ("41,905=76=", 41_905_76),
        ("500/-", 500_00),
        ("₹ 500/-", 500_00),
        ("१२५०.५०", 1_250_50),
        ("४१,१००=", 41_100_00),
        ("-0.16", -16),
        ("(-)0.16", -16),
    ],
)
def test_a_handwritten_amount_is_read_as_the_figure_it_means(written, paise):
    assert _money_value(written) == paise


def test_a_long_run_of_marks_is_cut_off_at_once_not_backtracked_over():
    # The model's reply is not trusted input: a long run of " =" must not hang the reader (CodeQL py/redos, alert 16).
    started = time.monotonic()

    assert _money_value("=" + " =" * 100_000) is None
    assert _money_value("1" + " =" * 100_000 + "x") is None
    assert _money_value("41,905=76" + " =" * 100_000) is None  # longer than any amount: not read in part either
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize(
    ("written", "date"),
    [
        ("०७-११-२६", datetime.date(2026, 11, 7)),
        ("07-11-26", datetime.date(2026, 11, 7)),
        ("१५ नोव्हेंबर २०२६", datetime.date(2026, 11, 15)),
        ("5 डिसेंबर 26", datetime.date(2026, 12, 5)),
        ("3 जनवरी 2026", datetime.date(2026, 1, 3)),
        ("12 सप्टेंबर, 2026", datetime.date(2026, 9, 12)),
        ("1 सितम्बर 2026", datetime.date(2026, 9, 1)),
    ],
)
def test_a_date_in_any_script_or_month_language_is_understood(written, date):
    assert _parse_date(written) == date


def test_a_notebook_cash_bill_fills_in_and_its_arithmetic_ties():
    # 39,142.86 + 978.57 + 978.57 = 41,100.00, written the way a cash bill writes it.
    reading = reading_from_fields(
        {
            "buyer_name": "Namuna Kirana Gavthan", "buyer_name_original": "नमुना किराणा गावठाण", "invoice_no": "20",
            "invoice_date": "2026-11-09", "taxable": "39142=86", "cgst": "978=57", "sgst": "978=57", "total": "41100 =",
            "payment_mode": "cash",
            "items": [{"description": "Sample Gold oil 5 kg x 15 box", "quantity": 15, "unit": "box", "amount": "39142=86"}],
        },
        today=datetime.date(2026, 12, 15),
    )

    assert reading.taxable_paise == 39_142_86 and reading.cgst_paise == 978_57 and reading.total_paise == 41_100_00
    assert reading.items[0]["amount_paise"] == 39_142_86
    assert reading.buyer_name == "Namuna Kirana Gavthan"
    assert reading.details["buyer_name_original"] == "नमुना किराणा गावठाण"
    assert reading.payment_mode == "cash" and reading.invoice_no == "20"
    # It fills in; only the GSTIN a cash bill does not carry fails.
    assert [c.name for c in reading.failed] == ["gstin"]


def test_a_total_only_bill_takes_the_total_as_the_taxable_value_and_says_so():
    reading = reading_from_fields({"buyer_name": "Namuna Kirana", "invoice_no": "8", "invoice_date": "2026-11-07", "total": "4500/-"})

    assert reading.taxable_paise == 4_500_00 and reading.total_paise == 4_500_00
    assert "taxable" in reading.unsure
    assert "no tax" in reading.details["taxable_note"]
    assert "arithmetic" not in [c.name for c in reading.failed] and not reading.proved


def test_a_taxable_value_taken_from_the_total_is_never_proved_so_never_booked_on_its_own():
    # Everything else is there and right; only the derived taxable value stands between it and the system booking it.
    reading = reading_from_fields(
        {"supplier_gstin": GSTIN, "invoice_no": "8", "invoice_date": "2026-11-07", "total": 4500, "document_type": "receipt"},
        today=datetime.date(2026, 12, 15),
    )
    assert reading.taxable_paise is None  # a GSTIN means a GST invoice: not filled
    chit = reading_from_fields({"invoice_no": "8", "invoice_date": "2026-11-07", "total": 4500}, today=datetime.date(2026, 12, 15))
    assert not chit.proved and "taxable_from_total" in [c.name for c in chit.failed]


def test_a_printed_tax_invoice_whose_tax_rows_were_missed_is_not_shown_as_zero_tax():
    for fields in ({"supplier_gstin": GSTIN, "total": 11800}, {"document_type": "Tax Invoice", "total": 11800}):
        reading = reading_from_fields(fields)
        assert reading.taxable_paise is None and "taxable_note" not in reading.details


def test_a_total_only_bill_with_a_round_off_still_ties():
    reading = reading_from_fields({"total": 1000, "round_off": 0.4})

    assert reading.taxable_paise == 999_60
    assert "arithmetic" not in [c.name for c in reading.failed]


def _tax_without_taxable(**over):
    """Lines and both tax rows written, no taxable line: tax at 5% a side short by 3 rupees, and a total 60 short again."""
    fields = {
        "supplier_gstin": GSTIN, "invoice_no": "8", "invoice_date": "2026-11-07",
        "cgst": "14997", "sgst": "14997", "total": "329934",
        "items": [{"description": "Sample item A", "amount": 100000}, {"description": "Sample item B", "amount": 200000}],
    }
    fields.update(over)
    return reading_from_fields(fields, today=datetime.date(2026, 12, 15))


def test_a_bill_with_tax_but_no_taxable_line_takes_the_lines_total_and_their_rate():
    reading = _tax_without_taxable()

    assert reading.taxable_paise == 3_00_000_00
    assert [(i["gst_rate"], i["gst_rate_derived"]) for i in reading.items] == [(10.0, True), (10.0, True)]
    assert "taxable" in reading.unsure and "lines" in reading.details["taxable_from_lines_note"]
    assert "taxable_note" not in reading.details  # that one says the bill shows no tax


def test_the_gaps_in_such_a_bill_are_flagged_not_hidden():
    failed = {c.name: c.detail for c in _tax_without_taxable().failed}

    assert "3.00 less" in failed["gst_amount"] and "each" in failed["gst_amount"]
    assert "not a usual GST rate" in failed["gst_amount"]
    assert "60.00 more than the total" in failed["arithmetic"]
    assert "amounts_found" not in failed


def test_a_taxable_value_taken_from_the_lines_is_never_proved_even_when_everything_ties():
    reading = _tax_without_taxable(cgst="27000", sgst="27000", total="354000")

    assert reading.taxable_paise == 3_00_000_00 and reading.items[0]["gst_rate"] == 18.0
    assert [c.name for c in reading.failed] == ["taxable_from_lines"] and not reading.proved


def test_tax_without_a_taxable_line_or_a_total_is_left_empty_when_the_lines_cannot_give_one():
    for items in ([], [{"description": "A", "amount": 100}, {"description": "B"}]):
        reading = reading_from_fields({"cgst": 900, "sgst": 900, "items": items})

        assert reading.taxable_paise is None and "amounts_found" in [c.name for c in reading.failed]


def test_names_written_in_their_own_script_are_kept_beside_the_english_letters():
    reading = reading_from_fields({"supplier_name": "Namuna Traders", "supplier_name_original": " नमुना  ट्रेडर्स ", "total": 10})

    assert reading.supplier_name == "Namuna Traders"
    assert reading.details["supplier_name_original"] == "नमुना ट्रेडर्स"


def test_the_prompt_tells_the_model_about_handwriting_scripts_and_rupee_paise_marks():
    text = invoice_vision.INSTRUCTION

    assert "handwritten" in text and "any language or script" in text
    assert "1047=62 is 1047.62" in text and "500/-" in text
    assert '"supplier_name_original"' in text and '"buyer_name_original"' in text
    for key in ("supplier_name_original", "buyer_name_original"):
        assert key in invoice_vision.INVOICE_SCHEMA["properties"] and key in invoice_vision.INVOICE_SCHEMA["required"]


def test_a_value_before_tax_written_as_zero_is_read_as_none_and_taken_from_the_lines():
    reading = _tax_without_taxable(taxable=0, cgst="27000", sgst="27000", total="354000")

    assert reading.taxable_paise == 3_00_000_00 and not reading.proved


def test_an_interstate_bill_with_no_taxable_line_is_added_up_too():
    reading = _tax_without_taxable(cgst=None, sgst=None, igst="54000", total="354000")

    assert reading.taxable_paise == 3_00_000_00 and reading.items[0]["gst_rate"] == 18.0 and not reading.proved


def test_lines_with_no_rate_take_the_one_the_tax_comes_to_and_an_unusual_one_is_flagged():
    lines = [{"description": "Sample item A", "amount": 100000}, {"description": "Sample item B", "amount": 200000}]
    odd = reading_from_fields({"taxable": 300000, "igst": 27000, "total": 327000, "items": lines})
    usual = reading_from_fields({"taxable": 300000, "igst": 54000, "total": 354000, "items": lines})

    assert [i["gst_rate"] for i in odd.items] == [9.0, 9.0] and "9%" in next(c.detail for c in odd.failed if c.name == "gst_amount")
    assert [i["gst_rate"] for i in usual.items] == [18.0, 18.0] and "gst_amount" not in [c.name for c in usual.failed]


def test_a_bill_with_a_total_and_tax_but_no_value_or_lines_takes_the_total_less_the_tax():
    reading = reading_from_fields({"cgst": 900, "sgst": 900, "total": 11800, "items": []})

    assert reading.taxable_paise == 10_000_00 and "taxable" in reading.unsure and not reading.proved
    assert "total less the GST" in next(c.detail for c in reading.failed if c.name == "taxable_from_lines")


def test_lines_written_with_the_gst_in_them_are_not_taken_for_the_value():
    lines = [{"description": "Sample item A", "amount": 5900}, {"description": "Sample item B", "amount": 5900}]
    reading = reading_from_fields({"cgst": 900, "sgst": 900, "total": 11800, "items": lines})

    assert reading.taxable_paise == 10_000_00 and not reading.proved
