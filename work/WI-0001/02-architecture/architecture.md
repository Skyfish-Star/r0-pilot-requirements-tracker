# Architecture

WI-0001 Pilot requirements tracker. Inputs: `../00-intake/work-item.md`, `../01-requirements/` (requirements, security requirements, `user-decisions.md` UD-01 to UD-12), `../gates/G1.md`, profile `python-mariadb-docker` (Django, MariaDB, Docker Compose on a Synology NAS, linux/amd64), ASVS level 2. Exposure: internet. Data: personal data (confidential), credentials (secret), items and screenshots (internal or confidential). No financial data.

## Context and components

```mermaid
flowchart LR
  subgraph INET["Internet (untrusted)"]
    B["C1 Browser: Reporter, Triager, Admin, or attacker"]
    LE["C18 Let's Encrypt (ACME)"]
    HIBP["C17 Pwned Passwords range API"]
  end
  BLD["C20 Build machine: user workstation, images moved by docker save and load"]
  RT["C2 Home router: forwards 80 to 8080 and 443 to 8443 only"]
  subgraph NAS["C19 Synology DS916+ host: DSM 7.4, Container Manager, shared kernel (one compose project)"]
    OP["C10 Operator: SSH, docker exec, restore"]
    subgraph EDGE["Docker network edge"]
      PX["C3 Caddy proxy container: non-root, high ports, TLS, HSTS, XFF set, masked access log"]
      APP["C4 Django app container: gunicorn, non-root, read-only fs, no Pillow"]
    end
    subgraph BACK["Docker network backend (internal, no route out)"]
      DB[("C6 MariaDB container: schemas tracker, tracker_audit, tracker_ops")]
      MIG["C7 migrate one-shot container"]
      BK["C8 backup container: nightly 01:30 UTC"]
      MT["C9 maintenance container: audit prune, session and file purge, log age"]
    end
    IMG["C5 image worker container: network none, no secrets, socket volume only"]
    VATT[("C11 volume attachments")]
    VLED[("C12 volume ledger: anonymisation record")]
    VST[("C13 volume backup_status")]
    VCADDY[("C16 volume caddy_data: TLS keys, access log")]
    SEC[("C15 secrets folder: root-owned files, mode 0440, one group per secret")]
    STORE[("C14 backup store: own shared folder on the same NAS volume as live data (AD-02), age-encrypted")]
  end
  B -- "HTTPS TLS1.2+" --> RT --> PX
  PX -- "HTTP, edge net" --> APP
  PX <-- "ACME" --> LE
  PX --> VCADDY
  APP -- "SQL, backend net" --> DB
  APP --> VATT
  APP --> VLED
  APP -- "k-anonymity range query" --> HIBP
  APP -- "unix socket on volume imgsock" --> IMG
  BLD -- "docker save, scp, docker load" --> NAS
  VST -- "ro" --> APP
  MIG --> DB
  MT --> DB
  MT --> VATT
  BK --> DB
  BK -- "ro" --> VATT
  BK -- "ro" --> VLED
  BK --> VST
  BK --> STORE
  OP -- "docker exec management commands" --> APP
  OP -- "restore" --> STORE
  SEC -. "mounted per service" .-> APP
  SEC -. "mounted per service" .-> BK
```

Trust boundaries (numbered as in `threat-model.md`): TB1 internet to router and proxy; TB2 proxy to app; TB3 app to database; TB4 app to attachment, ledger and status volumes; TB5 app to external services; TB6 database and volumes to backup job to backup store; TB7 operator to the NAS and containers; TB8 secrets files to services; TB9 app to the audit schema (append-only); TB10 build machine to the NAS (image transfer); TB11 app to the isolated image worker; TB12 containers to the NAS host (DSM, Docker daemon, shared kernel). The operator and build workstation (E5, which also holds the restore keys) sits behind TB7 and TB10. The NAS host (C19) contains TB2 to TB9 and is itself an element of the threat model.

