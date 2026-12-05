"""The reconciliation workflow end to end: load, match, decide, sign off."""

from __future__ import annotations

import datetime
import json

import pytest
from django.core.exceptions import PermissionDenied

from classify.models import Party
from core.db.session import firm_context
from core.models import FirmMembership, Role, User
from core.provisioning import create_client, create_firm
from gst import services
from gst.models import (
    DecisionKind,
    Gstr2bInvoice,
    ReconDecision,
    ReconRun,
    RegisterInvoice,
    RunStatus,
)
from gst.services import GstError

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]

from core.identifiers import gstin_check_character  # noqa: E402


def _gstin(first_fourteen: str) -> str:
    return first_fourteen + gstin_check_character(first_fourteen)


ME = _gstin("27AAAPL1234C1Z")
ACME = _gstin("29ABCPE1234F1Z")
BAD = ME[:-1] + ("0" if ME[-1] != "0" else "1")
PERIOD = datetime.date(2026, 8, 1)


@pytest.fixture
def firm():
    return create_firm("GST Test Firm")


@pytest.fixture
def client(firm):
    return create_client(firm, "Arjun Nair", datetime.date(2026, 4, 1))


def member(firm, role):
    user = User.objects.create_user(
        email=f"{role.lower()}@example.com", password="correct-horse-battery-staple"
    )
    with firm_context(firm.pk):
        return FirmMembership.objects.create(firm=firm, user=user, role=role)


@pytest.fixture
def senior(firm):
    return member(firm, Role.SENIOR_CA)


@pytest.fixture
def staff(firm):
    return member(firm, Role.STAFF)


def portal_json(gstin=ME, period="082026", invoices=None):
    invoices = invoices if invoices is not None else [
        {"inum": "INV-1", "dt": "12-08-2026", "txval": 10000, "cgst": 900, "sgst": 900},
        {"inum": "INV-2", "dt": "14-08-2026", "txval": 5000, "cgst": 450, "sgst": 450},
        {"inum": "INV-9", "dt": "20-08-2026", "txval": 700, "cgst": 63, "sgst": 63},
    ]
    return json.dumps(
        {"data": {"gstin": gstin, "rtnprd": period,
                  "docdata": {"b2b": [{"ctin": ACME, "trdnm": "Acme", "inv": invoices}]}}}
    ).encode()


REGISTER = (
    "GSTIN,Invoice No,Date,Taxable Value,CGST,SGST\n"
    f"{ACME},INV-1,12-08-2026,10000,900,900\n"       # matches
    f"{ACME},INV-2,14-08-2026,5000,450,460\n"        # amount differs
    f"{ACME},INV-3,25-08-2026,2000,180,180\n"        # not in 2B yet
).encode()


@pytest.fixture
def run(client):
    with firm_context(client.firm_id):
        reg = services.add_registration(client, ME)
        run = services.get_or_create_run(reg, PERIOD, None)
        services.load_register(run, REGISTER, "reg.csv", None)
        services.load_portal(run, portal_json(), "2b.json", None)
        services.reconcile_run(run)
        yield run


def test_reconcile_classifies_each_row_and_totals_the_credit(client, run):
    with firm_context(client.firm_id):
        s = services.summarise(run)
    assert s["counts"]["matched"] == 1
    assert s["counts"]["amount_mismatch"] == 1
    assert s["counts"]["missing_in_2b"] == 1
    assert s["counts"]["missing_in_books"] == 1
    assert s["eligible_paise"] == 1800_00
    assert s["unclaimed_in_2b_paise"] == 126_00
    assert s["unresolved"] == 1


def test_a_gstr2b_for_another_gstin_or_month_is_refused(client, run):
    with firm_context(client.firm_id):
        with pytest.raises(GstError, match="is for"):
            services.load_portal(run, portal_json(gstin=ACME), "2b.json", None)
        with pytest.raises(GstError, match="July 2026"):
            services.load_portal(run, portal_json(period="072026"), "2b.json", None)


