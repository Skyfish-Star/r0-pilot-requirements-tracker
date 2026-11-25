#!/bin/sh
# Entrypoint wrapper of every service (MOD-015, SEC-083, ADR-007, ADR-011).
#
# Before the real command starts, it checks that this service can read every secret it expects
# and can write a probe file in every volume it may write to, and it stops with a clear message
# if not. The paths come from two variables of the compose file, one path per line:
#   CHECK_SECRETS   secret files that must be readable and not empty
#   CHECK_WRITABLE  directories in which a probe file must be creatable
# Then it runs the command it was given ("$@"). The script runs under bash, dash and the
# busybox shell of the Caddy image, so it uses only POSIX sh features and holds no pipeline.
set -eu
# pipefail is not POSIX sh; switch it on where the shell has it.
# shellcheck disable=SC3040
(set -o pipefail) 2>/dev/null && set -o pipefail

fail() {
    printf 'entrypoint: %s\n' "$*" >&2
    exit 78
}

check_secret() {
    if [ ! -r "$1" ]; then
        fail "the secret file $1 is missing or this service may not read it (owner, group, group_add)"
    fi
    if [ ! -s "$1" ]; then
        fail "the secret file $1 is empty"
    fi
}

check_writable() {
    probe="$1/.probe.$$"
    if [ ! -d "$1" ]; then
        fail "the volume $1 is not mounted"
    fi
    if ! : >"$probe" 2>/dev/null; then
        fail "the volume $1 is not writable for user $(id -u):$(id -g); has volinit set it up?"
    fi
    rm -f "$probe"
}

while IFS= read -r path; do
    if [ -n "$path" ]; then
        check_secret "$path"
    fi
done <<EOS
${CHECK_SECRETS:-}
EOS

while IFS= read -r path; do
    if [ -n "$path" ]; then
        check_writable "$path"
    fi
done <<EOW
${CHECK_WRITABLE:-}
EOW

if [ "$#" -eq 0 ]; then
    fail "no command was given"
fi
exec "$@"