| ID | Component | Runs on | Responsibility | Talks to |
| --- | --- | --- | --- | --- |
| C1 | Browser | User device (external) | Renders pages, runs vendored HTMX and drag script; untrusted client | C2 |
| C2 | Home router | User network | Forwards external 80 and 443 to NAS 8080 and 8443 only (user-owned, out of scope) | C3 |
| C3 | Reverse proxy (Caddy 2) | Container, network `edge`, UID 10006, listens on 8080 and 8443 inside and publishes the same | TLS 1.2+ termination, ACME certificates, HTTP to HTTPS redirect, HSTS, overwrites X-Forwarded-For, body buffering and time limits, access log with masked addresses | C4, C16, C18 |
| C4 | Web app (Django, gunicorn) | Container, networks `edge` and `backend`, UID 10001, read-only root | Pages, authentication, sessions, authorisation, items, attachments, user management, audit writes, backup warning | C3, C5, C6, C11, C12, C13, C17 |
| C5 | Image worker (ADR-015) | Container, UID 10002, `network_mode: none`, no secrets, tmpfs and volume `imgsock` only | Decode, validate and re-encode uploaded images | C4 |
| C6 | MariaDB 11.4 | Container, network `backend` only, volume `dbdata`, UID 999 | Items, users, credentials, attachment metadata, audit log (separate schema), sessions and counters (schema `tracker_ops`) | C4, C7, C8, C9 |
| C7 | migrate job and volinit | One-shot containers; migrate on `backend`; volinit with no network and only CHOWN and FOWNER | migrate runs Django migrations with the `migrate` account; volinit sets volume ownership (ADR-011) | C6 |
| C8 | Backup job | Container, `backend`, supercronic, UID 10003 | Nightly full database dump, incremental attachment sets, age encryption, signing, retention, free-space check, status file (AD-08) | C6, C11, C12, C13, C14 |
| C9 | Maintenance job | Container, `backend`, UID 10004 | Daily audit prune (`audit_retention` account), session and counter cleanup (`maint` account), purge of removed attachment files after 48 h, deletion of proxy log files older than 30 days | C6, C11, C16 |
| C10 | Operator | Person on the NAS (SSH, console) | Deploys (manually), runs `create_first_admin`, `reset_mfa`, `post_restore`, restores | C4, C14 |
| C11 | Volume `attachments` | Docker named volume | Re-encoded images under generated names | C4, C8, C9 |
| C12 | Volume `ledger` | Docker named volume | Append-only anonymisation record (user ID and date) | C4, C8 |
| C13 | Volume `backup_status` | Docker named volume | Last backup time and result, read by app | C8, C4 |
| C14 | Backup store | Bind mount of its own shared folder on the same NAS volume as the live data (AD-02), path `/volume1/RequirementsAppBackup`, 50 GB DSM quota (AD-17), owner UID 10003 mode 0750; the DSM admin account runs the off-site job (AD-09) | Age-encrypted, signed backup files, 30 days | C8, C10 |
| C15 | Secrets folder | NAS file system, outside Git and volumes, root-owned | Docker file secrets (ADR-007) | C4, C6, C7, C8, C9 |
| C16 | Volumes `caddy_data`, `proxy_logs` | Docker named volumes, proxy (and maintenance for logs) | TLS private keys, ACME account, access log | C3, C9 |
| C17 | Pwned Passwords API | External service | Range lookup for breached-password check | C4 |
| C18 | Let's Encrypt | External service | Issues certificates | C3 |
| C19 | Synology DS916+ NAS host (AD-07) | Hardware, DSM 7.4, Container Manager 24.0.2, shared Linux kernel | Runs every container, volumes, secrets and the router-facing ports; trusted but a target (TM-001) | C2, C10, C20 |
| C20 | Build and operator workstation (E5) | User workstation (build location confirmed, AD-16; that it is also the restore and SSH machine is an assumption) | Builds linux/amd64 images, runs scans, moves images to the NAS with `docker save` and `docker load`; holds the NAS SSH key and, for restores, the age identity and minisign public key (SEC-098) | C19 |

## Deployment view

### Target host (AD-07, PF-004)

- Synology DS916+, Intel Pentium N3710 (x86-64, 4 cores, 1.6 GHz base), 8192 MB RAM, DSM 7.4, Container Manager 24.0.2 (Docker 24.0.2, Compose v2). The x86-64 CPU fits the profile's linux/amd64 images, and the Compose features used are all in the Compose specification supported by this Docker version (list in ADR-014). **Not verified in this phase:** that DSM 7.4 with Container Manager 24.0.2 is a supported pair on this model, the kernel version (believed 4.4.x, which is why Caddy uses high ports), and cgroup support for memory and PID limits; free disk space is unknown. These are the first items in the phase 6 deployment verification.
- Resource budget per service, gunicorn settings, MariaDB buffer pool, proxy upload buffering: ADR-014 (sum of limits about 4.7 GiB of the 8 GiB).

### Deployment

- **Host**: the NAS above, running one compose project `tracker`, started with `docker compose up -d` from the user's own terminal (UD-07; no pipeline agent deploys). Image platform linux/amd64. Images are built on the user's workstation (assumption) and moved with `docker save` and `docker load` (ADR-014).
- **Traffic path**: internet to the user's public DNS name to the router, which forwards external 80 to NAS 8080 and external 443 to NAS 8443, to the Caddy container (high ports 8080 and 8443 inside), over network `edge` to `app:8000`. Method chosen in ADR-008 and confirmed by the user (AD-01, decision for UD-04). The user has a public IP and the ISP allows inbound 80 and 443 (AD-10). Open item for deployment (phase 6): the public DNS name is not yet given; deployment is blocked until it is, and no host name is assumed here. Nothing else is forwarded: not DSM (5000/5001), not SSH, not 3306.
- **Backup location (AD-02, AD-08, AD-09, AD-15, AD-17)**: the backup store is the DSM shared folder `RequirementsAppBackup` on Volume 1, path `/volume1/RequirementsAppBackup`, with a DSM shared-folder quota of 50 GB (AD-17), on the same NAS volume as the live Docker volumes (separate from them as a location, not as a disk). One disk or volume failure therefore loses live data and backups together until the user's off-site copy exists (RR-01). Backups are a full database dump every night and incremental attachment sets with a new full set every 30 days (AD-08, AD-15, ADR-009). The store must fit 50 GB at peak (3 full sets, their increments, 30 dumps, margin), which sets the attachment quota to 12 GB (SEC-092); at the NFR-003 volume of 5 GB the store peaks at about 23 GB. The free space of Volume 1 itself is not known: the phase 6 check needs at least 70 GB free for the 50 GB store plus the live data, and lowers the attachment quota if there is less. The user's existing DSM admin account runs the off-site job and can therefore read, change and delete backups (AD-09, RR-17).
- **Ports published on the host**: `8080` and `8443` (proxy only). The app (8000) and database (3306) publish nothing.
- **Networks**: `edge` (proxy, app; outbound allowed for the breached-password lookup and ACME), `backend` (`internal: true`: app, db, migrate, backup, maintenance; no route out); the image worker has no network. Explicit subnets and the proxy's fixed address are set in compose (ADR-014).
- **Volumes**: `dbdata`, `attachments`, `ledger`, `backup_status`, `imgsock`, `caddy_data`, `caddy_config`, `proxy_logs`; bind mounts for the backup store and the secrets folder. Mounts per service are in ADR-011 and ADR-005.
- **Start order and reboot**: volinit completes, db healthy, migrate completes, app healthy, proxy. Backup and maintenance start with the project. Health checks, restart policies and reboot behaviour: ADR-014.
- **Schedules**: backup 01:30 UTC daily (catch-up at start if the last success is over 26 hours old); maintenance 03:30 UTC daily (audit prune, expired sessions, counters, removed-file purge after 48 h, proxy log age); certificate renewal by Caddy. All containers use `TZ=UTC`.
- **Configuration document** (NFR-011) lists: DNS name (open), router rules, subnets that do not overlap the LAN, secret generation and ownership commands (ADR-007), backup store `/volume1/RequirementsAppBackup` (AD-17) and its DSM settings (50 GB quota, Recycle Bin off, snapshots, no SMB share), free space of Volume 1 (phase 6 check), volume ownership and the probe-file check (ADR-011), age public key and minisign key, first-Admin command, deployment verification (versions and kernel, real client address visible, external port scan, each service reads its secrets), restore test, build and upgrade and rollback steps (ADR-014).
- **DSM and operations checklist (SEC-097, SEC-082, SEC-083):** two-step verification for every DSM admin account (TM-001e); DSM auto-update on; no other users in the docker group or with Container Manager rights, and no third-party packages that can use the Docker socket; NTP on; no forwarding of DSM, SSH or database ports; the secrets folder and the backup store not shared; the backup store `/volume1/RequirementsAppBackup` with a 50 GB quota, Recycle Bin off and no snapshot that keeps deleted files beyond 30 days (AD-17, ADR-009); DSM SSH only from the LAN and off when not in use, SSH key and age identity passphrase-protected or in a password manager (SEC-098); advice to the user for the DNS or dynamic-DNS account: MFA and, where supported, a CAA record limited to Let's Encrypt (the takeover risk is accepted by the user, AD-18); disks wiped before disposal (AD-11); **an offline copy, off the NAS, of the application secrets (including `recovery_code_key`), the age private identity and the minisign public key and its fingerprint (AD-12)**; at restore time, decryption only on a trusted machine (SEC-091). Phase 6 checks, in order: versions and kernel, `docker info` limit warnings, free space of Volume 1 (at least 70 GB beyond DSM's use), DNS name (open), volume ownership and probe files, reboot test.

