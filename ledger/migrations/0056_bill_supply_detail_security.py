"""Row-level security for place-of-supply details, so one firm never sees or writes another's."""

from django.db import migrations

from core.db.rls import ddl_tenant_context_operations, rls_operations


class Migration(migrations.Migration):
    dependencies = [("ledger", "0055_bill_supply_detail")]

    operations = [
        *ddl_tenant_context_operations(),
        *rls_operations("ledger_bill_supply_detail"),
    ]
