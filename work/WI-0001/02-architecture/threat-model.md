# Threat model

Method: STRIDE per element of the data flow diagram below (elements are numbered; component IDs C1 to C20 are in `architecture.md`; the external uptime check was dropped by AD-06 and its number E5 is now the build machine).
Every threat is a row in `threats.csv` (THR-001 to THR-076); high and critical threats have a mitigation and requirement IDs. Severity is likelihood times impact on the intake exposure (internet, authentication, personal data, ASVS level 2), before residual-risk acceptance. Every abuse case ABU-001 to ABU-041 maps to a threat (table at the end).

## Assets

| ID | Asset | Classification | Why it matters |
| --- | --- | --- | --- |
| A1 | Password hashes, temporary passwords | Secret | Account takeover, credential reuse by users |
| A2 | TOTP secrets, recovery codes, encryption key | Secret | Bypass of MFA, mainly for Admin |
| A3 | Session tokens | Secret | Act as the user |
| A4 | Application keys, DB passwords, backup public key, TLS private key | Secret | Full compromise, forged data |
| A5 | Personal data: display names, login names, reporter and assignee, dates, client addresses | Confidential | GDPR duties, anonymisation on request |
| A6 | Items and bug details | Internal (may hold personal data) | Integrity of triage and priority; accuracy of status |
| A7 | Attachments (screenshots) | Internal, may hold personal data | Metadata leaks, malicious files, shown to all users |
| A8 | Audit log | Confidential | Accountability, evidence |
| A9 | Backups and the anonymisation ledger | Confidential | Complete copy of all data; GDPR erasure must survive restore |
| A10 | Availability of the service and the host | n/a | NFR-004, NAS also hosts other things (shared host) |
| A11 | Role model (who can triage, who is Admin) | n/a | All business rules depend on it |
| A12 | Backup signing key and age identity | Secret | Authenticity and readability of backups (TM-006) |
| A13 | The NAS host (DSM, Docker daemon, kernel, other packages) | n/a | Every container and volume depends on it (TM-001) |

## Trust boundaries

| ID | Boundary | Crossing data | Control |
| --- | --- | --- | --- |
| TB1 | Internet to router and proxy | All requests, passwords, uploads | TLS 1.2+, HSTS, only 80 and 443 forwarded, body and time limits |
| TB2 | Proxy to app (network `edge`) | HTTP requests, X-Forwarded-For | App not published; proxy overwrites XFF; app trusts XFF only from proxy IP |
| TB3 | App to database (network `backend`) | SQL, secrets, credentials | Internal network, per-purpose accounts, parameterised queries |
| TB4 | App to attachment, ledger and status volumes | Files | Generated names, volume mounts per service, UID 10001 |
| TB5 | App and proxy to external services (HIBP, ACME) | Hash prefix, ACME challenges | Fixed URLs, TLS verification, fail closed |
| TB6 | Live data to backup job to backup store | Complete data set | Read-only mounts, age encryption, public key on the NAS |
| TB7 | Operator to NAS and containers | Commands, restore | Out of the web path; audit entries for commands; person trusted |
| TB8 | Secrets files to services | Keys, passwords | Root-owned file secrets, mode 0440, one group per secret, mounted per service with group_add (ADR-007) |
| TB9 | App to audit schema | Audit rows | INSERT and SELECT only for the app; DELETE only for the maintenance account |
| TB10 | Build machine to the NAS | Images, compose file | Pinned lockfile; image ID and tar sha256 recorded at build, checked before and after load; no pull on the NAS (SEC-096, AD-16) |
| TB11 | App to isolated image worker | Upload bytes and re-encoded images | Worker has no network, no secrets, no volumes except a socket; the app treats every reply as untrusted (length cap, format enum, magic number) and the worker restarts after 50 jobs or an hour (SEC-087, THR-075) |
| TB12 | Containers to the NAS host (DSM, Docker daemon, shared kernel) | Syscalls, mounts, volumes | Non-root, cap_drop ALL, read-only root, no privileged containers, no Docker socket (SEC-094); DSM checklist (SEC-097) |

