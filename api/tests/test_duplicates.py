"""Two records of one party, product or ledger are made one, entries and all; and what is never made one."""

from __future__ import annotations

import datetime

import pytest

from api.tests.conftest import create_firm, member, sign_in
from api.tests.test_bills import base, make_ledger, make_party, post_bill, voucher
from classify.models import LedgerAccount, Party, PartyAlias
from core.db.session import firm_context
from core.models import Client, Role
from ledger import consolidate
from ledger.models import Bill, BillLine, EntryChange, JournalLine, MasterChange, StockItem

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


@pytest.fixture
def purchases(api, client_record):
    return make_ledger(api, client_record)


@pytest.fixture
def by_hand(settings):
    settings.AUTO_CONSOLIDATE = False


def bill_for(api, client_record, party, ledger, **extra):
    response = post_bill(api, client_record, voucher(party, ledger, **extra))
    assert response.status_code == 201, response.content
    return response.json()


def listed(api, client_record):
    return api.get(f"{base(client_record)}/duplicates/").json()["duplicates"]


def merge(api, client_record, kind, keep, *others):
    return api.post(f"{base(client_record)}/duplicates/merge/", {"kind": kind, "keep": str(keep), "others": [str(o) for o in others]}, format="json")


def item_line(name, amount=10_000_000, **extra):
    return {"description": name, "quantity": "10", "unit": "Box", "hsn_sac": "1507", "amount_paise": amount, **extra}


def test_two_suppliers_that_sound_the_same_are_shown_and_merged_with_their_bills(api, client_record, firm, purchases, by_hand):
    first, second = (make_party(api, client_record, n, gstin="") for n in ("Nazir Kirana Vasrali", "Najeer Kirana Vasarali"))
    bill_for(api, client_record, first, purchases)
    bill_for(api, client_record, first, purchases, reference="INV-3")
    moved = bill_for(api, client_record, second, purchases, reference="INV-2")

    found = listed(api, client_record)
    assert [(d["kind"], d["sure"], d["keep"]["id"], [o["id"] for o in d["others"]]) for d in found] == [("party", False, first["id"], [second["id"]])]
    said = merge(api, client_record, "party", first["id"], second["id"])
    assert said.status_code == 200, said.content
    assert said.json() == {"merged": 1, "entries": 1}

    with firm_context(firm.pk):
        keep = Party.objects.get(client=client_record)
        assert str(keep.pk) == first["id"] and Bill.objects.filter(party=keep).count() == 3
        lines = JournalLine.objects.filter(party=keep)
        assert {x.ledger_account_id for x in lines} == {keep.ledger_id} and sum(x.signed_paise for x in lines) == -3 * 11_800_000
        assert PartyAlias.objects.filter(party=keep, alias_display="Najeer Kirana Vasarali").exists()
        change = EntryChange.objects.get(entry_id=Bill.objects.get(pk=moved["id"]).entry_id)
        assert second["id"] in str(change.before) and first["id"] in str(change.after)
        assert MasterChange.objects.filter(object_id=second["id"], action="REMOVED").exists()
    # The same number again, now from the one party, is still the same bill.
    assert post_bill(api, client_record, voucher(first, purchases, reference="INV-2")).status_code == 422
    assert listed(api, client_record) == []


def test_two_gstins_are_two_parties(api, client_record, purchases, by_hand):
    from core.identifiers import gstin_check_character

    other = "27AABCR1234F1Z"
    first = make_party(api, client_record)
    second = make_party(api, client_record, "Ravi Traders.", gstin=other + gstin_check_character(other))
    assert first["gstin"] != second["gstin"] and listed(api, client_record) == []
    assert merge(api, client_record, "party", first["id"], second["id"]).status_code == 400


def test_the_same_bill_booked_on_both_stops_the_merge_and_changes_nothing(api, client_record, firm, purchases, by_hand):
    first, second = (make_party(api, client_record, n, gstin="") for n in ("Asha Stores Pune", "ASHA STORES PUNE."))
    for party in (first, second):
        bill_for(api, client_record, party, purchases)

    said = merge(api, client_record, "party", first["id"], second["id"])

    assert said.status_code == 400 and "bill entered twice" in said.content.decode()
    with firm_context(firm.pk):
        assert Party.objects.filter(client=client_record).count() == 2 and not EntryChange.objects.exists()


def test_signed_off_books_are_not_touched(api, client_record, firm, purchases, by_hand):
    first, second = (make_party(api, client_record, n, gstin="") for n in ("Asha Stores Pune", "ASHA STORES PUNE."))
    bill = bill_for(api, client_record, second, purchases)
    with firm_context(firm.pk):
        Client.objects.filter(pk=client_record.pk).update(signed_off_through=datetime.date(2025, 10, 31))
        assert consolidate.run(client_record) == 0
        assert str(Bill.objects.get(pk=bill["id"]).party_id) == second["id"]
    said = merge(api, client_record, "party", first["id"], second["id"])
    assert said.status_code == 400 and "signed off" in said.content.decode()


def test_the_database_lets_a_bill_change_its_party_and_nothing_else(api, client_record, firm, purchases, by_hand):
    from django.db import DatabaseError, transaction

    bill = bill_for(api, client_record, make_party(api, client_record), purchases)
    with firm_context(firm.pk), pytest.raises(DatabaseError, match="never edited"), transaction.atomic():
        Bill.objects.filter(pk=bill["id"]).update(reference="INV-9")


