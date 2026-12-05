#!/bin/sh
# Keep GST portal sessions alive, so one OTP lasts the whole API-access period the taxpayer chose on the portal (up to 30 days)
# instead of the few hours of one token. Run once on the server:
#
#   sudo sh deploy/install-portal-keepalive.sh
#
# One systemd timer:
#   autoca-portal-keepalive   every hour: manage.py keep_portal_sessions (gst/management/commands/keep_portal_sessions.py)
#
# Look at it with:  systemctl list-timers 'autoca-*'      and      journalctl -u autoca-portal-keepalive -n 50
# To remove: systemctl disable --now autoca-portal-keepalive.timer, then delete the two unit files below.
set -eu

[ "$(id -u)" -eq 0 ] || { echo "install-portal-keepalive: run this with sudo" >&2; exit 1; }

repo="$(cd "$(dirname "$0")/.." && pwd)"
unit_dir="/etc/systemd/system"

cat > "$unit_dir/autoca-portal-keepalive.service" <<UNIT
[Unit]
Description=Renew AutoCA GST portal sessions near their end
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
WorkingDirectory=$repo
ExecStart=/usr/bin/docker compose --env-file .env.prod -f compose.prod.yaml exec -T web python manage.py keep_portal_sessions
TimeoutStartSec=300
UNIT

cat > "$unit_dir/autoca-portal-keepalive.timer" <<UNIT
[Unit]
Description=Run the AutoCA GST portal keep-alive every hour

[Timer]
OnCalendar=hourly
RandomizedDelaySec=120
Persistent=true

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now autoca-portal-keepalive.timer
echo
systemctl list-timers 'autoca-*' --no-pager
