#!/bin/bash
# shellcheck shell=bash
# Creates the three schemas and the five application accounts of the database (MOD-015, ADR-005,
# data design "Database accounts", SEC-049, SEC-053, SEC-069, SEC-095). The sixth account, root,
# is created by the image from db_root_password and reachable only through the local socket
# (MARIADB_ROOT_HOST=localhost in the compose file).
#
# The image's entrypoint SOURCES this file on the first start with an empty data directory and
# keeps its own shell options (-e and pipefail); this file does not change them. Every password
# comes from its secret file and may hold only the characters A-Z a-z 0-9 . _ ~ -, at least 24 of
# them, so it can be written into the statement safely (the generated values have 64 hex
# characters). The statements go to the client through its standard input, never through a
# command line, so no password appears in a process list.
#
# Hosts: every account may connect only from the backend network of the compose file, written as
# an address and netmask (DB_ACCOUNT_HOST, for example 10.231.20.0/255.255.255.0).

if ! declare -F docker_process_sql >/dev/null; then
    echo "init: this file must be sourced by the MariaDB image entrypoint" >&2
    exit 1
fi

secret_value() { # name
    local file="/run/secrets/$1" value
    if [ ! -r "$file" ]; then
        echo "init: the secret file $file is not readable" >&2
        return 1
    fi
    value=$(<"$file")
    if [[ ! "$value" =~ ^[A-Za-z0-9._~-]{24,}$ ]]; then
        echo "init: $1 must have at least 24 characters from A-Z a-z 0-9 . _ ~ -" >&2
        return 1
    fi
    printf '%s' "$value"
}

account_host="${DB_ACCOUNT_HOST:-}"
if [[ ! "$account_host" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
    echo "init: DB_ACCOUNT_HOST must be an address and netmask such as 10.231.20.0/255.255.255.0" >&2
    exit 1
fi

pw_app=$(secret_value db_app_password)
pw_migrate=$(secret_value db_migrate_password)
pw_audit=$(secret_value db_audit_retention_password)
pw_maint=$(secret_value db_maint_password)
pw_backup=$(secret_value db_backup_password)

docker_process_sql <<EOSQL
CREATE DATABASE tracker CHARACTER SET utf8mb4;
CREATE DATABASE tracker_audit CHARACTER SET utf8mb4;
CREATE DATABASE tracker_ops CHARACTER SET utf8mb4;

-- app: the web application and the operator commands. No DDL; on tracker_audit only INSERT and
-- SELECT, so the audit log is append-only for the application (SEC-049, SEC-053).
CREATE USER 'app'@'${account_host}' IDENTIFIED BY '${pw_app}' WITH MAX_USER_CONNECTIONS 30;
GRANT SELECT, INSERT, UPDATE, DELETE ON tracker.* TO 'app'@'${account_host}';
GRANT SELECT, INSERT ON tracker_audit.* TO 'app'@'${account_host}';
GRANT SELECT, INSERT, UPDATE, DELETE ON tracker_ops.* TO 'app'@'${account_host}';

-- migrate: the one-shot migrate service, the only account with DDL rights, without GRANT OPTION.
CREATE USER 'migrate'@'${account_host}' IDENTIFIED BY '${pw_migrate}' WITH MAX_USER_CONNECTIONS 2;
GRANT ALL PRIVILEGES ON tracker.* TO 'migrate'@'${account_host}';
GRANT ALL PRIVILEGES ON tracker_audit.* TO 'migrate'@'${account_host}';
GRANT ALL PRIVILEGES ON tracker_ops.* TO 'migrate'@'${account_host}';

-- audit_retention: deletes audit rows older than 365 days; nothing else (SEC-069).
CREATE USER 'audit_retention'@'${account_host}' IDENTIFIED BY '${pw_audit}' WITH MAX_USER_CONNECTIONS 2;
GRANT SELECT, DELETE ON tracker_audit.* TO 'audit_retention'@'${account_host}';

-- maint: prunes the disposable tables; no right on tracker or tracker_audit (SEC-095).
CREATE USER 'maint'@'${account_host}' IDENTIFIED BY '${pw_maint}' WITH MAX_USER_CONNECTIONS 2;
GRANT SELECT, DELETE ON tracker_ops.* TO 'maint'@'${account_host}';

-- backup: reads the two backed-up schemas; cannot read tracker_ops, which is not backed up.
CREATE USER 'backup'@'${account_host}' IDENTIFIED BY '${pw_backup}' WITH MAX_USER_CONNECTIONS 2;
GRANT SELECT, SHOW VIEW, TRIGGER, LOCK TABLES ON tracker.* TO 'backup'@'${account_host}';
GRANT SELECT, SHOW VIEW, TRIGGER, LOCK TABLES ON tracker_audit.* TO 'backup'@'${account_host}';
EOSQL

unset pw_app pw_migrate pw_audit pw_maint pw_backup