def test_registrations_are_validated_and_unique(client):
    with firm_context(client.firm_id):
        with pytest.raises(GstError):
            services.add_registration(client, BAD)
        services.add_registration(client, ME)
        with pytest.raises(GstError, match="already"):
            services.add_registration(client, ME)
        # one PAN, a second state: allowed, and reported separately
        assert services.add_registration(client, ACME).state_code == "29"


def test_a_partys_reverse_charge_default_carries_into_the_register(client):
    with firm_context(client.firm_id):
        party = Party(firm_id=client.firm_id, client=client, canonical_name="Acme", rcm_default=True)
        party.set_gstin(ACME)
        party.save()
        reg = services.add_registration(client, ME)
        run = services.get_or_create_run(reg, PERIOD, None)
        services.load_register(run, REGISTER, "reg.csv", None)
        services.load_portal(run, portal_json(), "2b.json", None)
        services.reconcile_run(run)
        assert services.summarise(run)["counts"]["rcm"] == 3


def test_decisions_change_the_numbers_and_survive_a_rematch(client, run, staff):
    with firm_context(client.firm_id):
        mismatch = run.matches.get(kind="amount_mismatch")
        with pytest.raises(GstError):
            services.decide(run, run.matches.get(kind="missing_in_2b"),
                            DecisionKind.CLAIM_ITC, "", staff.user)
        services.decide(run, mismatch, DecisionKind.CLAIM_ITC, "supplier confirmed", staff.user)
        s = services.summarise(run)
        assert s["unresolved"] == 0
        assert s["eligible_paise"] == 1800_00 + 450_00 + 450_00  # min per head

        services.reconcile_run(run)  # rebuilds the matches; the decision is by invoice, not row
        assert services.summarise(run)["eligible_paise"] == 1800_00 + 900_00


def test_a_disallowed_credit_moves_from_eligible_to_ineligible(client, run, staff):
    with firm_context(client.firm_id):
        matched = run.matches.get(kind="matched")
        services.decide(run, matched, DecisionKind.DISALLOW_ITC, "personal use", staff.user)
        s = services.summarise(run)
        assert s["eligible_paise"] == 0
        assert s["ineligible_paise"] >= 1800_00


def test_sign_off_needs_a_senior_and_no_open_rows_then_freezes_the_run(client, run, staff, senior):
    with firm_context(client.firm_id):
        with pytest.raises(PermissionDenied):
            services.sign_off_run(run, staff.user, staff)
        with pytest.raises(GstError, match="no decision"):
            services.sign_off_run(run, senior.user, senior)

        services.decide(run, run.matches.get(kind="amount_mismatch"),
                        DecisionKind.DEFER, "next month", senior.user)
        services.sign_off_run(run, senior.user, senior)
        run.refresh_from_db()
        assert run.status == RunStatus.SIGNED_OFF and run.signed_off_by == senior.user

        with pytest.raises(GstError, match="signed off"):
            services.load_register(run, REGISTER, "reg.csv", None)
        with pytest.raises(GstError, match="signed off"):
            services.reconcile_run(run)
        with pytest.raises(GstError, match="signed off"):
            services.decide(run, run.matches.first(), DecisionKind.NOTE, "x", senior.user)


def test_a_change_is_refused_when_the_run_was_signed_off_after_this_copy_of_it_was_read(client, run, senior):
    """A large upload is parsed for seconds before anything is written. The freeze is judged on the run as it is now, not as it was read."""
    with firm_context(client.firm_id):
        match = run.matches.first()
        stale = ReconRun.objects.get(pk=run.pk)  # read while the run was still open
        assert stale.status != RunStatus.SIGNED_OFF
        ReconRun.objects.filter(pk=run.pk).update(status=RunStatus.SIGNED_OFF)  # the lead signs it off in the meantime

        with pytest.raises(GstError, match="signed off"):
            services.load_register(stale, REGISTER, "reg.csv", None)
        with pytest.raises(GstError, match="signed off"):
            services.load_portal(stale, portal_json(), "2b.json", None)
        with pytest.raises(GstError, match="signed off"):
            services.reconcile_run(stale)
        with pytest.raises(GstError, match="signed off"):
            services.decide(stale, match, DecisionKind.NOTE, "late", senior.user)
        assert stale.status == RunStatus.SIGNED_OFF  # and the copy in hand now says so
        assert run.register_rows.exists() and run.portal_rows.exists()  # nothing was replaced


