"""Keep GST portal sessions alive, so one OTP lasts the whole API-access period the taxpayer chose (up to 30 days on the portal)
instead of the few hours of one token. Run hourly by a systemd timer (deploy/install-portal-keepalive.sh); safe to run by hand.

Each run looks at every firm and renews the sessions with less than two hours left. A session the portal will not extend (the
taxpayer's period is over) is forgotten, and the GST screen asks for a new OTP as before.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from classify.management.commands.run_assistant import firm_ids
from core.db.session import firm_context
from gst.services import keep_portal_sessions_alive


class Command(BaseCommand):
    help = "Renew GST portal sessions that are near their end, for every firm."

    def handle(self, *args, **options):
        totals = {"renewed": 0, "ended": 0, "failed": 0}
        for firm_id in firm_ids():
            with firm_context(firm_id):
                for key, value in keep_portal_sessions_alive().items():
                    totals[key] += value
        self.stdout.write(f"portal sessions: {totals['renewed']} renewed, {totals['ended']} ended, {totals['failed']} failed")
