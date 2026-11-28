#!/bin/sh
# The shell text that prints the whole access log of the proxy: the active file, the rolled files
# access-<time>.log and the compressed ones access-<time>.log.gz (Caddy rolls at 1 MiB; the pattern
# access.log* matches none of them). It runs inside the proxy container as `sh -c "$(cat this)"`.
# One text for tests/test_security_stack.py (TC-154) and .github/scripts/dast_stack.sh, so the two
# cannot drift apart.
cat /var/log/caddy/access.log
for f in /var/log/caddy/access-*.log; do [ -f "$f" ] && cat "$f"; done
for f in /var/log/caddy/access-*.log.gz; do [ -f "$f" ] && zcat "$f"; done
true
