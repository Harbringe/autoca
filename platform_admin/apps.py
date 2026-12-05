from django.apps import AppConfig


class PlatformAdminConfig(AppConfig):
    """The owner's admin application. Removable; see README.md."""

    name = "platform_admin"
    default_auto_field = "django.db.models.BigAutoField"