## Key interactions

### Login with optional or required TOTP

```mermaid
sequenceDiagram
  actor U as User browser
  participant P as Proxy
  participant A as App
  participant D as MariaDB
  U->>P: POST /login (login name, password) over TLS
  P->>A: same request, X-Forwarded-For set by proxy
  A->>A: client_address()#59; per-address throttle check (refuse before hashing)
  A->>D: load user by login name (parameterised)
  A->>A: one Argon2id verify (dummy hash if unknown, locked or disabled)
  alt wrong, unknown, locked, disabled or throttled
    A->>D: failure counters#59; audit entry (address, target id if exists)
    A-->>U: identical generic refusal
  else password ok and MFA enrolled
    A->>D: pending-login record (5 min, no privileges)
    A-->>U: TOTP page
    U->>A: POST code or recovery code
    A->>D: verify code, step not reused#59; wrong code counts toward lockout and throttle
    A->>D: new session row, delete pending, audit success
    A-->>U: Set-Cookie __Host-sessionid Secure HttpOnly SameSite=Lax
  else password ok, no MFA (Reporter, Triager)
    A->>D: new session row, audit success
    A-->>U: Set-Cookie, item list
  end
  Note over A: must_change_password then Admin TOTP enrolment are allowed screens only, in that order
```

### Item change: status, priority, rank, edit

```mermaid
sequenceDiagram
  actor U as User browser
  participant A as App
  participant D as MariaDB
  U->>A: POST change (session cookie, CSRF token)
  A->>A: session valid (idle 30 min, absolute 12 h), rate limit, CSRF, policy can(user, action, item)
  A->>A: form allowlist drops unknown fields#59; status machine table
  A->>D: BEGIN#59; lock level rows#59; UPDATE ... WHERE id and version (compare and increment)#59; renumber ranks 1..n
  A->>D: INSERT audit row (same transaction)
  A->>D: COMMIT
  A-->>U: HTMX fragment or page#59; stale version gives reload message
```

### Attachment upload and download

```mermaid
sequenceDiagram
  actor U as User browser
  participant P as Proxy
  participant A as App
  participant W as Image worker (own container, no network)
  participant V as Volume attachments
  participant D as MariaDB
  U->>P: POST /items/id/attachments (multipart, at most 10.5 MB)
  P->>A: forwarded
  A->>A: authorise per attachment rights#59; count under 5#59; upload rate under 30 per hour#59; quota and free space#59; byte cap 10,000,000
  A->>W: bytes over unix socket#59; limits 10 s CPU, 448 MiB, 25 Mpixel, 200 frames#59; reply length, format code and magic number checked by the app
  W-->>A: re-encoded image without metadata, or refusal
  A->>V: write uuid4 name under /data/attachments
  A->>D: attachment row, audit entry, item updated date
  A-->>U: item page with attachment listed
  U->>A: GET /attachments/aid/inline or /download
  A->>D: authenticated#59; row where id and item match, else 404
  A->>V: read file
  A-->>U: allowlisted Content-Type, nosniff, Content-Disposition, no-store
```

### Admin actions: create account, reset password, reset MFA, disable, anonymise

```mermaid
sequenceDiagram
  actor Ad as Admin browser
  participant A as App
  participant D as MariaDB
  participant L as Volume ledger
  Ad->>A: POST create account or reset password
  A->>A: Admin only#59; validate fields#59; CSRF
  A->>A: generate temporary password (secrets, about 95 bits)
  A->>D: store Argon2id hash, expiry 24 h, must_change#59; delete sessions on reset#59; audit
  A-->>Ad: temporary password in the response body once, Cache-Control no-store
  Ad->>A: POST anonymise (disabled account only)
  A->>D: BEGIN#59; placeholder names#59; delete credentials, TOTP, recovery hashes, sessions#59; anonymised=true#59; audit (IDs only)
  A->>D: COMMIT
  A->>L: append user id and date (only after the commit succeeded)
```

### Operator commands: first Admin and last-Admin MFA reset

