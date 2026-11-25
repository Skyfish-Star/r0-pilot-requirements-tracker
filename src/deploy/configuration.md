# Configuration document and DSM checklist (NFR-011, SEC-097, SEC-098)

This is the operator's document for the compose project of the pilot requirements tracker. It
describes what the files in this repository do on the NAS and what the operator must do by hand.
The design behind it is in `work/WI-0001/02-architecture` (ADR-005 to ADR-015). Nothing here is run
by the build pipeline: deployment is done by the operator, from their own terminal (SC-015, UD-07).

## 1. What is where

| File | Purpose |
| --- | --- |
| `compose.yaml` | The one compose file: eight services, two networks, eight named volumes, eleven secrets |
| `Dockerfile` | One multi-stage file; targets `app`, `imgworker` and `backup` |
| `src/deploy/Caddyfile` | The proxy (TLS, redirect, limits, headers, masked access log) |
| `src/deploy/db/my.cnf`, `db/init/10-accounts.sh` | Server settings; the three schemas and five accounts |
| `src/deploy/volinit.sh` | Owner, group and mode of the volumes at every `up` |
| `src/deploy/entrypoint.sh` | Start-up check of every secret and every writable volume |
| `src/deploy/make_secrets.sh` | Creates the secret files with the right owner, group and mode |
| `src/deploy/backup_job.py` | The backup job (`backup run`) |
| `src/deploy/verify_release.py` | Release check before and after `docker load` |
| `src/deploy/restore_verify.py` | Restore tool, run on the trusted workstation |
| `src/deploy/lock/*.txt` | Hashed lock files of the images (`make_lock.py` writes them) |

## 2. Values that differ per host

Set them in the shell or in a `.env` file next to `compose.yaml` that holds no secret:

| Variable | Meaning | Default |
| --- | --- | --- |
| `TRACKER_PUBLIC_HOST` | The one public host name (required; `ALLOWED_HOSTS`, the Caddy site, the CSRF origin) | none |
| `TRACKER_RELEASE` | Image tag | `local` |
| `TRACKER_SECRETS_DIR` | Folder of the secret files | `./secrets` |
| `TRACKER_BACKUP_DIR` | The backup store | `/volume1/RequirementsAppBackup` |
| `TRACKER_EDGE_NET`, `TRACKER_BACKEND_NET` | First address of the two /24 networks | `10.231.10.0`, `10.231.20.0` |
| `TRACKER_PROXY_ADDRESS` | The fixed proxy address on `edge` (trusted for `X-Forwarded-For`) | `10.231.10.10` |
| `TRACKER_BACKUP_QUOTA_BYTES` | The DSM quota of the backup folder | `50000000000` |

The two network defaults are examples. Choose ranges that overlap nothing on the LAN, a VPN or other
Docker networks of the NAS (ADR-014), and keep the proxy address inside the `edge` range.

## 3. Before the first start (phase 6 records the answers)

