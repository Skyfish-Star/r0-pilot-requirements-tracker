#!/bin/bash
# The daily maintenance run (MOD-013, API-038 to API-041): every job runs, whatever an earlier one
# did, and the exit status is non-zero if any job failed. Each job is a management command that
# uses the settings tracker.settings_maint (no application secret, SEC-095).
set -euo pipefail

cd /app/src
status=0
for job in prune_audit prune_ops purge_removed_attachments purge_proxy_logs; do
    if ! python manage.py "$job"; then
        echo "maintenance: $job failed" >&2
        status=1
    fi
done
exit "$status"
