from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("platform_admin", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="UsageDay",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("target_firm", models.UUIDField()),
                ("target_client", models.UUIDField()),
                ("day", models.DateField()),
                ("measure", models.CharField(max_length=24)),
                ("value", models.BigIntegerField(default=0)),
            ],
            options={"db_table": "platform_usage_day"},
        ),
        migrations.AddIndex(model_name="usageday", index=models.Index(fields=["day", "target_firm"], name="idx_usage_day_firm")),
        migrations.AddConstraint(
            model_name="usageday",
            constraint=models.UniqueConstraint(fields=("target_firm", "target_client", "day", "measure"), name="uq_usage_day"),
        ),
    ]
