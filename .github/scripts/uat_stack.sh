#!/bin/bash
# Builds and starts the stack for the person's UAT run in a private GitHub Codespace (VD-01).
#
#   uat_stack.sh setup     the first run of a new Codespace (the devcontainer's postCreateCommand)
#   uat_stack.sh reload-proxy   regenerates the UAT Caddyfile copy and restarts the proxy alone
#                          (the accounts and data stay); run it in a plain terminal after a git pull
#   uat_stack.sh resume    after a stop and start of the Codespace (postStartCommand): the same
#                          stack comes back; nothing is rebuilt and no account is made
#
# What it does, in order: builds the three images (as the CI images job does), makes throw-away
# secrets and backup keys in a folder under the Codespace's home folder (never in the repository),
# makes the CI copy of the Caddyfile (Caddy's internal CA; GitHub's forwarding proxy talks HTTPS to
# the proxy container and shows the browser its own trusted certificate), starts the compose stack,
# waits until every service is healthy, checks that the forwarded host name is accepted, creates the
# first Admin `admin.sample` and prints its one-time temporary password once, on this terminal.
# The password is in no file. Nothing else is seeded: the person creates the other accounts.
#
# The public host name is the name that GitHub's proxy gives port 8443 of this Codespace. The
# browser sends it as the Host header, so ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS (both made from
# TRACKER_PUBLIC_HOST by the app settings) accept it. Delete the Codespace after the UAT: that
# deletes the stack and all its data.
set -euo pipefail

mode=${1:-}
case "$mode" in
setup | resume | reload-proxy) ;;
*)
    printf 'usage: %s setup|resume|reload-proxy\n' "$0" >&2
    exit 2
    ;;
esac

