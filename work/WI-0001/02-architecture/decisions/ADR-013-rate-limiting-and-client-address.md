# ADR-013: Rate limiting and client address

- Status: accepted
- Date: 2026-11-22

## Context

SEC-005, SEC-045, SEC-067, SEC-070, THR-035. Values from UD-05: 300 requests a minute per session, 30 uploads an hour per user, 10 failed logins in 5 minutes per address. G1 high finding RC-001: behind the proxy every request seems to come from the proxy.

## Decision

**Client address.** The app container is reachable only from `proxy` over the `edge` network. The proxy discards any inbound `X-Forwarded-For` and sets it to the connection address (ADR-008). The app takes the client address from `X-Forwarded-For` **only when the TCP peer is the proxy's address** (a fixed IP on `edge`, configured by setting); otherwise it uses the peer address. One function `client_address(request)` is the only reader; Django's `REMOTE_ADDR` is not used elsewhere. Gunicorn `--forwarded-allow-ips` is set to the same proxy address, so `X-Forwarded-Proto` is trusted only from it.

**Counters.** In MariaDB (no extra service): table `login_failure` for the per-address throttle (ADR-002), per-session request counter (fixed one-minute buckets, stored on the session row), and per-user upload counter (one-hour sliding window over `attachment.uploaded_at`, which already exists). Over the limit: status 429 with `Retry-After`; each throttle episode is audited once.

## Options rejected

- Redis: an extra container and secret for 20 users.
- Per-process in-memory counters: gunicorn workers do not share them, so limits would be multiplied by the worker count.
- `django-ratelimit` keyed on `REMOTE_ADDR`: would key everything on the proxy address.
- Trusting the right-most or left-most entry of a multi-value `X-Forwarded-For`: not needed once the proxy overwrites the header.

## Consequences

- The login path writes to the database on failures only, so a flood of failures is bounded by the throttle itself.
- Unauthenticated requests other than logins are not rate limited (SEC-045 is per session); a flood of them is a residual denial-of-service risk (THR-050).
- If the NAS's Docker networking hides the real client address behind the gateway, all users share one key; the deployment verification in ADR-008 checks this before go-live.
