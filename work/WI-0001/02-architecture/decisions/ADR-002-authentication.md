# ADR-002: Authentication, password storage, lockout and TOTP MFA

- Status: accepted
- Date: 2026-11-22

## Context

Requirements: SEC-001 to SEC-015, SEC-070, SEC-075, REQ-001, REQ-035 to REQ-045, REQ-048 to REQ-051, REQ-063 to REQ-069. Intake A5, A6, A10, A11. User decisions UD-02, UD-05, UD-09. ASVS 4.0.3 V2.

## Decision

**Password hashing (SEC-003).** Argon2id through Django's `Argon2PasswordHasher` (`argon2-cffi`), first in `PASSWORD_HASHERS`, with explicit parameters: memory 65,536 KiB, time cost 3, parallelism 1 (above the SEC-003 floor of 19,456 KiB, 2 iterations, 1). Hashes carry the parameters in the encoded string, so the SEC-003 test reads them. Django upgrades hashes on login if parameters rise. Measured login time must stay under about 300 ms on the NAS CPU (assumption; verified in phase 5; lower memory to the SEC-003 floor if not).

**Password rules (SEC-001, SEC-002).** Minimum 12, maximum 128 accepted (the requirement needs 64 accepted; no composition rules; Unicode NFKC normalised before hashing). Breached-password check: ADR-012.

**Backend.** Custom user model (login name case-insensitive unique, display name, role, `is_enabled`, `must_change_password`, `temp_password_expires_at`, failure counters, `anonymised`). A custom authentication backend does the checks in this order for every attempt, always running one Argon2 verification (against a fixed dummy hash for unknown accounts) so unknown, locked, disabled and wrong-password cases take the same work and return the same response (SEC-006, SEC-075, SEC-015).

**Lockout and throttle (SEC-004, SEC-005, SEC-070).** Implemented in the app, not with a third-party package, because it must also count wrong TOTP and recovery codes (SEC-070), return an identical response (SEC-006) and use the trusted-proxy address (ADR-013). Per account: failure counter and `locked_until` on the user row; 5 consecutive failures lock 15 minutes; a success resets; an Admin unlocks (REQ-042). Per address: table `login_failure(address, at)`; 10 failures in 5 minutes blocks that address for 15 minutes, answered before any hashing. Throttle refusals write one audit entry per address per window, not one per request (limits audit flooding, THR-052).

**TOTP (SEC-007 to SEC-011, SEC-052, SEC-070, SEC-080).** `pyotp`, 30-second step, accepted window current step plus or minus 1 (assumption SEC-010), the last accepted step stored per user so a code cannot be replayed. Secret stored Fernet-encrypted (`cryptography`; key from Docker secret, MultiFernet for rotation, ADR-007). 10 recovery codes of at least 80 bits each (random, so a fast keyed hash is safe), stored only as HMAC-SHA256 hashes keyed with the dedicated secret `recovery_code_key` (not derived from the Django secret key, so its rotation is independent, TM-023), so checking a code costs one hash per configured key (at most two, current and fallback) whatever the number of codes (SEC-089, TM-009); shown once at enrolment, each marked used on use. Login with MFA is two steps: password verified, then a server-side pending record (5-minute life, no privileges, no `_auth_user_id`) waits for the code; a new session key is created only after the second step (SEC-018). Wrong codes count toward both counters.

**Forced states (REQ-040, REQ-049, SEC-008).** One middleware reads `must_change_password` and `must_enrol_mfa` (true for Admin without TOTP) and allows only the matching screen plus logout, in the order password change, then enrolment, then everything else (deny by default, ADR-004).

**Temporary passwords (SEC-013, REQ-039, REQ-063, REQ-064).** Generated with `secrets`, 16 characters from a 62-character set (about 95 bits), stored as an Argon2id hash with expiry 24 hours, rendered in the POST response itself (no redirect, no session or flash storage, `no-store`), cleared on first use.

**Admin MFA reset (UD-09, SEC-012, SEC-064, SEC-080).** Web screen for any account other than one's own; operator command `manage.py reset_mfa` for the last Admin (no HTTP route exists for it). Both delete TOTP secret and recovery codes, end the user's sessions, and write an audit entry.

**First Admin (REQ-068, REQ-069, SEC-078, SEC-079).** `manage.py create_first_admin` inside the container; refuses if an enabled Admin exists; prints a generated temporary password once. No migration or fixture creates any account.

## Options rejected

- PBKDF2 (Django default): allowed by SEC-003 but needs 600,000 iterations and is weaker against GPUs than Argon2id.
- bcrypt: 72-byte input limit conflicts with 64+ character passwords unless pre-hashed.
- django-axes and django-otp: reasonable, but lockout must also count TOTP failures, use the SEC-067 address rule and give identical responses; adapting them costs about as much as the small custom code. Revisit in phase 3 if the custom code grows.
- SMS, e-mail, WebAuthn: out of scope (no e-mail, SC-019 says TOTP).
- Self-service e-mail reset: out of scope by the user's answer.

## Consequences

- Argon2id memory per login is 64 MiB. Two `flock` slot files on the tmpfs `/tmp` are shared by all gunicorn processes in the container and allow at most 2 concurrent verifications (128 MiB) per container, not per process (TM-022); a login request that finds both slots busy gets status 429 at once and never waits in a thread, so a flood cannot hold all 8 gunicorn threads (PF-024); so a distributed flood of logins cannot exhaust the 1 GiB container limit (SEC-088, TM-009). The per-address throttle and a daily prune of `login_failure` (maintenance, `tracker_ops`) bound table growth. The Pentium N3710 is slow, so the Argon2id cost is measured in phase 5 and lowered to the SEC-003 floor if a verification takes more than 300 ms.
- Losing the application encryption key makes every TOTP secret unreadable; recovery is MFA reset for each user (Admin, or the operator command for the last Admin).
