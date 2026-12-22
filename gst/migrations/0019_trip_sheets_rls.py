"""Tenant isolation for consolidated e-way bills."""

from django.db import migrations

from core.db.rls import ddl_tenant_context_operations, rls_operations


class Migration(migrations.Migration):
    dependencies = [("gst", "0018_trip_sheets")]

    operations = [*ddl_tenant_context_operations(), *rls_operations("gst_trip_sheet")]
