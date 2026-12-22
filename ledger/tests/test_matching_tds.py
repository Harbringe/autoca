"""What a customer may have deducted from a sales bill before paying it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ledger import matching
from ledger.models import BillKind


@pytest.mark.parametrize(("section", "expected"), [("194H", [2_000_00, 5_000_00]), ("194C", [1_000_00, 2_000_00]), ("", [])])
def test_the_usual_rates_of_the_customers_section_are_tried(section, expected):
    bill = SimpleNamespace(
        kind=BillKind.SALES, party=SimpleNamespace(tds_section=section), open_paise=1_18_000_00, total_paise=1_18_000_00, taxable_paise=1_00_000_00
    )

    assert matching._tds_options(bill) == expected
