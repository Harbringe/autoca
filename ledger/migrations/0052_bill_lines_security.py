"""Tenant isolation for the bill's lines and details, and the rule that they belong to their own client's bill and product."""

from django.db import migrations

from core.db.rls import ddl_tenant_context_operations, rls_operations


def _same_client(table: str, name: str, column: str, target: str) -> str:
    return (
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY (client_id, {column}) REFERENCES {target} (client_id, id) "
        "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED;"
    )


FORWARD = [
    "ALTER TABLE ledger_bill ADD CONSTRAINT uniq_bill_client_id UNIQUE (client_id, id);",
    "ALTER TABLE ledger_stock_item ADD CONSTRAINT uniq_stock_item_client_id UNIQUE (client_id, id);",
    _same_client("ledger_bill_line", "bill_line_bill_same_client", "bill_id", "ledger_bill"),
    _same_client("ledger_bill_line", "bill_line_item_same_client", "stock_item_id", "ledger_stock_item"),
    _same_client("ledger_bill_detail", "bill_detail_bill_same_client", "bill_id", "ledger_bill"),
]
REVERSE = [
    "ALTER TABLE ledger_bill_detail DROP CONSTRAINT bill_detail_bill_same_client;",
    "ALTER TABLE ledger_bill_line DROP CONSTRAINT bill_line_item_same_client;",
    "ALTER TABLE ledger_bill_line DROP CONSTRAINT bill_line_bill_same_client;",
    "ALTER TABLE ledger_stock_item DROP CONSTRAINT uniq_stock_item_client_id;",
    "ALTER TABLE ledger_bill DROP CONSTRAINT uniq_bill_client_id;",
]


class Migration(migrations.Migration):
    dependencies = [("ledger", "0051_bill_lines_and_details")]

    operations = [
        *ddl_tenant_context_operations(),
        migrations.RunSQL(sql=FORWARD, reverse_sql=REVERSE),
        *rls_operations("ledger_bill_line"),
        *rls_operations("ledger_bill_detail"),
    ]
