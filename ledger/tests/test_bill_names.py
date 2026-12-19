"""A handwritten name read twice, told apart by sound, and the figures of a bill that prove or repair each other (invented names)."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from core.identifiers import gstin_check_character
from integrations.llm.base import LLMError
from ledger import bill_names, invoice_fill, invoice_vision
from ledger.invoice_reader import doubts, reading_from_fields
from ledger.name_check import sounds_of

GSTIN = "27AABCR1234F1Z" + gstin_check_character("27AABCR1234F1Z")
OTHER_STATE = "36AABCR1234F1Z" + gstin_check_character("36AABCR1234F1Z")


class Model:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def complete_json_with_images(self, system, instruction, pages, **_):
        self.asked.append((instruction, len(pages)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(text=json.dumps(reply), model="m", prompt_tokens=1, completion_tokens=1)


@pytest.fixture(autouse=True)
def _no_records(monkeypatch):
    monkeypatch.setattr(invoice_vision, "record", lambda **_: None)
    monkeypatch.setattr(bill_names, "area_of", lambda client: "Market Road, Pune")


def page() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (40, 80), "white").save(out, format="PNG")
    return out.getvalue()


def written(name="Vimla Kirana", original="विमला किराणा"):
    return reading_from_fields({"buyer_name": name, "buyer_name_original": original, "total": 100})


def test_names_said_the_same_in_either_script_sound_the_same():
    assert sounds_of("Najeer Kirana Vasarali") == sounds_of("Nazir Kirana Vasrali") == sounds_of("नजीर किराणा वासराळी")
    assert sounds_of("Vimal Kirana Pune") != sounds_of("Vimal Kirana Nashik")


def test_a_name_in_its_own_script_is_read_again_closer_and_the_first_reading_is_kept_beside_it():
    parsed = written()
    model = Model({"words": ["विमल", "किराणा", "पुणे"], "english": ["Vimal", "Kirana", "Pune"], "other_readings": ["विमान किराणा पुणे"]})

    bill_names.look_closer(parsed, lambda: [page()], model)

    assert (parsed.buyer_name, parsed.details["buyer_name_original"]) == ("Vimal Kirana Pune", "विमल किराणा पुणे")
    assert parsed.name_readings == ["विमला किराणा", "विमान किराणा पुणे", "Vimla Kirana"] and "buyer_name" in parsed.unsure
    assert "Market Road, Pune" in model.asked[0][0] and model.asked[0][1] == 2


def test_a_name_in_english_letters_is_not_read_again_and_a_failure_changes_nothing():
    plain = reading_from_fields({"buyer_name": "Vimal Kirana", "total": 100})
    bill_names.look_closer(plain, lambda: pytest.fail("no page is wanted"), Model())

    parsed = written()
    bill_names.look_closer(parsed, lambda: [page()], Model(LLMError("down")))
    assert parsed.buyer_name == "Vimla Kirana"


def test_a_second_reading_whose_english_is_another_name_is_not_taken():
    parsed = written()
    bill_names.take(parsed, "buyer_name", {"words": ["विमल", "किराणा"], "english": "Ganesh Kirana", "other_readings": []})
    assert parsed.buyer_name == "Vimla Kirana"


def test_parties_are_found_by_sound_or_by_another_reading_and_never_when_two_fit(monkeypatch):
    shops = [SimpleNamespace(pk=i, canonical_name=n, gstin_hash="") for i, n in enumerate(("Nazir Kirana Vasrali", "Vimal Kirana Pune"))]
    monkeypatch.setattr(invoice_fill, "Party", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: shops)))
    monkeypatch.setattr(invoice_fill, "PartyAlias", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: [])))
    client = SimpleNamespace(firm_id=1)

    assert invoice_fill.match_party(client, "SALES", "Najeer Kirana Vasarali", "नजीर किराणा वासराळी") == (shops[0], "sound")
    assert invoice_fill.match_party(client, "SALES", "Ganesh Kirana Wai", readings=["विमल किराणा पुणे"]) == (shops[1], "reading")
    shops.append(SimpleNamespace(pk=9, canonical_name="Najir Kirana Vasrali", gstin_hash=""))
    assert invoice_fill.match_party(client, "SALES", "Najeer Kirana Vasaraali")[1] not in ("sound", "exact")


def bill(**fields):
    return reading_from_fields({"taxable": 10000, "cgst": 250, "sgst": 250, "total": 10500, **fields})


def test_gst_read_for_one_half_or_misread_is_what_lies_between_the_value_and_the_total():
    for wrong in ({"sgst": None}, {"cgst": 260}, {"cgst": 520, "sgst": 520}):
        parsed = bill(**wrong)
        assert (parsed.taxable_paise, parsed.cgst_paise, parsed.sgst_paise, parsed.total_paise) == (10000_00, 250_00, 250_00, 10500_00)
        assert "repaired_figure" in [c.name for c in parsed.failed]


def test_gst_between_two_states_is_igst():
    parsed = bill(cgst=None, sgst=None, supplier_gstin=OTHER_STATE, buyer_gstin=GSTIN)
    assert (parsed.cgst_paise, parsed.sgst_paise, parsed.igst_paise) == (0, 0, 500_00)


def test_a_difference_that_is_no_gst_rate_is_left_and_a_bill_with_no_gst_gets_none():
    assert bill(sgst=None, total=10700).sgst_paise == 0
    assert bill(cgst=None, sgst=None).cgst_paise == 0


def test_paise_dropped_from_a_whole_rupee_total_are_rounding():
    parsed = reading_from_fields({"taxable": 1012.40, "cgst": 25.31, "sgst": 25.31, "total": 1063})
    assert parsed.round_off_paise == -2
    parsed = reading_from_fields({"taxable": 1012, "cgst": 25.3, "sgst": 25.3, "total": 1063})
    assert parsed.round_off_paise == 40


def test_one_misread_line_is_put_right_from_its_quantity_and_rate():
    lines = [{"description": "A", "quantity": 10, "rate": 400, "amount": 4000}, {"description": "B", "quantity": 12, "rate": 500, "amount": 5000}]
    parsed = bill(items=lines)
    assert [i["amount_paise"] for i in parsed.items] == [4000_00, 6000_00] and "items" in parsed.unsure and not doubts(parsed)


def test_figures_that_do_not_add_up_are_asked_again_once_and_the_better_reading_is_used():
    lines = [{"description": "A", "amount": 10000}]
    right = {"taxable": 10000, "cgst": 250, "sgst": 250, "total": 10500, "items": lines}
    wrong = {**right, "total": 10900, "invoice_no": "20"}
    right = {**right, "invoice_no": "28"}
    for second, total in ((right, 10500_00), (wrong, 10900_00), (LLMError("down"), 10900_00)):
        model = Model(wrong, second)
        parsed = invoice_vision.read_scanned_invoice(b"", 1, model, page_images=[page()])
        assert parsed.invoice_no == "20"  # asked again about the figures only
        assert parsed.total_paise == total and len(model.asked) == 2 and "did not add up" in model.asked[1][0]
    model = Model(right)
    invoice_vision.read_scanned_invoice(b"", 1, model, page_images=[page()])
    assert len(model.asked) == 1


def test_the_clients_own_gstin_with_a_letter_dropped_is_the_clients_own():
    parsed = bill(buyer_gstin=GSTIN[:-2] + GSTIN[-1])
    assert parsed.buyer_gstin == ""
    invoice_fill.known_gstins(None, parsed, {GSTIN, OTHER_STATE})
    assert parsed.buyer_gstin == GSTIN and parsed.rejected == []


def test_the_area_is_taken_from_a_purchase_that_is_not_confirmed_yet(monkeypatch):
    from ledger import invoice_intake
    from ledger.models import InvoiceReading

    monkeypatch.undo()
    kept = [
        SimpleNamespace(kind="", fields={"suggested_kind": "SALES", "buyer_address": "Not this one"}),
        SimpleNamespace(kind="", fields={"suggested_kind": "PURCHASE", "buyer_address": "Market Road,  Nashik"}),
    ]
    rows = SimpleNamespace(exclude=lambda **_: SimpleNamespace(order_by=lambda *_: kept))
    monkeypatch.setattr(InvoiceReading, "objects", SimpleNamespace(filter=lambda **_: rows))
    monkeypatch.setattr(invoice_intake, "fields_of", lambda reading: reading.fields)

    assert bill_names.area_of(SimpleNamespace(firm_id=1, address="")) == "Market Road, Nashik"
    assert bill_names.area_of(SimpleNamespace(firm_id=1, address="Station Road, Wai")) == "Station Road, Wai"


def test_a_name_parted_elsewhere_or_filed_without_its_village_is_the_same_shop(monkeypatch):
    shops = [SimpleNamespace(pk=i, canonical_name=n, gstin_hash="") for i, n in enumerate(("SHIV SHANKAR KIRANA VASRALI", "Vimal Kirana"))]
    monkeypatch.setattr(invoice_fill, "Party", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: shops)))
    monkeypatch.setattr(invoice_fill, "PartyAlias", SimpleNamespace(objects=SimpleNamespace(filter=lambda **kw: [])))
    client = SimpleNamespace(firm_id=1)

    assert invoice_fill.match_party(client, "SALES", "Shivshankar Kirana Vasarali") == (shops[0], "sound")
    assert invoice_fill.match_party(client, "SALES", "Vimal Kirana Mandalwadi") == (shops[1], "alike")
    # With another branch on file, the village decides.
    shops.append(SimpleNamespace(pk=9, canonical_name="Vimal Kirana Pune", gstin_hash=""))
    assert invoice_fill.match_party(client, "SALES", "Vimal Kirana Mandalwadi") == (None, "")
