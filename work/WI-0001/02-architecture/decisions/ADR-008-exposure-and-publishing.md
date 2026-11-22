# ADR-008: Exposure path and NAS publishing method (UD-04)

- Status: accepted; method confirmed by the user (AD-01, Caddy in Compose plus router forwarding of 80 and 443). The user has a public IP address and the ISP allows inbound 80 and 443 (AD-10). **Open item for phase 6 (deployment):** the public DNS name is not yet given (AD-01, AD-10); the design is blocked from deployment until it is. No host name is invented here, and `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` and the Caddyfile site address take the name once given.
- Date: 2026-11-22

## Context

Intake: internet-facing, Docker Compose on the NAS behind a TLS-terminating reverse proxy. UD-04: method not decided. Requirements: SEC-042 (TLS 1.2+, forward secrecy, AEAD, redirect from HTTP), SEC-043 (HSTS), SEC-067 (trusted-proxy address), SEC-071 (access logs 30 days), SEC-048 (no query strings in logs), NFR-004, NFR-011. Out of scope: provisioning the NAS, port forwarding, DNS and the proxy itself. Synology DSM already listens on ports 80, 443, 5000 and 5001.

## Decision

- Reverse proxy: **Caddy 2 in the compose project** (image pinned by digest), the only service with published ports. Caddy runs as non-root with no capabilities and listens on **high ports inside the container**, so the mapping is `8080:8080` and `8443:8443` (the kernel on this NAS is too old for the unprivileged-port sysctl, ADR-014; per-service settings in ADR-011). The user's router forwards external 80 to NAS 8080 and external 443 to NAS 8443, nothing else (in particular never DSM ports 5000/5001 or SSH). A DNS name (for example a dynamic DNS name) points at the router's public address. This avoids clashing with DSM's own web server.
- Certificates: Caddy's built-in ACME client with Let's Encrypt, with `alt_http_port 8080` and `alt_tlsalpn_port 8443` so that challenges arriving on external 80 and 443 reach the high ports. Account and certificate keys live in the proxy-only volume `caddy_data` (owned by the proxy user). **Fallback (PF-014):** if external port 80 turns out to be unusable, TLS-ALPN-01 on 443 alone is enough for certificates, and port 80 can then be left closed (SEC-042 only needs HTTPS; the redirect is then lost). If inbound 443 itself is unavailable, the method must be revisited with the user (tunnel or VPN); the user decides.
- TLS settings in the Caddyfile: protocols `tls1.2 tls1.3`; TLS 1.2 cipher suites limited to ECDHE with AES-GCM and ChaCha20-Poly1305 (SEC-042); plain HTTP on port 80 only redirects to HTTPS and serves ACME challenges.
- Response headers added by the proxy: `Strict-Transport-Security: max-age=31536000` (SEC-043). The app adds the other headers (ADR-001); setting HSTS in both places is intended (the app's copy protects direct testing and `check --deploy`).
- Client address: Caddy is configured with no trusted upstream proxies, so it **replaces** any client-supplied `X-Forwarded-For` with the connection address, and sets `X-Forwarded-Proto: https`. The app container is not published, so only Caddy can reach it (ADR-013, SEC-067).
- Request limits at the proxy: header and body timeouts (`read_header`, `read_body`) to cut slow clients, body size limit 10.5 MB on the upload path and 1 MB elsewhere.
- Access log (PF-007): Caddy JSON log to a file in the volume `proxy_logs`, `roll_size 1MiB`, `roll_keep_for 720h`, with log filters that remove the query string, drop request headers and cookies, and mask client addresses (`ip_mask`, IPv4 /24 and IPv6 /48); no request bodies are logged (SEC-048, SEC-071). Because Caddy rolls only by size, the maintenance job also deletes rolled files older than 30 days each day. The active file can hold lines older than 30 days only after 30 days of fewer than about 3,500 requests, and those hold masked addresses only. The same filters apply to Caddy's runtime log on stderr, so Docker's `json-file` log of the proxy holds no full address either. The full address of failed logins is kept in the audit log (365 days).
- Routing: `/healthz` is not routed (answered 404 by the proxy); the container health check uses it inside the network only. No external uptime check is part of the design (AD-06).
- Verification at deployment (part of the NFR-011 document): after publishing, a request from a host outside the LAN must show that host's real address in the audit log for a failed login. If a private Docker gateway address appears instead, the per-address throttle would treat all users as one address; stop and fix before go-live (THR-035).

## Options rejected

- DSM built-in reverse proxy and certificate: configuration lives outside the compose file (not reproducible, NFR-011), TLS cipher control is limited to DSM profiles, and header and log control is weaker.
- Cloudflare Tunnel or another hosted tunnel: removes the open router port but a third party terminates TLS and sees all traffic including passwords; adds an account dependency the user has not chosen. Can be revisited by the user.
- VPN-only access (WireGuard or Tailscale): the safest option, but the user stated internet exposure (intake Q1) and several users; not chosen by the user.
- Binding the proxy to 80 and 443 on the NAS: conflicts with DSM.
- Traefik or nginx: workable; Caddy gives safe TLS defaults and automatic certificates with the least configuration.
- Publishing the app container directly with gunicorn terminating TLS: no certificate automation, weaker TLS control.

## Consequences

- The user owns router forwarding, DNS and the Let's Encrypt reachability; a wrong rule can expose DSM or leave HTTP-01 failing and the certificate expiring (THR-040, THR-047).
- The proxy is the only internet-facing process; a flaw in Caddy or Go TLS is the first line of exposure (patched through image updates, SEC-063).
- No rate limiting at the proxy for unauthenticated flooding (Caddy core has none); accepted residual (THR-050).