def test_decisions_are_append_only(client, run, staff):
    from django.db import DatabaseError, transaction

    with firm_context(client.firm_id):
        services.decide(run, run.matches.get(kind="matched"), DecisionKind.NOTE, "ok", staff.user)
        d = ReconDecision.objects.get()
        d.note = "changed"
        with pytest.raises(DatabaseError), transaction.atomic():
            d.save()
        with pytest.raises(DatabaseError), transaction.atomic():
            ReconDecision.objects.all().delete()


def _cdn_run(client):
    """A run holding an invoice and a credit note that share the number 6, each differing from the books."""
    run = services.get_or_create_run(
        services.add_registration(client, ME), datetime.date(2026, 8, 1), None
    )
    rows = [("B2B", 100_000, 9_000), ("CDN", 20_000, 1_800)]
    for position, (section, taxable, tax) in enumerate(rows, start=1):
        for model, shift in ((RegisterInvoice, 500), (Gstr2bInvoice, 0)):
            row = model(
                firm_id=client.firm_id, run=run, invoice_no="6", invoice_date=datetime.date(2026, 8, 10), section=section,
                taxable_paise=taxable + shift, cgst_paise=tax, sgst_paise=tax, source_row=position,
            )
            row.set_gstin(ACME)
            row.save()
    run.register_from_books = True
    run.save(update_fields=["register_from_books"])
    services.reconcile_run(run)
    return run


def test_a_decision_on_an_invoice_does_not_carry_to_the_credit_note_with_its_number(client, staff):
    with firm_context(client.firm_id):
        run = _cdn_run(client)
        invoice = run.matches.get(register_invoice__section="B2B")
        services.decide(run, invoice, "accept_match", "", staff.user)
        decided = {s.match.register_invoice.section: s.decision is not None for s in services.standings(run)}
        assert decided == {"B2B": True, "CDN": False}


def test_the_portals_reverse_charge_flag_is_kept(client, run):
    with firm_context(client.firm_id):
        data = json.loads(portal_json())
        data["data"]["docdata"]["b2b"][0]["inv"][0]["rev"] = "Y"
        services.load_portal(run, json.dumps(data).encode(), "2b.json", None)
        assert run.portal_rows.filter(rcm=True).count() == 1


def test_a_reverse_charge_row_that_differs_needs_a_decision_and_never_becomes_credit_by_it(client, staff, senior):
    with firm_context(client.firm_id):
        run = services.get_or_create_run(services.add_registration(client, ME), PERIOD, None)
        services.load_register(
            run, f"GSTIN,Invoice No,Date,Taxable Value,CGST,SGST,RCM\n{ACME},T-1,12-08-2026,6110,152,152,Y\n".encode(), "r.csv", None
        )
        services.load_portal(
            run, portal_json(invoices=[{"inum": "T-1", "dt": "12-08-2026", "txval": 610, "cgst": 15, "sgst": 15, "rev": "Y"}]), "2b.json", None
        )
        services.reconcile_run(run)
        assert services.unresolved(run) == 1
        with pytest.raises(GstError):
            services.sign_off_run(run, senior.user, senior)
        services.decide(run, run.matches.get(), "accept_match", "supplier copy checked", staff.user)
        assert services.unresolved(run) == 0
        assert services.summarise(run)["eligible_paise"] == 0
