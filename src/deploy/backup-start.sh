#!/bin/bash
# Start of the backup service (MOD-012, ADR-009, ADR-014): wait for the database for up to 120
# seconds, run a catch-up backup if the last success is older than 26 hours, then run the
# scheduler (backup.crontab, 01:30 UTC). A failed catch-up is recorded in backup.json by the job
# and does not stop the scheduler.
set -euo pipefail

if ! python3 /deploy/healthcheck.py tcp "${DB_HOST:-db}" "${DB_PORT:-3306}" 120; then
    echo "backup: the database did not answer within 120 seconds" >&2
    exit 1
fi
if ! python3 /deploy/backup_job.py run --if-stale; then
    echo "backup: the catch-up run failed; see backup.json" >&2
fi
exec supercronic -json /deploy/backup.crontab
