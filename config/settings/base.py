"""
Base settings shared by every environment.

ARCHITECTURAL RULE #1 (see docs/ARCHITECTURE.md):
Every external service reaches the codebase through an adapter in
``integrations/``, selected here by env var. No vendor SDK is imported anywhere
else. Free-tier today, AWS at beta, should be a config change plus one new
adapter file.
"""

from __future__ import annotations

import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# The test suite gets its own env file, because it connects as a different
# database role: autoca_test has CREATEDB (the runner builds a scratch database
# per run) while autoca_web deliberately does not. Loading .env for tests would
# silently run the suite against the development database.
_DOTENV = BASE_DIR / (
    ".env.test" if os.environ.get("DJANGO_SETTINGS_MODULE", "").endswith(".test") else ".env"
)
load_dotenv(_DOTENV, override=False)


def env(key, default=None):
    return os.environ.get(key, default)


def env_bool(key, default=False):
    raw = os.environ.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_required(key):
    value = os.environ.get(key)
    if not value:
        raise RuntimeError(
            f"Required environment variable {key} is not set. "
            "Copy .env.example to .env and fill it in."
        )
    return value


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

SECRET_KEY = env_required("DJANGO_SECRET_KEY")
DEBUG = False
#: Where the web application is served. Used for the redirect from /, the
#: admin's "Open the app" link, and the links inside invitations. Its origin is
#: also a trusted CSRF origin: a proxy in front of this server forwards the
#: browser's Origin (the app) but rewrites Host, and Django refuses the pair
#: unless the origin is named.
FRONTEND_URL = env("FRONTEND_URL", "http://localhost:5173").rstrip("/")

#: True only under config.settings.prod. Deploy checks that make no sense on a laptop key off it.
IS_PRODUCTION = False

ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]

INSTALLED_APPS = [
    # Jazzmin themes the admin and must precede it: it works by shadowing
    # django.contrib.admin's templates, and the first app to claim a template
    # path wins.
    "jazzmin",
    # Our own AdminConfig, so the admin site is the platform-owner one in
    # core.adminsite rather than Django's default. See ADMIN_ACCESS below.
    "core.adminsite.PlatformAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # MFA
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    # API
    "rest_framework",
    "drf_spectacular",
    # First-party
    "core",
    "api",
    "integrations",
    "documents",
    # Feature apps.
    "banking",
    "ledger",
    "gst",
    "classify",
    "teams",
    # Removable add-on; see superadmin/README.md.
    "superadmin",
    # Removable add-on: what the model costs, per call. See usage/models.py.
    "usage",
    # Removable add-on: the owner's admin, served on its own (config/settings/admin.py). See platform_admin/README.md.
    "platform_admin",
]

#: Dotted path to ``callable(request) -> bool``: may a signed-in user with no
#: firm membership be served this request (with only the user context)? None
#: refuses every such request. Set by the removable super admin console.
FIRMLESS_ACCESS = "superadmin.firmless.allow_firmless"

#: Is Django's own admin panel served at /admin/? Never on the public site: the owner's admin is platform_admin, a process of its own
#: on the owner's computer. On only in development and tests (dev.py, test.py). Not read from the environment, so no server setting
#: can open it by mistake. deploy/Caddyfile refuses the addresses as well.
DJANGO_ADMIN_SERVED = False

#: Dotted path to ``callable(user) -> bool``: may this signed-in staff user
#: open the Django admin? Django itself asks only for ``is_staff``, which in a
#: multi-tenant product would let a firm's own administrator edit rows with
#: none of the app's guard rails in front of them. The platform owner is the
#: only intended operator, so the answer comes from the super admin add-on.
#: None falls back to Django's rule, which keeps the admin working if the
#: add-on is removed.
ADMIN_ACCESS = "superadmin.firmless.allow_admin"


# ---------------------------------------------------------------------------
# The admin's appearance
#
# Jazzmin gives the platform panel a sidebar, search and a themed shell. The
# colours are chosen to match the product's own: navy chrome, amber accent, the
# same palette as the web application (web/src/styles).
#
# One thing it does that this deployment does not want: its base template links
# a stylesheet from fonts.googleapis.com. The admin ships under a
# Content-Security-Policy of style-src 'self', so that request is refused by the
# browser and the panel falls back to the system font stack -- which is what the
# rest of the product uses anyway. Refusing it is deliberate: a CA firm's admin
# should not announce itself to a third party on every page load.
# ---------------------------------------------------------------------------

