from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("gst", "0007_portal_session")]

    operations = [
        migrations.AddField(
            model_name="gstregistration",
            name="filing_frequency",
            field=models.CharField(
                choices=[("monthly", "Monthly"), ("quarterly", "Quarterly (QRMP)")],
                db_default="monthly",
                default="monthly",
                max_length=16,
            ),
        ),
    ]
