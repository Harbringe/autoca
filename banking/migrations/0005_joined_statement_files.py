"""One file may hold several statements.

Only the unique constraint on ``document_id`` goes. Django's own ``AlterField`` would drop and re-add the foreign key as well, and adding
one makes Postgres read the table outside any firm, which row-level security refuses.
"""

import django.db.models.deletion
from django.db import migrations, models

DROP_UNIQUE = """
DO $$
DECLARE found text;
BEGIN
    SELECT c.conname INTO found FROM pg_constraint c
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
    WHERE c.conrelid = 'banking_statement'::regclass AND c.contype = 'u' AND array_length(c.conkey, 1) = 1 AND a.attname = 'document_id';
    IF found IS NOT NULL THEN
        EXECUTE format('ALTER TABLE banking_statement DROP CONSTRAINT %I', found);
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS banking_statement_document_id_idx ON banking_statement (document_id);
"""

ADD_UNIQUE = """
DROP INDEX IF EXISTS banking_statement_document_id_idx;
ALTER TABLE banking_statement ADD CONSTRAINT banking_statement_document_id_key UNIQUE (document_id);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("banking", "0004_card_accounts"),
        ("documents", "0004_document_unique_per_client"),
    ]

    operations = [
        migrations.AddField(
            model_name="statement",
            name="file_parts",
            field=models.PositiveSmallIntegerField(default=1, db_default=1),
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="statement",
                    name="document",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="statements", to="documents.document"
                    ),
                ),
            ],
            database_operations=[migrations.RunSQL(DROP_UNIQUE, ADD_UNIQUE)],
        ),
    ]