## Data flow diagram

```mermaid
flowchart LR
  E1["E1 Browser users and attackers"]
  E2["E2 Operator"]
  E3["E3 Pwned Passwords API"]
  E4["E4 Let's Encrypt"]
  E5["E5 Build machine (user workstation)"]
  H1["H1 NAS host: DSM, Docker daemon, shared kernel, other packages"]
  subgraph TB1["TB1 boundary: internet to NAS"]
    P1["P1 Proxy (Caddy)"]
  end
  subgraph TB2["TB2 / TB3 / TB4 boundaries: containers"]
    P2["P2 Web app"]
    P3["P3 Image worker container (no network)"]
    P5["P5 Maintenance job"]
    P6["P6 Operator commands"]
    P4["P4 Backup job"]
    P7["P7 Migrate job"]
  end
  D1[("D1 MariaDB tracker")]
  D2[("D2 MariaDB audit schema")]
  D3[("D3 Attachments")]
  D4[("D4 Ledger")]
  D5[("D5 Backup store")]
  D6[("D6 Secrets")]
  D7[("D7 Proxy data: TLS keys, access log")]
  D8[("D8 Backup status")]
  E1 -- "F1 HTTPS" --> P1
  P1 -- "F3 HTTP plus XFF" --> P2
  P2 -- "F4 SQL" --> D1
  P2 -- "F5 audit insert and read" --> D2
  P2 -- "F6 file read and write" --> D3
  P2 -- "F7 image bytes" --> P3
  P2 -- "F8 range query" --> E3
  P2 -- "F9 ledger append and check" --> D4
  D8 -- "F10 status read" --> P2
  P4 -- "F11 dump" --> D1
  P4 -- "F12 read copy" --> D3
  P4 -- "F13 read ledger" --> D4
  P4 -- "F14 encrypted write and delete" --> D5
  P4 -- "F15 status write" --> D8
  P5 -- "F16 prune audit" --> D2
  P5 -- "F29 delete rolled log files older than 30 days" --> D7
  P5 -- "F17 purge files" --> D3
  E2 -- "F18 docker exec" --> P6
  P6 -- "F19 SQL and audit" --> D1
  E2 -- "F20 restore" --> D5
  D6 -- "F21 mounted secrets" --> P2
  P1 -- "F22 ACME" --> E4
  P1 -- "F23 keys and log" --> D7
  P7 -- "F24 DDL" --> D1
  E5 -- "F25 docker save, scp, docker load" --> H1
  H1 -. "F26 runs and mounts everything in TB2 to TB9" .-> P2
  D9[("D9 MariaDB tracker_ops: sessions and counters")]
  P2 -- "F27 sessions and counters" --> D9
  P5 -- "F28 cleanup" --> D9
```

## STRIDE per element

Letters: S spoofing, T tampering, R repudiation, I information disclosure, D denial of service, E elevation of privilege. Cell content is the threat IDs that cover the category; "n/a" has the reason.

### External entities

| Element | S | T | R | I | D | E |
| --- | --- | --- | --- | --- | --- | --- |
| E1 Browser users and attackers | THR-001, 002, 004, 005, 006, 007, 008, 035, 036, 053 | n/a: the client is untrusted; its tampering shows up on flows F1 and F3 | THR-059 (user denies a change) | n/a: client side data loss is on the user's device, out of scope | THR-003, 050 | THR-010, 011, 012 |
| E2 Operator | THR-041 (acts as another person), THR-063 (DSM admin account taken over) | n/a: trusted human; covered by R | THR-041 | THR-048, THR-065 (plaintext left after restore) | n/a: operator error is a process matter | THR-041, THR-061 |
| E5 Build and operator workstation (assumed to be one machine: builds images, holds the NAS SSH key, and holds the age identity and minisign public key for restores) | THR-076 (its SSH key and keys used to act as the operator) | THR-072 (tampered image or JavaScript), THR-076 (swap of the minisign trust anchor so planted sets verify) | THR-041 (no per-person identity) | THR-076 (all backups in plaintext on restore) | n/a | THR-076 (root on the NAS through SSH and Docker) |
| E3 Pwned Passwords API | n/a: TLS certificate verified, fixed URL; no data is trusted from it beyond match counts | n/a: a false answer can only weaken the check, not change data | n/a: no actions to attribute | THR-045 | THR-045 | n/a: no code or data from it is executed |
| E4 Let's Encrypt | n/a: ACME validation is the proxy's own | n/a | n/a | n/a: only public data and the challenge | THR-047 (renewal fails) | n/a |