: "${CODESPACE_NAME:?this script runs inside a GitHub Codespace (CODESPACE_NAME is not set)}"
: "${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:?this script runs inside a GitHub Codespace (no port forwarding domain)}"
: "${HOME:?HOME is not set}"

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
home_dir="$HOME/uat-stack"
# Secrets, keys, the backup folder and the Caddyfile copy never go into the repository.
case "$home_dir/" in
"$root"/*)
    printf 'the working folder %s is inside the repository %s; refusing to start\n' "$home_dir" "$root" >&2
    exit 2
    ;;
*) ;;
esac
cd "$root"

export TRACKER_RELEASE=uat
export TRACKER_PUBLIC_HOST="${CODESPACE_NAME}-8443.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}"
export TRACKER_SECRETS_DIR="$home_dir/secrets"
export TRACKER_BACKUP_DIR="$home_dir/backup-store"
export TRACKER_CI_CADDYFILE="$home_dir/Caddyfile.ci"
keys="$home_dir/keys"
ready="$home_dir/ready"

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

restart_count() {
    local id
    id=$(compose ps -q "$1" 2>/dev/null || true)
    if [ -z "$id" ]; then
        printf '0
'
        return 0
    fi
    docker inspect --format '{{.RestartCount}}' "$id"
}

wait_until_healthy() {
    local deadline=$((SECONDS + 600)) service all
    while true; do
        all=yes
        for service in db app imgworker proxy maintenance backup; do
            if [ "$(service_health "$service")" != "healthy" ]; then
                all=no
            fi
        done
        if [ "$all" = yes ]; then
            return 0
        fi
        # A service in a restart loop never gets healthy: stop at once and show why, instead of
        # waiting out the deadline (the proxy's exit 1 on the first UAT Caddyfile hid this way).
        for service in db app imgworker proxy maintenance backup; do
            if [ "$(restart_count "$service")" -ge 3 ]; then
                printf '%s keeps restarting; its last log lines:
' "$service" >&2
                compose logs --no-color --tail 20 "$service" >&2 || true
                compose ps -a >&2 || true
                return 1
            fi
        done
        if [ "$SECONDS" -ge "$deadline" ]; then
            printf 'the stack is not healthy after 600 s\n' >&2
            compose ps -a >&2 || true
            return 1
        fi
        sleep 5
    done
}

# The UAT copy of the Caddyfile (VD-11, VD-13): the CI copy plus four changes for GitHub's forwarder.
# It is made inside the app image, so that the Codespace needs no Python of its own, and written
# outside the repository. The whole repository is mounted read-only at /repo, so the script finds
# its own layout (<repo>/.github/scripts) and its guard against writing into src/ works as in CI.
make_caddyfile() {
    docker run --rm --user "$(id -u):$(id -g)" --entrypoint python \
        --volume "$root:/repo:ro" --volume "$home_dir:/out" "tracker-app:$TRACKER_RELEASE" \
        /repo/.github/scripts/make_ci_caddyfile.py --uat /repo/src/deploy/Caddyfile /out/Caddyfile.ci
}

check_forwarder_form() {
    # What GitHub's forwarder really sends (VD-13, seen in the app log of a Codespace): TLS to
    # localhost:8443, with the SNI "localhost" or none, and "Host: localhost:8443". The browser's
    # Origin stays https://<public name>. The UAT copy of the Caddyfile turns that Host into the
    # public name for the app, so the login page must answer 200 and a form post must not be
    # refused (403). A failure here is the 400, 403 or 502 that the browser would show.
    local work code token
    work=$(mktemp -d)
    code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
        --header "Host: localhost:8443" --cookie-jar "$work/jar" "https://localhost:8443/login" || true)
    if [ "$code" != 200 ]; then
        printf 'https://localhost:8443/login with Host localhost:8443 answered %s, not 200: the forwarded page would fail\n' \
            "$code" >&2
        rm -rf "$work"
        return 1
    fi
    code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
        --header "Host: localhost:8443" "https://127.0.0.1:8443/login" || true)
    if [ "$code" != 200 ]; then
        printf 'https://127.0.0.1:8443/login (no SNI) with Host localhost:8443 answered %s, not 200\n' "$code" >&2
        rm -rf "$work"
        return 1
    fi
    token=$(curl --silent --insecure --header "Host: localhost:8443" --cookie "$work/jar" \
        --cookie-jar "$work/jar" "https://localhost:8443/login" \
        | sed -n 's/.*name="csrf-token" content="\([^"]*\)".*/\1/p' | head -n 1)
    if [ -z "$token" ]; then
        printf 'the login page through localhost:8443 carries no CSRF token\n' >&2
        rm -rf "$work"
        return 1
    fi
    # The forwarder rewrites the browser's Origin to https://localhost:8443 (VD-14); the UAT proxy
    # maps exactly that origin back, so the login post must be answered, not refused.
    code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
        --header "Host: localhost:8443" --header "Origin: https://localhost:8443" \
        --header "Referer: https://localhost:8443/login" \
        --cookie "$work/jar" --cookie-jar "$work/jar" \
        --data-urlencode "login_name=uat-host-check" --data-urlencode "password=$(openssl rand -hex 16)" \
        --data-urlencode "csrfmiddlewaretoken=$token" "https://localhost:8443/login" || true)
    if [ "$code" = 403 ] || [ "$code" = 400 ]; then
        printf 'a form post through localhost:8443 with the forwarder'"'"'s Origin was refused (%s)\n' "$code" >&2
        rm -rf "$work"
        return 1
    fi
    local accepted=$code
    # Any other Origin passes the proxy unchanged, so a cross-site post must still be refused.
    code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
        --header "Host: localhost:8443" --header "Origin: https://uat-check.invalid" \
        --cookie "$work/jar" --cookie-jar "$work/jar" \
        --data-urlencode "login_name=uat-host-check" --data-urlencode "password=$(openssl rand -hex 16)" \
        --data-urlencode "csrfmiddlewaretoken=$token" "https://localhost:8443/login" || true)
    rm -rf "$work"
    if [ "$code" != 403 ]; then
        printf 'a form post with a foreign Origin answered %s, not 403: the CSRF origin check is not working\n' \
            "$code" >&2
        return 1
    fi
    printf 'forwarder check: Host localhost:8443 reaches the app as %s (login page 200, form post %s, foreign Origin 403)\n' \
        "$TRACKER_PUBLIC_HOST" "$accepted"
}

