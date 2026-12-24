"""What the statements screen is told about missing periods and an opening balance that should move. Figures are invented."""

from __future__ import annotations

import dataclasses
import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from banking.ingest import confirm_opening_balance
from banking.tests.test_joined_and_gaps import APRIL, JULY, LAST_YEAR, MAY, load
from core.db.session import firm_context

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]


def accounts(api, client):
    return api.get(f"/api/v1/clients/{client.pk}/bank-accounts/").json()["results"]


def test_an_account_says_which_period_is_missing_and_what_it_must_come_to(api, firm, client_record):
    with firm_context(firm.pk):
        load(client_record, APRIL, JULY)
    (account,) = accounts(api, client_record)
    (gap,) = account["missing_periods"]
    assert (gap["after"], gap["before"], gap["movement_paise"]) == ("2026-04-30", "2026-07-01", 660)
    assert gap["from_display"] == "₹12.40" and gap["to_display"] == "₹19.00"


def test_an_earlier_year_asks_for_the_opening_to_move_and_moving_it_answers(api, firm, client_record):
    with firm_context(firm.pk):
        account = load(client_record, APRIL).bank_account
        confirm_opening_balance(account, balance_paise=1000, as_of=datetime.date(2026, 4, 1))
        load(client_record, LAST_YEAR, name="last-year.pdf")
    (shown,) = accounts(api, client_record)
    assert shown["opening_to_confirm"] == {"as_of": "2025-04-01", "balance_paise": 100, "balance_display": "₹1.00"}
    body = {"opening_balance_paise": 100, "opening_as_of": "2025-04-01"}
    moved = api.post(f"/api/v1/clients/{client_record.pk}/bank-accounts/{account.pk}/opening-balance/", body, format="json")
    assert moved.status_code == 200 and moved.json()["opening_to_confirm"] is None


def test_the_list_costs_the_same_however_many_accounts(api, firm, client_record):
    with firm_context(firm.pk):
        load(client_record, APRIL)
    with CaptureQueriesContext(connection) as one:
        accounts(api, client_record)
    with firm_context(firm.pk):
        for n in range(3):
            load(client_record, dataclasses.replace(APRIL, account_number=f"90000000000010{n}"), name=f"{n}.pdf")
    with CaptureQueriesContext(connection) as four:
        assert len(accounts(api, client_record)) == 4
    assert len(four) == len(one)


def test_rows_shared_with_an_earlier_statement_are_not_added_up_twice(api, firm, client_record):
    with firm_context(firm.pk):
        load(client_record, APRIL)
        load(client_record, MAY, name="may.pdf")
    listed = api.get(f"/api/v1/clients/{client_record.pk}/statements/").json()["results"]
    assert sorted((s["transaction_count"], s["rows_held"]) for s in listed) == [(3, 1), (4, 4)]