### Processes

| Element | S | T | R | I | D | E |
| --- | --- | --- | --- | --- | --- | --- |
| P1 Proxy | THR-055 (Host header), 020, 071 (DNS takeover) | THR-020, 068 | n/a: its access log is not the accountability record | THR-027, 047, 068 | THR-050, 047 | THR-040 (router exposes more than intended), 068 (proxy compromise) |
| P2 Web app | THR-001, 002, 004, 006, 008, 009, 056 | THR-010, 014, 015, 018, 043 | THR-025, 033, 059 | THR-013, 019, 027, 028, 034 | THR-017, 050, 052 | THR-010, 011, 012, 030, 031, 054 |
| P3 Image worker (container, ADR-015) | n/a: no identity, input only; a replaced socket is covered by THR-075 | THR-016, 075 (forged reply) | n/a: no actions of its own | THR-019, 054 (an exploit finds no secrets or network), 075 (sees other users' uploads until restart) | THR-017, 075 (oversized reply) | THR-054 (contained: no network, no secrets, no volumes) |
| P4 Backup job | n/a: runs only from its schedule | THR-039 (silent failure), 066 (planted set restored later) | n/a: result is in status file and log | THR-023, 065 | THR-038, 039, 069 | THR-031 (its mounts) |
| P5 Maintenance job | n/a | THR-057 | THR-025 | n/a: its `maint` account can read only the disposable schema, and its audit account only deletes audit rows (SEC-095) | THR-057 | n/a: two single-purpose DB accounts (ADR-005) |
| P2 and P1 resource use | n/a | n/a | n/a | n/a | THR-067 (login amplification), 069 (disk full) | n/a |
| P6 Operator commands (including post_restore) | THR-036 | THR-041, 074 | THR-041 | n/a: prints one temporary password by design (THR-007) | n/a | THR-041, 032, 074 |
| P7 Migrate job | n/a | n/a: runs only from the image built by the pipeline | n/a | n/a | n/a: runs before start-up | THR-031 (account has DDL; secret mounted only here) |

### Data stores

| Element | S | T | R | I | D | E |
| --- | --- | --- | --- | --- | --- | --- |
| D1 MariaDB tracker | n/a: access by account and password only | THR-015, 021, 043 | n/a: changes are audited in D2 | THR-021, 022, 049, 064 (disk theft) | THR-021, 038, 069 | THR-031 |
| D9 MariaDB tracker_ops (sessions, counters) | n/a: session keys are random (THR-008) | THR-008 | n/a | THR-008 | THR-067 | n/a |
| H1 NAS host (DSM, Docker daemon, kernel) | THR-063 | THR-060, 061 | n/a: host logs are DSM's, outside this model | THR-060, 064 | THR-069 (disk full) | THR-060, 061, 062 |
| D2 Audit schema | n/a: rows written by the app only | THR-025, 057, 074 (a compromised app can insert forged rows, so replay never trusts them) | THR-025, 033, 041 | THR-027 | THR-052 | n/a: grants fixed (ADR-005) |
| D3 Attachments | n/a | THR-016, 018 | n/a | THR-013, 019, 064, 070 | THR-017, 069 | THR-016 |
| D4 Ledger | n/a | THR-058 (injected or altered line), 074 (forged line used at restore) | THR-029 | n/a: holds no personal data | THR-058 | n/a |
| D5 Backup store | n/a | THR-038 (ransomware deletes), 066 (planted or altered set) | n/a | THR-023, 065 | THR-038, 069 | THR-066 (a planted set gives an Admin on restore) |
| D6 Secrets | n/a | THR-024 | n/a | THR-024, 048, 049, 060 | THR-049 (key loss) | n/a |
| D7 Proxy data | n/a | THR-057 (maintenance deletes rolled log files; limited to rolled names, TM-027) | n/a | THR-027, 047 | THR-047 | n/a |
| D8 Backup status | n/a | THR-039 | n/a | n/a: no sensitive content | THR-039 | n/a |

### Data flows

| Flow | S | T | R | I | D | E |
| --- | --- | --- | --- | --- | --- | --- |
| F1 Browser to proxy | THR-008 | THR-020 | n/a | THR-020 | THR-050 | n/a |
| F2 (not used) | n/a: the external uptime check was dropped (AD-06); the number is not reused | n/a | n/a | n/a | n/a | n/a |
| F3 Proxy to app | THR-035, 055 | n/a: network `edge` holds only these two services | n/a | n/a: same | n/a | n/a |
| F4 App to D1 | n/a | THR-015 | n/a | THR-021 | n/a | n/a |
| F5 App to D2 | n/a | THR-025 | THR-025 | n/a | THR-052 | n/a |
| F6 App to D3 | n/a | THR-018 | n/a | THR-013 | n/a | n/a |
| F7 App to image worker and the reply | n/a | THR-016, 075 | n/a | THR-075 | THR-017, 075 | THR-054 |
| F8 App to HIBP | n/a | n/a | n/a | THR-045 | THR-045 | n/a |
| F9 App to ledger | n/a | THR-058 | n/a | n/a | n/a | n/a |
| F10 Status read | n/a | n/a | n/a | n/a | n/a | n/a: read-only, no sensitive content; a forged file would only hide a warning (THR-039) |
| F11 to F13 Backup reads | n/a | n/a: read-only mounts | n/a | THR-023 | n/a | n/a |
| F14 Backup write and retention | n/a | THR-038, 057 | n/a | THR-023 | THR-038 | n/a |
| F15 Status write | n/a | THR-039 | n/a | n/a | n/a | n/a |
| F16, F17, F29 Maintenance (audit prune, file purge, log file deletion) | n/a | THR-057 | n/a | n/a | THR-057 | n/a |
| F18, F19 Operator commands | THR-041 | THR-041 | THR-041 | n/a | n/a | THR-041 |
| F20 Restore | n/a | THR-042, 066, 074 | THR-042 | THR-023, 065 | THR-038 | THR-042, 066, 074 |
| F25 Image transfer | n/a | THR-072 | n/a | n/a | n/a | n/a |
| F26 Host to containers | n/a | THR-060 | n/a | THR-060 | n/a | THR-062 |
| F27, F28 Sessions and counters | n/a | THR-008 | n/a | THR-008 | THR-067 | n/a |
| F21 Secrets mounts | n/a | THR-024 | n/a | THR-048 | n/a | n/a |
| F22 ACME | n/a: ACME validates the proxy | n/a | n/a | n/a | THR-047 | n/a |
| F23 Proxy keys and log | n/a | n/a | n/a | THR-027, 047 | n/a | n/a |
| F24 DDL | n/a | THR-031 | n/a | n/a | n/a | THR-031 |

## Residual risks

For the approver to accept at G2.

| ID | Residual risk | Threats | Why it remains |
| --- | --- | --- | --- |
| RR-01 | Backups are in their own shared folder on the **same NAS volume** as the live data (AD-02). One disk or volume failure, loss of the NAS, ransomware with write access, or fire destroys the live data and all backups together until the user's off-site copy exists | THR-038, THR-023 | UD-03 (off-site copy is the user's, out of scope) and AD-02 (user chose the same volume over a separate one) |
| RR-02 | Anyone with root on the NAS or the operator account can read secrets, change data, and alter the audit log; no tamper-evident log | THR-025, 041, 048 | Single-host pilot; operator is trusted |
| RR-03 | Personal data in free text, screenshots and 30 days of backups is not scrubbed by anonymisation | THR-029, 044 | A7: accepted by the user |
| RR-04 | A flood of unauthenticated requests or a slow-client attack can degrade the service; no rate limiting at the proxy for unauthenticated traffic; one slow host, 99 % target. Logins are bounded by the 2-verification limit, which turns a login flood into 429 responses rather than an outage of the app | THR-050, THR-067 | SEC-045 is per session; Caddy core has no limiter; restated after TM-009 |
| RR-05 | A patient attacker who knows a login name can keep an account locked, including the only Admin | THR-003 | Lockout design (SEC-004); lock expires, operator can intervene |
| RR-06 | The app container has unrestricted outbound internet access | THR-046 | Needed for the breached-password lookup; no egress filter in Compose |
| RR-07 | The app-to-database link inside the Docker network is not encrypted | THR-021 | Accepted by the user (AD-04): the link stays inside the Compose network on one host; no requirement (RI-08a closed) |
| RR-08 | Operator actions are logged with the fixed actor `operator`, not a person | THR-041 | RI-04 |
| RR-09 | Password changes depend on a third-party service; the range query reveals a 5-character hash prefix to it | THR-045 | ADR-012 |
| RR-10 | Router rules, DNS, dynamic DNS and certificate reachability are owned by the user; a wrong rule can expose the NAS or let the certificate lapse; a taken-over DNS record lets an attacker get a valid certificate. The public IP and inbound 80/443 are confirmed (AD-10); the DNS name is still open (AD-01) and deployment waits for it. DNS or dynamic-DNS account takeover is accepted by the user, who secures the account themselves (AD-18); no requirement added | THR-040, 047, 071 | Out of scope; AD-18; advice only (MFA on the DNS account, CAA record) |
| RR-11 | If Docker on the NAS hides the real client address, the per-address throttle fails to separate users | THR-035 | Verified at deployment, not by code |
| RR-12 | After a restore, accounts, roles and password hashes revert to the backup state. Sessions are gone, anonymisations and later security events (disable, MFA reset, password reset, role change, recovery-code use) are re-applied from the audit log, but anything not recorded there, and the audit log itself if the database was fully lost, is not | THR-042 | SEC-085 narrows it; the Admin still reviews the user list |
| RR-13 | Unknown flaws in Django, Pillow, Caddy, MariaDB or the base image between scans | THR-030, 054 | SEC-063 covers known issues at release only; monthly rebuild is a process |
| RR-14 | TOTP with a 30-second step and one step either side; recovery codes are the fallback to a lost device and are as strong as the user's storage of them | THR-005, 006 | Design values (SEC-010, SEC-011) |
| RR-15 | No antivirus scan of uploads in the app (ASVS V12.4.2); protection rests on the format allowlist, re-encoding in an isolated container, and the NAS's own antivirus on stored items | THR-016, THR-054 | Accepted by the user (AD-05) |
| RR-16 | Availability (NFR-004) cannot be measured externally; an outage is noticed only by users or the operator | THR-047, THR-050 | Accepted by the user (AD-06) |
| RR-17 | The user's existing DSM admin account runs the off-site job and so can read, change and delete the backups, and as root-equivalent on the NAS can read the signing key; backup signing does not protect against it. Related to planted or altered backups | THR-066, THR-038 | Accepted by the user's choice of the existing admin account (AD-09) over a dedicated read-only account |
| RR-18 | Live volumes on the NAS disks are not encrypted at rest; a stolen NAS or a returned or discarded disk exposes the live data (the TOTP key sits on the same NAS). Disks are wiped before disposal | THR-064 | Accepted by the user (AD-11) |
| RR-19 | Containers share the NAS kernel (believed 4.4.x on the DS916+, old); a kernel flaw could allow container escape despite non-root, capability dropping and read-only roots | THR-031, THR-062 | Cannot be removed on this hardware; the kernel version is recorded in phase 6 |
| RR-20 | An authenticated user or a hijacked low-rights account can download all items and screenshots without an audit trace; no download-spike alert | THR-070 | Accepted by the user (AD-14) |
| RR-21 | An Admin can reset another Admin's password and MFA and then act under that identity, so later actions are attributed to the victim | THR-073, THR-033 | Design of SEC-012 and UD-09; operator command remains for the last Admin |
| RR-22 | A compromised proxy sees every password, TOTP code and cookie in clear and holds the TLS key; hardening reduces but does not remove this | THR-068 | The proxy terminates TLS by design (intake) |
| RR-23 | The offline copy of the secrets and the age identity depends on the user; if it is lost, MFA must be re-enrolled for everyone and encrypted backups cannot be read | THR-049, THR-023 | User keeps the offline copy (AD-12) |
| RR-24 | Other DSM packages, other DSM admins and root on the NAS are trusted: a compromise of the host reaches the volumes and the secrets (mode 0440 root-owned files stop only non-root users) | THR-060, THR-061, THR-063 | Shared host; checklist (SEC-097) only |
| RR-25 | A compromised image worker can read the uploads sent to it, and can replace its socket file, until it restarts (after 50 jobs or one hour); it still has no network, secrets, database or stored attachments, and its replies are validated by the app | THR-075 | Cannot be fully removed without a worker per job; ADR-015 |
| RR-26 | Compromise of the operator workstation (build machine, SSH key, restore keys; assumed to be one machine) gives root on the NAS and plaintext of all backups on restore, and could change the minisign trust anchor | THR-076 | Single-user setup; passphrase, password manager or hardware key, fingerprint check, LAN-only SSH (SEC-098) reduce it |
| RR-27 | When the 50 GB backup quota is full, or the growth assumption is wrong, backups stop and only the REQ-070 warning tells the Admin; RPO then exceeds 24 hours (NFR-005) until space is freed | THR-069, THR-039 | AD-17 fixes the quota at 50 GB; attachment quota 12 GB derived from it (SEC-092, RI-19) |
| RR-28 | After a restore following an app compromise, rights the attacker gave are not replayed, but rights removals made after the backup are replayed only if the operator confirms them; unconfirmed ones are lost. The operator's attention is the control | THR-074, THR-042 | Replay needs a human check because the audit log can be forged by a compromised app (ADR-009) |

