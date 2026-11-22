# Work item

## Request

I want to build an app with a web front end that allows me to capture new requirements and bug reports for an application and assign each a priority. captured items can be viewed and ordered according to their priority. They can be marked as in-progress, ready for testing, or completed.

## Classification

- Type: new-app
- Affected components (all new; assumed from ssdlc.json profile python-mariadb-docker):
  - Web front end (login, capture form, ordered list view with drag-to-reorder rank, status change, attachment upload and view, admin user screens)
  - Python back-end (HTTP API / server-side logic, role checks)
  - Authentication and session component (login, password policy and breached-password check, failed-login lockout or throttling, session idle and absolute timeouts, TOTP MFA required for Admin and optional for Reporter and Triager, user-initiated password change)
  - Admin user management function (admin creates accounts, resets passwords, disables accounts, anonymises personal data of disabled users on request)
  - Audit logging of security and admin events (assumption A9; SC-016)
  - Secrets and key management (TOTP secret encryption, database credentials, session key; assumption A10; SC-017)
  - Backup job and backup store (nightly backup of database and attachment volume; assumption A8; SC-014)
  - Attachment storage and upload handling (upload checks on type and size, storage on a Docker volume outside the web root, access-controlled retrieval)
  - MariaDB database (items, priority, rank, status, users, roles, credential hashes, attachment metadata)
  - Docker packaging (Dockerfile, compose.yaml, volumes for database and attachments)
  - Reverse proxy terminating TLS in front of the app (deployment component; outside the app code, but part of the trust boundary)