def test_booking_a_bill_makes_one_of_what_is_surely_one_and_tidies_the_names(api, client_record, firm, purchases):
    party = make_party(api, client_record)
    with firm_context(firm.pk):
        items = []
        for name in ("Namuna Gold Soyabean Ref.Oil 1 Ltr Pp (12 Pack)", "NAMUNA GOLD SOYABEAN REF OIL 12X1 LTR"):
            ledger = LedgerAccount.objects.create(firm_id=firm.pk, client=client_record, name=f"Purchases - {name}", group="PURCHASE")
            items.append(StockItem.objects.create(firm_id=firm.pk, client=client_record, name=name, unit="Box", hsn_sac="1507", purchase_ledger=ledger))
    heads = [{"ledger": str(i.purchase_ledger_id), "amount_paise": 5_000_000} for i in items]

    bill_for(api, client_record, party, purchases, heads=heads, items=[item_line(i.name, 5_000_000) for i in items])

    tidy = "Namuna Gold Soyabean Ref Oil 1 Ltr 12 Pack"
    with firm_context(firm.pk):
        kept = StockItem.objects.get(client=client_record)
        assert (kept.name, kept.purchase_ledger.name) == (tidy, f"Purchases - {tidy}")
        assert {i.name for i in items} <= set(kept.aliases)
        assert set(BillLine.objects.values_list("stock_item", flat=True)) == {kept.pk}
        # The two lines of the entry that are now on one ledger are one line.
        assert [x.amount_paise for x in JournalLine.objects.filter(ledger_account=kept.purchase_ledger)] == [10_000_000]


def test_products_counted_in_different_units_are_left_for_a_person(api, client_record, firm, by_hand):
    with firm_context(firm.pk):
        for name, unit in (("Namuna Gold Oil 1 Ltr", "Box"), ("NAMUNA GOLD OIL 1 LTR.", "Pcs")):
            StockItem.objects.create(firm_id=firm.pk, client=client_record, name=name, unit=unit)
        assert consolidate.run(client_record) == 0
    (found,) = listed(api, client_record)
    assert not found["sure"] and "different units" in found["why"]
    assert merge(api, client_record, "item", found["keep"]["id"], found["others"][0]["id"]).status_code == 400


def test_a_ledger_tally_knows_is_kept_and_never_renamed(api, client_record, firm, purchases):
    with firm_context(firm.pk):
        ours = LedgerAccount.objects.create(firm_id=firm.pk, client=client_record, name="Freight  Inward.", group="DIRECT_EXPENSE")
        theirs = LedgerAccount.objects.create(firm_id=firm.pk, client=client_record, name="FREIGHT INWARD", group="DIRECT_EXPENSE", tally_name="FREIGHT INWARD")
    bill_for(api, client_record, make_party(api, client_record), purchases, heads=[{"ledger": str(ours.pk), "amount_paise": 10_000_000}])
    with firm_context(firm.pk):
        assert not LedgerAccount.objects.filter(pk=ours.pk).exists()
        theirs.refresh_from_db()
        assert theirs.name == "FREIGHT INWARD" and theirs.journal_lines.count() == 1
        # A later Tally file that still says the old name lands on the kept ledger.
        assert consolidate.former_ledgers(client_record)["freight inward."] == theirs


def test_one_who_may_only_look_may_not_merge(api, client_record, firm, by_hand):
    # Staff may: they hold the right to post (core.rbac), and this changes entries that are posted.
    looker = sign_in(member(firm, Role.READ_ONLY, "look@example.test").user)
    first, second = (make_party(api, client_record, n, gstin="") for n in ("Asha Stores Pune", "ASHA STORES PUNE."))
    assert merge(looker, client_record, "party", first["id"], second["id"]).status_code in (403, 404)


def test_two_names_in_their_own_script_that_differ_by_a_vowel_sign_are_two(api, client_record, firm, by_hand):
    first, second = (make_party(api, client_record, n, gstin="") for n in ("Vimal Kirana", "Vimla Kirana"))
    with firm_context(firm.pk):
        for made, said in ((first, "विमल किराणा"), (second, "विमला किराणा")):
            consolidate.remember_name(Party.objects.get(pk=made["id"]), said)
        assert PartyAlias.objects.filter(client=client_record, alias_display__in=["विमल किराणा", "विमला किराणा"]).count() == 2


def test_tidying_takes_no_more_queries_for_more_products(api, client_record, firm, by_hand, django_assert_max_num_queries):
    with firm_context(firm.pk):
        for n in range(60):
            ledger = LedgerAccount.objects.create(firm_id=firm.pk, client=client_record, name=f"Purchases - Namuna {n} Gold Oil", group="PURCHASE")
            StockItem.objects.create(firm_id=firm.pk, client=client_record, name=f"Namuna {n} Gold Oil", purchase_ledger=ledger)
        with django_assert_max_num_queries(30):
            consolidate.duplicate_items(client_record, alike=False)
            consolidate.duplicate_ledgers(client_record)
            consolidate.duplicate_parties(client_record, alike=False)
            consolidate.tidy_names(client_record)


def test_another_firm_may_not_merge(api, client_record, by_hand):
    stranger = sign_in(member(create_firm("Other Firm"), Role.SENIOR_CA, "other@example.test").user)
    first, second = (make_party(api, client_record, n, gstin="") for n in ("Asha Stores Pune", "ASHA STORES PUNE."))
    assert merge(stranger, client_record, "party", first["id"], second["id"]).status_code in (403, 404)
