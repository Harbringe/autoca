"""Tenant isolation for the GSTR-1 filing record."""

from django.db import migrations

from core.db.rls import ddl_tenant_context_operations, rls_operations


class Migration(migrations.Migration):
    dependencies = [("gst", "0010_return_filing")]

    operations = [*ddl_tenant_context_operations(), *rls_operations("gst_return_filing")]