```mermaid
sequenceDiagram
  actor O as Operator (SSH)
  participant A as App container
  participant D as MariaDB
  O->>A: docker compose exec app manage.py create_first_admin
  A->>D: refuse if an enabled Admin exists
  A->>D: create Admin, generated temporary password hash, expiry 24 h#59; audit (actor operator)
  A-->>O: temporary password printed once on the console
  O->>A: docker compose exec app manage.py reset_mfa LOGIN
  A->>D: delete TOTP and recovery codes, delete sessions#59; audit (actor operator)
```

### Nightly backup

```mermaid
sequenceDiagram
  participant B as Backup job
  participant D as MariaDB
  participant V as attachments and ledger (ro)
  participant S as Backup store
  participant T as backup_status
  B->>S: free-space check (stop and warn below 10 GB)
  B->>D: full mariadb-dump --single-transaction (account backup)
  B->>V: tar only new or changed attachment files (new full set every 30 days, AD-15)#59; copy of ledger
  B->>B: manifest with counts, sha256, sequence number, previous manifest hash#59; minisign signature
  B->>S: age -r public key, write .part then rename
  B->>S: delete dumps older than 30 days and chains superseded by a newer chain that is 30 days old
  B->>T: write backup.json (time, result)#59; failure also to log
```

### Restore

```mermaid
sequenceDiagram
  actor O as Operator
  participant S as Backup store
  participant D as MariaDB
  participant V as attachments and ledger
  participant A as App
  O->>O: stop proxy, app, maintenance
  O->>S: copy dump day D and the attachment chain (base plus increments)#59; on a trusted machine verify signatures and sha256, decrypt with the private identity kept off the NAS
  O->>D: stream plaintext into scratch DB, compare counts with manifest#59; then into live tracker schema#59; drop scratch DB
  O->>V: stream attachments base then increments#59; ledger merged by union, never overwritten
  O->>A: manage.py post_restore (delete sessions, re-apply anonymisations and later security events, clear purge queue, audit)
  O->>A: start app#59; app answers 503 until every ledger entry is applied
```

## Data stores

| Store | Content | Classification | Who can reach it |
| --- | --- | --- | --- |
| MariaDB `tracker` (C6) | Users, Argon2id hashes, encrypted TOTP secrets, recovery-code hashes, items, attachment metadata | Secret (credentials) and confidential (personal data) | App (`app` account, DML), migrate job (DDL), backup job (read), operator (root). Not reachable from the host or internet; plaintext on the NAS disk (AD-11, RR-18) |
| MariaDB `tracker_ops` (C6) | Sessions, login-failure and rate counters, attachment-purge queue; not backed up | Secret (session keys) | App (DML), maintenance (`maint` account, SELECT and DELETE), migrate (DDL) |
| MariaDB `tracker_audit` | Audit log (IDs, codes, addresses of failed logins) | Confidential | App INSERT and SELECT only; maintenance DELETE; backup read; Admin reads through the app |
| Volume `attachments` (C11) | Re-encoded images, generated names | Internal, may contain personal data (treat as confidential) | App rw, maintenance rw, backup ro. Any logged-in user through the app (UD-01) |
| Volume `ledger` (C12) | User ID and date of each anonymisation | Internal (no personal data) | App append, backup ro |
| Volume `backup_status` (C13) | Time and result of last backup | Internal | Backup rw, app ro |
| Backup store (C14) | Age-encrypted full database dumps, attachment base sets and increments, ledger copy, signed manifests; own shared folder on the same NAS volume as the live data (AD-02, AD-08) | Confidential (encrypted at rest) | Backup job write; operator; the user's DSM admin account, which runs the off-site job and can read, change and delete (AD-09, RR-17). Decryption needs the private identity held off the NAS |
| Secrets folder (C15) | Django key, encryption key, DB passwords, age public key, minisign secret key | Secret | Root on the NAS and the mounted services only, through per-secret groups (ADR-007) |
| `caddy_data` and `proxy_logs` (C16) | TLS private key, ACME account; access log with masked client addresses (30 days) | Secret (keys), confidential (addresses) | Proxy; maintenance for log files; operator |
| Live NAS disks | All of the above in plaintext | Secret and confidential | Anyone with the disks; not encrypted at rest, disks wiped before disposal (AD-11, RR-18) |
| Container logs | JSON warnings and errors without bodies, queries, cookies or client addresses | Internal | Operator; `max-size` limited |

## ASVS references marked "verify in design" (UD-08, G1 risk 5)

Checked against ASVS 4.0.3 from the architect's knowledge of the standard; this phase has no access to the standard text, so the approver or phase 3 should confirm the section numbers once.

| Requirement | Reference in requirements | Design finding |
| --- | --- | --- |
| SEC-006, SEC-075 | V2.2.1 (related) | V2.2.1 is anti-automation; enumeration resistance is under V2.2.1/V3.x guidance and V2.1.x; keep V2.2.1 and add V2.2.3 (secure notifications) only if notifications exist (they do not). No change in design |
| SEC-007 | V2.8.1, V2.2.1 | MFA for Admin is V2.2.x/V4.3.1 (admin interfaces use MFA, L2). Use V4.3.1 for SEC-007; V2.8.x covers the OTP properties |
| SEC-011 | V2.5.? | Closest: V2.5.6/V2.5.7 (lost MFA needs identity proofing) and V2.8.x. The operator command and Admin reset are the proofing steps |
| SEC-038 | V12.1.? | No exact ASVS 4.0.3 item for metadata stripping; closest V8.3.4 (sensitive data controls) and V12.3.x. Keep as an A12 requirement |
| SEC-041 | V12.4.2 | Likely a wrong reference: V12.4.2 is antivirus scanning of untrusted files. Access control for files is V4.2.1 and V12.4.1. See Requirement issues |
| SEC-044 | V1.14.? | V1.14.1 (segregation of components of different trust levels) fits |
| SEC-053 | V1.2.? | V1.2.2 (components authenticated and least privilege) fits |
| SEC-055, SEC-057 | V8.3.?, V1.? | No ASVS 4.0.3 item names backup or restore tests; treat as A8 requirements, not ASVS-derived |
| SEC-059, SEC-060 | V8.3.? | Data minimisation and deletion are V8.3.x/V6.x; fine as GDPR-derived |
| SEC-072 | V13.1.? | V12.1.x (file size, decompression) fits; V13.1 is the API area |
| SEC-073 | V3.3.? , V8.2.1 | V8.2.1 (anti-caching headers) fits; logout behaviour is V3.3.1 |
| SEC-074 | V5.1.? | V5.1.2 (framework protects against mass parameter assignment) fits |