# Checks that the public name is accepted with the public name as the Host, as the app sees every
# request after the UAT proxy (VD-13), and that a form post from https://<name> is not refused.
check_host_name() {
    local work code token
    work=$(mktemp -d)
    # The certificate is Caddy's internal one and is not what the browser sees, so it is not checked.
    code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
        --resolve "$TRACKER_PUBLIC_HOST:8443:127.0.0.1" --header "Host: $TRACKER_PUBLIC_HOST" \
        --cookie-jar "$work/jar" "https://$TRACKER_PUBLIC_HOST:8443/login" || true)
    if [ "$code" != 200 ]; then
        printf 'the login page of %s answered %s, not 200: ALLOWED_HOSTS or the proxy do not accept the name\n' \
            "$TRACKER_PUBLIC_HOST" "$code" >&2
        rm -rf "$work"
        return 1
    fi
    token=$(curl --silent --insecure --resolve "$TRACKER_PUBLIC_HOST:8443:127.0.0.1" \
        --header "Host: $TRACKER_PUBLIC_HOST" --cookie "$work/jar" --cookie-jar "$work/jar" \
        "https://$TRACKER_PUBLIC_HOST:8443/login" | sed -n 's/.*name="csrf-token" content="\([^"]*\)".*/\1/p' | head -n 1)
    if [ -z "$token" ]; then
        printf 'the login page carries no CSRF token\n' >&2
        rm -rf "$work"
        return 1
    fi
    # A login with an account that does not exist and a random password: it must be answered as a
    # failed login (200), never as a refused form (403 from the CSRF origin check).
    code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
        --resolve "$TRACKER_PUBLIC_HOST:8443:127.0.0.1" --header "Host: $TRACKER_PUBLIC_HOST" \
        --header "Origin: https://$TRACKER_PUBLIC_HOST" --cookie "$work/jar" --cookie-jar "$work/jar" \
        --data-urlencode "login_name=uat-host-check" --data-urlencode "password=$(openssl rand -hex 16)" \
        --data-urlencode "csrfmiddlewaretoken=$token" "https://$TRACKER_PUBLIC_HOST:8443/login" || true)
    rm -rf "$work"
    if [ "$code" = 403 ]; then
        printf 'a form post from https://%s was refused (403): CSRF_TRUSTED_ORIGINS does not accept it\n' \
            "$TRACKER_PUBLIC_HOST" >&2
        return 1
    fi
    printf 'host name check: %s is accepted (login page 200, form post %s)\n' "$TRACKER_PUBLIC_HOST" "$code"
    check_forwarder_form
}

# Checks that GitHub's forwarding proxy reaches the HTTPS backend. A private port needs the
# Codespace's own token; a 502 or 503 means that the proxy could not talk to the backend.
check_forwarding() {
    local code
    if [ -z "${GITHUB_TOKEN:-}" ]; then
        printf 'forwarding check skipped: no GITHUB_TOKEN in this Codespace\n'
        return 0
    fi
    code=$(curl --silent --output /dev/null --write-out '%{http_code}' --max-time 30 \
        --header "X-Github-Token: $GITHUB_TOKEN" "https://$TRACKER_PUBLIC_HOST/login" || true)
    case "$code" in
    200) printf 'forwarding check: GitHub'"'"'s proxy reaches the stack (login page 200)\n' ;;
    502 | 503 | 504 | 000)
        printf 'forwarding check FAILED (%s): the proxy of GitHub cannot reach port 8443 over HTTPS.\n' "$code" >&2
        printf 'Check the Ports tab: port 8443 must be forwarded with protocol HTTPS and stay private.\n' >&2
        return 1
        ;;
    *) printf 'forwarding check: answered %s (not decisive; open the address in the browser)\n' "$code" ;;
    esac
}

banner() {
    printf '\n==============================================================\n'
    printf '%s\n' "$@"
    printf '==============================================================\n'
}

if [ "$mode" = resume ]; then
    if [ ! -f "$ready" ]; then
        printf 'the stack was never set up in this Codespace; run: bash .github/scripts/uat_stack.sh setup\n'
        exit 0
    fi
    compose up --detach
    wait_until_healthy
    banner "The UAT stack is running again." "Open: https://$TRACKER_PUBLIC_HOST/" \
        "The creation log may hide the address. Use the Ports tab, or run in a terminal:" \
        "  echo \"https://\${CODESPACE_NAME}-8443.\${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}/\""
    exit 0
fi

if [ "$mode" = reload-proxy ]; then
    if [ ! -f "$ready" ]; then
        printf 'the stack was never set up in this Codespace; run: bash .github/scripts/uat_stack.sh setup\n' >&2
        exit 1
    fi
    printf '\n== reload-proxy: the UAT copy of the Caddyfile, then the proxy alone\n'
    make_caddyfile
    compose up --detach --force-recreate --no-deps proxy
    wait_until_healthy
    check_host_name
    check_forwarding
    banner "The proxy was restarted with the UAT Caddyfile. The accounts and data are unchanged." \
        "Open: https://$TRACKER_PUBLIC_HOST/" \
        "The creation log may hide the address. Use the Ports tab, or run in a terminal:" \
        "  echo \"https://\${CODESPACE_NAME}-8443.\${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}/\""
    exit 0
fi

