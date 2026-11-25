#!/bin/bash
# Creates the secret files of the compose project (MOD-015, ADR-007, SEC-051, SEC-083).
#
#   make_secrets.sh SECRETS_DIR [--age-recipient FILE] [--signing-key FILE]
#
# Generates the Django secret key, the TOTP encryption key (a Fernet key), the recovery code key
# and the five database passwords from /dev/urandom (32 random bytes each). It never overwrites a
# file that exists (rotation is a documented procedure, not a re-run). The age PUBLIC recipient and
# the minisign secret key of the backup job are made on the workstation (age-keygen, minisign -G -W)
# and handed over with the two options; the age private identity never goes near the NAS (SEC-056).
#
# Run as root, so that the files get the ownership of ADR-007: the folder is root:root 0711, every
# file is owned by root with its own group id (10101 and up) and mode 0440. Without root the files
# are created and the script says that the ownership was not set. Nothing is printed but the names.
set -euo pipefail

usage() {
    printf 'usage: %s SECRETS_DIR [--age-recipient FILE] [--signing-key FILE]\n' "$0" >&2
    exit 2
}

[ "$#" -ge 1 ] || usage
dir=$1
shift
age_recipient=""
signing_key=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --age-recipient) [ "$#" -ge 2 ] || usage; age_recipient=$2; shift 2 ;;
        --signing-key) [ "$#" -ge 2 ] || usage; signing_key=$2; shift 2 ;;
        *) usage ;;
    esac
done

# name:group id (ADR-007, compose.yaml group_add)
secrets=(
    django_secret_key:10101
    app_encryption_key:10102
    db_app_password:10103
    db_migrate_password:10104
    recovery_code_key:10105
    db_audit_retention_password:10106
    db_maint_password:10107
    db_backup_password:10108
    db_root_password:10109
    backup_age_recipient:10110
    backup_signing_key:10111
)

random_hex() { # 32 random bytes as 64 hex characters
    head -c 32 /dev/urandom | od -An -vtx1 | tr -d ' \n'
}

random_fernet() { # 32 random bytes, URL-safe base64, as a Fernet key
    head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n'
}

umask 077
mkdir -p "$dir"
for entry in "${secrets[@]}"; do
    name=${entry%%:*}
    target="$dir/$name"
    if [ -e "$target" ]; then
        printf 'kept (exists): %s\n' "$name"
        continue
    fi
    case "$name" in
        app_encryption_key) random_fernet >"$target" ;;
        backup_age_recipient)
            if [ -z "$age_recipient" ]; then
                printf 'not created (give --age-recipient): %s\n' "$name"
                continue
            fi
            cp -- "$age_recipient" "$target"
            ;;
        backup_signing_key)
            if [ -z "$signing_key" ]; then
                printf 'not created (give --signing-key): %s\n' "$name"
                continue
            fi
            cp -- "$signing_key" "$target"
            ;;
        *) random_hex >"$target" ;;
    esac
    printf 'created: %s\n' "$name"
done

if [ "$(id -u)" -eq 0 ]; then
    chown root:root "$dir"
    chmod 0711 "$dir"
    for entry in "${secrets[@]}"; do
        name=${entry%%:*}
        gid=${entry##*:}
        if [ -e "$dir/$name" ]; then
            chown "root:$gid" "$dir/$name"
            chmod 0440 "$dir/$name"
        fi
    done
    printf 'ownership set: folder root:root 0711, files root:<group> 0440\n'
else
    printf 'not run as root: owner, group and mode of the files were NOT set (see the configuration document)\n'
fi
