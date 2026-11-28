#!/bin/bash
# volinit (MOD-015, ADR-011, PF-016): sets owner, group and mode of every named volume, once per
# "docker compose up", and creates the directories the services expect. The container runs as
# root with the capabilities CHOWN and FOWNER only, has no network and a read-only root file
# system, and exits when done; the other services start after it (service_completed_successfully).
#
# Without DAC_OVERRIDE, root cannot enter or write into a directory owned by someone else. The one
# directory that needs a child is therefore opened for a moment (mode 0777, inside a volume that
# no other container has mounted yet) and gets its final owner and mode afterwards.
set -euo pipefail

VOL=/vol

fix() { # directory owner group mode
    local dir=$1 owner=$2 group=$3 mode=$4
    if [ ! -d "$dir" ]; then
        printf 'volinit: %s is not mounted\n' "$dir" >&2
        exit 1
    fi
    # chmod by root without CAP_FSETID drops the setgid bit of a directory whose group root is not
    # in (D-03, D-21). The mode is therefore set while the group is root's own, and the group is
    # set afterwards (chown keeps the setgid bit of a directory). Without it, the shard
    # directories the app creates in the attachment volume get the app's group, not 10120, and the
    # backup job cannot read them.
    chown "$owner:0" "$dir"
    chmod "$mode" "$dir"
    chown "$owner:$group" "$dir"
}


# The attachment directory and its staging directory (API-018, MOD-007).
# On a repeated run root cannot even look inside the directory (owner 10001, mode 2770, no
# DAC_OVERRIDE), so the directory is opened first, every time.
chmod 0777 "$VOL/attachments"
if [ ! -d "$VOL/attachments/incoming" ]; then
    mkdir "$VOL/attachments/incoming"
fi
fix "$VOL/attachments/incoming" 10001 10120 2770
fix "$VOL/attachments" 10001 10120 2770

fix "$VOL/dbdata" 999 999 0750
fix "$VOL/ledger" 10001 10121 2750
fix "$VOL/backup_status" 10003 10122 2750
# The setgid bit of 2770 is dropped here: chmod by root without the FSETID capability, in a group
# other than the file's, clears it (D-03). The worker therefore sets the socket's group itself
# (imgworker/sockperm.py); the directory's group and mode 0770 are what volinit guarantees.
fix "$VOL/imgsock" 10002 10123 2770
fix "$VOL/proxy_logs" 10006 10124 2770
# Docker copies the owner and mode of an image directory into a named volume that is still empty
# when the first container mounts it. The Caddy image has /data and /config owned by root, so that
# copy would undo the owner set here. A marker file keeps the two volumes from being empty. It can
# only be made on the first run: afterwards root may not enter the directory, which is fine.
for name in caddy_data caddy_config; do
    : >"$VOL/$name/.volinit" 2>/dev/null || true
done
fix "$VOL/caddy_data" 10006 10006 0700
fix "$VOL/caddy_config" 10006 10006 0700

# The backup store is a bind mount of a DSM shared folder (AD-17). Its group and ACL belong to
# DSM, so only the owner is set here, and a refusal is a warning: the backup service checks that
# it can write there and stops with a message if not.
if [ -d "$VOL/backup_store" ]; then
    chown 10003 "$VOL/backup_store" || printf 'volinit: warning: could not set the owner of the backup store\n' >&2
    chmod 0750 "$VOL/backup_store" || printf 'volinit: warning: could not set the mode of the backup store\n' >&2
fi

printf 'volinit: volumes ready\n'
