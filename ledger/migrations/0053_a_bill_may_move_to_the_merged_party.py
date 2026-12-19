"""Two records of one supplier or customer can be made one, bills and all.

A bill is still never edited: what it says (date, amounts, number, entry) stays as booked. The one thing that may change is whose it is,
together with the key that is made from whose it is, and only to another party of the same client, and only while its date is not inside
signed-off books. ``ledger.consolidate`` is the only writer.
"""

import importlib

from django.db import migrations

BEFORE = importlib.import_module("ledger.migrations.0012_bills_security")

OLD_RULE = """    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'a bill is never edited'
            USING ERRCODE = '42501',
                  HINT = 'Remove it and book it again, before the books are signed off.';
    END IF;
"""
NEW_RULE = """    IF TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW) - 'party_id' - 'invoice_key') IS DISTINCT FROM (to_jsonb(OLD) - 'party_id' - 'invoice_key') THEN
            RAISE EXCEPTION 'a bill is never edited'
                USING ERRCODE = '42501',
                      HINT = 'Remove it and book it again, before the books are signed off.';
        END IF;
    END IF;
"""


def _guard() -> str:
    found = [v for v in vars(BEFORE).values() if isinstance(v, str) and "FUNCTION app.ledger_bill_guard()" in v and OLD_RULE in v]
    if len(found) != 1:
        raise RuntimeError("The bill guard in 0012 is not the one this migration was written for.")
    return found[0]


class Migration(migrations.Migration):
    dependencies = [("ledger", "0052_bill_lines_security")]

    # The rest of the guard then runs on the update too: the books must be open for the bill's date, and the party the client's own.
    operations = [migrations.RunSQL(sql=[_guard().replace(OLD_RULE, NEW_RULE)], reverse_sql=[_guard()])]
