#!/bin/bash
# Seeds the stack of the CI workflow with test users and items (phase 5).
#
#   seed_stack.sh
#
# Runs seed_stack.py inside the app container with ``manage.py shell``, as the real app account,
# so nothing is weakened for the test. The script generates every password and TOTP secret and
# prints one line ``SEED_RESULT {json}``; this wrapper keeps that line in
# $TRACKER_STACK_DIR/seed.json (mode 0600). The values exist for the run only.
set -euo pipefail

: "${TRACKER_STACK_DIR:?set TRACKER_STACK_DIR}"
: "${TRACKER_RELEASE:?set TRACKER_RELEASE}"
: "${TRACKER_PUBLIC_HOST:?set TRACKER_PUBLIC_HOST}"
: "${TRACKER_CI_CADDYFILE:?set TRACKER_CI_CADDYFILE}"
: "${TRACKER_SECRETS_DIR:?set TRACKER_SECRETS_DIR}"
: "${TRACKER_BACKUP_DIR:?set TRACKER_BACKUP_DIR}"

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"

output=$(docker compose --file compose.yaml --file .github/stack/compose.ci.yaml \
    exec -T app python manage.py shell <"$root/.github/scripts/seed_stack.py")
line=$(printf '%s\n' "$output" | grep '^SEED_RESULT ' | tail -n 1 || true)
if [ -z "$line" ]; then
    printf 'the seed script printed no result\n' >&2
    exit 1
fi
umask 077
printf '%s\n' "${line#SEED_RESULT }" >"$TRACKER_STACK_DIR/seed.json"
printf 'seeded; the result is in %s\n' "$TRACKER_STACK_DIR/seed.json"
