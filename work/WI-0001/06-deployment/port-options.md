# Options for the public ports 80 and 443 (conflict with Web Station)

Work item: WI-0001. Written 2026-12-08 by the release-engineer, after RD-09 and RD-10.
Status: analysis only. The plans (`deployment-plan.md`, `rollback-plan.md`) are **not** changed.
Nothing here was run on the NAS. "Check on the NAS" marks a fact I cannot know from the repository:
I did not assume any DSM or Caddy behaviour that the repository does not show.

## 1. The conflict, exactly

The approved design (ADR-008, ADR-014, AD-01, AD-10, `configuration.md` section 6) asks the router for
**external 80 to NAS 8080** and **external 443 to NAS 8443**. The NAS side of those two rules is the
published ports of the `proxy` service (`compose.yaml`: `8080:8080`, `8443:8443`). It does not touch the
NAS's own ports 80 and 443. The conflict is therefore at the **router**: it already forwards external 80
and 443 to the NAS's own 80 and 443 (Web Station, `www.visalia.ch`). A router forwards one external port to
one destination; it does not choose by host name. Two sites cannot both own external 80 and 443 without a
program on the NAS that looks at the host name.

What the repository fixes, so that every option can be judged against it:

- Caddy's site is `{$TRACKER_PUBLIC_HOST}:8443`; plain HTTP is `http://{$TRACKER_PUBLIC_HOST}:8080`, which only
  redirects with `redir https://{host}{uri} permanent` (the Caddyfile comment: written "so that it carries no
  port"). Any other host name gets 404 on 8080 and no certificate on 8443 (`strict_sni_host on`; SEC-084, TC-092).
- The certificate comes from `issuer acme` (Let's Encrypt) with `alt_http_port 8080` and `alt_tlsalpn_port 8443`.
  These two lines only say where Caddy listens for the challenge. Let's Encrypt itself always validates on
  **external 80 (HTTP-01) or 443 (TLS-ALPN-01)**, so one of them must reach Caddy.
- The client address: Caddy sets `header_up X-Forwarded-For {remote_host}`, the connection address of the
  peer. The app (`sessions_app/helpers.py` `client_address`) trusts `X-Forwarded-For` only when the TCP peer is
  `TRACKER_PROXY_ADDRESS`, and only if the header is **one valid address**; anything else falls back to the peer.
  Behind a second proxy `{remote_host}` is that proxy's address, so every user would share one throttle key
  and one audit address (THR-035; the case TC-218 says "if every user shares one key the case fails").
- The app takes the one public host from `TRACKER_PUBLIC_HOST` (`ALLOWED_HOSTS = [host]`,
  `CSRF_TRUSTED_ORIGINS = ["https://<host>"]`, no port). CI's stack, e2e and DAST runs use
  `https://tracker.localhost:8443` and pass, so a browser Origin with a port works without a settings change
  (Django compares the Origin with `https://` plus the Host header, which keeps the port).
- Only `TRACKER_PUBLIC_HOST`, `TRACKER_RELEASE`, `TRACKER_SECRETS_DIR`, `TRACKER_BACKUP_DIR`,
  `TRACKER_EDGE_NET`, `TRACKER_BACKEND_NET`, `TRACKER_PROXY_ADDRESS` and `TRACKER_BACKUP_QUOTA_BYTES` are
  variables. **None of them changes a published port, the redirect, the SNI rule or the forwarded-address
  header.** The host-side ports are fixed in `compose.yaml`.

Which files are "code": `src/deploy/Caddyfile`, `compose.yaml` and `src/deploy/configuration.md` are in the
repository's code paths (as you stated for the first two). A change to them means G5 is rejected and the change
goes through phases 4 and 5 again; a change that alters the design's ports, TLS or client address goes through
phase 2 (ADR-008 amended) and phase 3 (test cases) as well.

Timing that bears on the choice: E-1, E-2 and E-3 expire on 2026-12-25 and the window ends 2026-12-20. A
rejection of G5 that goes through phases 2 to 5 will not be finished by 2026-12-25, so the three exceptions would
have to be renewed (RD-09).

## 2. Options

### Option A: DSM's reverse proxy on 443 sends `tracker.visalia.ch` to Caddy on 8443

How it would work: the router keeps 80 and 443 pointing at the NAS's 80 and 443; a DSM reverse proxy rule
(source HTTPS, host `tracker.visalia.ch`, destination `localhost:8443`) hands the tracker's traffic to Caddy.
Users open `https://tracker.visalia.ch`.

- **Repository files that change: yes.**
  - `src/deploy/Caddyfile`: the hop from DSM to Caddy needs (a) a way for Caddy to accept it, because Caddy
    refuses a handshake whose SNI does not match (`strict_sni_host on`; the Codespace needed four changes of this
    kind, VD-11, VD-13, VD-14, and the CI note of VD-08 about missing SNI), or a plain-HTTP listener for the app
    (today `http://<host>:8080` only redirects); and (b) trust of the DSM peer with the real client address taken
    from its forwarded header, and `header_up X-Forwarded-For` changed from `{remote_host}` to the client
    address. Which exact lines work I cannot say without a test; that is for the developer and the stack tests.
  - `compose.yaml`: probably `127.0.0.1:8443:8443` so that only the NAS itself reaches the proxy; otherwise any
    host on the LAN can send a forged forwarded header.
  - `src/deploy/configuration.md` section 6; `.github/scripts/make_ci_caddyfile.py` and its diff test if the issuer
    block changes; `tests/test_deploy_files.py` and the stack tests.
  - Phase 2: ADR-008 rejected this option in writing ("DSM built-in reverse proxy and certificate: configuration
    lives outside the compose file, TLS cipher control is limited to DSM profiles, header and log control is
    weaker"), ADR-011 and ADR-013 are written on the proxy being the TCP peer; phase 3: TC-181, TC-184, TC-218.
- **Client address:** with the repository as it is, lost: Caddy would see the DSM peer, so SEC-005 and SEC-067
  fail and TC-218 fails (THR-035, rated high). With the Caddyfile change it works only if DSM forwards the real
  address in a header. **Check on the NAS:** which headers the DSM reverse proxy sends (it may send `X-Real-IP`
  and `X-Forwarded-For`; I do not know whether it appends or replaces), and whether it sends SNI and the original
  Host to an HTTPS destination.
- **TLS and certificate:** DSM terminates the public TLS with a DSM certificate. SEC-042 (TLS 1.2 or later,
  ECDHE AEAD suites only) would then be proved against DSM's TLS profile, not Caddy's `ciphers` line. **Check on
  the NAS:** whether any DSM profile limits TLS 1.2 to ECDHE with AES-GCM or ChaCha20 (the rejection in ADR-008
  says its control is limited to profiles). The key of the public certificate leaves the proxy-only volume
  (SEC-053, TC-236 then only covers the internal hop).
- **HSTS and headers:** Caddy and the app both set HSTS and the security headers (SEC-043, TC-183); they
  should pass through DSM. **Check on the NAS** that DSM does not drop or double them.
- **Web Station site:** untouched, stays on 80 and 443 by host name. Port 80 for the tracker host still needs a
  rule to reach Caddy for ACME HTTP-01, or Caddy's certificate is no longer needed at all.
- **Requirements and cases affected:** SEC-005, SEC-067 (TC-218, TC-013, TC-212), SEC-042 (TC-181, TC-289),
  SEC-043 (TC-183, TC-182), SEC-053 (TC-236), SEC-071 and SEC-048 (TC-154: the DSM web server keeps its own log
  with full client addresses; Caddy's masked log then shows only the DSM address), SEC-084 (TC-092), NFR-011
  (TC-198: the document no longer describes the setup), THR-071 unchanged.
- **Threat-model impact:** THR-035 (high) is realised unless fixed in the Caddyfile; THR-068 grows (a second proxy,
  DSM's web server, runs as part of DSM with root-level components and also serves the Web Station sites, in the
  path of every password and TOTP code); THR-020 depends on DSM's TLS profile; THR-040 unchanged (80 and 443).
- Cost: a G5 rejection through phases 2 to 5.

### Option B: a second public port, router external 8443 to NAS 8443

How it would work: the router keeps 80 and 443 for Web Station and adds external 8443 (or another port N) to NAS
8443. Users open `https://tracker.visalia.ch:8443`. No program is added; the stack is the approved one.

- **Repository files that change: none**, as long as the certificate problem below is solved outside the
  repository. If the certificate is supplied as a file instead of by ACME, `src/deploy/Caddyfile` (a `tls` line
  with certificate and key) and `compose.yaml` (a mount) would change: then this option needs a G5 rejection too.
- **Client address:** unchanged and correct. The router forwards by NAT, Caddy is the TCP peer and sees the real
  address, `X-Forwarded-For {remote_host}` carries it, TC-218 can pass as written. (A browser on the LAN that uses
  the public name may need hairpin NAT on the router; **check on the router**; if not, its address is the router's.)
- **TLS and certificate: the weak point.** Caddy's ACME cannot get a certificate: Let's Encrypt validates only on
  external 80 or 443, both of which belong to Web Station, and `alt_http_port` and `alt_tlsalpn_port` do not
  change that. Ways out, none in the repository:
  1. Forward only the tracker's HTTP challenge: a DSM reverse proxy rule for source `http://tracker.visalia.ch:80`
     to `localhost:8080`, so Caddy's HTTP-01 answer reaches Let's Encrypt, and Web Station keeps every other host.
     **Check on the NAS:** that DSM accepts a rule by host on port 80 next to Web Station, and that it passes
     `/.well-known/acme-challenge/` unchanged. Renewal repeats every 60 days or so; if the rule goes, the certificate
     expires with no warning (THR-047; no external monitor, AD-06, until RD-06's check exists).
  2. A certificate from another source loaded into Caddy: file change as above, manual renewal every 90 days.
  3. DNS-01: the stock Caddy image has no DNS provider module; a custom Caddy image changes the Dockerfile and
     the pinned digest. Not possible without a rebuild.
  **Check at DNS:** whether `roic.dscloud.biz` has an AAAA record: Let's Encrypt may validate over IPv6, which the
  router may send straight to the NAS's Web Station. Check also for a CAA record at Infomaniak that excludes
  letsencrypt.org. (These two checks apply to every option.)
- **Redirect and URL:** the port-80 redirect is `https://{host}{uri}` with no port, so it points to
  `https://tracker.visalia.ch/` on 443, which is Web Station, not the tracker. Users must type `:8443`. HSTS does
  not carry a port, so a browser that visited the tracker will upgrade `http://tracker.visalia.ch` to port 443, again
  Web Station.
- **HSTS and headers:** unchanged (HSTS is per host name, not per port). The `__Host-` session cookie is
  host-only and not port-bound, which is harmless here because the tracker has its own host name.
- **Web Station site:** untouched.
- **Requirements and cases affected:** SEC-082 and TC-184: "only 80 and 443 are open from outside... 8443 closed;
  router forwards are exactly 80 and 443" is false by design (a recorded user decision reading SEC-082 as
  "80, 443 and 8443; DSM, SSH and the database closed" would be needed; phase 1 is read-only); THR-040 text.
  TC-181 "Port 80 redirects to HTTPS" is true but lands on the wrong site; TC-198 (the document says 80 and 443);
  `configuration.md` section 6 is no longer what is done. SEC-005, SEC-067, SEC-042, SEC-043 and their cases stay as written.
- **Threat-model impact:** THR-035 unchanged (kept). THR-040: a third externally open port, with the NAS also
  exposing Web Station; THR-047 worse (certificate depends on a side rule). Everything else unchanged.
- Cost: no phase loop, but a recorded reading of SEC-082, a router rule, a DSM rule that I cannot verify, and a
  URL with a port.

### Option C: the tracker's Caddy takes external 80 and 443; Web Station moves

Two readings:

- **C1, Web Station leaves the standard ports.** The router forwards 80 to NAS 8080 and 443 to NAS 8443 as
  designed. The Web Station site `www.visalia.ch` and `ds.visalia.ch` are served on other external ports (for
  example the router forwards external 8081 and 8444 to the NAS's 80 and 443), or are no longer public.
  - **Repository files that change: none.** The deployment is exactly the approved one.
  - **Client address, TLS and certificate, HSTS and headers:** as designed, every case as written
    (TC-181, TC-183, TC-184, TC-218, SEC-005, SEC-042, SEC-043, SEC-067, SEC-082).
  - **Web Station and the rest of the NAS:** every visitor of `www.visalia.ch` and `ds.visalia.ch` needs a port in the
    URL or loses access; certificates of those two names that DSM renews by HTTP-01 on external 80 stop renewing
    (that renewal would now reach Caddy), so DSM must use another method or those sites get no valid certificate.
    The MX record points to the NAS: mail uses its own ports and is not affected by this change (**check on the
    NAS** that no mail service uses 80 or 443 for its validation or its web mail). Other DSM services published on
    80 or 443 (**check**: Synology Drive, Photos, WebDAV) move as well.
  - **Requirements and cases affected:** none of the tracker's. Out of scope for the tracker: the existing site.
  - **Threat-model impact:** none new for the tracker; THR-040 as written (exactly 80 and 443).
- **C2, Caddy also serves `www` and `ds` and forwards them to Web Station.** `src/deploy/Caddyfile` (new sites and
  a route to the NAS host, which the `edge` network may not reach), `compose.yaml`, ADR-008, SEC-084 ("any other
  host name gets nothing") and the threat model all change; Caddy would carry the existing site's traffic and
  certificates. Not recommended: a G5 rejection and a widening of the one process that faces the internet (THR-068).

### Option D: found in the repository: an operator-side override without editing `compose.yaml`

The repository already has the pattern: `.github/stack/compose.ci.yaml` is a second compose file that changes the
proxy's Caddyfile mount, and `.github/scripts/make_ci_caddyfile.py` writes copies of the Caddyfile that differ in
named lines (VD-02, VD-08, VD-11, VD-13, VD-14). An operator could do the same on the NAS for production: a second
compose file and a changed Caddyfile copy that make Option A or B work, with `src/deploy/Caddyfile` and `compose.yaml`
untouched.

- Repository files that change: none. But the NAS would then run a file that no CI test ran (the stack tests run the
  CI copy), so "tested equals deployed" (RD-01, TC-195, SEC-096) no longer holds for the proxy, and the approved
  evidence for SEC-042, SEC-043, SEC-067 would not cover it. The CI copy and the Codespace copy were accepted as
  test harness only (VD-02, VD-11), never for production. This is a user decision of the kind VD-06 or VD-28 record,
  and I would not make it silently. It also does not remove Option A's problems; it only moves them outside Git.
- Not recommended.

### Options I considered and dismissed

- Setting `TRACKER_PUBLIC_HOST` to a name with a port: `ALLOWED_HOSTS` matches the name without the port, so the
  app would answer 400 to every request.
- A TCP pass-through on 443 that routes by SNI before TLS: I do not know whether DSM offers this and the repository
  does not use it; **check on the NAS** if the user wants to pursue it; it would also need the client address
  (PROXY protocol), which the app and Caddyfile do not read.
- A second public IP or IPv6 only: depends on the ISP and the router; not in the design.

## 3. Comparison

| | A: DSM reverse proxy on 443 | B: public port 8443 | C1: Web Station moves | D: override on the NAS |
| --- | --- | --- | --- | --- |
| Repository files changed | Caddyfile, compose.yaml, configuration.md, tests, make_ci_caddyfile.py | none (file change only if the certificate is a file) | none | none |
| G5 rejection and phases 2 to 5 | yes | no (yes for a file certificate) | no | no (a user decision, untested) |
| Client address (SEC-005, SEC-067, TC-218) | lost until the Caddyfile is changed and proved | correct | correct | as A |
| TLS control (SEC-042, TC-181) | DSM's profile, unknown | Caddy, as written | Caddy, as written | as A |
| Certificate | DSM's, plus Caddy's internal hop | not obtainable by Caddy without a port-80 rule, a file or a custom image | Caddy ACME, as designed | as A or B |
| URL for users | `https://tracker.visalia.ch` | `https://tracker.visalia.ch:8443` | `https://tracker.visalia.ch` | as A or B |
| Existing Web Station site | untouched | untouched | needs other ports; DSM certificate renewal affected | untouched |
| Cases that fail as written | TC-181 (possibly), TC-218, TC-236 | TC-184 (SEC-082 text), TC-198 | none | as A |
| Threat model | THR-035 realised, THR-068 larger | THR-040 wider, THR-047 worse | unchanged | as A |

## 4. Recommendation

**Option C1**, if `www.visalia.ch` and `ds.visalia.ch` can live on other external ports (or be no longer public)
for the time being.

Reasons:
1. It is the only option that deploys exactly what G5 approved and what 1,337 unit tests, the stack tests and the
   DAST proved: no repository file changes, the client address, the TLS suites, the HSTS and the security headers are
   as written, and TC-181, TC-183, TC-184 and TC-218 can pass as written.
2. It avoids a G5 rejection that cannot finish before 2026-12-25, when E-1 to E-3 expire.
3. Option A removes a mitigation the threat model rates high (THR-035) and reopens a choice ADR-008 rejected in
   writing; Option B depends on a DSM rule I cannot verify for the certificate that keeps the site running, and
   breaks SEC-082's text; Option D hides the same changes from the tests.

If the user needs `www.visalia.ch` to stay on 80 and 443: take **Option B only if** the check on the NAS shows the
port-80 host rule works (or the user accepts a manual certificate, which needs a G5 rejection), with a recorded
decision reading SEC-082, a router rule for external 8443, and the knowledge that users type the port. The lasting
solution then is Option A through phases 2 to 5, with ADR-008 amended and the Caddyfile and test cases changed
together; that is the user's call to reject G5.

## 5. Checks on the NAS and router that decide this (the person reports; none is run yet)

1. Which services on the NAS use external 80 and 443 today (Web Station sites, DSM, mail web access, others), and
   what they would lose in C1.
2. Whether the DSM certificate for `www` and `ds` is renewed by HTTP-01 on port 80.
3. DNS: AAAA record of `roic.dscloud.biz`; CAA records of `visalia.ch`; that `tracker.visalia.ch` resolves (RD-10).
4. Router: that it forwards by port only; hairpin NAT for LAN clients that use the public name.
5. For Option B only: whether DSM accepts a host-based HTTP rule on port 80 beside Web Station and passes the ACME
   path. For Option A only: what DSM sends to an HTTPS destination (SNI, Host, forwarded headers), and DSM's TLS
   profiles.

## 6. Effect on the plans when decided

None made now. After a decision: C1 changes only the router rules, the step S-12 and TC-184's wording of "router
rules", plus a note that the other sites moved; B changes S-12, V-3, V-4, TC-181, TC-184, TC-198 and adds the port to
every URL; A or D change the plan and the report only after the repository change has gone through its phases.