Run on the NAS and write the output into the deployment record: `docker version`,
`docker compose version`, `uname -r`, `docker info` (look for warnings about missing memory, PID or CPU
limit support), the free space of Volume 1 (at least 70 GB beyond DSM's own use, ADR-009). If a
limit is not enforced, lower the concurrency as ADR-014 says and record the residual risk.

## 4. Secrets (ADR-007, SEC-051, SEC-083)

1. On the workstation make the backup keys: `age-keygen -o identity.txt` (the **identity stays off the NAS**,
   in the password manager or an offline copy) and `minisign -G -W -p backup.pub -s backup.key` (unencrypted
   secret key, because the job signs without a person; the public key and its fingerprint,
   `python3 restore_verify.py fingerprint --public-key backup.pub`, are kept off the NAS).
2. Copy `backup.key` and the one-line public recipient (`age1...`, the "public key" comment of `identity.txt`) to the NAS.
3. As root on the NAS: `bash src/deploy/make_secrets.sh /path/to/secrets --age-recipient recipient.txt --signing-key backup.key`.
   The folder becomes `root:root 0711`, every file `root:<own group> 0440` (groups 10101 to 10111).
   Then delete the copies of `backup.key` and `recipient.txt` from the NAS.
4. The folder is outside Git, outside every volume and **not** in the backup set. It must not be shared
   by SMB or File Station, and not be in a Hyper Backup or snapshot task that other users can read.
5. Keep an offline copy, off the NAS, of the application secrets (above all `app_encryption_key`), the age
   identity and the minisign public key (AD-12). Losing `app_encryption_key` means every MFA must be
   re-enrolled; losing the age identity means the backups cannot be read.
6. Passphrase rule (SEC-098): the age identity and the offline copy are protected by a long passphrase
   or kept in a password manager; the passphrase is never stored on the NAS or next to the backups.

## 5. Images and start (ADR-014)

Build on the workstation: `docker build --platform linux/amd64 --target app -f Dockerfile -t tracker-app:<release> src` and the
same for `imgworker` and `backup`. Pull `mariadb` and `caddy` by the digests written in `compose.yaml`. Then
`docker save` every image, write the release record (`verify_release.py record`), copy the tars and the
record to the NAS and run, in this order:

```
python3 src/deploy/verify_release.py tars   --record release.json --tar-dir <folder>   # before docker load
docker load -i <each tar>
python3 src/deploy/verify_release.py images --record release.json                       # after docker load
python3 src/deploy/verify_release.py compose --file compose.yaml                        # pull_policy never
python3 src/deploy/verify_release.py sbom --sbom sbom.json --static-dir src/static_client/static --record release.json
docker compose up -d
docker compose exec app python manage.py create_first_admin
```

The SBOM check expects the vendored files (HTMX, the drag library, the Bootstrap CSS, the Lucide SVG files,
the mascot SVG files) as components of the SBOM; `syft dir:.` alone does not list minified vendored files,
so the SBOM of a release must be completed with them before the check can pass.

Monthly (SEC-063) and after any advisory for Django, Pillow, Caddy or MariaDB: rebuild from the lock files,
run the scans, load the new images and restart. Before an upgrade run a backup on demand and check it:
`docker compose exec backup python3 /deploy/backup_job.py run --on-demand`. Rollback: start the previous
image; if a migration was applied, run its reverse with the old image and the `migrate` account, or restore the
pre-upgrade backup.

## 6. Router and exposure (SEC-082, ADR-008)

Forward **external 80 to NAS 8080** and **external 443 to NAS 8443**, nothing else. Never forward DSM
(5000, 5001), SSH or the database. Point the DNS name at the router's public address. After publishing,
a failed login from a host outside the LAN must show that host's real address in the audit log; if a
Docker gateway address appears, stop and fix it before go-live (THR-035). An outside port scan must find
only 80 and 443 open.

## 7. DSM checklist (SEC-097, ADR-009, ADR-014)

- [ ] DSM and Container Manager are updated; NTP time sync is on (audit times and TOTP need it).
- [ ] The shared folder `RequirementsAppBackup` is on Volume 1 with a 50 GB quota, Recycle Bin off, no
      SMB or NFS access for other users, no snapshot schedule that keeps deleted files longer than 30 days
      (or the folder is excluded), owner 10003 (set by `volinit`), mode 0750, group `administrators`.
- [ ] The secrets folder is not shared and not in any Hyper Backup or snapshot task others can read.
- [ ] The off-site copy of the backup folder (AD-09) is set up by the user; it is outside this project.
- [ ] No other package on the NAS listens on 8080 or 8443.
- [ ] The router forwards exactly external 80 and 443 (section 6).

## 8. Backup, restore and the restore record (ADR-009, SEC-057, SEC-090, SEC-091)

The backup job runs at 01:30 UTC, and at start when the last success is more than 26 hours old. It writes
the signed set to the store and `backup.json` to the volume `backup_status` (the app shows the warning of
REQ-070 when a run fails or is 26 hours late). Maintenance runs at 03:30 UTC.

Restore of night `D` (label `YYYYMMDD`):

1. `docker compose exec app python manage.py begin_restore`, then `docker compose stop proxy app maintenance`.
2. On the **workstation** (not on the NAS) with the age identity, the minisign public key and its offline
   fingerprint: copy the files of the chain from the store, then
   `python3 restore_verify.py verify --store <folder> --label D --public-key backup.pub --expected-fingerprint <offline value> --record-out record.json`.
   It refuses an unsigned, altered, out-of-sequence or incomplete set before anything is loaded.
3. Load into a scratch MariaDB first (a container of the pinned image with its own empty volume and no
   published port), compare the counts with `counts` in the manifest, then into the live `db`:
   `python3 restore_verify.py restore ... --age-identity identity.txt --db-sink "<command>" --att-sink "<command>"`.
   The sinks are commands that read standard input on the NAS, for example
   `ssh nas "cd <project> && docker compose exec -T db sh -c 'exec mariadb -uroot -p\"$(cat /run/secrets/db_root_password)\"'"`
   and `ssh nas "cd <project> && docker compose run --rm --no-deps -T --entrypoint tar app -x -C /data/attachments"`
   (the attachment sets are unpacked as the app user, so the files get the right owner). No decrypted file
   and no identity is left on the NAS.
4. Normal case: `tracker_audit` and the ledger stay as they are. Disaster case (the database volume is lost):
   restore both schemas and merge the ledger copy by union (`--ledger-sink`).
5. `docker compose run --rm --no-deps app python manage.py post_restore` (add `--skip-replay` after a suspected
   compromise), then `docker compose up -d`.
6. Do the wipe steps of the record (`record.json`), and keep the record with this document: date, source set,
   counts, the fingerprint check, what `post_restore` applied and skipped. A restore with a forged promotion
   row and a forged anonymisation row must be tried once before go-live (they must not be applied).

## 9. Rotation (ADR-007)

At least once a year and on any suspected exposure. Django secret key: `SECRET_KEY_FALLBACKS`. Application
encryption key: make the new key the primary `app_encryption_key`, keep the old one as a second secret named by
`APP_ENCRYPTION_KEY_PREVIOUS_FILE` (the same for `recovery_code_key` with `RECOVERY_CODE_KEY_PREVIOUS_FILE`; the compose
file does not wire these two during normal operation, add them to the `app` service for the rotation),
run `manage.py rotate_totp_keys`, then remove the old key. Database
passwords: `ALTER USER`, replace the secret file, recreate the service. Backup key: add a new age recipient
and keep the old identity until the last backup encrypted to it is 30 days old. Signing key: a new minisign key cannot
extend the chain of the old one (the job stops when the latest manifest does not verify), so move the old store
folder aside, keep it for restores with the old public key, and start the new key with an empty store.
