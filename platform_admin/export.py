"""Everything the firm app holds about one firm, as a zip: one CSV a table, and the files its people uploaded.

Read inside the firm's own context, so row-level security, not this code, decides what belongs to it. Sessions, tokens and
anything encrypted are left out: they open doors and are of no use to the firm.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import tempfile
import zipfile

from django.apps import apps

from core.db.session import firm_context
from core.models import Firm, FirmMembership, FirmScopedModel
from documents.models import Document
from platform_admin.http import NotFound
from platform_admin.models import Ticket, TicketEntry, TicketFile

logger = logging.getLogger("autoca.admin")
SECRET = re.compile(r"(_enc$|token|secret|password|hash$|session)", re.IGNORECASE)


def _cell(value):
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, default=str)
    # A leading = + - @ would run as a formula in a spreadsheet; numbers and dates are not text and are left alone.
    return f"'{value}" if isinstance(value, str) and value[:1] in "=+-@\t\r" else value


def _table(archive, model, firm_id, rows=None, leave_out=()) -> int:
    fields = [f for f in model._meta.concrete_fields if f.name not in leave_out and not SECRET.search(f.name) and f.get_internal_type() != "BinaryField"]
    names = [f.attname for f in fields]
    count = 0
    with archive.open(f"tables/{model._meta.db_table}.csv", "w") as raw, io.TextIOWrapper(raw, "utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(names)
        for row in (model._default_manager.filter(firm_id=firm_id) if rows is None else rows).order_by("pk").values_list(*names).iterator(chunk_size=2000):
            writer.writerow([_cell(v) for v in row])
            count += 1
    return count


def build(firm_id):
    """(an open temporary file, what is in it). The caller sends the file, which vanishes when closed."""
    from integrations.registry import get_storage

    out = tempfile.TemporaryFile()  # noqa: SIM115 -- handed to the response, which closes it
    counts, missing = {}, []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive, firm_context(firm_id):
        firm = Firm.objects.filter(pk=firm_id).first()
        if firm is None:
            raise NotFound("That firm does not exist.")
        for model in sorted(apps.get_models(), key=lambda m: m._meta.db_table):
            if (issubclass(model, FirmScopedModel) or model is FirmMembership) and model._meta.managed and not model._meta.proxy:
                counts[model._meta.db_table] = _table(archive, model, firm_id)
        # Their questions to support, with what they were told; not our notes, nor who had the ticket. Filtered here because the owner sees all.
        counts["support_tickets"] = _table(archive, Ticket, firm_id, Ticket.objects.filter(target_firm=firm_id), ("assigned_to", "priority", "waiting_since"))
        counts["support_messages"] = _table(archive, TicketEntry, firm_id, TicketEntry.objects.filter(target_firm=firm_id, kind__in=TicketEntry.PUBLIC))
        sent = TicketFile.objects.filter(target_firm=firm_id, private=False)
        counts["support_files"] = _table(archive, TicketFile, firm_id, sent, ("key",))
        people = FirmMembership.objects.filter(firm_id=firm_id).select_related("user").order_by("user__email")
        listed = io.StringIO()
        writer = csv.writer(listed)
        writer.writerow(["id", "name", "email", "role"])
        writer.writerows([str(p.user_id), _cell(p.user.full_name), p.user.email, p.role] for p in people)
        archive.writestr("people.csv", "\ufeff" + listed.getvalue())
        storage, files = get_storage(), 0
        for d in Document.objects.filter(firm_id=firm_id).exclude(storage_key="").order_by("pk").iterator(chunk_size=500):
            name = re.sub(r"[^\w .()-]+", "_", d.original_filename or "file")[-120:]
            try:
                storage.verify_tenant_key(d.storage_key, firm_id)
                archive.writestr(f"files/{d.client_id}/{d.pk}-{name}", storage.get(d.storage_key))
                files += 1
            except Exception:  # noqa: BLE001 -- one lost file must not lose the rest, but it is said
                logger.warning("export: document %s could not be read", d.pk, exc_info=True)
                missing.append(f"{d.pk} {d.original_filename}")
        for f in sent:
            try:
                storage.verify_tenant_key(f.key, firm_id)
                archive.writestr(f"files/support/{f.ticket_id}/{f.pk}-{f.name}", storage.get(f.key))
                files += 1
            except Exception:  # noqa: BLE001
                logger.warning("export: support file %s could not be read", f.pk, exc_info=True)
                missing.append(f"{f.pk} {f.name}")
        lines = [f"{firm.name}", "", f"{files} files", *(f"{t}: {n} rows" for t, n in counts.items() if n)]
        if missing:
            lines += ["", "These files are on record but could not be read:", *missing]
        archive.writestr("contents.txt", "\r\n".join(lines))
    out.seek(0)
    return firm.name, out, {"rows": sum(counts.values()), "files": files, "missing": len(missing)}
