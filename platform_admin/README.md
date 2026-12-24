# Platform admin

The owner's admin application: firms, people, access, billing, the money ledger, announcements, security, system and activity. Served on its own, apart from the firm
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
| `core/jobqueue.py` | `execute` times a job through `JOB_METER`; `ranked_firms` skips the firms `FIRMS_PAUSED` names |
| `config/settings/base.py` | `platform_admin.control.AccessMiddleware` (refuses a read-only firm's changes); `FIRMS_PAUSED`; `FIRM_NOTICES` |
| `classify/management/commands/run_assistant.py` | skips paused firms |
| `config/settings/base.py` | `WORK_METER`, `PAID_CALL_METER`, `DAILY_METER`, `COST_AWS_PROFILE` |
| `classify/management/commands/run_assistant.py`, `core/jobqueue.py` | the assistant's batches are timed through `WORK_METER`; its loop runs `DAILY_METER` once a day |
| `integrations/sandbox_client.py` | each call the GST provider charges for goes to `PAID_CALL_METER` |
| `api/serializers/core.py`, `web/src/features/shell/Shell.tsx` | `me.notices`, shown as a line at the top of the firm app |
| `api/urls.py`, `api/views/audit.py`, `config/settings/base.py` | the firm app's `/api/v1/support/`; its wording in the firm's audit log; the `support` rate |
| `web/src/features/support`, `routes/_app/support`, `lib/trail.ts`, `lib/sidebarNav.ts`, `features/shell`, `api/client.ts` | the firm app's Support pages and the dot for a new answer |

## Support

Firms ask at `/api/v1/support/` (`firm_support.py`); the desk answers here (`support.py`); the rules both share are in `tickets.py`.

- A support agent (`SupportAgent`) is an account the owner adds. It belongs to no firm, is not a superuser and needs the second step.
  `access.SUPPORT_PATHS` is all its session reaches; every other view is `owner_only` by default. `test_support.py` tries every address.
- Any firm member can ask, and a read-only firm still can. A person sees their own tickets, an administrator the firm's.
- Row security (migration 0006) keeps firms apart and hides private notes and assignments from the firm, whatever a view does.
- A ticket's story is insert-only. The firm is told of replies, resolving and reopening, and nothing else.
- Incidents is the same tickets seen by who has them.
- Live by short questions, not held connections: the server has six request threads, and six open chats would take them all. An open
  ticket asks `…/live` every two seconds while people talk, eight when they do not, and loads the ticket only when `stamp` changes.
  Writing and being here are one row a side (`TicketPresence`). A private note being written is never told to the firm.
- The admin's own asking carries `quiet=1` once nobody has touched the page for a minute, and `access.py` does not renew the session
  for it, so an unattended computer is still signed out.
- Files (`files.py`) are known by their bytes, kept under the firm's own prefix, and stored before the ticket is locked. Only pictures
  and video are shown; the rest download. Files on a private note are hidden from the firm by row security too. They count as storage.
- `context.py` copies onto the ticket what the browser noted and what the server refused that person: addresses, codes and request ids,
  never a query string or a colleague's work. Of a failed upload's message only the place is kept ("page 14"), as the rest can quote the
  statement; `admin/src/details.tsx` says what each code means. The person is shown it before sending.
- Measured 2026-12-22 on a PC with the live server's three processes of two threads: 200 open chats, 78 questions a second, 9 ms each,
  half of one processor core, no errors, and the clients list as quick as before. The live server is smaller and was not measured.
- A recording has no sound (the site's own headers refuse the microphone), three minutes and 45 MB at most.
- From the owner's PC against live, files open only with `LIVE_ALLOW_STORAGE` on.
- Not built: email when a ticket or an answer arrives, and deleting a file that was sent.

## Money

Amounts are whole paise. Invoices, credit notes, payments and plan versions can only be added: triggers in migration 0003
refuse an update or a delete, so a mistake is corrected by a credit note or a reversal. The ledger is worked out from those
rows, from bill lines and from AI usage; nothing is kept twice. A month is charged from the clients with an upload, a change or a deletion in it.

## Costs

`costs.py`. The provider's bill is the total; what each client used only decides how it is divided, in whole paise by largest
remainder. So for every category and month, the firms' shares and what was not divided add up to the bill (`test_costs.py`).

- Bill lines (`CostLine`) are insert-only (migration 0004). A mistake is reversed; a later change by AWS is added as its own line.
- Credits are kept beside the price, never netted away.
- An open AWS month is `CostRunning`, replaced at each reading. It becomes bill lines once AWS closes it.
- AI is estimated from list prices until a bill covers those days and models. Then the bill is the total and those calls only divide it.
- A dollar rate nobody gave is marked a guess. Reading an AWS month again with the right rate adds a correcting line.
- `paid_on` places a bill in the ledger; `start` and `end` only spread it over months.
- AWS charges about $0.01 for each Cost Explorer request, so it is read only when the button is pressed. The credentials used need
  `ce:GetCostAndUsage`; `COST_AWS_PROFILE` names a profile.
- Server cost is divided by processor and database time together. That is a choice, not a measurement of the machine.

Health, income and alerts (`insight.py`) are worked out when asked; only what was put away is stored. A firm's export
(`export.py`) reads inside the firm's own context and leaves out tokens and anything encrypted.

## Not done yet

Deleting a firm's data is not built. Neither are email alerts, or reading bills other than AWS's by themselves.


## Where it is served

`admin.caworkbench.site` (`ADMIN_HOST` in `.env.prod` names another): the `admin` service in `compose.prod.yaml`, and the `{$ADMIN_HOST}` block in
`deploy/Caddyfile`. It still signs in to the database as the app role; a role of its own is not built. The server's own AWS role cannot read
costs, so "Read AWS bill" works only from the owner's PC (`scripts/run-admin-live.ps1`).
