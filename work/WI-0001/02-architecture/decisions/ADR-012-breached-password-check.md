# ADR-012: Breached-password check

- Status: accepted; the live range API, and the outbound HTTPS call from the app, confirmed by the user (AD-03)
- Date: 2026-11-22

## Context

SEC-002: a new password found in a named public breached-password dataset is refused; the Pwned Passwords dataset was assumed and the source was fixed here; the dataset is "refreshed at least every 6 months"; five sample entries must be present in the chosen list. The check runs on password change (REQ-041, REQ-040). Passwords from the operator command and from Admin reset are system-generated and not checked.

## Decision

- Use the Pwned Passwords **range API** (k-anonymity): the app computes SHA-1 of the candidate, sends only the first 5 hex characters to `https://api.pwnedpasswords.com/range/<prefix>` with the `Add-Padding: true` header, a 3-second timeout, TLS verified, and compares the suffix locally. The password and full hash never leave the container. No cookies or user data are sent.
- Always current, so the 6-month refresh in SEC-002 is met by construction.
- **Fail closed**: if the service cannot be reached, the change is refused with "The password check is unavailable, try again later". Outbound traffic goes only from the `app` container, through the `edge` network; the URL is a fixed constant (no user-supplied URL, so no SSRF path).
- The five sample entries: this phase could not download the dataset (no network in the design sandbox), so presence is **not verified here**. All five are common patterns and are expected to be present in the full dataset; a phase 3 test queries the range API for each and the author replaces any entry found absent, as SEC-002 requires.

## Options rejected

- Local copy of the full dataset (about 40 GB hashed, or a trimmed top-N list): large on the NAS, needs a refresh process every 6 months that nobody owns, and a trimmed list misses entries; the offline option is the fallback if the user does not want the outbound call.
- A bundled small list (for example top 100,000): weaker, and fixed samples may be absent.
- No check: violates SEC-002 and ASVS V2.1.7.
- Fail open when the service is down: lets a user set a weak password during an outage.

## Consequences

- Password changes depend on a third-party service being up; a long outage blocks password changes (not logins). The first Admin is not affected (generated temporary password, but the forced change at first login is: it needs the service). Operator documentation says so.
- The app container has outbound internet access (ADR-011 residual).
