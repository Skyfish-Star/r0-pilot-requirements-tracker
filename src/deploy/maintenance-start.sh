#!/bin/bash
# Start of the maintenance service (MOD-013, MOD-015, ADR-014): wait for the database for up to
# 120 seconds, then run the scheduler. The jobs run at 03:30 UTC (maintenance.crontab).
set -euo pipefail

if ! python /deploy/healthcheck.py tcp "${DB_HOST:-db}" "${DB_PORT:-3306}" 120; then
    echo "maintenance: the database did not answer within 120 seconds" >&2
    exit 1
fi
cd /app/src
exec supercronic -json /deploy/maintenance.crontab
