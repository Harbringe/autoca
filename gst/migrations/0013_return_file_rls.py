"""Tenant isolation for the attached GSTR-1 files."""

from django.db import migrations

from core.db.rls import ddl_tenant_context_operations, rls_operations


class Migration(migrations.Migration):
    dependencies = [("gst", "0012_return_file")]

    operations = [*ddl_tenant_context_operations(), *rls_operations("gst_return_file")]
