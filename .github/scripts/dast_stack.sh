#!/bin/bash
# DAST of the CI stack: ZAP baseline scans, passive only (phase 5, VD-05).
#
#   dast_stack.sh
#
# Needs, in the environment (the workflow sets them): RUNNER_TEMP, TRACKER_STACK_DIR (the CA root
# and the seed), TRACKER_PUBLIC_HOST (tracker.localhost, VD-08: a name with a dot, so the Java
# TLS client sends SNI; the runner's hosts file and --add-host make it resolve to the runner). Three runs of zap-baseline.py against the proxy, each with
# the spider and the passive rules only (the baseline script sends no attack traffic):
#   dast-unauthenticated  no session
#   dast-reporter         the session of the seeded Reporter dast_user (item list, item pages,
#                         account pages)
#   dast-admin            the session of the seeded Admin dast_admin, which has TOTP (the admin
#                         pages)
# The sessions come from dast_session.py (the real login). A session cookie is passed to ZAP in an
# environment variable that is named, never valued, on the docker command line; it is masked in
# the workflow log and replaced by [session] in every line and report file that is kept.
# The internal CA of the CI stack is trusted by ZAP through a truststore that holds only that CA
# and exists for this run (VD-02); nothing is switched off.
#
# The signed-in runs keep their session (ST-001): the spider must not submit the routes that end
# or change the session it holds (log out, end other sessions, change the password, enrol, and the
# account actions of the Admin), so ZAP gets a global exclusion for them. The signed-in runs use the
# plain spider only. They had the AJAX spider (-j) before, and it was dropped (ST-001): in CI runs
# 46136655750 and 46138961002 the AJAX spider's browser sent more than 430 requests inside one
# minute (the Admin run: 134 and then 295 requests answered 429, SEC-045, against the 300 a minute
# the app allows a session; the order of the request list shows the plain spider's 100 GET requests,
# then about 200 form submissions by the AJAX browser, then the 429 block), no ZAP option slowed it,
# and it submits state-changing forms (priority, status, assignee, move, attachments), which ST-001
# keeps out of a signed-in run. Every hx-post of the pages is a form with a plain action, and the
# one hx-get (the item list filter) is a plain GET form, so the plain spider reaches the same URLs
# through links and GET forms. After each signed-in run dast_session.py --check opens the role's page with the
# same cookie: a session that ended during the run fails this script. dast_requests.py writes the
# requests the proxy saw during each run (method, path, status; no query string, no header) to
# NAME-requests.txt, so the report can say which URLs were fetched.
#
# Throttle (ST-001 follow-up): the app limits a session to 300 requests a minute (SEC-045) and the
# limit is not raised for the scan. In the first signed-in runs the Admin run got 429 on 259 of 369
# requests, so most of its surface was never scanned signed in. Guessed slower ZAP options and a ZAP
# rate limit rule did not work (run 46138961002: 295 of 688), so the AJAX spider is gone, and
# after each signed-in run check_throttle fails this script when more than max_throttled_percent
# of the requests the proxy saw were answered 429. A scan that was throttled
# cannot pass silently.
# Reports go to $RUNNER_TEMP/dast. ZAP exit codes: 0 pass, 1 a FAIL rule, 2 only WARN rules,
# 3 any other failure. A WARN is printed as a workflow warning and triaged in the validation
# report; a FAIL or a ZAP error fails this script (after all three runs are done).
set -euo pipefail

: "${RUNNER_TEMP:?set RUNNER_TEMP}"
: "${TRACKER_STACK_DIR:?set TRACKER_STACK_DIR}"
: "${TRACKER_PUBLIC_HOST:?set TRACKER_PUBLIC_HOST}"

