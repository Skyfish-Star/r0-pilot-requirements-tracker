# ADR-015: Image decoding in its own isolated container

- Status: accepted (architect's decision for TM-003; no user decision needed). Amends ADR-006 step 3.
- Date: 2026-11-22

## Context

Finding TM-003: a decoder exploit in a child process of the app would have the app's UID, secrets, database access and internet egress, so rlimits alone would not contain it.

## Decision

- A separate service `imgworker` decodes and re-encodes every upload. Settings: `network_mode: none` (no network at all), no secrets, no volumes except the small named volume `imgsock` that holds only a Unix socket, `read_only: true`, `tmpfs` `/tmp` of only 16 MiB (decoding is done from memory, so no large scratch space is needed), `cap_drop: [ALL]`, `security_opt: no-new-privileges`, Docker's default seccomp profile (a custom profile is not planned), `user: 10002`, `mem_limit` 1280 MiB, `pids_limit` 64, `cpus` 1. Consistent numbers (PF-017): 2 concurrent jobs at `RLIMIT_AS` 448 MiB each is at most about 900 MiB, plus about 100 MiB for the parent process and the 16 MiB tmpfs, inside 1280 MiB, so two worst-case jobs cannot trigger a cgroup OOM kill. Phase 5 runs an OOM test with two worst-case images (25 Mpixel); if it fails, concurrency drops to 1.
- The app (UID 10001, member of the group that owns `imgsock` through `group_add`) connects to the socket and sends the upload bytes with a length prefix. The worker handles one job per forked child with `RLIMIT_CPU` 10 s, `RLIMIT_AS` 512 MiB and `RLIMIT_FSIZE`, a 10-second wall-clock kill, the 25 Mpixel and 200-frame limits, and returns the re-encoded bytes or an error code. At most 2 jobs run at once (NFR-003). The app writes the result to the attachment volume itself; the worker never sees a stored file.
- The app image does not include Pillow; only the worker image does. A decoder flaw therefore can run only inside a container with no network, no secrets, no database and no attachment data other than the one upload being processed.
- If the worker is killed or crashes, Docker restarts it; the app treats a dead socket as "upload temporarily unavailable" and stores nothing.

## The return path is untrusted (TM-019)

The app has no Pillow, so everything it gets back comes from the worker, which may be compromised. The app therefore:
- caps the reply length before reading it (the upload limit of 10,000,000 bytes plus 2 MB margin, 12,000,000 bytes) and aborts the connection beyond that, so a reply cannot exhaust app memory, tmpfs or the attachment volume;
- takes the format from a small integer code and maps it to its own allowlist enumeration (PNG, JPEG, WebP, GIF); it never uses a string from the worker as a file extension or a Content-Type;
- checks that the returned bytes start with the magic number of that format, and that the length is the one announced;
- stores the file only under its own generated name, as before.
The worker, for its part, runs each job in a forked child in its own process group and kills the whole group after the job, on timeout or on crash (no `setsid` survivor), and **exits after 50 jobs or one hour**, whichever comes first, so Docker restarts it with a clean memory image. The socket sits alone on `imgsock`, which the worker can write (the app cannot create the socket for it); a compromised worker could replace the socket file, and until its next restart could read the uploads sent to it. This is accepted as residual risk RR-25: the worker cannot reach any secret, network, database or stored attachment, and what it returns is validated as above. Requirement SEC-087 carries these checks.

## Options rejected

- A child process in the app container with a separate UID and a seccomp or namespace network drop (TM-003 option 2): it needs capabilities and privileges that `cap_drop ALL` removes, and the kernel on this NAS may be too old for the features.
- Running the decode in the gunicorn worker: no containment at all.
- Passing bytes over an internal Docker network: gives the worker a network and an address that the app and other containers could reach.

## Consequences

- One more service to patch and scan, and a build of one more image.
- The worker holds an uploaded image in memory while processing; a compromised worker can return a crafted result, but the app only stores it as an image with the detected type and serves it with nosniff, an allowlisted content type and a sandbox CSP.
- THR-016 and THR-054 now rely on this isolation (SEC-087).