## Decisions

| ADR | Subject |
| --- | --- |
| [ADR-001](decisions/ADR-001-framework-features.md) | Framework features, no Django admin, HTMX, headers |
| [ADR-002](decisions/ADR-002-authentication.md) | Argon2id, lockout, TOTP, forced states, operator commands |
| [ADR-003](decisions/ADR-003-session-mechanism.md) | Server-side sessions, timeouts, cookie, CSRF |
| [ADR-004](decisions/ADR-004-authorisation-and-item-integrity.md) | Policy module, status machine, rank, edit conflicts |
| [ADR-005](decisions/ADR-005-storage.md) | MariaDB schemas and accounts, attachment volume, ledger |
| [ADR-006](decisions/ADR-006-attachment-pipeline.md) | Upload validation, re-encoding sandbox, inline versus download |
| [ADR-007](decisions/ADR-007-secrets-handling.md) | File secrets, rotation, backup public key |
| [ADR-008](decisions/ADR-008-exposure-and-publishing.md) | Caddy and router forwarding (UD-04) |
| [ADR-009](decisions/ADR-009-backup-and-restore.md) | Backup job, 30-day retention, restore procedure |
| [ADR-010](decisions/ADR-010-audit-logging-and-anonymisation.md) | Audit log, log retention, anonymisation |
| [ADR-011](decisions/ADR-011-container-and-network-hardening.md) | Images, networks, volumes, container settings |
| [ADR-012](decisions/ADR-012-breached-password-check.md) | Pwned Passwords range API, fail closed |
| [ADR-013](decisions/ADR-013-rate-limiting-and-client-address.md) | Counters and trusted-proxy address |
| [ADR-014](decisions/ADR-014-target-host-and-operations.md) | Target host (AD-07), resource budget, health checks, schedules, upgrade and rollback |
| [ADR-015](decisions/ADR-015-isolated-image-worker.md) | Image decoding in an isolated container |

G1 items left to this phase: NAS publishing method (ADR-008, confirmed AD-01); backup retention (ADR-009, 30 days confirmed AD-02); "verify in design" ASVS references (table above); the 19 round 2 fixes (next section); rotation (ADR-007); download logging, log retention and inline display (ADR-006, ADR-010); breached-password source (ADR-012, confirmed AD-03). User answers of phase 2 are in `user-decisions.md` (AD-01 to AD-06).

## Non-functional requirements against the design (PF-003)

| NFR | Design element | Status |
| --- | --- | --- |
| NFR-001 List in 2 s with 2,000 items | One query with `select_related` and an index on (priority, rank); no per-row queries; compact row template; gzip at the proxy; no pagination (out of scope), so up to 10,000 rows can be returned | **At risk** on a Pentium N3710 with 8 GB shared with DSM. Plan: a load test with 2,000 and 10,000 items in phase 5, before the list view is finished; fallback is a row cap with a "narrow the filter" message, which needs a requirement change |
| NFR-002 500 ms p95 at 20 users | Each request writes the session row and a counter row; `ATOMIC_REQUESTS`; at most 2 concurrent Argon2id verifications shared across processes, and a login that finds both slots busy is refused at once (429) so a login flood cannot occupy the 8 gunicorn threads (PF-024); gunicorn 2 x 4 threads | **At risk**: per-request writes on NAS disk, and the Argon2id time at 64 MiB and 3 passes on the 1.6 GHz CPU is unmeasured (logins per second unknown); the phase 5 load test includes it. Plan: measure in phase 5; counters can move to the session row only; login excluded from the 500 ms measure only if the requirement is read that way |
| NFR-003 Capacity | Limits in ADR-014; attachment quota 12 GB (SEC-092, derived from the 50 GB backup quota, ADR-009), above the NFR-003 5 GB | Within the budget; verified by load test |
| NFR-004 Availability 99 % per month | One host, restart policies, health checks (ADR-014); catch-up of missed work after reboot | **Accepted as unmeasured** (AD-06). Planned maintenance rule is unchanged. Wording in NFR-004 about an external check cannot be met (RI-12) |
| NFR-005 RPO 24 h | Nightly dump, catch-up backup at start, 26-hour warning (REQ-070) | Met if the NAS is up at least once a day |
| NFR-006 RTO 4 h | Restore chain with a base of at most 30 days and the increments since (ADR-009, AD-15) | Estimated well under 4 h at 5 GB; measured in phase 5 |
| NFR-007 Browsers | Server-rendered pages, vendored HTMX, no framework-specific features beyond current browsers | Met by design; scripted test per browser |
| NFR-008 WCAG 2.1 AA | Native HTML controls, keyboard move buttons that work without JavaScript, visible focus | Met by design; checker and manual pass in phase 5 |
| NFR-010 Persistence | Named volumes and bind mounts survive `down` and recreate | Met |
| NFR-011 One compose file and a document | Compose file, migrate service in the start order, configuration document list in "Deployment" | Met; the document is a phase 6 deliverable |
| NFR-012 UTC times | Database stores UTC; templates convert in the browser | Met |
| NFR-013 10 MB upload in 30 s at 10 Mbit/s | Transfer about 8 s, proxy buffering, decode and re-encode up to 10 s in the worker with at most 2 at once | Met on paper; one decode may wait if two others run; measured in phase 5 |

## Architecture-derived requirements (AD-13)

