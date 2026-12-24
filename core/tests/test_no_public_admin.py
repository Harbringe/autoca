"""No admin, old or new, can be reached through the public site."""

import importlib
import re
from pathlib import Path

import yaml
from django.test import override_settings

import config.urls
from config.settings import base


def _routes(resolver, prefix=""):
    for p in resolver.url_patterns:
        here = prefix + str(p.pattern)
        yield from _routes(p, here) if hasattr(p, "url_patterns") else [(here, p.callback.__module__)]


def test_the_public_site_has_no_admin_address_or_admin_view():
    assert base.DJANGO_ADMIN_SERVED is False
    try:
        with override_settings(DJANGO_ADMIN_SERVED=False):
            public = importlib.reload(config.urls)
            routes = [r for p in public.urlpatterns for r in (_routes(p, str(p.pattern)) if hasattr(p, "url_patterns") else [(str(p.pattern), p.callback.__module__)])]
    finally:
        importlib.reload(config.urls)
    assert len(routes) > 100
    assert not [r for r, _ in routes if re.match(r"\^?admin", r)]
    # Of the owner's admin the public site has one part: a firm's own support tickets.
    assert {m for _, m in routes if m.startswith(("platform_admin", "superadmin", "django.contrib.admin"))} == {"platform_admin.firm_support"}


def test_only_development_and_tests_turn_it_on():
    settings = Path(base.__file__).parent
    assert {p.name for p in settings.glob("*.py") if re.search(r"^DJANGO_ADMIN_SERVED = True", p.read_text(encoding="utf-8"), re.M)} == {"dev.py", "test.py"}


def test_the_web_server_refuses_admin_addresses_and_forwards_none():
    caddy = (Path(base.BASE_DIR) / "deploy/Caddyfile").read_text(encoding="utf-8").split("{$ADMIN_HOST} {")[0]
    assert "admin:8000" not in caddy and "/srv/admin" not in caddy
    assert "@admin path /admin /admin/* /admin-api /admin-api/*" in caddy
    assert "admin" not in re.search(r"@backend path (.*)", caddy)[1]


def test_the_admin_has_its_own_host_process_and_settings():
    root = Path(base.BASE_DIR)
    own = (root / "deploy/Caddyfile").read_text(encoding="utf-8").split("{$ADMIN_HOST} {")[1]
    assert "reverse_proxy admin:8000" in own and "web:8000" not in own and "/srv/app" not in own
    admin = yaml.safe_load((root / "compose.prod.yaml").read_text(encoding="utf-8"))["services"]["admin"]
    assert admin["environment"]["DJANGO_SETTINGS_MODULE"] == "config.settings.admin"
    assert "ports" not in admin and ".env.owner" not in admin["env_file"] and admin["mem_limit"]
