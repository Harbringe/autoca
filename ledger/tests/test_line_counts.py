"""A line's name, size, packing, count and unit, each told apart; and stock counted in one unit."""

from __future__ import annotations

import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from ledger import inventory, line_counts
from ledger.item_names import parts


@pytest.mark.parametrize(
    ("name", "product", "size", "packing", "packs"),
    [
        ("NAMUNA GOLD REF. OIL 15 LTR (A+) TIN PATTI PACK", "Namuna Gold Ref Oil", "15 Ltr", "Tin Patti Pack A+", None),
        ("Namuna Gold Ref Oil A+ Tin Patti Pack 15 Ltr", "Namuna Gold Ref Oil", "15 Ltr", "Tin Patti Pack A+", None),
        ("NAMUNA GOLD REF. OIL 1 LTR PP (12 PACK)", "Namuna Gold Ref Oil", "1 Ltr", "", 12),
        ("Water Bottle 1 Ltr", "Water Bottle", "1 Ltr", "", None),
        ("Portland Cement", "Portland Cement", "", "", None),
    ],
)
def test_a_name_is_taken_apart(name, product, size, packing, packs):
    assert (lambda p: (p.product, p.size, p.packing, p.packs))(parts(name)) == (product, size, packing, packs)


@pytest.mark.parametrize(
    ("line", "count", "unit"),
    [("नमुना गोल्ड लिटर 1 x 25 बॉक्स", "25", "box"), ("नमुना १५ लिटर × २० टिन", "20", "tin"), ("namuna gold 4 kg x 10 dabba", "10", "dabba")],
)
def test_the_count_and_unit_are_the_ones_the_line_ends_in(line, count, unit):
    item = {"as_written": line, "description": "Namuna Gold", "quantity": "1", "unit": "tin", "rate_paise": 5}
    assert line_counts.count_as_written([item]) is True
    assert (item["quantity"], item["unit"], item["rate_paise"]) == (count, unit, None)


@pytest.mark.parametrize("line", ["NAMUNA OIL 12 x 1 LTR", "NAMUNA OIL 1 LTR x 12 PACK", "NAMUNA OIL 15 LTR TIN", ""])
def test_a_pack_printed_in_a_name_is_not_taken_for_the_count(line):
    assert line_counts.written_count(line) is None


def settled(**item):
    line = {"description": "", "read_description": "", "pack_size": "", "boxes": "", "pieces": "", "quantity": "", "unit": "", **item}
    said = line_counts.settle(line, line.pop("packs", None))
    return line, said


def test_boxes_and_pieces_are_worked_out_from_each_other():
    sold, _ = settled(description="Namuna Oil 1 Ltr 12 Pack", pack_size="1", quantity="25", unit="box")
    assert [sold[k] for k in ("pack_size", "per_box", "boxes", "pieces", "unit")] == ["1 Ltr", "12", "25", "300", "box"]
    # A jar whose box is told only by the two counts printed.
    jar, _ = settled(description="Namuna Oil Jar 4 Kg", quantity="100", unit="NO'S", boxes="25")
    assert [jar[k] for k in ("pack_size", "per_box", "boxes", "pieces", "unit")] == ["4 Kg", "4", "25", "100", "nos"]
    tin, _ = settled(description="Namuna Oil Tin 15 Ltr", quantity="25", unit="nos", boxes="25", pieces="25", pack_size="1X1")
    assert [tin[k] for k in ("pack_size", "per_box", "boxes", "pieces")] == ["15 Ltr", "", "25", ""]


def test_a_word_that_may_be_a_box_or_a_tin_is_told_by_what_one_costs():
    before = line_counts.bought([[{"description": "Namuna Gold Oil 4 KG JAR", "quantity": "100", "boxes": "25", "unit": "NO'S", "amount_paise": 6400000}]])
    (known,) = before.values()
    assert known == {"piece_paise": 64000, "per_box": 4}
    for amount, unit in ((2609524, "box"), (650000, "jar"), (9900000, "dabba")):
        line = {"description": "Namuna Gold Oil Jar 4 Kg", "quantity": "10", "unit": "dabba", "amount_paise": amount}
        line_counts.unit_by_price(line, known)
        assert line["unit"] == unit


def test_a_product_spelled_a_little_differently_takes_the_clients_spelling():
    from ledger.invoice_fill import as_listed

    ours = ["NAMUNA GOLD SOYABEAN OIL 1 LTR PP (12 PACK)", "NAMUNA GOLD SOYABEAN OIL 15 LTR TIN"]
    assert as_listed("Namuna Gold Soybean Oil 1 LTR (12 PACK)", ours) == ours[0]
    for other in ("Namuna Gold Soybean Oil 5 LTR TIN", "Namuna Gold Sunflower Oil 15 LTR TIN"):
        assert as_listed(other, ours) == other