Added in phase 2 at the user's request (AD-13), because the threat model found threats whose nearest phase 1 requirement did not carry the mitigation (TM-004 and related findings). Phase 1 files are not changed. These rows are in `traceability.csv` (type security) and are shown for approval at G2. ASVS references are the architect's best fit and are not verified against the standard text.

| ID | Requirement | ASVS reference | Acceptance criteria |
| --- | --- | --- | --- |
| SEC-082 | Only ports 80 and 443 of the public address are reachable from the internet; DSM web ports, SSH, the database port and the app port are not. | V1.14.1, V14.1 | Given a port scan of the public address from outside the LAN, then only 80 and 443 answer; given a request to 80, then it is redirected to HTTPS or refused; given the DSM ports 5000 and 5001, port 22 and port 3306, then they do not answer. |
| SEC-083 | Secret files are owned by root, readable only by the group of that secret (mode 0440), and not shared over SMB, File Station or any backup task; each service can read exactly its own secrets. | V6.4.1, V14.1.3 | Given the secrets folder, when owners and modes are listed, then no file is world-readable or writable and each file's group is a dedicated group not held by any DSM user; given each service started, then it reads its own secrets, writes a probe file in every volume it may write (ADR-011 table), and stops with a message if a secret is unreadable or a volume is not writable; given a shell in the app container, then `db_root_password` and `backup_signing_key` cannot be read; given the share list of DSM, then the secrets folder is not on it. |
| SEC-084 | A request whose Host header is not the configured public name is refused. | V14.5.? (host header; verify in design), V13.1.? | Given a request with `Host: evil.example` and a valid session, when it is sent to the app through the proxy or directly, then the response is status 400 and nothing changes. |
| SEC-085 | After a restore, before the app serves any request, all sessions are invalid, and the events recorded in the audit log after the backup time that take rights away (disable, role demotion, MFA reset, password reset, recovery-code use) are re-applied only after the operator confirms a printed list of every event and ledger entry newer than the backup. A role promotion or a re-enable is never replayed. A skip-replay mode applies nothing automatically. | V3.3.1, V7.1.3 | Given a backup taken at time T, then an MFA reset, a disable and a recovery-code use after T, when the backup is restored and `post_restore` has run and the operator confirmed, then the old sessions are refused, the disabled account is disabled, the reset account has no TOTP, and the used recovery code is refused. Given a forged audit row promoting an account to Admin and a forged anonymisation row for a real Admin, both dated after T, when `post_restore` runs, then both appear on the printed list, the promotion is never applied, and the anonymisation is applied only if the operator confirms it. Given `--skip-replay`, then nothing from the audit log or the ledger is applied and the app stays at 503 until the operator clears the restore flag. Given `post_restore` has not run, then every route except the health route answers 503. |
| SEC-086 | Only the app and proxy containers have a network route to the internet. | V1.14.1, V14.1 | Given a shell in each of the db, backup, maintenance, migrate and image worker containers, when an outbound connection to a public address is attempted, then it fails; given the app container, then it and the proxy can open outbound connections (the app is not restricted to one host; see RI-18). |
| SEC-087 | Image decoding runs in a container with no network, no secrets, no writable volume except a socket volume, a read-only root file system and all capabilities dropped. | V12.1.1, V14.1 | Given a shell in the image worker container, when it lists mounts and `/run/secrets`, then no secret and no attachment or database volume is present; when it opens any network connection, then it fails; when it writes to the root file system, then it fails. Given a reply from the worker longer than 12,000,000 bytes, an unknown format code, or bytes that do not start with the magic number of the announced format, when the app receives it, then the upload is refused, nothing is stored and the connection is closed; given a worker that has run 50 jobs or one hour, then it exits and is restarted. |
| SEC-088 | At most 2 password hash verifications run at the same time in the whole app container (across all its worker processes); a login attempt that finds both slots busy gets status 429 at once and does not wait. | V2.2.1, V11.1.4 | Given 200 simultaneous login attempts with wrong passwords from different addresses, when they are sent, then the app container stays within its memory limit with no out-of-memory kill, at most 2 verifications run at once across both gunicorn processes, the excess attempts get status 429 within 100 ms, and an already logged-in user's request during the flood is answered. |
| SEC-089 | Checking a recovery code takes a fixed number of hash computations (one per configured key, at most two) whatever the number of stored codes; the recovery-code key is a dedicated secret, so rotating the Django secret key does not invalidate recovery codes. | V2.8.?, V11.1.4 | Given an account with 10 unused recovery codes, when a wrong recovery code is submitted, then at most two hash computations are done for it and the time differs from an account with 1 code by at most 50 ms. Given a rotation of the Django secret key, then an unused recovery code still works; given a rotation of the recovery-code key with the old key kept as fallback, then an unused code still works once and is re-keyed. |
| SEC-090 | Every backup file and manifest is signed with a key held only by the backup service, the manifests form a chain, and a restore refuses a set that is unsigned, altered, out of sequence or has a missing member. | V6.2.? (integrity; verify in design), V1.? (recovery) | Given a backup set, when one byte of a file or of a manifest is changed, a file is replaced by one made with only the public age key, or an increment is removed, then the restore check fails before any data is loaded. |
| SEC-091 | After a restore or a restore test, no decrypted dump, no decrypted attachment archive, no scratch database and no age private identity remains on the NAS. | V8.3.? , V6.4.1 | Given a completed restore test, when the NAS file systems and the database server are searched, then no plaintext dump or archive, no identity file and no scratch database exist, and the restore record lists the wipe steps with their date. |
| SEC-092 | The total size of stored attachments (including removed files not yet purged) is limited to 12 GB (assumption, derived from the 50 GB backup quota with 30-day full sets, AD-15 and AD-17; not below the NFR-003 volume of 5 GB) and uploads are refused when the attachment volume has less than 10 GB free. The backup job uses the 50 GB DSM quota of `/volume1/RequirementsAppBackup`: it does not start and raises the REQ-070 warning when the quota's remaining space is below 3 GB on an incremental night, or below the current attachment total plus 3 GB on a night when a new full set is due. | V12.1.1, V13.1.? | Given attachments totalling 12 GB, when a user uploads another file, then it is refused with a message; given 9 GB free on the volume, then uploads are refused; given 2 GB remaining in the backup quota, when an incremental backup is due, then no backup starts, the Admin screen shows the warning and the log has the failure; given 12 GB of attachments and 14 GB remaining in the quota, when a full set is due, then no backup starts and the warning is shown; given the same with 16 GB remaining, then the backup runs. |
| SEC-093 | An anonymisation ledger line is written only after the database change commits. After a restore a ledger entry is applied only after the operator confirms it from the printed list; the audit log is shown as information only and is not treated as proof, because the app can insert audit rows. | V8.3.?, V7.1.3 | Given a forced commit failure during anonymisation, then no ledger line exists; given a ledger line for an ID with no audit entry, then the app answers 503 until `post_restore` is run, the line is printed with "no audit entry", and the account is not anonymised unless the operator confirms; given a ledger line with a forged matching audit row, then it is still applied only after confirmation; given an anonymised account missing from the ledger after a crash, when the app starts, then the line is added. |
| SEC-098 | The age private identity and the SSH key used for the NAS are protected by a passphrase, a password manager or a hardware key and are not stored in clear on the build machine; the fingerprint of the minisign public key is compared with the offline copy before each restore and the result is recorded; DSM SSH is reachable only from the LAN and is turned off when not in use. | V6.4.1, V2.10.? | Given the operator workstation, when the age identity and the SSH key files are inspected, then each is passphrase-protected or held in a password manager or hardware key; given a restore record, then it holds the fingerprint comparison with its date and result; given the DSM settings, then SSH is off or limited to LAN addresses. |
| SEC-094 | Every service runs as a non-root user with all Linux capabilities dropped, no-new-privileges and a read-only root file system. | V14.1, V1.14.? | Given the running stack, when each container is inspected, then the user is not 0, the dropped capabilities include ALL with none added, the root file system is read-only and no container is privileged or has the Docker socket; the one exception is the one-shot `volinit` service, which has only CHOWN and FOWNER, no network, and is not running after start-up. |
| SEC-095 | The maintenance job has no database rights on the `tracker` schema and holds no application secret. | V1.2.2 | Given the maintenance container, when it tries to read or change a table in `tracker`, then the database refuses; when `/run/secrets` is listed, then `django_secret_key`, `app_encryption_key` and `db_app_password` are absent. Given a queue row holding a path with `..` or a path outside `<aa>/<uuid4>.<ext>`, when the maintenance job runs, then nothing is deleted and the row is reported; given the proxy log volume, then only rolled log files are deleted, never the active file. |
| SEC-096 | At build the image ID and the sha256 of the transfer tar file are recorded; the sha256 is checked before `docker load` and the image IDs after it; upstream images are delivered in the same tar and never pulled on the NAS; vendored JavaScript files appear in the SBOM and the dependency scan. | V14.2.1, V10.3.? | Given a tar file whose sha256 differs from the release record, when the deployment check runs, then it fails before the load; given a loaded image whose ID differs from the record, then it fails; given a compose file, then every service has `pull_policy: never`; given the SBOM, then HTMX and the drag library appear with versions and are checked by the scan. |
| SEC-097 | DSM admin accounts use two-step verification, DSM auto-update is on, and only named administrators have Docker or Container Manager rights. | V1.14.? , V2.8.? | Given the DSM user list, then every administrator account has two-step verification enabled; given the docker group and Container Manager permissions, then only the named administrators are members; given the DSM update settings, then auto-update of important updates is on. |