- Trust boundaries (to be designed in phase 2, listed here for scope): internet to reverse proxy (TLS) to app (login, API, file upload); app to MariaDB; app to attachment volume; database and attachment volume to the backup job to the backup store (separate location from the live volumes, see A8); app to audit log (see A9).
- Data affected (from the user's answers):
  - Personal data: user identities (name or login, role), reporter and assignee on items, created and updated dates linked to people. Free text and screenshots may also incidentally contain personal data.
  - Credentials: password hashes, optional TOTP secrets, session tokens.
  - Attachments: uploaded images (screenshots), treated as untrusted content that may contain personal data.
  - Financial: none.
- Exposure: **internet** (publicly reachable), from the answer to Q1. Together with authentication and personal data this is why the user chose ASVS Level 2.

## Impact on the existing application

New application; no existing behaviour. The repository is greenfield (only ssdlc.json and work/). No existing tests or features are at risk.

## Phases to run

All phases (0 to final), no skips. Architecture (phase 2) must run: this is a new app, so components, interfaces, data flow and trust boundaries are all new. Repository rules (ssdlc.json): ASVS Level 2, max 2 challenge rounds, code phases 4 and 5. Deploy gating gap (SC-015): the current deploy_command_patterns in ssdlc.json only match `docker --context` or `docker -c` directly followed by a nas or prod name, so they do not cover `docker compose --context`, `docker -H/--host`, `docker context use` or `DOCKER_CONTEXT=`. The user is widening the patterns (only a person may edit ssdlc.json; not edited here). Until then, deploys to the NAS are done manually by the user from their own terminal, and no pipeline agent runs a deploy command against the NAS.

## Request restated (scope as written, no requirements)

- Capture new requirements and bug reports for an application.
- Assign each item a priority.
- View captured items, ordered by priority.
- Set status: in-progress, ready for testing, completed.

Scope added by the user's answers: login with roles (Reporter, Triager, Admin), admin-managed accounts, manual rank within a priority level, bug detail fields, assignee, reporter and dates, image attachments, status New added to the workflow.

### Permissions as stated by the user (restatement of answers, not requirements)

| Action | Reporter | Triager | Admin | Assignee |
| --- | --- | --- | --- | --- |
| Capture item (picks priority; status New set automatically) | yes | assumed yes | assumed yes | n/a |
| Edit item | own items, only while New | yes (A1, confirmed) | yes (A1, confirmed) | description and bug details of own item only (answered; status limit in A4) |
| Change priority | no | yes | assumed yes | no (answered) |
| Set manual rank | no | yes | assumed yes | no (answered) |
| Set assignee | no | yes (A2, confirmed) | yes (A2, confirmed) | no (A2) |
| Move status | no | yes | yes | own item to Ready for testing only |
| Manage users (create, reset password, disable, anonymise) | no | no | yes | n/a |

### Status transitions (SC-011)

Forward moves are one step at a time, as answered. Roles for backward moves are assumption A3.

| From | To | Allowed roles | Basis |
| --- | --- | --- | --- |
| New | In progress | Triager, Admin | answered |
| In progress | Ready for testing | Triager, Admin, assignee of that item | answered |
| Ready for testing | Completed | Triager, Admin | answered |
| Ready for testing | In progress | Triager, Admin | direction answered; roles are A3 |
| Completed | New (reopen) | Triager, Admin | target answered; roles are A3 |
| any other move (skips, other backward moves) | n/a | nobody | answered (one step at a time) |

Reporters cannot move status in any case. Priority and rank on a reopened item are kept; the triager may change them at re-triage (assumption A3).

## Open questions

Blocking (requirements cannot be written without an answer):

None. Q1 to Q5 and the follow-ups from scope-challenger round 1 are answered below.

Answered (moved out of the blocking list):

1. Exposure: internet. Answered.
2. Users and access: several users, login, roles Reporter / Triager / Admin, admin creates accounts. Answered; authentication details answered in the round 1 answers.
3. Priority scheme: Low, Medium, High, Critical; required at capture; manual rank within a level. Answered.
4. Item fields: bug details, reporter, created and updated dates, assignee, image attachments. Answered.
5. Status workflow: New, In progress, Ready for testing, Completed; forward one step at a time; Ready for testing may go back to In progress; Completed reopens to New. Answered.

Non-blocking (can proceed with a stated assumption):

6. Edit and delete: reporters may edit their own items only while New (answered). Assumption A1: triagers and admins may edit any item; delete is not required.
7. "An application": one tracked application, or several? Assumption: one.
8. View features: filtering by status and type, search, pagination? Assumption: filter by status and type only, no search.
9. Deployment target: answered. Docker Compose on the NAS behind a reverse proxy that terminates TLS. Assumption: the NAS is reachable from the internet through that proxy (port forwarding or equivalent); the user to confirm the host and how it is published. Deploy gating: see the gap recorded under Phases to run (SC-015); until the user widens the patterns, the user deploys manually from their own terminal.
10. Retention and backup: answered. Items kept indefinitely; personal data of disabled users anonymised on request; database and attachments backed up nightly. Assumption: backup retention period and restore testing are set in the design phase.
11. Attachments (assumption, SC-008): allowed types PNG, JPEG, WebP and GIF only, checked by content and not only by file name or extension; maximum size 10 MB per file (count per item to be set in requirements); stored on a Docker volume outside the web root under generated names; viewable only by authenticated users who may see the item; retained with the item and included in the nightly backup. The requester may change any of these.
12. MFA: answered in round 2 (SC-019). TOTP MFA is required for Admin and optional for Reporter and Triager. Assumption A11 covers enrolment.
13. Assignee (assumption A2, confirmed in round 2): only triagers and admins set the assignee, and the assignee must be an enabled user.

Non-blocking assumptions for the user to confirm or change at gate G0 (ASVS Level 2 aligned; the user has not answered these). Where a value is marked "fixed in phase N", the exact value is set there and the requester may still override it.

A3 (SC-011, transitions). Ready for testing to In progress and the reopen from Completed to New may be done only by Triagers and Admins; the assignee and reporters may not. Priority and rank are kept on reopen.
A4 (SC-011, assignee edit). The assignee may edit the description and bug details of their own item while it is not Completed. Assignees have no right over priority, rank or assignee. Admin is assumed to be allowed to change priority and rank, as in the permission table.
A5 (SC-012, lockout). Mechanism: per-account lockout with escalating delay, plus per-source-address throttling at the app or proxy. Starting values: 5 consecutive failures lock the account for 15 minutes; the counter resets after a successful login; the lock lifts automatically when the time passes, or earlier when an Admin unlocks the account. Responses do not reveal whether the account exists. Exact thresholds are fixed in phase 3 (requirements) and phase 2 (design).
A6 (SC-012, admin reset and own change). An Admin reset creates a single-use temporary password, shown once to the Admin and handed over out of band (no email). It expires after 24 hours, must be changed at first login, and ends all sessions of that user. Any user may change their own password while logged in by giving the current password; the new one must meet the 12-character and breached-password rules. Admin MFA reset and lost-device recovery are fixed in phase 3.
A7 (SC-013, anonymisation). Requested by an Admin, acting on a request from the person concerned or on the owner's instruction; the request and action are written to the audit log. In scope: display name, login name and any contact field of the disabled user, replaced by a placeholder (for example "Anonymised user 123"); the reporter and assignee references on items are kept and point to the anonymised record; credential hashes and TOTP secrets are deleted. Free text and screenshots are not scrubbed automatically (the user may have written personal data into them); an Admin can edit or delete them case by case. Audit entries keep the internal user ID only. Backups are not rewritten; after any restore, recorded anonymisations are re-applied before the app is reopened. Fixed in phase 2 (design) and phase 3 (requirements).
A8 (SC-014, backup). A backup job runs nightly and copies the database dump and the attachment volume to a backup store that is separate from the live Docker volumes. The target host is not stated and is to be named by the user (assumption: a second disk or host the user controls, not exposed to the internet). Backups are encrypted at rest, only the user and Admin-level operators can read them, and the encryption key is stored apart from the backups. Retention period and restore testing are fixed in phase 2 (design), as already assumed.
A9 (SC-016, audit log). Recorded events: login success and failure, lockout and unlock, password change and reset, MFA enrolment and reset, account creation, disable, role change and anonymisation, status changes, priority and assignee changes, attachment upload, and access denied. Each entry has time, actor, action, target and outcome; no passwords, tokens or TOTP secrets are logged. Readable by Admin only, append-only for the app, kept 12 months. Attachment downloads are logged as a count of denied attempts plus uploads; whether every download is logged is fixed in phase 2. Log retention is fixed in phase 2.
A10 (SC-017, secrets and keys). Passwords are stored only as salted hashes with a modern adaptive algorithm (chosen in phase 2). TOTP secrets are encrypted at rest with an application key. The application key, database credentials and session signing key are supplied at deploy time through Docker secrets or an environment file kept outside the image and the repository, are never stored in the database, and are not included in the nightly backup of the database. Rotation is fixed in phase 2.
A11 (SC-019, MFA enrolment). Admin accounts must enrol TOTP at first login before they can use any other function. Recovery codes handling is fixed in phase 3.
A12 (SC-018, attachment metadata). Embedded metadata (such as EXIF location and device data) is stripped on upload by re-encoding the image; files that cannot be re-encoded are rejected. Files are served with a content type from the allowlist set by the server, the header X-Content-Type-Options: nosniff, and Content-Disposition: attachment by default; inline display, if wanted for thumbnails, is decided in phase 2 and must keep nosniff and a restrictive Content-Security-Policy.

### Answers from the user (2026-11-22)

- Q1 Exposure: **Internet** (publicly reachable).
- Q2 Users and access: **several users with roles**, login required. Roles: **Reporter / Triager / Admin**. Reporters capture items, triagers set priority, rank and status, admins manage users. Accounts: **an admin creates accounts**; there is no public sign-up.
- Q3 Priority scheme: **named levels plus a manual rank** (drag-to-reorder within a level).
- Q4 Item fields, besides title, description, type (requirement or bug), priority and status: **bug details** (steps to reproduce, expected and actual behaviour, bugs only), **reporter plus created and updated dates**, **assignee**, **image attachments** (screenshots).
- Q5 Status workflow: an initial status **New** is added, giving New → In progress → Ready for testing → Completed. Items move **forward one step at a time**. Ready for testing can go back to In progress, and Completed can be reopened.
- Security level: the user chose **ASVS Level 2**, because the app is internet-facing and has authentication. Only a person may edit ssdlc.json, so the user changes `asvs_level` from 1 to 2 there. (Intake note, SC-020: ssdlc.json now has `asvs_level` 2, set by the user; no further change is needed.)

### Answers from the user after scope-challenger round 1 (2026-11-22)

- Priority (SC-005): levels **Low, Medium, High, Critical**. Priority is **required at capture** (the reporter picks one) and a triager may change it. A manual rank orders items within each level.
- Permissions and status (SC-006): **New** is set automatically at capture. Triagers and admins move status. The assignee may also move their own item to Ready for testing. Reporters may edit only their own items, and only while they are New. A completed item that is reopened goes **back to New** for re-triage.
- Authentication (SC-007): **ASVS L2 baseline**. Passwords must be at least 12 characters and are checked against breached-password lists. Repeated failed logins trigger lockout or throttling. Sessions time out after 30 minutes idle and 12 hours absolute. Admins reset passwords and disable accounts, with no self-service email reset. TOTP MFA is optional.
- Deployment and data (SC-009, SC-010): **Docker Compose on the NAS behind a reverse proxy that terminates TLS**.

### Answers from the user after scope-challenger round 2 (2026-11-22)

- Admin MFA (SC-019): TOTP MFA is **required for Admin** accounts and optional for Reporter and Triager.
- Deploy guard (SC-015): the user will **widen deploy_command_patterns** in ssdlc.json to also cover `docker compose --context`, `docker -H/--host`, `docker context use` and `DOCKER_CONTEXT=`, matching nas or prod.
- A1 and A2 (SC-011): **confirmed**. Triagers and admins may edit any item, and only triagers and admins set the assignee. In addition, the **assignee may edit the description and bug details of their own item**, but not its priority or rank. Items are kept indefinitely. The personal data of disabled users is anonymised on request. The database and attachments are backed up nightly.
