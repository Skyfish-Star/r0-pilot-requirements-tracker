# ADR-011: Container packaging, network topology and hardening

- Status: accepted
- Date: 2026-11-22

## Context

SEC-044, SEC-054, SEC-063, SEC-053, NFR-010, NFR-011, profile (Docker, `hadolint`, `trivy`, `linux/amd64`).

## Decision

- **Images**: one project image (`tracker`) used for `app`, `migrate`, `maintenance` and operator commands, plus `backup` (separate small image), and the pinned upstream images `mariadb` and `caddy`. Base images pinned by digest; Python dependencies installed from a hashed lockfile (`pip install --require-hashes`); multi-stage build so compilers and caches are not in the final image; `.dockerignore` excludes `.git`, `work/`, secrets.
- **Per-service table (PF-002, TM-010, SEC-094).** Every service has `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, `read_only: true`, `init: true`, and runs as a non-root user. No `cap_add` is used, with one exception: the one-shot `volinit` service (below) has `CHOWN` and `FOWNER`, no network, a read-only root, and exits when done. No container is privileged; no Docker socket is mounted anywhere. Limits are in ADR-014.

| Service | User | Ports inside the container | Writable paths | Notes |
| --- | --- | --- | --- | --- |
| proxy (Caddy) | 10006 | 8080 and 8443 (high ports, so no `NET_BIND_SERVICE` and no sysctl); host maps 8080:8080 and 8443:8443 | `caddy_data`, `caddy_config`, `proxy_logs` (named volumes owned by 10006), tmpfs `/tmp` | The official image runs as root; here `user:` overrides it. ACME uses `alt_http_port 8080` and `alt_tlsalpn_port 8443`; the Caddyfile redirects HTTP to `https://{host}{uri}` itself so the redirect carries no port |
| app | 10001 | 8000 | tmpfs `/tmp` (64 MiB); `attachments`, `ledger` volumes | no Pillow in the image |
| imgworker | 10002 | none (`network_mode: none`) | tmpfs `/tmp` (16 MiB); `imgsock` volume | ADR-015 |
| volinit (one-shot) | root, `cap_add: [CHOWN, FOWNER]` only | none (`network_mode: none`) | all named volumes, once | Sets the owner, group and mode of every named volume as in the table below, then exits; the other services start after it (`service_completed_successfully`). Needed because Docker creates empty named volumes as root and `cap_drop ALL` removes chown from the other services (PF-016) |
| db (MariaDB) | `user: 999:999` (the image's `mysql` user, verify in phase 6) | 3306 on `backend` only | `dbdata`; tmpfs `/run/mysqld` and `/tmp` | Starting as non-root makes the entrypoint skip `chown` and the privilege drop, so `CHOWN`, `SETUID`, `SETGID` and `DAC_OVERRIDE` are not needed. `dbdata` ownership is set by `volinit` (table below), not by Docker's first-use copy |
| migrate | 10005 | none | tmpfs `/tmp` | same image as app, different user and secret |
| backup | 10003 | none | tmpfs `/tmp` (64 MiB); `backup_status`; backup store | |
| maintenance | 10004 | none | tmpfs `/tmp`; `attachments` (purge by uuid from the queue, path built and checked by maintenance), `proxy_logs` (deletes only rolled log files by name pattern, never the active file; TM-027) | DB access only through the `audit_retention` and `maint` accounts |

- **Networks**:
  - `edge` (bridge): `proxy` and `app`. Not internal, because the proxy accepts internet traffic and the app makes the outbound breached-password lookup (ADR-012). Only these two services have a route to the internet (SEC-086).
  - `backend` (bridge, `internal: true`, no route out): `app`, `db`, `migrate`, `backup`, `maintenance`.
  - `imgworker` has no network. Subnets are fixed in compose (ADR-014).
  - Only `proxy` publishes ports (`8080`, `8443`). `app` (port 8000) and `db` (3306) publish nothing (SEC-044). A process on the NAS host can still reach `app:8000` on the bridge; the app trusts `X-Forwarded-For` only from the proxy's address, so such a caller cannot forge a client address (SEC-067, THR-061).
- **Volumes**: `dbdata` (db), `attachments` (app rw; maintenance rw for purge; backup ro), `ledger` (app rw; backup ro), `backup_status` (backup rw; app ro), `imgsock` (app, imgworker), `caddy_data`, `caddy_config` and `proxy_logs` (proxy; maintenance has `proxy_logs`), backup store bind mount (backup only), secrets (ADR-007). Named volumes survive `down` and recreate (NFR-010).
- **Volume ownership (PF-016).** Set by `volinit` at every `up` (idempotent). Group ids 10120 to 10129 are reserved for volumes (secret groups are 10101 to 10119, ADR-007); services get the groups they need through `group_add`.

| Volume | Owner:group | Mode | Written by | Read by (group_add) |
| --- | --- | --- | --- | --- |
| `dbdata` | 999:999 | 0750 | db | db |
| `attachments` | 10001:10120 | 2770 (setgid) | app (10001), maintenance (10004, group 10120) | backup (10003, group 10120, mounted read-only) |
| `ledger` | 10001:10121 | 2750 | app | backup (group 10121, read-only mount) |
| `backup_status` | 10003:10122 | 2750 | backup | app (group 10122, read-only mount) |
| `imgsock` | 10002:10123 | 2770 (setgid) | imgworker (creates the socket with mode 0660) | app (group 10123 connects) |
| `proxy_logs` | 10006:10124 | 2770 (setgid) | proxy | maintenance (group 10124, deletes rolled files only) |
| `caddy_data`, `caddy_config` | 10006:10006 | 0700 | proxy | proxy |
| `/volume1/RequirementsAppBackup` (bind mount, AD-17) | 10003:administrators | 0750 | backup | the DSM admin account (off-site job, AD-09) |

Each service entrypoint checks at start-up that it can read every secret it needs (ADR-007) and can write a probe file in every volume it may write, and stops with a clear message if not (SEC-083). Docker's `dbdata` first-use ownership is no longer relied on.
- **Start order**: `volinit` completes, `db` healthy, then `migrate` to completion, then `app` healthy, then `proxy`; `docker compose up -d` is the single command (NFR-011). Deployment is run by the user from their own terminal (SC-015, UD-07); no pipeline agent runs it.
- **Supply chain**: `pip-audit`, `trivy image`, `syft` SBOM, `hadolint`, `gitleaks` as in the profile; scheduled rebuild at least monthly to pick up base-image fixes (SEC-063).
- **Time**: NAS time sync (NTP) enabled so audit and TOTP times are right (checklist item).

## Options rejected

- Putting all services on one network: the database would then share a network with the internet-facing proxy and an egress route.
- `internal: true` for `edge`: would block the proxy's published ports on some Docker versions and the HIBP lookup.
- Host networking for the proxy: bypasses the container network isolation.
- Separate app image per job: more images to scan and patch for no gain.
- Egress filtering by hostname for the app (outbound proxy or firewall): not available in Docker Compose without extra components; recorded as residual (THR-046).

## Consequences

- The app-to-database link is not encrypted; the user accepts this as residual risk (AD-04, RR-07).
- The containers share the NAS kernel (believed 4.4.x on this model, ADR-014); a kernel flaw could allow escape despite these settings. Accepted as residual (RR-19).
- A compromised app container can reach the internet and the database account `app` but not the audit schema rights beyond INSERT/SELECT, the host, other volumes (except those mounted) or other networks.
- Read-only root file system requires every writable path to be declared (`/tmp`, attachment volume); phase 3 must test start-up with it.
