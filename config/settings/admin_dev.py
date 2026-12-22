"""The owner's admin on a laptop: development settings with the admin's URLs. The second sign-in step is still required."""

from __future__ import annotations

from platform_admin.conf import overlay

from .dev import *  # noqa: F401,F403
from .dev import API_PATH_PREFIXES, env

globals().update(overlay(API_PATH_PREFIXES))

SESSION_COOKIE_NAME = "autoca_admin_session"
SESSION_COOKIE_AGE = 60 * 30
SESSION_SAVE_EVERY_REQUEST = True
CSRF_TRUSTED_ORIGINS = ["http://localhost:5181"]

# A demo reads no real AWS bill into its example figures unless it is started with COST_AWS_PROFILE set. This profile does not exist.
COST_AWS_PROFILE = env("COST_AWS_PROFILE", "none-in-the-demo")