JAZZMIN_SETTINGS = {
    "site_title": "AutoCA platform",
    "site_header": "AutoCA",
    "site_brand": "AutoCA platform",
    "welcome_sign": "Platform administration",
    "copyright": "",
    "site_logo": None,
    "login_logo": None,
    "show_ui_builder": DEBUG,
    # One scrolling page, not tabs. A profile is meant to answer "everything
    # about this person" at a glance, and tabs hide most of the answer.
    "changeform_format": "single",
    #: The firm picker, reachable from every page. Which firm is currently
    #: selected is shown next to the page title; see templates/admin/base_site.html.
    "topmenu_links": [
        {"name": "Open the app", "url": FRONTEND_URL, "new_window": True},
    ],
    "icons": {
        "core.User": "fas fa-right-to-bracket",
        "core.Profile": "fas fa-id-card",
        "superadmin.PlatformFirm": "fas fa-building",
        "superadmin.PlatformMembership": "fas fa-id-badge",
        "superadmin.PlatformClient": "fas fa-briefcase",
        "superadmin.PlatformAuditLog": "fas fa-clipboard-list",
        "superadmin.PlatformJob": "fas fa-gears",
        "otp_totp.TOTPDevice": "fas fa-mobile-screen",
        "otp_static.StaticDevice": "fas fa-key",
    },
    #: Accounts and people first, then the platform's firms, then second factors.
    "order_with_respect_to": [
        "core",
        "core.User",
        "core.Profile",
        "superadmin",
        "superadmin.PlatformFirm",
        "superadmin.PlatformMembership",
        "superadmin.PlatformClient",
        "superadmin.PlatformAuditLog",
        "superadmin.PlatformJob",
        "otp_totp",
        "otp_static",
    ],
    "hide_apps": [],
    "related_modal_active": False,
}

JAZZMIN_UI_TWEAKS = {
    "navbar_small_text": False,
    "footer_small_text": True,
    "body_small_text": False,
    "brand_small_text": False,
    "brand_colour": "navbar-dark",
    "accent": "accent-warning",
    "navbar": "navbar-dark",
    "no_navbar_border": True,
    "navbar_fixed": True,
    "layout_boxed": False,
    "footer_fixed": False,
    "sidebar_fixed": True,
    "sidebar": "sidebar-dark-primary",
    "sidebar_nav_small_text": False,
    "sidebar_disable_expand": False,
    "sidebar_nav_child_indent": True,
    "sidebar_nav_compact_style": False,
    "sidebar_nav_legacy_style": False,
    "sidebar_nav_flat_style": False,
    "theme": "default",
    "button_classes": {
        "primary": "btn-primary",
        "secondary": "btn-outline-secondary",
        "info": "btn-info",
        "warning": "btn-warning",
        "danger": "btn-danger",
        "success": "btn-success",
    },
}


MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.middleware.headers.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # --- First-party. Order matters; see each module's docstring. ---
    "core.middleware.mfa.MFARequiredMiddleware",
    # What each firm uses (removable, see platform_admin/README.md). Outside tenancy, so it writes after the request's transaction.
    "platform_admin.meter.MeterMiddleware",
    "core.middleware.tenancy.TenantContextMiddleware",
    "core.middleware.audit.AuditMiddleware",
    # Refuses changes from a firm the platform owner made read-only (removable). Inside audit, so the refusal is on record.
    "platform_admin.control.AccessMiddleware",
    # Last: forgets the shared figures (core.freshness) after a person's change commits.
    "core.middleware.freshness.FreshnessMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# ---------------------------------------------------------------------------
# Database
#
# Two aliases against the SAME physical database, with DIFFERENT roles:
#
#   default  -> the application role. NOT a superuser, NOT the table owner, NOT
#               granted BYPASSRLS. This is the connection that serves every web
#               request, so RLS is a wall the app cannot climb over regardless
#               of what a future bug in business logic does.
#   owner    -> the DDL/migration role. Owns the tables. Used only by
#               `manage.py migrate` and maintenance commands.
#
# Splitting them is what makes "deny by default" structural rather than
# aspirational. FORCE ROW LEVEL SECURITY is applied as well, so even the owner
# is subject to the policies.
# ---------------------------------------------------------------------------

_APP_DB_URL = env_required("DATABASE_URL")
_OWNER_DB_URL = env("DATABASE_OWNER_URL") or _APP_DB_URL

