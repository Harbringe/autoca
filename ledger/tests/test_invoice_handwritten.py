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


def test_a_bill_with_tax_but_no_taxable_value_is_not_filled_in():
    # Tax was read and the taxable value was missed: that is a misread, not a bill with no tax.
    reading = reading_from_fields({"cgst": 900, "sgst": 900, "total": 11800})

    assert reading.taxable_paise is None
    assert "taxable_note" not in reading.details
    assert "amounts_found" in [c.name for c in reading.failed]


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
