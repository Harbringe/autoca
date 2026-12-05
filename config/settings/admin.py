"""The owner's admin in production: the firm app's production settings, serving the admin's URLs and nothing else.

Run as its own process, on its own host name. See platform_admin/README.md.
"""

from __future__ import annotations

from platform_admin.conf import overlay

from .base import env_required
from .prod import *  # noqa: F401,F403
from .prod import API_PATH_PREFIXES

globals().update(overlay(API_PATH_PREFIXES))

#: Where the admin itself is served. FRONTEND_URL stays the firm app: invitation and reset links point there.
ADMIN_APP_URL = env_required("ADMIN_APP_URL").rstrip("/")
ALLOWED_HOSTS = [ADMIN_APP_URL.split("://", 1)[-1]]
CSRF_TRUSTED_ORIGINS = [ADMIN_APP_URL]
# Its own cookie, signed out after 30 minutes without use.
SESSION_COOKIE_NAME = "autoca_admin_session"
SESSION_COOKIE_DOMAIN = None
CSRF_COOKIE_DOMAIN = None
SESSION_COOKIE_AGE = 60 * 30
SESSION_SAVE_EVERY_REQUEST = True