# Supabase's pooler, and pgbouncer generally, runs in transaction pooling mode.
# CONN_MAX_AGE must be 0 and server-side cursors off. This is also exactly why
# the tenancy middleware uses SET LOCAL rather than SET: transaction-scoped
# settings are the only ones that are safe under a transaction pooler.
_POOLED = env_bool("DATABASE_IS_POOLED", False)

_DB_COMMON = {
    "conn_max_age": 0 if _POOLED else 60,
    "conn_health_checks": not _POOLED,
    "ssl_require": env_bool("DATABASE_SSL_REQUIRE", True),
}

DATABASES = {
    "default": dj_database_url.parse(_APP_DB_URL, **_DB_COMMON),
    "owner": dj_database_url.parse(_OWNER_DB_URL, **_DB_COMMON),
}
DATABASES["default"]["DISABLE_SERVER_SIDE_CURSORS"] = _POOLED
DATABASES["owner"]["DISABLE_SERVER_SIDE_CURSORS"] = _POOLED

# The owner alias points at the same physical database, so the test runner must
# not create a second test database for it.
DATABASES["owner"]["TEST"] = {"MIRROR": "default"}

DATABASE_ROUTERS = ["core.db.routers.OwnerMigrationRouter"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# The Postgres GUC every RLS policy reads. Changing this means changing every
# policy, so it is defined in exactly one place.
TENANT_GUC = "app.firm_id"

# Keys every deterministic lookup column for an encrypted identifier -- bank
# account numbers today, GSTIN and PAN when the GST module lands. Generated once
# and kept: rotating it makes every existing blind index unfindable, which is a
# data migration, not a config change. See core/crypto.blind_index.
BLIND_INDEX_KEY = env("BLIND_INDEX_KEY", "")

# Set before the firm GUC, and only ever read by the membership bootstrap
# policy. It exists so that "which firm am I in?" can be answered under RLS
# instead of by an RLS bypass. See core/db/rls.py.
TENANT_USER_GUC = "app.user_id"

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = "core.User"
AUTHENTICATION_BACKENDS = ["core.auth.backends.EmailBackend"]

# Argon2PasswordHasher uses argon2id.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "/auth/login/"
#: Dotted path to ``callable(user) -> bool``: may this account start a session here at all? None allows every account. The
#: admin sets it so only the platform owner can.
SIGN_IN_ALLOWED = None
#: Dotted path to a context manager ``(firm_id) -> report(outcome)`` that times a background job. None counts nothing.
JOB_METER = "platform_admin.meter.job"
# The same for the assistant's batches, for calls to the GST provider (it charges by the call), and for each day's stored files.
WORK_METER = "platform_admin.meter.work"
PAID_CALL_METER = "platform_admin.meter.paid_call"
DAILY_METER = "platform_admin.meter.snapshot_storage"
# The AWS profile the owner's admin reads the AWS bill with. Blank: whatever credentials the process has.
COST_AWS_PROFILE = env("COST_AWS_PROFILE", "")
#: How often each process writes its usage counts out.
METER_FLUSH_SECONDS = 60
#: Dotted path to ``callable() -> set of firm ids (str)`` whose background work waits. None pauses nobody.
FIRMS_PAUSED = "platform_admin.control.paused_firms"
#: Dotted path to ``callable(firm) -> list of messages`` shown at the top of the firm app. None shows none.
FIRM_NOTICES = "platform_admin.control.notices"
#: How long a password reset link made by the platform owner works.
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24
#: Where Django's own auth views land after a successful sign-in. Only the
#: Django admin uses them -- the SPA posts to /auth/login/ and routes itself
#: -- and Django's default, /accounts/profile/, is a URL this project does
#: not serve. Signing in at /admin/login/ directly would 404 without this.
LOGIN_REDIRECT_URL = "/admin/"
OTP_TOTP_ISSUER = env("OTP_TOTP_ISSUER", "AutoCA")

# Paths that answer with JSON rather than HTML. Used to decide whether a
# half-authenticated request is redirected to the MFA page or told in a body
# that it cannot proceed.
API_PATH_PREFIXES = ("/api/",)

# ...except these, which are HTML pages a person opens in a browser. They sit
# under /api/ but are documentation, not the API.
API_DOC_PATH_PREFIXES = ("/api/docs/", "/api/redoc/")

#: How long a request-audit row (core_audit_log) is kept before `trim_audit_log` may remove it. The database itself
#: refuses to remove anything younger than core.migrations.0016_audit_log_retention.RETENTION_FLOOR_DAYS (30), whatever
#: this is set to, so a shorter value here can never actually delete a row before that floor.
AUDIT_LOG_RETENTION_DAYS = int(env("AUDIT_LOG_RETENTION_DAYS", "30"))

#: Local-demo escape hatch only. Honoured when DEBUG is on and never otherwise;
#: a system check fails the process if it is set without DEBUG.
MFA_DISABLED = False

# TOTP is mandatory. These are the only paths reachable by a session that has
# passed a password check but not yet a second factor.
MFA_EXEMPT_PATH_PREFIXES = (
    # Only a token. Signing in rotates it, and the page needs the new one to
    # post its second factor; without this the request is sent to the enrolment page.
    "/auth/csrf/",
    "/auth/login/",
    "/auth/logout/",
    "/auth/mfa/",
    "/auth/invite/",
    "/healthz",
    "/static/",
)

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_AGE = 60 * 60 * 8
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = "Lax"

# ---------------------------------------------------------------------------
# Abuse limits
# ---------------------------------------------------------------------------

# Failed-attempt counters live in the cache. One process can count in memory;
# more than one must share a Redis so a lockout on one is a lockout on all.
# core.checks flags a deployed locmem cache.
CACHES = {
    "default": (
        {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": env("CACHE_URL")}
        if env("CACHE_URL")
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "autoca"}
    )
}

# attempts within window_seconds -> locked out for lockout_seconds. See core/throttle.py.
# Seconds the firm overview and alerts are shared between requests (core.freshness); 0 turns the sharing off. A person's own changes are
# seen at once whatever this is; only what no request did (a worker's postings, the date) can be this old.
FRESHNESS_TTL = int(env("FRESHNESS_TTL", "30"))
# How long a client's costly alert checks (the books-closing report) are kept, in seconds. A change under that client forgets them at once;
# only what no request did (a worker's postings, the date) can be this old. 0 turns it off.
FRESHNESS_DETAIL_TTL = int(env("FRESHNESS_DETAIL_TTL", "120"))

THROTTLE_LIMITS = {
    # Sign-in is counted three ways (core.throttle.sign_in_*): per address and account together, so one person
    # mistyping is locked out alone; per address, so one source cannot spray passwords across accounts; and per
    # account with a much higher line, so many addresses guessing one account are still stopped.
    "login": {"attempts": 10, "window_seconds": 15 * 60, "lockout_seconds": 5 * 60},
    "login_address": {"attempts": 40, "window_seconds": 15 * 60, "lockout_seconds": 15 * 60},
    "login_account": {"attempts": 60, "window_seconds": 60 * 60, "lockout_seconds": 15 * 60},
    # TOTP codes are six digits and a window is thirty seconds. django-otp
    # throttles the device itself as well; this is the address-level backstop.
    "mfa": {"attempts": 6, "window_seconds": 10 * 60, "lockout_seconds": 15 * 60},
    # Dead password reset links, counted per address only, so one source guessing never blocks anyone else's link.
    "password_reset": {"attempts": 10, "window_seconds": 10 * 60, "lockout_seconds": 15 * 60},
    # Keyed on the invite token, not the address: a wrong password against an
    # existing account's invite should not lock out an office behind one IP.
    "invite": {"attempts": 8, "window_seconds": 15 * 60, "lockout_seconds": 15 * 60},
    # Making invites: the sender holds the link, so each one is a chance to probe an address. Per sender per hour, and per address per day.
    "invite_create": {"attempts": 60, "window_seconds": 60 * 60, "lockout_seconds": 60 * 60},
    "invite_target": {"attempts": 3, "window_seconds": 24 * 60 * 60, "lockout_seconds": 24 * 60 * 60},
}

# Sending an invitation by email. Off: nothing is sent unless INVITE_EMAIL_ENABLED is true AND EMAIL_BACKEND names a real mail
# backend (for example Amazon SES through django-anymail). The default backend discards mail. It is deliberately NOT the console
# backend: that would print every invitation link into the container log, and a link is a credential.
INVITE_EMAIL_ENABLED = env("INVITE_EMAIL_ENABLED", "") in ("1", "true", "True")
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.dummy.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "AutoCA <no-reply@localhost>")

