"""What the admin changes about the settings it is served with. One place, so the tests run on exactly what is served."""

from __future__ import annotations


def overlay(api_path_prefixes) -> dict:
    return {
        "ROOT_URLCONF": "platform_admin.urls",
        # A caller of the admin API gets JSON refusals, never a redirect to an HTML page.
        "API_PATH_PREFIXES": (*api_path_prefixes, "/admin-api/"),
        # Only the platform owner and support agents can start a session here, and an agent's reaches the support pages only.
        "SIGN_IN_ALLOWED": "platform_admin.access.sign_in_allowed",
        "FIRMLESS_ACCESS": "platform_admin.access.allow_firmless",
        # The local switch that turns the second step off is not honoured here (access.owner_only also checks it itself).
        "MFA_DISABLED": False,
        # Cookies are shared by every port on a host: the firm app's name would be overwritten on a laptop.
        "CSRF_COOKIE_NAME": "autoca_admin_csrftoken",
    }