## Review of the 19 round 2 requirement additions (RC-026 to RC-040, SR-011 to SR-014)

No reviewer re-checked REQ-062 to REQ-071, SEC-076 to SEC-081 and ABU-040, ABU-041. Design review found them implementable, with these points: REQ-062 (ADR-004 transaction and lock), REQ-063 and REQ-064 (ADR-002), REQ-065 and REQ-066 (case-insensitive unique login name, Admin forms only; the system placeholder "Anonymised user N" contains spaces and is not subject to REQ-066 validation), REQ-067, REQ-068 and REQ-069 (operator commands, ADR-002), REQ-070 (backup status file, ADR-009), REQ-071 (ADR-003), SEC-076 and SEC-077 (ADR-003), SEC-078 and SEC-079 (ADR-002, ADR-010), SEC-080 (ADR-003), SEC-081 (ledger volume, ADR-005). Issues found are listed below as RI-04, RI-07 and RI-08.

## Requirement issues

Requirements are not changed here. Each item is for the approver to accept, or to send back to phase 1.

- **RI-01 SEC-023 versus public static files.** "Given an unauthenticated request to any endpoint except login, then it is refused." The login page needs CSS and JavaScript, so static files (`/static/...`) must be served without login; they hold no data. The proxy health route is not exposed. Design: static files are the only other unauthenticated route. Suggest rewording to "except login and static files".
- **RI-02 Reverse proxy out of scope versus SEC-042, SEC-043, SEC-067, SEC-071, SEC-048.** `requirements.md` puts "the reverse proxy itself" out of scope, yet these requirements can only be met by proxy configuration (TLS suites, HSTS, address header, log retention and query-string removal). Design ships the Caddy service and Caddyfile as part of the compose project (ADR-008), so they are in scope as deployment artifacts. Provisioning the router, DNS and NAS stays out of scope.
- **RI-03 SEC-002 "refreshed at least every 6 months" and the five sample entries.** This assumes a local dataset. The design uses the live range API (ADR-012), so refresh is automatic, and the presence of the five sample entries could not be checked in this phase. Phase 3 must test them (and replace any absent). Also the requirement does not say what happens if the list is unreachable; design fails closed.
- **RI-04 SEC-047 "actor is the internal user ID" versus operator commands (SEC-064, SEC-079, REQ-068).** The operator has no user ID inside the container; design records the fixed actor `operator`. The person is not identified. Accept, or require the operator to pass a name.
- **RI-05 SEC-046 "access denied" and unauthenticated requests.** Logging every unauthenticated request would let anyone fill the audit log. Design logs 403s for authenticated users and one entry per throttle episode. Confirm this reading.
- **RI-06 SEC-048 limits client addresses to failed-login audit entries and access logs.** Design also stores the address on throttle-episode entries (needed for SEC-005 forensics). Confirm, or the entry would omit the address.
- **RI-07 SEC-041 cites V12.4.2, and ASVS V12.4.2 asks for antivirus scanning of untrusted files.** No requirement covers antivirus scanning. ADR-006 chooses allowlist plus re-encoding in a resource-limited child process instead of ClamAV. The user does not require antivirus scanning in the app because the NAS already runs antivirus on stored items (AD-05); accepted as residual risk (RR-15). Status: closed by AD-05. The wrong-cite note (V12.4.2 versus V4.2.1/V12.4.1 in the ASVS table) stands.
- **RI-08 Gaps (threat with no covering requirement of its own).** Status after round 1: gap (a) is accepted as residual (AD-04); gaps (b), (c) and (d) are now covered by the architecture-derived requirements SEC-085, SEC-082, SEC-083, SEC-097 and SEC-086 (AD-13, TM-004), and SEC-084 covers the Host header gap of THR-055. Threats still with no requirement: THR-064 (disk theft) and THR-071 (DNS takeover); both are medium and both are accepted by the user as residual risks (AD-11 and AD-18, no requirement added). THR-064 no longer links to SEC-052, which does not carry its mitigation (TM-026). Original text: (a) No requirement for encrypting the app-to-database link inside the Docker network (ASVS V9.2.2 style); the design relies on the `internal` network and does not enable MariaDB TLS (residual risk RR-07). Item (a) is closed: the user accepts it as residual risk (AD-04). (b) No requirement for flushing sessions and reviewing accounts after a restore (THR-042); designed in ADR-009 step 5 and 7. (c) No requirement for NAS and router hardening (DSM exposure, NTP, file shares), only the deployment document in NFR-011 (THR-040, THR-048). (d) No requirement for outbound egress limits from the app container (THR-046). Each threat is linked to the nearest requirement in `threats.csv`, but the approver should decide whether to add requirements for (b), (c) and (d).
- **RI-09 SEC-004 and SEC-005 versus availability of the last Admin (ABU-003).** An attacker who knows the only Admin's login name can keep that account locked (5 failures, 15 minutes) and Admin unlock needs an Admin. The lock expires by itself, and the operator can reset; per-address throttling slows the attacker but not a patient one using many addresses. Accepted as residual (RR-05).
- **RI-10 REQ-044 and SEC-060 versus REQ-066.** See review section; no change needed, noted so tests do not apply REQ-066 to the placeholder.
- **RI-11 SEC-062 "never deleted automatically" versus the 48-hour purge of removed attachment files (ADR-005).** The purge applies only to attachments a user already removed (REQ-034, REQ-053), so it is not automatic deletion of live data. Confirm the reading.
- **RI-12 NFR-004 uptime check.** NFR-004 says availability is measured by an external uptime check every 5 minutes. The user does not require uptime monitoring (AD-06), so availability cannot be measured externally and the user accepts that. No component or ADR depends on a monitor; only the container health check (internal `/healthz`) exists. Status: closed by AD-06 (accepted; NFR-004 stays unmeasured).
- **RI-13 SEC-001 maximum.** The requirement accepts 64 characters; design accepts up to 128. Not a conflict.
- **RI-14 SEC-066 (30 days) versus incremental attachment backups (AD-08).** With incremental sets, a chain cannot be cut at 30 days without losing files that are still live, so the design starts a new full set every 30 days (the user's decision, AD-15) and deletes an old chain only when a newer chain at least 30 days old exists and its full set is written. Every day of the last 30 days is restorable, but files of attachments removed by a user, and old anonymised screenshots, can stay in backups for up to about 60 days. The user accepts this deviation from SEC-066 (AD-15). Closed.
- **RI-15 NFR-004 wording and NFR-001/NFR-002 risk.** NFR-004 cannot be measured as written (RI-12, AD-06). NFR-001 and NFR-002 are at risk on the DS916+ CPU (see the NFR table); if the phase 5 load test fails, a requirement change (for example a row cap on the list) is needed.
- **RI-16 SEC-071 and masked addresses.** The proxy access log stores client addresses masked (IPv4 /24, IPv6 /48), which is stricter than SEC-071 needs; full addresses of failed logins stay in the audit log (SEC-047). Noted so the SEC-071 test checks the age limit and not the full address.
- **RI-18 SEC-086 and the app's internet access.** The app container can reach any internet host, not only the breached-password API, because Docker Compose cannot filter egress by host name. SEC-086 now says only what the design delivers: db, backup, maintenance, migrate and the image worker have no route out; the app and proxy do. The unrestricted app egress is recorded as residual RR-06 and goes to G2 (TM-021, PF-019).
- **RI-19 SEC-092 quota derived from AD-17.** The 20 GB attachment quota first assumed does not fit the 50 GB backup quota with 30-day full sets and 3 full sets at once; the largest quota that fits is about 12 GB (3.75 x quota + 4.5 GB <= 50 GB), which is above the NFR-003 volume of 5 GB, so the quota is set to 12 GB. It stays an assumption; the growth assumption (increments of at most a quarter of the quota per chain) is the weakest part, and the free-space check turns a miss into a REQ-070 warning, not a full volume (RR-27).
- **RI-17 SEC-011 hash type.** Recovery codes are stored as keyed HMAC-SHA256 hashes (high-entropy random codes), not Argon2id; SEC-011 says only "hashes", so this is within the requirement.