# How many reverse proxies stand between the internet and this process. Zero
# means X-Forwarded-For is a header anyone could have sent and is ignored.
TRUSTED_PROXY_COUNT = int(env("TRUSTED_PROXY_COUNT", "0"))

# A bank statement PDF for a year is a few megabytes. This is a ceiling for the
# request body, not a target; the upload serializer applies a tighter one to
# the file itself and checks that it is a PDF before reading it.
MAX_STATEMENT_UPLOAD_BYTES = 25 * 1024 * 1024

# Live GSTIN lookups a firm may make in a calendar month (a cached answer costs nothing); see gst/verify.py.
GSTIN_CHECKS_PER_MONTH = int(env("GSTIN_CHECKS_PER_MONTH", "500"))
# Writing a return to the GST portal (uploading a GSTR-1 and filing it). Off unless a server is deliberately set up for it.
GST_FILING_ENABLED = env("GST_FILING_ENABLED", "false").lower() == "true"
# The same for the GSTR-3B (which also pays its tax), the GSTR-9, and e-invoices and e-way bills. Each is its own decision.
GST_3B_FILING_ENABLED = env("GST_3B_FILING_ENABLED", "false").lower() == "true"
GST_9_FILING_ENABLED = env("GST_9_FILING_ENABLED", "false").lower() == "true"
GST_EINVOICE_ENABLED = env("GST_EINVOICE_ENABLED", "false").lower() == "true"
# The stand-in portal acknowledges anything, so it may "file" only where a test says so. Not read from the environment.
GST_FILING_ALLOW_STUB = False
# A Tally masters file is names and numbers: ten megabytes is far past a real company's chart.
MAX_TALLY_IMPORT_BYTES = 10 * 1024 * 1024
# A firm's years of vouchers come as one large export. XML is read as a stream, JSON whole, so JSON has the lower limit.
MAX_TALLY_VOUCHERS_XML_BYTES = 150 * 1024 * 1024
MAX_TALLY_VOUCHERS_JSON_BYTES = 100 * 1024 * 1024
# A vouchers file up to this size is read inside the request; a larger one is stored and read by the worker.
TALLY_SYNC_READ_BYTES = MAX_TALLY_IMPORT_BYTES
# Extraction cost grows with pages, not bytes: a 300 KB file with two thousand
# blank pages held a request for over two minutes. Checked before any extraction.
MAX_STATEMENT_PAGES = int(env("MAX_STATEMENT_PAGES", "300"))
# Where an uploaded statement is read: "inline" in the request (what tests and local development use, and the way back if the worker is ever
# in doubt) or "background" by the reader process (core.jobqueue), which answers the upload at once and does the 35-second part elsewhere.
STATEMENT_UPLOAD_MODE = env("STATEMENT_UPLOAD_MODE", "inline")
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 5

