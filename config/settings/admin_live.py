"""The owner's admin on this PC against the LIVE database, through the tunnel (docs/LIVE.md).

Everything the live settings refuse stays refused (they come first), including migrate: the admin's tables arrive with a deploy.
What you do here is real. The second sign-in step is required.
"""

from __future__ import annotations

from platform_admin.conf import overlay

from .live import *  # noqa: F401,F403
from .live import API_PATH_PREFIXES

globals().update(overlay(API_PATH_PREFIXES))

SESSION_COOKIE_NAME = "autoca_admin_session"
SESSION_COOKIE_AGE = 60 * 30
SESSION_SAVE_EVERY_REQUEST = True
CSRF_TRUSTED_ORIGINS = ["http://localhost:5181"]
#: Invitation and reset links made here are for real people, so they point at the real app.
FRONTEND_URL = "https://app.caworkbench.site"
