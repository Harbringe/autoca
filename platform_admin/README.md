# Platform admin

The owner's admin application: firms, people, password reset links and activity. Served on its own, apart from the firm
app; `config.urls` never routes to it.

## Run it on a laptop (throwaway database only)

    DJANGO_SETTINGS_MODULE=config.settings.admin_dev python manage.py runserver 8011
    cd admin && npm install && npm run dev        # http://localhost:5181

The account must be a superuser that belongs to no firm: `python manage.py superadmin grant you@example.com --create`.

## Hooks in existing code

| File | Hook |
|---|---|
| `config/settings/base.py` | `platform_admin` in `INSTALLED_APPS`; `SIGN_IN_ALLOWED`; `PASSWORD_RESET_TIMEOUT` |
| `config/settings/admin.py`, `admin_dev.py` | the settings it is served with |
| `core/views.py` | `login_view` honours `SIGN_IN_ALLOWED` |
| `core/reset.py`, `config/urls.py` | `/auth/reset/`, where a reset link is used (firm app) |
| `teams/service.py` | `platform_invite_member` |
| `web/src` | the `/reset/<token>` page |
| `pytest.ini` | `platform_admin` in `testpaths` |
| `config/settings/base.py` | `platform_admin.meter.MeterMiddleware`; `JOB_METER`; `METER_FLUSH_SECONDS` |
| `core/jobqueue.py` | `execute` times a job through `JOB_METER` |

## Not done yet

Not served on the internet: no deploy files start it. It runs on the owner's PC (`scripts/run-admin-live.ps1`), and the
remaining work before it gets its own address is tracked in the design notes kept outside this repository.
