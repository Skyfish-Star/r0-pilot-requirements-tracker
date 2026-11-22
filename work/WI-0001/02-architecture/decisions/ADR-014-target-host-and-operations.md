# ADR-014: Target host, resource budget, health checks, schedules, upgrade and rollback

- Status: accepted. Host facts are the user's statement (AD-07); items marked **assumption** are the architect's and must be confirmed in phase 6.
- Date: 2026-11-22

## Context

Findings PF-003, PF-004, PF-008, PF-009, PF-010, PF-011, PF-012. AD-07: "Model is DS916+ 4 CPU Cores and 8192 MB RAM, DSM version 7.4. Container Manager is 24.0.2".

## Decision

**Target host (AD-07).** Synology DS916+ with 4 cores and 8 GB RAM, DSM 7.4, Container Manager 24.0.2 (Docker engine 24.0.2 and a Compose v2 plugin).
- CPU architecture: the DS916+ has an Intel Pentium N3710 (Braswell), which is x86-64, so `linux/amd64` images from the profile fit. The CPU is slow (1.6 GHz base) and has no AVX; the images used (Python, MariaDB, Caddy, Pillow and argon2 wheels) do not need AVX. Slowness is a performance risk (NFR table in `architecture.md`).
- Compose features relied on: `depends_on.condition: service_completed_successfully`, `healthcheck`, `user`, `group_add`, `read_only`, `tmpfs`, `cap_drop`, `security_opt`, `network_mode: none`, `pids_limit`, `mem_limit`, `cpus`, `init`, `platform`, file-based `secrets`, `networks.ipam`. All are in the Compose specification and are supported by Compose v2 on Docker 24. The exact Compose version bundled with Container Manager 24.0.2 is **not verified here**.
- **Not verified in this phase (no access to the NAS or to Synology's support lists):** that DSM 7.4 and Container Manager 24.0.2 are a supported pair on a DS916+; the Linux kernel version (believed to be 4.4.x on this model); and cgroup support for memory and PID limits. The design therefore avoids features that need a newer kernel: Caddy listens on high ports inside the container instead of using the sysctl `net.ipv4.ip_unprivileged_port_start` (needs kernel 4.11 or later), and no user namespace remapping is used. Phase 6 must run `docker version`, `docker compose version`, `uname -r` and `docker info` (look for warnings about missing memory or PID limit support) and record the result before the first start. Also check CPU CFS quota support (needed for `cpus`) and memory-limit enforcement when swap accounting is off (PF-021). **Fallback if any limit is not enforced:** lower the concurrency settings (gunicorn 1 worker x 4 threads, image worker concurrency 1, one Argon2id slot) so the budget holds without the limit, and record the missing enforcement as a residual risk for the user to sign off at deployment.
- Free space on Volume 1 is not known (the user gave the backup folder `/volume1/RequirementsAppBackup` and its 50 GB quota, AD-17, but not the volume's free space); phase 6 records it and requires at least 70 GB free beyond DSM's own use (ADR-009).

**Resource budget** (limits, not reservations; mem_limit, cpus and pids_limit service keys). DSM and other packages keep the rest of the 8 GiB.

| Service | Memory | CPUs | PIDs | Notes |
| --- | --- | --- | --- | --- |
| db (MariaDB) | 1 GiB | 2.0 | 256 | `innodb_buffer_pool_size` 384M, `max_connections` 60, `innodb_flush_log_at_trx_commit` 1 |
| app | 1 GiB | 2.0 | 128 | gunicorn gthread, 2 workers x 4 threads, `timeout` 60 s, `graceful_timeout` 30 s, `max_requests` 1000 with jitter; limit of 2 concurrent Argon2id verifications **shared across both gunicorn processes** by two `flock` slot files on the tmpfs `/tmp` (2 x 64 MiB, ADR-002); a login that finds both slots busy gets 429 at once and never waits in a thread (TM-022, PF-024) |
| imgworker | 1280 MiB | 1.0 | 64 | at most 2 concurrent decodes, `RLIMIT_AS` 448 MiB each (about 900 MiB at worst) plus about 100 MiB for the parent and a 16 MiB tmpfs; fits the limit (PF-017, ADR-015); OOM test with two worst-case images in phase 5, with concurrency 1 as the fallback |
| volinit (one-shot) | 16 MiB | 0.25 | 16 | runs once before the others to set volume ownership (ADR-011); the only service with `cap_add` (CHOWN, FOWNER); no network |
| proxy (Caddy) | 256 MiB | 1.0 | 128 | `request_buffers` on the upload route so a slow upload does not pin a gunicorn thread (the proxy receives the whole body, up to 10.5 MB, before it contacts the app) |
| backup | 512 MiB | 1.0 | 64 | streams, no large staging |
| maintenance | 256 MiB | 0.5 | 64 | |
| migrate (one-shot) | 384 MiB | 1.0 | 64 | runs only at `up` |
| Sum of limits | about 4.7 GiB | | | steady state about 4.3 GiB without migrate; leaves about 3.3 GiB for DSM |

**Health checks and reboot behaviour (PF-009).**
- `db`: the image's `healthcheck.sh --connect --innodb_initialized`, every 10 s. `stop_grace_period: 60s` so a NAS shutdown lets InnoDB finish.
- `app`: `python -c` GET of `http://127.0.0.1:8000/healthz` every 15 s. `/healthz` is handled by the outermost WSGI middleware before Django host validation, the SSL redirect and the post-restore gate, so it answers 200 whenever the process is up (it returns only "ok"; the proxy does not route it).
- `proxy`: `wget --spider http://127.0.0.1:8080/_proxy_health`, a constant 204 route served by Caddy itself.
- `imgworker`: a test of the socket with a one-byte ping. `backup` and `maintenance`: process check (`pgrep supercronic`).
- Restart policy `unless-stopped` for all long-running services; `migrate` has `restart: "no"`. After a NAS reboot Docker does not enforce `depends_on`, so the app retries its database connection with backoff for 120 s at start; `migrate` is not re-run on a plain restart (the schema has not changed). `backup` runs a catch-up backup at start if the last success is older than 26 hours (supports NFR-005 when the NAS was off at the scheduled time). `backup` and `maintenance` entrypoints wait for `db` readiness with the same retry loop as the app (120 s) before doing anything, and a catch-up never leaves a usable partial set: a night counts only when its signed manifest exists (ADR-009; PF-022). Phase 6 includes a reboot test: restart the NAS or the stack, and check that every service becomes healthy, the app serves, the catch-up backup completes, and no partial set is accepted. `init: true` on every service.

**Schedules and time zone (PF-012).** All containers set `TZ=UTC`. Backup runs at 01:30 UTC and maintenance at 03:30 UTC, fixed in UTC so daylight saving changes never skip or repeat them. NAS time sync (NTP) is on (checklist).

**Networks (PF-011).** Explicit subnets, no overlap with the LAN, VPN or other Docker networks on the NAS: `edge` and `backend` in compose with `ipam` subnets and `proxy` with a fixed `ipv4_address` (the address ADR-013 trusts). The values are chosen in phase 6 from the user's actual LAN ranges (example only: 10.231.10.0/24 and 10.231.20.0/24). The image worker has no network (ADR-015).

**Django deploy settings behind the proxy (PF-010)** are in ADR-001.

**Build, transfer, upgrade and rollback (PF-008).**
- Build location (confirmed by the user, AD-16): the user's workstation, where the pipeline runs `docker build --platform linux/amd64`. There is no registry. Images reach the NAS with `docker save` and `docker load` (copied by `scp` into a folder only the deploying user can write).
- **What is recorded and checked (TM-024, PF-020, SEC-096).** A locally built image has no registry digest, and save and load keep only the image ID. At build the release record holds, per image, the image ID (`docker image inspect --format '{{.Id}}'`) and the sha256 of the tar file. On the NAS the deployment check compares the sha256 of the tar **before** `docker load` and the image IDs **after** it, and fails on any difference.
- **Upstream images (`mariadb`, `caddy`, base images).** They are pulled on the workstation by digest (`name@sha256:...`), scanned there, written into the same tar and loaded on the NAS; the NAS never pulls. Every service in compose sets `pull_policy: never`, so a missing image stops the start instead of pulling an unscanned one. Their image IDs are in the release record too.
- Monthly rebuild: the user, once a month and after any security advisory for Django, Pillow, Caddy or MariaDB, rebuilds from the lockfile, runs the scans, loads the new images and restarts. If nobody does it, SEC-063 is not kept; this is a process the architect cannot enforce (residual risk).
- Upgrade steps: (1) run the backup job on demand and check it succeeded; (2) load the new images; (3) `docker compose up -d` (the `migrate` service runs forward migrations first; if it fails the app does not start because of `service_completed_successfully`); (4) check the health and the deployment verification list.
- Rollback: re-tag and start the previous image; if a migration was applied, either run the reverse migration with the old image and the `migrate` account (the profile requires reversible migrations), or restore the pre-upgrade backup (ADR-009 restore). MariaDB: the image tag stays on the 11.4 LTS line, with minor updates through the monthly rebuild; a major upgrade is a dump and restore into a new `dbdata`, done only after an on-demand backup.

## Options rejected

- Relying on the sysctl for low ports: not available on the believed kernel.
- A private registry on the NAS: another service to patch and secure for one host.
- Automatic image updates (Watchtower): replaces images without a backup or review.
- Local-time schedules: daylight saving gaps (PF-012).

## Consequences

- The budget assumes at most 20 concurrent sessions (NFR-003). Phase 5 must run a load test on this hardware, because the CPU is slow and the NFR-001 and NFR-002 targets are at risk (see the NFR table in `architecture.md`).
- Several facts here are unverified until phase 6 (kernel, cgroup support, Compose version, free space of Volume 1; the build location is confirmed, AD-16).
