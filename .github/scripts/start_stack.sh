#!/bin/bash
# Starts the compose stack for the security tests of the CI workflow (phase 5, VD-02).
#
#   start_stack.sh IMAGE_TAR_DIR
#
# Needs, in the environment (the workflow sets them): TRACKER_RELEASE (the image tag),
# TRACKER_PUBLIC_HOST (tracker.localhost, VD-08), TRACKER_SECRETS_DIR, TRACKER_BACKUP_DIR, TRACKER_STACK_DIR and
# TRACKER_CI_CADDYFILE. Every secret is generated for the run and lives in a folder of the runner.
#
# Steps: load the three image tars of the images job, make throw-away secrets (as the images job
# does), make the CI copy of the Caddyfile (Caddy's internal CA instead of Let's Encrypt; the
# production file and compose.yaml are not changed), start the stack with the override, wait until
# every service is healthy, export the root certificate of the internal CA and wait until the
# proxy answers over HTTPS. Test users are seeded afterwards by seed_stack.sh.
set -euo pipefail

if [ "$#" -ne 1 ]; then
    printf 'usage: %s IMAGE_TAR_DIR\n' "$0" >&2
    exit 2
fi
tar_dir=$1
: "${TRACKER_RELEASE:?set TRACKER_RELEASE}"
: "${TRACKER_PUBLIC_HOST:?set TRACKER_PUBLIC_HOST}"
: "${TRACKER_SECRETS_DIR:?set TRACKER_SECRETS_DIR}"
: "${TRACKER_BACKUP_DIR:?set TRACKER_BACKUP_DIR}"
: "${TRACKER_STACK_DIR:?set TRACKER_STACK_DIR}"
: "${TRACKER_CI_CADDYFILE:?set TRACKER_CI_CADDYFILE}"

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"

compose() {
    docker compose --file compose.yaml --file .github/stack/compose.ci.yaml "$@"
}

service_health() {
    local id
    id=$(compose ps -q "$1" 2>/dev/null || true)
    if [ -z "$id" ]; then
        printf 'absent\n'
        return 0
    fi
    docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id"
}

wait_until_healthy() {
    local deadline=$((SECONDS + 420))
    local service state all
    while true; do
        all=yes
        for service in db app imgworker proxy maintenance backup; do
            state=$(service_health "$service")
            if [ "$state" != "healthy" ]; then
                all=no
            fi
        done
        if [ "$all" = yes ]; then
            return 0
        fi
        if [ "$SECONDS" -ge "$deadline" ]; then
            printf 'the stack is not healthy after 420 s\n' >&2
            compose ps -a >&2 || true
            return 1
        fi
        sleep 5
    done
}

mkdir -p "$TRACKER_STACK_DIR" "$TRACKER_BACKUP_DIR"

# 1. The images built by the images job (the upstream images were pulled by digest by the workflow).
for name in app imgworker backup; do
    docker load --input "$tar_dir/tracker-$name.tar"
done

# 2. Throw-away secrets, the age and minisign keys of the backup job included.
keys="$TRACKER_STACK_DIR/keys"
mkdir -p "$keys"
chmod 0777 "$keys"
docker run --rm --user "$(id -u):$(id -g)" --volume "$keys:/keys" --entrypoint age-keygen \
    "tracker-backup:$TRACKER_RELEASE" -o /keys/identity.txt
grep '^# public key: ' "$keys/identity.txt" | cut -d' ' -f4 >"$keys/recipient.txt"
docker run --rm --user "$(id -u):$(id -g)" --volume "$keys:/keys" --entrypoint minisign \
    "tracker-backup:$TRACKER_RELEASE" -G -W -p /keys/backup.pub -s /keys/backup.key
sudo bash src/deploy/make_secrets.sh "$TRACKER_SECRETS_DIR" \
    --age-recipient "$keys/recipient.txt" --signing-key "$keys/backup.key"

# 3. The CI copy of the Caddyfile: the one change is the issuer (written outside src/).
python3 .github/scripts/make_ci_caddyfile.py src/deploy/Caddyfile "$TRACKER_CI_CADDYFILE"

# 4. Start, wait, export the root of the internal CA, wait for the HTTPS answer.
compose up --detach
wait_until_healthy

ca="$TRACKER_STACK_DIR/ca.pem"
deadline=$((SECONDS + 90))
until compose exec -T proxy cat /data/caddy/pki/authorities/local/root.crt >"$ca" 2>/dev/null \
    && [ -s "$ca" ]; do
    if [ "$SECONDS" -ge "$deadline" ]; then
        printf 'the root certificate of the internal CA did not appear\n' >&2
        exit 1
    fi
    sleep 2
done

deadline=$((SECONDS + 90))
until [ "$(curl --silent --output /dev/null --write-out '%{http_code}' --cacert "$ca" \
    "https://$TRACKER_PUBLIC_HOST:8443/login" || true)" = 200 ]; do
    if [ "$SECONDS" -ge "$deadline" ]; then
        printf 'the proxy does not answer over HTTPS\n' >&2
        compose logs --no-color --tail 100 proxy >&2 || true
        exit 1
    fi
    sleep 2
done
printf 'the stack is up; the CA root is %s\n' "$ca"
