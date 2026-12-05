import uuid

import django.utils.timezone
from django.db import migrations, models

from core.db.rls import APP_ROLE

# Not a firm's table, so no row-level security; it is insert-only. The trigger is the guard that lasts: grant_app_role runs
# again on every deploy and hands the grants back.
APPEND_ONLY = f"""
REVOKE UPDATE, DELETE ON platform_admin_action FROM {APP_ROLE};

CREATE OR REPLACE FUNCTION app.platform_admin_action_immutable()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'platform_admin_action is append-only' USING ERRCODE = '42501';
END;
$$;

DROP TRIGGER IF EXISTS platform_admin_action_immutable ON platform_admin_action;
CREATE TRIGGER platform_admin_action_immutable
    BEFORE UPDATE OR DELETE ON platform_admin_action
    FOR EACH ROW EXECUTE FUNCTION app.platform_admin_action_immutable();
"""

UNDO = """
DROP TRIGGER IF EXISTS platform_admin_action_immutable ON platform_admin_action;
DROP FUNCTION IF EXISTS app.platform_admin_action_immutable();
"""


class Migration(migrations.Migration):
    initial = True
    dependencies = [("core", "0013_audit_log_append_only")]

    operations = [
        migrations.CreateModel(
            name="AdminAction",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("at", models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ("actor_id", models.UUIDField()),
                ("actor_email", models.EmailField(max_length=254)),
                ("action", models.CharField(max_length=40)),
                ("target_type", models.CharField(blank=True, default="", max_length=20)),
                ("target_id", models.CharField(blank=True, default="", max_length=64)),
                ("target_label", models.CharField(blank=True, default="", max_length=255)),
                ("target_firm", models.UUIDField(blank=True, db_index=True, null=True)),
                ("before", models.JSONField(blank=True, default=dict)),
                ("after", models.JSONField(blank=True, default=dict)),
                ("reason", models.TextField(blank=True, default="")),
                ("ip_address", models.GenericIPAddressField(blank=True, null=True)),
                ("request_id", models.CharField(blank=True, default="", max_length=64)),
            ],
            options={"db_table": "platform_admin_action", "ordering": ["-at"]},
        ),
        migrations.RunSQL(APPEND_ONLY, UNDO),
    ]