mkdir -p "$home_dir" "$keys" "$TRACKER_BACKUP_DIR"
chmod 0700 "$home_dir" "$keys"

free_gb=$(df -BG --output=avail / | tail -n 1 | tr -dc '0-9')
if [ "${free_gb:-0}" -lt 14 ]; then
    printf 'warning: only %s GB are free; an upload needs more than 10 GB free on the attachment volume (DC-017)\n' \
        "${free_gb:-0}" >&2
fi

# 1. The three images, built as the CI images job builds them.
printf '\n== UAT setup step 1 of 6: build the three images\n'
docker build --platform linux/amd64 --target app -f Dockerfile -t "tracker-app:$TRACKER_RELEASE" src
docker build --platform linux/amd64 --target imgworker -f Dockerfile -t "tracker-imgworker:$TRACKER_RELEASE" src
docker build --platform linux/amd64 --target backup -f Dockerfile -t "tracker-backup:$TRACKER_RELEASE" src

# 2. Throw-away secrets and the backup job's keys, in the home folder.
printf '\n== UAT setup step 2 of 6: throw-away secrets\n'
if [ ! -s "$keys/recipient.txt" ]; then
    docker run --rm --user "$(id -u):$(id -g)" --volume "$keys:/keys" --entrypoint age-keygen \
        "tracker-backup:$TRACKER_RELEASE" -o /keys/identity.txt
    grep '^# public key: ' "$keys/identity.txt" | cut -d' ' -f4 >"$keys/recipient.txt"
    docker run --rm --user "$(id -u):$(id -g)" --volume "$keys:/keys" --entrypoint minisign \
        "tracker-backup:$TRACKER_RELEASE" -G -W -p /keys/backup.pub -s /keys/backup.key
fi
sudo bash src/deploy/make_secrets.sh "$TRACKER_SECRETS_DIR" \
    --age-recipient "$keys/recipient.txt" --signing-key "$keys/backup.key"

printf '\n== UAT setup step 3 of 6: the UAT copy of the Caddyfile\n'
# 3. The UAT copy of the Caddyfile (internal issuer plus the three changes of VD-11).
make_caddyfile

# 4. Start the stack and wait for it. compose.yaml sets pull_policy: never (TC-185), so the two
# upstream images are pulled first, by the exact digest references compose.yaml names, as the CI
# stack job does. Reading them from compose.yaml keeps the two from drifting apart.
printf '\n== UAT setup step 4 of 6: pull the upstream images and start the stack\n'
grep -E '^[[:space:]]+image:[[:space:]]+[^ ]+@sha256:[0-9a-f]{64}[[:space:]]*$' "$root/compose.yaml" \
    | sed -E 's/^[[:space:]]+image:[[:space:]]+//' | sort -u | while read -r upstream; do
    docker pull "$upstream"
done
compose up --detach
wait_until_healthy

# 5. Checks before the hand-over.
printf '\n== UAT setup step 5 of 6: host name and forwarding checks\n'
check_host_name
check_forwarding

printf '\n== UAT setup step 6 of 6: the first Admin\n'
# 6. The first Admin. The temporary password is printed once, here, and is kept nowhere.
created=no
if output=$(compose exec -T app python manage.py create_first_admin \
    --login-name admin.sample --display-name "Admin Sample" 2>&1); then
    created=yes
elif ! grep -q 'already exists' <<<"$output"; then
    printf 'the first Admin could not be created: %s\n' "$output" >&2
    exit 1
fi
: >"$ready"

if [ "$created" = yes ]; then
    banner "THE UAT STACK IS READY." \
        "" \
        "Open this address in your browser (private to your GitHub account):" \
        "  https://$TRACKER_PUBLIC_HOST/" \
        "The creation log may hide the address. Use the Ports tab, or run in a terminal:" \
        "  echo \"https://\${CODESPACE_NAME}-8443.\${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}/\"" \
        "" \
        "First login (shown ONCE, copy it now; it is stored nowhere):" \
        "$output" \
        "" \
        "When the UAT is done, DELETE this Codespace (github.com/codespaces):" \
        "that removes the stack and all its data."
else
    banner "THE UAT STACK IS READY (the first Admin existed already; no password is shown again)." \
        "Open: https://$TRACKER_PUBLIC_HOST/" \
        "The creation log may hide the address. Use the Ports tab, or run in a terminal:" \
        "  echo \"https://\${CODESPACE_NAME}-8443.\${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}/\"" \
        "When the UAT is done, DELETE this Codespace: that removes the stack and all its data."
fi
