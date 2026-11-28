"""Lists the requests the proxy answered since a time (phase 5, ST-001).

    docker compose ... exec -T proxy sh -c 'cat access.log*' | python dast_requests.py START

Reads the JSON lines of the proxy's access log on standard input and prints one line per request
that was handled at or after ``START`` (epoch seconds): status, method and path. The log holds no
query string, no header and no cookie (SEC-048, SEC-071), so the output holds none either. At the
end it prints a count by status. A signed-in ZAP run that kept its session shows 200 on the pages
of its role; a 302 on a GET of such a page means the request was answered as signed out.
"""

from __future__ import annotations

import json
import sys
from collections import Counter


def main(start: float) -> int:
    rows: list[tuple[float, int, str, str]] = []
    for line in sys.stdin:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("request"), dict):
            continue
        stamp = float(entry.get("ts", 0))
        if stamp < start:
            continue
        request = entry["request"]
        rows.append(
            (
                stamp,
                int(entry.get("status", 0)),
                str(request.get("method")),
                str(request.get("uri")),
            )
        )
    rows.sort()
    for _, status, method, uri in rows:
        print(f"{status} {method} {uri}")
    counts = Counter(status for _, status, _, _ in rows)
    print("requests:", len(rows), "by status:", dict(sorted(counts.items())))
    redirects = sum(1 for _, status, method, _ in rows if method == "GET" and status == 302)
    print("GET requests answered 302:", redirects)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: dast_requests.py START_EPOCH_SECONDS")
    sys.exit(main(float(sys.argv[1])))
