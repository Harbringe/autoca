"""Tenant isolation for advances, the GSTR-3B and GSTR-9, the e-invoice logins, and e-invoices and e-way bills."""

from django.db import migrations

from core.db.rls import ddl_tenant_context_operations, rls_operations


class Migration(migrations.Migration):
    dependencies = [("gst", "0016_advances_returns_einvoice")]

    operations = [
        *ddl_tenant_context_operations(),
        *rls_operations("gst_advance"),
        *rls_operations("gst_portal_return"),
        *rls_operations("gst_nic_login"),
        *rls_operations("gst_e_document"),
    ]