def test_a_unit_taken_from_the_column_beside_is_put_right_and_a_mixed_bill_is_not():
    def lines(*units):
        return [{"unit": u, "pack_size": "15 Ltr", "packing": "Tin"} for u in units]

    boxed = lines("nos", "box")
    line_counts.one_stray_unit(boxed)
    assert [i["unit"] for i in boxed] == ["nos", "nos"]
    stray, mixed = lines("nos", "nos", "bag"), lines("tin", "box", "bag")
    line_counts.one_stray_unit(stray)
    line_counts.one_stray_unit(mixed)
    assert [i["unit"] for i in stray] == ["nos"] * 3 and [i["unit"] for i in mixed] == ["tin", "box", "bag"]


def test_the_count_sold_is_never_taken_for_the_pieces_in_a_box():
    for written in ("नमुना 4 kg x 10 डबा", "Namuna 4 kg x 10 box"):
        line, _ = settled(description="Namuna Gold Oil Jar 4 Kg", read_description=written, quantity="10", unit="box", packs=4)
        assert (line["per_box"], line["pieces"]) == ("4", "40")


def test_a_column_headed_with_two_units_is_the_piece():
    assert [line_counts.unit_of(u) for u in ("CTN/TIN", "NO'S", "Pcs", "Box", "ltr")] == ["tin", "nos", "nos", "box", ""]


def test_boxes_that_do_not_make_the_pieces_are_said():
    _, wrong = settled(description="Namuna Oil 1 Ltr 12 Pack", quantity="1000", unit="nos", boxes="100", pieces="1000")
    assert wrong == "100 boxes of 12 make 1200, and the line says 1000."


@pytest.mark.parametrize(("unit", "left"), [("nos", Decimal(1200)), ("box", Decimal(100))])
def test_goods_bought_by_the_piece_and_sold_by_the_box_are_counted_in_the_products_own_unit(monkeypatch, unit, left):
    from ledger.models import StockItem

    item = SimpleNamespace(name="Namuna Oil 1 Ltr 12 Pack", unit=unit, packs_per_unit=12)
    monkeypatch.setattr(StockItem, "objects", SimpleNamespace(filter=lambda **_: [item]))
    day = datetime.date(2026, 11, 7)
    moves = [
        inventory.Movement(day, "IN", item.name, "nos", Decimal(1500), 150000),
        inventory.Movement(day, "OUT", item.name, "box", Decimal(25), 40000),
    ]
    (found,) = inventory.summarise(inventory._one_unit(SimpleNamespace(firm_id=1), moves), 2026)
    assert (found.closing_qty, found.unit) == (left, unit)


def test_a_unit_that_cannot_be_turned_is_left_alone(monkeypatch):
    from ledger.models import StockItem

    item = SimpleNamespace(name="Namuna Oil 1 Ltr", unit="nos", packs_per_unit=None)
    monkeypatch.setattr(StockItem, "objects", SimpleNamespace(filter=lambda **_: [item]))
    moves = [inventory.Movement(datetime.date(2026, 11, 7), "OUT", item.name, "box", Decimal(25), 0)]
    assert inventory._one_unit(SimpleNamespace(firm_id=1), moves) == moves


BEFORE = {
    "Namuna Oil Jar 4 Kg": {"piece_paise": 64000, "per_box": 4},
    "Namuna Oil Tin 15 Kg": {"piece_paise": 229500, "per_box": None},
    "Other Oil Jar 4 Kg": {"piece_paise": 65000, "per_box": 4},
}


@pytest.mark.parametrize(
    ("name", "amount", "doubted"),
    [
        ("Namuna Oil Tin 15 Kg", 2609500, True),  # ten at 2,609.50 each: four jars at 640, not a tin at 2,295
        ("Namuna Oil Tin 15 Kg", 2340000, False),  # the price of the tin
        ("Namuna Oil Jar 4 Kg", 2609500, False),  # a boxful, as read
        ("Namuna Oil Tin 15 Kg", 4000000, False),  # fits no size: nothing to say
        ("Namuna Oil 1 Ltr", 2609500, False),  # never bought: nothing to go by
    ],
)
def test_a_size_whose_price_is_that_of_another_size_is_doubted(name, amount, doubted):
    said = line_counts.size_by_price({"description": name, "quantity": "10", "amount_paise": amount}, BEFORE)
    assert said == ("Namuna Oil: the size was read as 15 Kg, but the price fits 4 Kg, 4 to a box. Check the size on the bill." if doubted else "")


@pytest.mark.parametrize(
    ("sunflower", "amount", "right"),
    [
        (19000, 1680000, "Gold Palm Oil 1 Ltr"),  # ten boxes of twelve at 140 each: the palm oil's price, far from the other's
        (19000, 2300000, "Gold Sunflower Oil 1 Ltr"),
        (19000, 2000000, ""),  # between the two
        (14500, 1680000, ""),  # both cost about that
        (None, 1680000, ""),  # one was never bought, so it could be that one
    ],
)
def test_a_price_names_the_product_only_when_it_fits_one_alone(sunflower, amount, right):
    fits = {
        "Gold Palm Oil 1 Ltr": {"piece_paise": 14000, "per_box": 12},
        "Gold Sunflower Oil 1 Ltr": {"piece_paise": sunflower, "per_box": 12} if sunflower else None,
    }
    assert line_counts.which_product({"quantity": "10", "amount_paise": amount}, fits) == right