# ---------------------------------------------------------------------------
# Browser-enforced policy
#
# Strict by default: the application shell needs nothing from any other origin
# and runs no inline script. The documentation viewer and the Django admin
# cannot live under that and get their own, still without framing.
# ---------------------------------------------------------------------------

_CSP_STRICT = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "upgrade-insecure-requests"
)
_CSP_DOCS = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: https://cdn.jsdelivr.net; "
    "worker-src 'self' blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
_CSP_ADMIN = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
CONTENT_SECURITY_POLICIES = {
    "default": _CSP_STRICT,
    "by_prefix": {
        "/api/docs/": _CSP_DOCS,
        "/api/redoc/": _CSP_DOCS,
        "/admin/": _CSP_ADMIN,
        # The MFA pages carry an inline SVG QR code and a small inline style.
        "/auth/mfa/": _CSP_ADMIN,
    },
}
PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
    "accelerometer=(), gyroscope=(), magnetometer=(), interest-cohort=()"
)

# ---------------------------------------------------------------------------
# Integrations: the adapter registry.
#
# Each value is the dotted path of a class implementing the matching interface
# in integrations/<name>/base.py. Swapping a dev adapter for its AWS beta
# counterpart is a change to this dict (via env var) and nothing else.
# ---------------------------------------------------------------------------

INTEGRATIONS = {
    "storage": env("STORAGE_BACKEND", "integrations.storage.r2.R2StorageAdapter"),
    "ocr": env("OCR_BACKEND", "integrations.ocr.stub.StubOCRAdapter"),
    "pdf": env("PDF_BACKEND", "integrations.pdf.pdfplumber_text.PdfPlumberAdapter"),
    "queue": env("QUEUE_BACKEND", "integrations.queue.celery_redis.CeleryRedisQueueAdapter"),
    "kms": env("KMS_BACKEND", "integrations.kms.local_fernet.LocalFernetKMSAdapter"),
    "llm": env("LLM_BACKEND", "integrations.llm.stub.StubLLMAdapter"),
    "gstverify": env("GSTVERIFY_BACKEND", "integrations.gstverify.stub.StubGstinVerifier"),
    "gstportal": env("GSTPORTAL_BACKEND", "integrations.gstportal.stub.StubGstPortal"),
}