# The image is pinned by the digest of the tag "stable" (a multi-architecture index), read from the
# GitHub container registry on 2026-11-26. Change it by a reviewed commit only.
zap_image=ghcr.io/zaproxy/zaproxy@sha256:9624669db72f54d86c4b46a7064518bd9bf79d8c61a4c31befa9923489f328af

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
base="https://${TRACKER_PUBLIC_HOST}:8443"
dast="$RUNNER_TEMP/dast"
trust="$RUNNER_TEMP/dast-trust"
mkdir -p "$dast" "$trust"
chmod 0777 "$dast" # the scanner runs as another user and writes its reports here

# The routes a signed-in spider must not request (ST-001): they end the session or change what the
# session belongs to. A Java regular expression on the whole URL, with no space in it.
excluded_routes='.*/(logout|account/(password|mfa/.*|sessions/.*)|manage/users/[0-9]+/(role|disable|enable|reset-password|reset-mfa|unlock|anonymise)).*'
export DAST_EXCLUDES="-config globalexcludeurl.url_list.url(0).description=dast-state-changing -config globalexcludeurl.url_list.url(0).enabled=true -config globalexcludeurl.url_list.url(0).regex=$excluded_routes"

# A signed-in run fails when more than this share of its requests got 429 (SEC-045).
max_throttled_percent=3

# A truststore with the CI root alone, for the JVM of ZAP. Its password is generated and unused by
# the scanner (a trust store can be read without it).
store_pass=$(openssl rand -hex 16)
printf '::add-mask::%s\n' "$store_pass"
rm -f "$trust/ca.p12"
if command -v keytool >/dev/null 2>&1; then
    keytool -importcert -noprompt -alias tracker-ci -file "$TRACKER_STACK_DIR/ca.pem" \
        -keystore "$trust/ca.p12" -storetype PKCS12 -storepass "$store_pass" >/dev/null
else
    docker run --rm --entrypoint keytool -v "$TRACKER_STACK_DIR:/ca:ro" -v "$trust:/trust" \
        "$zap_image" -importcert -noprompt -alias tracker-ci -file /ca/ca.pem \
        -keystore /trust/ca.p12 -storetype PKCS12 -storepass "$store_pass" >/dev/null
fi
chmod 0755 "$trust"
chmod 0644 "$trust/ca.p12"
export JAVA_TOOL_OPTIONS="-Djavax.net.ssl.trustStore=/trust/ca.p12 -Djavax.net.ssl.trustStoreType=PKCS12"

docker pull --quiet "$zap_image" >/dev/null
printf 'ZAP image: %s\n' "$zap_image"

failed=0

# Replace the session value by [session] (nothing when there is no session).
scrub() {
    if [ -n "$1" ]; then sed -u "s/$1/[session]/g"; else cat; fi
}
scrub_file() {
    if [ -n "$2" ]; then sed -i "s/$2/[session]/g" "$1"; fi
}

# The access log of the proxy (JSON lines, query strings and headers already removed by the log
# filters of the Caddyfile). Needs the same environment as the stack steps of the workflow.
proxy_access_log() {
    (cd "$root" && docker compose --file compose.yaml --file .github/stack/compose.ci.yaml \
        exec -T proxy sh -c "$(cat "$root/.github/scripts/proxy_access_log.sh")")
}

# check_throttle NAME: the share of 429 among the requests of a signed-in run (NAME-requests.txt).
# The list holds the rolled and compressed log files too (Caddy rolls the log at 1 MiB into
# access-<time>.log.gz, which the old pattern access.log* did not match, so the start of a run
# could be missing from the list). An empty list fails as well: the run cannot be judged.
check_throttle() {
    local total throttled
    total=$(grep -Ec '^[0-9]{3} ' "$dast/$1-requests.txt" || true)
    throttled=$(grep -Ec '^429 ' "$dast/$1-requests.txt" || true)
    printf 'throttle check %s: %s of %s requests answered 429 (limit %s percent)
'         "$1" "$throttled" "$total" "$max_throttled_percent"
    if [ "$total" -eq 0 ]; then
        printf '::error::%s: the proxy log shows no request of the run
' "$1"
        failed=1
    elif [ $((throttled * 100)) -gt $((total * max_throttled_percent)) ]; then
        printf '::error::%s: %s of %s requests were throttled with 429 (SEC-045); the run did not scan signed in; slow ZAP more
'             "$1" "$throttled" "$total"
        failed=1
    fi
}

