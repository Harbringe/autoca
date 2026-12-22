"""Tenant isolation for the sales reconciliation, and immutability for its decisions."""

from django.db import migrations

from core.db.rls import append_only_operations, ddl_tenant_context_operations, rls_operations


class Migration(migrations.Migration):
    dependencies = [("gst", "0014_sales_recon")]

    operations = [
        *ddl_tenant_context_operations(),
        *rls_operations("gst_sales_recon"),
        *append_only_operations("gst_sales_decision"),
    ]