INTEGRATION_OPTIONS = {
    "storage": {
        "bucket": env("STORAGE_BUCKET", "autoca-dev"),
        "endpoint_url": env("STORAGE_ENDPOINT_URL"),
        "region": env("STORAGE_REGION", "auto"),
        "access_key_id": env("STORAGE_ACCESS_KEY_ID"),
        "secret_access_key": env("STORAGE_SECRET_ACCESS_KEY"),
        "root": env("STORAGE_LOCAL_ROOT", str(BASE_DIR / ".devdata" / "storage")),
    },
    "ocr": {},
    "pdf": {},
    "queue": {
        "broker_url": env("CELERY_BROKER_URL"),
    },
    "kms": {
        # Dev only. Stands in for a KMS-wrapped data key; see
        # integrations/kms/local_fernet.py for what it is and is not.
        "master_key": env("KMS_LOCAL_MASTER_KEY"),
        # Beta:
        "key_id": env("KMS_KEY_ID"),
        "region": env("KMS_REGION"),
    },
    # Sandbox (sandbox.co.in): one account serves the GSTIN check and the GSTR-2B fetch. Test keys talk to the test host.
    "gstverify": {"api_key": env("SANDBOX_API_KEY"), "api_secret": env("SANDBOX_API_SECRET"), "base_url": env("SANDBOX_BASE_URL")},
    "gstportal": {"api_key": env("SANDBOX_API_KEY"), "api_secret": env("SANDBOX_API_SECRET"), "base_url": env("SANDBOX_BASE_URL")},
    "llm": {
        # The provider's key, model and endpoint. LLM_* names work for any provider; the GROQ_* names are
        # kept so an existing Groq setup keeps working untouched.
        "api_key": env("LLM_API_KEY") or env("GROQ_API_KEY"),
        "model": env("LLM_MODEL") or env("GROQ_MODEL"),
        "base_url": env("LLM_BASE_URL") or env("GROQ_BASE_URL"),
        "timeout_seconds": float(env("LLM_TIMEOUT_SECONDS", "30")),
        # OpenAI only: some current models accept just their default temperature, so it is sent only when set.
        "temperature": float(env("LLM_TEMPERATURE")) if env("LLM_TEMPERATURE") else None,
        "token_param": env("LLM_TOKEN_PARAM", "max_completion_tokens"),
        # Enforce the JSON schema a caller supplies (OpenAI only). Set only after a real call showed the model takes it.
        "strict_schema": env_bool("LLM_STRICT_SCHEMA", False),
        # How closely page images are read (low, high, original, auto). Dense tables may read better at "original".
        "image_detail": env("LLM_IMAGE_DETAIL", "high"),
    },
}

# Rows per model call. Classification is not latency-sensitive; fewer, larger
# calls share the system prompt and cost less.
LLM_BATCH_SIZE = int(env("LLM_BATCH_SIZE", "10"))

# Reading scanned or partly scanned statements by sending their page images to the model. OFF unless a firm
# switches it on: page images cannot be masked the way narrations are, so the provider sees the whole page.
# Whatever it reads must still pass the same running-balance proof as any other statement, or it is refused.
VISION_READING = env_bool("VISION_READING", False)

# A short-lived archive of what was read and what the model replied, for debugging (integrations/debug_archive.py,
# docs/DEBUG_ARCHIVE.md). OFF unless both the flag and a bucket are set. It holds client data, so the bucket is its own, expires by a
# lifecycle rule, and the server may only write to it.
DEBUG_ARCHIVE_ENABLED = env_bool("DEBUG_ARCHIVE_ENABLED", False)
DEBUG_ARCHIVE_BUCKET = env("DEBUG_ARCHIVE_BUCKET", "")
DEBUG_ARCHIVE_REGION = env("DEBUG_ARCHIVE_REGION", "ap-south-1")
DEBUG_ARCHIVE_PREFIX = env("DEBUG_ARCHIVE_PREFIX", "dev")
# Optional: a KMS key id to encrypt the archive with; blank uses S3's own encryption. Every object is encrypted either way.
DEBUG_ARCHIVE_KMS_KEY_ID = env("DEBUG_ARCHIVE_KMS_KEY_ID", "")