## Abuse case to threat map

| Abuse case | Threat | Abuse case | Threat | Abuse case | Threat |
| --- | --- | --- | --- | --- | --- |
| ABU-001 | THR-001 | ABU-015 | THR-014 | ABU-029 | THR-028 |
| ABU-002 | THR-002 | ABU-016 | THR-015 | ABU-030 | THR-029 |
| ABU-003 | THR-003 | ABU-017 | THR-016 | ABU-031 | THR-030 |
| ABU-004 | THR-004 | ABU-018 | THR-017 | ABU-032 | THR-031 |
| ABU-005 | THR-005 | ABU-019 | THR-018 | ABU-033 | THR-032 |
| ABU-006 | THR-007 | ABU-020 | THR-019 | ABU-034 | THR-033 |
| ABU-007 | THR-008 | ABU-021 | THR-020 | ABU-035 | THR-006 |
| ABU-008 | THR-009 | ABU-022 | THR-021 | ABU-036 | THR-010 |
| ABU-009 | THR-010 | ABU-023 | THR-022 | ABU-037 | THR-034 |
| ABU-010 | THR-011 | ABU-024 | THR-023 | ABU-038 | THR-035 |
| ABU-011 | THR-011 | ABU-025 | THR-024 | ABU-039 | THR-011 |
| ABU-012 | THR-012 | ABU-026 | THR-025 | ABU-040 | THR-036 |
| ABU-013 | THR-010 | ABU-027 | THR-026 | ABU-041 | THR-037 |
| ABU-014 | THR-013 | ABU-028 | THR-027 | | |

All 41 abuse cases map to at least one threat.
