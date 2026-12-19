"""One tidy way to write a product, and two sizes of one product kept apart."""

import pytest

from ledger.item_memory import similar
from ledger.item_names import sizes_differ, tidy


@pytest.mark.parametrize(
    ("printed", "name", "size", "packs"),
    [
        ("Namuna Gold Soyabean Ref.Oil 1 Ltr Pp (12 Pack)", "Namuna Gold Soyabean Ref Oil 1 Ltr 12 Pack", "1 Ltr", 12),
        ("NAMUNA GOLD SOYABEAN REF OIL 12X1 LTR", "Namuna Gold Soyabean Ref Oil 1 Ltr 12 Pack", "1 Ltr", 12),
        ("Namuna Vanaspati 500 ML x 20", "Namuna Vanaspati 500 ml 20 Pack", "500 ml", 20),
        ("Sunflower Oil 15 KGS tin", "Sunflower Oil Tin 15 Kg", "15 Kg", None),
        ("Ghee 0.5 ltr. pouch", "Ghee Pouch 0.5 Ltr", "0.5 Ltr", None),
        ("Portland Cement", "Portland Cement", "", None),
        ("M.S. Pipe 2.5 inch", "M.S. Pipe 2.5 Inch", "", None),
        ("PP rope", "PP Rope", "", None),
        ("UltraTech Cement 120 Bags", "UltraTech Cement 120 Bags", "", None),
        ("Combo 1 ltr oil and 500 ml ghee", "Combo 1 Ltr Oil and 500 Ml Ghee", "", None),
        ("", "", "", None),
    ],
)
def test_a_name_is_tidied(printed, name, size, packs):
    got = tidy(printed)
    assert (got.name.lower(), got.size, got.packs) == (name.lower(), size, packs)
    assert tidy(got.name) == got  # tidying again changes nothing


def test_two_sizes_of_one_oil_are_two_products():
    assert sizes_differ("Namuna Gold Oil 500 ml", "Namuna Gold Oil 1 Ltr")
    assert not similar("Namuna Gold Soyabean Oil 500 ml", "Namuna Gold Soyabean Oil 1 Ltr")
    assert similar("Namuna Gold Soyabean Oil 500 ml", "NAMUNA GOLD SOYABEAN OIL 0.5 LTR")
    assert similar("Namuna Gold Soyabean Oil", "Namuna Gold Soyabean Oil 1 Ltr")