# What a model call costs, for the platform owner's usage page (usage/). US dollars per million tokens: ``input`` is
# ordinary input, ``cached`` is input the provider served from its cache, ``output`` is what the model wrote. A model
# not listed is recorded as "unpriced" rather than free. Prices are the provider's published list prices; change them here
# when the provider does (a call is priced when it is recorded, so history is not rewritten).
LLM_PRICES = {
    "gpt-6-luna": {"input": 0.10, "cached": 0.01, "output": 0.50},
}
# For the rupee estimate beside each dollar figure. An estimate: a card's own rate and fees are not in it.
USD_INR_RATE = float(env("USD_INR_RATE", "90"))
# A monthly ceiling in US dollars for the usage page's budget bar. 0 shows no bar. It does not stop any call.
LLM_MONTHLY_BUDGET_USD = float(env("LLM_MONTHLY_BUDGET_USD", "0"))
# Pages sent per call, and the resolution they are drawn at. More pages per call is cheaper; more dots is
# clearer for small print and costs more.
VISION_PAGES_PER_CALL = int(env("VISION_PAGES_PER_CALL", "3"))
VISION_DPI = int(env("VISION_DPI", "150"))
# Whether the client's product names go with an invoice being read, so handwritten lines are matched to them. Never party names.
INVOICE_PRODUCT_HINTS = env_bool("INVOICE_PRODUCT_HINTS", True)
# How long the model thinks over an invoice: "low" read 13 real bills as well as "medium" in under half the time (2026-12-19). Blank
# leaves it to the model, for one that takes no such setting.
INVOICE_READING_EFFORT = env("INVOICE_READING_EFFORT", "low")
# Whether a name written by hand in an Indian script is read a second time, closer: one more model call for such a bill only.
INVOICE_NAME_LOOK = env_bool("INVOICE_NAME_LOOK", True)
# Whether two records that are surely one party, product or ledger are made one when a bill is booked (``ledger.consolidate``).
AUTO_CONSOLIDATE = env_bool("AUTO_CONSOLIDATE", True)

# The longest scan that will be read in one go. Each group of pages is a paid model call, so a very long file
# is refused up front rather than costing a hundred calls.
VISION_MAX_PAGES = int(env("VISION_MAX_PAGES", "40"))

# The minutes a person would have spent placing and posting one row by hand. It
# turns "rows the assistant posted" into an *estimate* of time saved
# (``ledger.metrics``); nothing measures it.
ASSUMED_MINUTES_PER_ROW = int(env("ASSUMED_MINUTES_PER_ROW", "2"))

# Whether an organisation's name may be sent to the model as part of a row.
# People's names never are -- see classify/pseudonymise.py. A firm that wants
# nothing but aliases sent sets this to 0 and accepts weaker suggestions.
LLM_SHARE_BUSINESS_NAMES = env_bool("LLM_SHARE_BUSINESS_NAMES", True)

# ---------------------------------------------------------------------------
# API
#
# Session authentication, not tokens. A stolen JWT is valid until it expires and
# cannot be revoked, which is a poor trade for a product holding client
# financial records -- and the SPA is first-party, so there is no third-party
# client that a cookie would be awkward for. CSRF is enforced.
#
# Nothing is readable without authentication. There is no public corner of this
# API, so the default permission is the strict one and an endpoint opts out
# rather than opting in.
# ---------------------------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "api.permissions.IsFirmMember",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "api.pagination.DefaultPagination",
    "PAGE_SIZE": 50,
    "EXCEPTION_HANDLER": "api.exceptions.api_exception_handler",
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        # The browsable API is a genuinely useful way to poke at endpoints by
        # hand, and it is behind the same login as everything else. Off in
        # production, where it is only a way to leak field names.
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
    "COERCE_DECIMAL_TO_STRING": True,
    "DATETIME_FORMAT": "iso-8601",
    # Per signed-in person; see api/throttles.py. Backstops, well above real use.
    "DEFAULT_THROTTLE_RATES": {"upload": "120/hour", "model": "1500/hour", "preview": "3000/hour", "gstverify": "300/hour", "gstportal": "60/hour", "support": "60/hour", "supportchat": "600/hour", "einvoice": "600/hour"},
}

