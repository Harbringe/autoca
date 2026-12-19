"""Every alert goes to a screen that exists, and to the one record when it is about only one."""

import pathlib
import re
from types import SimpleNamespace

from ledger import alerts, openitems

ROUTES = pathlib.Path(__file__).resolve().parents[2] / "web" / "src" / "routes" / "_app" / "clients" / "$clientId"


def item(link=None):
    return SimpleNamespace(item=SimpleNamespace(link=link))


def test_one_bill_or_file_opens_itself_and_several_open_their_own_list():
    one = {"type": "invoice", "id": "x"}
    assert alerts._where("invoice_unbooked", [item(one)]) == ("bills/x", {"as": "reading"})
    assert alerts._where("invoice_unbooked", [item(one), item(one)]) == ("invoices", {})
    assert alerts._where("bill_without_document", [item({"type": "bill", "id": "b"})]) == ("bills/b", {"as": "bill"})
    assert alerts._where("money_on_account", [item()]) == ("open-items", {"kind": "money_on_account"})


def test_every_screen_an_alert_names_is_a_page():
    source = pathlib.Path(alerts.__file__).read_text(encoding="utf-8")
    named = set(re.findall(r'^\s+"(review|statements|daybook|books|tds)",$', source, flags=re.M)) | set(alerts.ITEM_SCREEN.values())
    named |= {alerts._where(kind, [item(), item()])[0] for kind in openitems._DETECTORS}
    assert len(named) >= 8
    assert [s for s in named if not (ROUTES / f"{s}.tsx").exists()] == []
