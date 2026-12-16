"""The English-letter name is compared with the Devanagari the reader copied beside it (invented names)."""

from __future__ import annotations

import pytest

from ledger.invoice_reader import reading_from_fields
from ledger.name_check import spelling_differs


@pytest.mark.parametrize(
    ("english", "written"),
    [
        ("Aditya Private Limited", "आदित्य प्रायवेट लिमीटेड"),
        ("Sandeep Kirana Wada", "संदीप किराणा वाडा"),
        ("Shri Ganesh Traders", "श्री गणेश ट्रेडर्स"),
        ("Vaibhav Agency", "वैभव एजन्सी"),
        ("Mahalaxmi Stores", "महालक्ष्मी स्टोअर्स"),
        ("Dnyaneshwar Phule", "ज्ञानेश्वर फुले"),
        ("Gupta Brothers", "गुप्ता ब्रदर्स"),
        ("Chaudhari & Sons", "चौधरी अँड सन्स"),
        ("Ramesh Kirana", "रमेश वाडा किराणा महेश"),
        ("Zaveri Jewellers", "झवेरी ज्वेलर्स"),
        ("R K Enterprises", "आर के एंटरप्रायझेस"),
        ("Namuna Traders", "નમૂના ટ્રેડર્સ"),  # another script: not judged
        ("Namuna Traders", ""),
    ],
)
def test_a_fair_spelling_is_left_alone(english, written):
    assert not spelling_differs(english, written)


@pytest.mark.parametrize(
    ("english", "written"),
    [
        ("Atiya Private Limited", "आदित्य प्रायवेट लिमीटेड"),
        ("Sunil Traders", "अनिल ट्रेडर्स"),
    ],
)
def test_a_name_that_does_not_match_what_the_page_writes_is_noticed(english, written):
    assert spelling_differs(english, written)


def test_a_misspelt_name_is_flagged_and_never_changed():
    reading = reading_from_fields({"supplier_name": "Atiya Private Limited", "supplier_name_original": "आदित्य प्रायवेट लिमीटेड", "total": 10})

    assert reading.supplier_name == "Atiya Private Limited"
    assert "supplier_name" in reading.unsure and not reading.proved
    detail = {c.name: c.detail for c in reading.failed}["name_spelling"]
    assert "Atiya Private Limited" in detail and "आदित्य" in detail