SPECTACULAR_SETTINGS = {
    "TITLE": "AutoCA API",
    "VERSION": "1.0.0",
    "DESCRIPTION": (
        "Bank statements in, approved double-entry journal entries out.\n\n"
        "### Two conventions worth knowing before you read anything else\n\n"
        "**Money is always a whole number of paise**, in a field named `*_paise`. "
        "Every amount also carries a `*_display` twin, already formatted with "
        "Indian digit grouping (`Rs 6,03,490.57`). Use the integer for arithmetic "
        "and the string for rendering, and never parse the string or format the "
        "integer yourself -- a JSON number with a decimal point becomes a float "
        "in a browser, which is exactly the rounding error the backend exists to "
        "avoid.\n\n"
        "**Nothing is final until a senior CA signs the books off.** Uploading a "
        "statement and classifying its rows produces *suggestions*. Rows reach the "
        "books in two ways: a person posts them (`POST /clients/{id}/approvals/`), "
        "or the assistant posts high-confidence rows automatically. Those entries "
        "carry a marker (posted by the assistant) and stay changeable until "
        "sign-off. Sign-off is refused while any such entry on or before the "
        "sign-off date is unchecked; a person checks them and marks them "
        "reviewed. Once signed off, entries cannot be edited or deleted -- "
        "corrections are new entries that reverse and replace.\n\n"
        "### Slow work\n\n"
        "Uploading a statement returns **202 Accepted** with a job. Poll "
        "`/jobs/{id}/` or subscribe to `/jobs/{id}/events/` for server-sent "
        "events.\n\n"
        "### Errors\n\n"
        "Failures carry a stable `code` and a `detail` written to be read by a "
        "person -- the parser's messages name the row and the figure that broke, "
        "and they are passed through rather than replaced. `422` means the "
        "document could not be read; `409` means the request conflicts with the "
        "current state; `403` is a role boundary and is never disguised as a 404."
    ),
    "SERVE_INCLUDE_SCHEMA": False,
    # The schema is a map of every endpoint and field. drf-spectacular defaults to AllowAny; it is for signed-in people.
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAuthenticated"],
    "COMPONENT_SPLIT_REQUEST": True,
    # Named so a generic "state" or "reason" choice set does not claim a bare component name.
    "ENUM_NAME_OVERRIDES": {
        "AssistantStateEnum": ["working", "idle", "paused"],
        "GstLineStatusEnum": "gst.lines.STATUSES",
        "AssistantReasonEnum": ["", "rate_limit", "daily_limit", "provider_down", "assistant_off", "paused_by_person"],
        # Bills and settlements. Several models share the field names "role" and "direction", and without a name
        # each choice set takes a hash.
        "AllocationKindEnum": ["AGAINST_BILL", "ON_ACCOUNT", "ADVANCE"],
        "PartyRoleEnum": ["VENDOR", "CUSTOMER", "BOTH", "OTHER"],
        "AccountSideEnum": ["DR", "CR"],
    },
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "TAGS": [
        {"name": "session", "description": "Who is signed in and what they may do."},
        {"name": "clients", "description": "The firm's clients."},
        {"name": "statements", "description": "Uploading statements and reading their rows."},
        {"name": "review", "description": "The review queue and the decisions made against it."},
        {"name": "ledger", "description": "Approval, the permanent journal, and corrections."},
        {"name": "reports", "description": "Trial balance, P&L, balance sheet, reconciliation."},
        {"name": "jobs", "description": "Progress on work the API did not block for."},
    ],
    "SWAGGER_UI_SETTINGS": {
        "persistAuthorization": True,
        "displayRequestDuration": True,
        "docExpansion": "none",
        "filter": True,
        "tryItOutEnabled": True,
    },
}

# ---------------------------------------------------------------------------
# Celery
# ---------------------------------------------------------------------------

CELERY_BROKER_URL = env("CELERY_BROKER_URL", "memory://")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND")
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_BROKER_USE_SSL = env_bool("CELERY_BROKER_USE_SSL", False)
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1

# ---------------------------------------------------------------------------
# i18n / static
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# This project serves the API and the platform admin, not the web application.
# The application (web/) is a separate static build, hosted apart from this
# server and reaching it through a same-origin proxy of /api/ and /auth/.
# WhiteNoise here serves only the admin's own static files.
WHITENOISE_MANIFEST_STRICT = False

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "filters": {
        # Every record is masked before it is written. See core/logging.py.
        "mask_identifiers": {"()": "core.logging.MaskingFilter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "standard",
            "filters": ["mask_identifiers"],
        },
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        "autoca.audit": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "autoca.tenancy": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "autoca.security": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