# run_zap NAME TARGET [COOKIE]: one baseline run. The cookie, if any, is replaced into every
# request as the Cookie header through the ZAP replacer; it stays in the DAST_COOKIE variable.
# With a cookie the run also has the global exclusions (ST-001).
run_zap() {
    local name=$1 target=$2 cookie=${3:-} code=0 value="" began
    if [ -n "$cookie" ]; then
        value=${cookie#*=}
        printf '::add-mask::%s\n' "$value"
    fi
    export DAST_COOKIE=$cookie
    printf '== %s: %s\n' "$name" "$target"
    began=$(date +%s)
    # The shell inside the container builds the -z option, so the value is in no docker argument.
    set +e
    # The single quotes keep $0, $1 and $DAST_COOKIE for the shell inside the container.
    # shellcheck disable=SC2016
    docker run --rm --network host --add-host "$TRACKER_PUBLIC_HOST:127.0.0.1" --env JAVA_TOOL_OPTIONS --env DAST_COOKIE --env DAST_EXCLUDES \
        --volume "$dast:/zap/wrk:rw" --volume "$trust:/trust:ro" \
        "$zap_image" sh -c '
            if [ -n "$DAST_COOKIE" ]; then
                zap-baseline.py -t "$0" -r "$1.html" -J "$1.json" -m 3 \
                    -z "$DAST_EXCLUDES -config replacer.full_list(0).description=session -config replacer.full_list(0).enabled=true -config replacer.full_list(0).matchtype=REQ_HEADER -config replacer.full_list(0).matchstr=Cookie -config replacer.full_list(0).regex=false -config replacer.full_list(0).replacement=$DAST_COOKIE"
            else
                zap-baseline.py -t "$0" -r "$1.html" -J "$1.json" -m 3
            fi' "$target" "$name" 2>&1 | scrub "$value" | tee "$dast/$name.txt"
    code=${PIPESTATUS[0]}
    set -e
    export DAST_COOKIE=
    for file in "$dast/$name".*; do
        if [ -f "$file" ]; then scrub_file "$file" "$value"; fi
    done
    # What the proxy saw during this run: method, path and status of each request.
    proxy_access_log | python3 "$root/.github/scripts/dast_requests.py" "$began" >"$dast/$name-requests.txt" || true
    tail -n 12 "$dast/$name-requests.txt" || true
    if [ -n "$cookie" ]; then check_throttle "$name"; fi
    case "$code" in
    0) printf 'ZAP %s: pass\n' "$name" ;;
    2) printf '::warning::ZAP %s: WARN rules fired; triage them in the validation report\n' "$name" ;;
    *)
        printf '::error::ZAP %s: exit code %s\n' "$name" "$code"
        failed=1
        ;;
    esac
}

# check_session KEY COOKIE: the session must still open the role's page after the run (ST-001).
check_session() {
    if ! DAST_SESSION=$2 python "$root/.github/scripts/dast_session.py" --check "$1"; then
        printf '::error::the session of %s had ended when its ZAP run was over; the run did not scan signed in to the end\n' "$1"
        failed=1
    fi
}

run_zap dast-unauthenticated "$base/"

cookie=$(python "$root/.github/scripts/dast_session.py" dast_user)
run_zap dast-reporter "$base/items/" "$cookie"
check_session dast_user "$cookie"

cookie=$(python "$root/.github/scripts/dast_session.py" dast_admin)
run_zap dast-admin "$base/manage/users/" "$cookie"
check_session dast_admin "$cookie"
cookie=

ls -l "$dast"
exit "$failed"
