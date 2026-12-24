"""The opening a statement fills in, the suggestion behind it, and the lists beside the bills, over HTTP."""

import pytest

from core.db.session import firm_context

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fixture_adapters")]
V1 = "/api/v1"


def test_the_opening_is_offered_with_its_reason_and_confirming_it_clears_the_mark(api, client_record, statement):
    base = f"{V1}/clients/{client_record.pk}/bank-accounts/{statement.bank_account.pk}/"
    assert api.get(base).json()["opening_basis"] == "STATEMENT"
    offered = api.get(f"{base}opening-balance/").json()
    assert (offered["opening_balance_paise"], offered["opening_as_of"], offered["basis"]) == (1_24_189_43, "2025-04-01", "STATEMENT")
    assert offered["check"]["status"] == "CALCULATED"

    body = {"opening_balance_paise": 1_24_189_43, "opening_as_of": "2025-04-01"}
    assert api.post(f"{base}opening-balance/", body, format="json").json()["opening_basis"] == ""
    confirmed = api.get(f"{base}opening-balance/").json()
    assert (confirmed["basis"], confirmed["check"]["status"]) == ("", "MATCHES")


def test_an_account_from_before_is_offered_an_opening_without_being_changed(api, client_record, statement):
    from banking.models import BankAccount

    with firm_context(client_record.firm_id):
        BankAccount.objects.update(opening_balance_paise=None, opening_as_of=None, opening_basis="")
    base = f"{V1}/clients/{client_record.pk}/bank-accounts/{statement.bank_account.pk}/"
    assert api.get(f"{base}opening-balance/").json()["opening_balance_paise"] == 1_24_189_43
    assert api.get(base).json()["has_opening_balance"] is False


def test_the_books_say_how_many_vouchers_came_from_tally(api, client_record):
    body = api.get(f"{V1}/clients/{client_record.pk}/books/").json()
    assert body["tally_vouchers"] == {"count": 0, "date_from": None, "date_to": None, "months": []}


def test_sales_without_a_bill_are_a_list_of_their_own(api, client_record):
    url = f"{V1}/clients/{client_record.pk}/bills/unbilled/"
    assert api.get(url, {"fy": 2025}).json() == []
    assert api.get(url, {"fy": "x"}).status_code == 400
