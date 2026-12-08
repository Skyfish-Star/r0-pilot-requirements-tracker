"""Timing client for the NAS measures TC-148, TC-199, TC-200 and TC-201 (WI-0001 phase 6, RD-05).

DEPLOYMENT TOOLING, NOT APPLICATION CODE. Standard library only, written for Python 3.8 or later
(no walrus operator, no `X | Y` types, no `match`, no newer library function; checked by reading, not
by running). It runs on the workstation on the LAN, not on the NAS. It has not been run. The person reviews it before running it, on a client machine (the workstation, or the
shaped-link machine of TC-148), against the public address. It reads nothing but the file written
by seed_load_data.py (mode 0600, holds the generated password: never paste it) and prints only
timings, counts and status codes: never a password, cookie or token.

    python timing.py list   --base https://tracker.visalia.ch:8443 --creds <LOAD_DIR>/seed-output.txt
    python timing.py mixed  --base ... --creds ... --users 20 --minutes 10 [--upload-file F]
    python timing.py upload --base ... --creds ... --file <10,000,000-byte image> --count 10

list    TC-199. One Reporter signs in and opens /items/ --count times (default 200), one after the
        other. For each request it times the HTML document, and the document plus every
        same-site /static/ file it links, fetched one after the other without a cache (a first
        visit). The second figure is an upper bound of "time to first complete render"; the
        person confirms the figure of the record with the browser's developer tools on a sample
        of 10. Prints n, median, p95 (nearest rank), max for both.
mixed   TC-200 and TC-201. --users sessions (default 20) run for --minutes (default 10). Each
        user signs in (one at a time: the app allows two Argon2id checks at once and answers 429 to
        a third, so the script retries) and then repeats, with a pause of 0.5 to 1.5 s: list,
        filtered list, one item page, and for Triagers a capture of a new item (POST /items/new)
        and a priority change (POST /items/<id>/priority, each user on its own items, so no 409).
        With --upload-file a Triager also uploads that file now and then (TC-201 only; not TC-200).
        Prints, per kind of request, n, median, p95, max, and the count of answers that are not
        2xx or the expected 302. Zero failures is part of TC-201.
upload  TC-148. A Triager uploads --file (the person's valid image of exactly 10,000,000 bytes)
        to --count different items without attachments, and times from the start of the POST to
        the answer of the item page that lists the new attachment. Prints each time, the
        maximum, and MB/s. The 10 Mbit/s link is the person's setup, not this script's. The app
        allows 30 uploads an hour per user: stay under it.

What it leaves behind: new items "LOADTEST ..." (mixed), priority changes, and attachments
(upload). They are in dbdata and attachments and are removed by "docker compose down --volumes"
of the rollback plan (R-4). It makes no other change.
"""

import argparse
import http.client
import json
import math
import random
import re
import ssl
import statistics
import sys
import threading
import time
import uuid
from urllib.parse import urlencode, urlsplit

CSRF_META = re.compile(r'<meta name="csrf-token" content="([^"]+)">')
VERSION = re.compile(r'name="version" value="(\d+)"')
STATIC = re.compile(r'(?:href|src)="(/static/[^"]+)"')
INLINE = re.compile(r'/attachments/\d+/inline"')
RESULT_LINE = "LOAD_SEED_RESULT "


class Session:
    def __init__(self, base):
        parts = urlsplit(base)
        self.host = parts.hostname
        self.port = parts.port or 443
        self.origin = f"https://{parts.hostname}:{self.port}" if parts.port else f"https://{parts.hostname}"
        self.cookies = {}
        self.context = ssl.create_default_context()

    def request(self, method, path, body=None, headers=None, form=None):
        sent = dict(headers or {})
        if form is not None:
            body = urlencode(form).encode()
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        if self.cookies:
            sent["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if method == "POST":
            sent["Origin"] = self.origin
        connection = http.client.HTTPSConnection(
            self.host, self.port, timeout=120, context=self.context
        )
        started = time.perf_counter()
        try:
            connection.request(method, path, body=body, headers=sent)
            response = connection.getresponse()
            data = response.read()
            received = response.getheaders()
            status = response.status
        finally:
            connection.close()
        elapsed = time.perf_counter() - started
        for key, value in received:
            if key.lower() == "set-cookie":
                pair = value.split(";", 1)[0]
                name, _, cookie = pair.partition("=")
                if cookie:
                    self.cookies[name.strip()] = cookie.strip()
        location = next((v for k, v in received if k.lower() == "location"), None)
        return status, location, data.decode("utf-8", "replace"), elapsed

    def token(self, path):
        status, _, text, _ = self.request("GET", path)
        found = CSRF_META.search(text)
        if status != 200 or found is None:
            raise RuntimeError(f"no CSRF token on {path} (status {status})")
        return found.group(1)

    def login(self, name, password):
        for _ in range(30):
            token = self.token("/login")
            status, location, _, _ = self.request(
                "POST",
                "/login",
                form={"login_name": name, "password": password, "csrfmiddlewaretoken": token},
            )
            if status == 302 and location and "/login" not in location:
                return
            if status == 429:
                time.sleep(2)
                continue
            raise RuntimeError(f"login of {name} answered {status}")
        raise RuntimeError(f"login of {name} kept answering 429")


def load_creds(paths):
    """Reads one or more seed output files (the first run, then the LOAD_EXTEND run). The password
    and the accounts come from the file that has them; a later file replaces the item lists."""
    merged = {}
    for path in paths:
        found = None
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.startswith(RESULT_LINE):
                    found = json.loads(line[len(RESULT_LINE):])
        if found is None:
            raise SystemExit(f"no LOAD_SEED_RESULT line in {path}")
        for key, value in found.items():
            if value is not None:
                merged[key] = value
    if "password" not in merged or "users" not in merged:
        raise SystemExit("no seed file holds the password and the accounts")
    return merged


def p95(values):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def summary(label, values):
    if not values:
        print(f"{label}: n=0")
        return
    print(
        f"{label}: n={len(values)} median={statistics.median(values) * 1000:.0f} ms "
        f"p95={p95(values) * 1000:.0f} ms max={max(values) * 1000:.0f} ms"
    )


def multipart(path_name, data, token):
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"csrfmiddlewaretoken\"\r\n\r\n{token}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{path_name}\"\r\n"
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head + data + tail, {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def pick(creds, role):
    names = [u["login"] for u in creds["users"] if u["role"] == role]
    return names[0]


def cmd_list(args):
    creds = load_creds(args.creds)
    session = Session(args.base)
    session.login(pick(creds, "Reporter"), creds["password"])
    document, complete = [], []
    failures = 0
    for _ in range(args.count):
        status, _, text, elapsed = session.request("GET", "/items/")
        if status != 200:
            failures += 1
            continue
        total = elapsed
        for path in sorted(set(STATIC.findall(text))):
            total += session.request("GET", path)[3]
        document.append(elapsed)
        complete.append(total)
    summary("document", document)
    summary("document plus static files", complete)
    print(f"failures: {failures}")
    return 0 if failures == 0 else 1


def cmd_upload(args):
    creds = load_creds(args.creds)
    with open(args.file, "rb") as handle:
        data = handle.read()
    if len(data) != 10_000_000:
        raise SystemExit(f"the file has {len(data)} bytes, TC-148 needs exactly 10000000")
    session = Session(args.base)
    session.login(pick(creds, "Triager"), creds["password"])
    free = creds["items_free_of_files"]
    if len(free) < args.count:
        raise SystemExit("not enough items without attachments in the seed result")
    times, failures = [], 0
    for item_id in free[: args.count]:
        before = len(INLINE.findall(session.request("GET", f"/items/{item_id}/")[2]))
        token = session.token(f"/items/{item_id}/")
        body, headers = multipart("load.jpg", data, token)
        started = time.perf_counter()
        status, location, _, _ = session.request(
            "POST", f"/items/{item_id}/attachments", body=body, headers=headers
        )
        after = before
        if status in (200, 302):
            page = session.request("GET", location if location else f"/items/{item_id}/")
            after = len(INLINE.findall(page[2]))
        elapsed = time.perf_counter() - started
        ok = status in (200, 302) and after == before + 1
        failures += 0 if ok else 1
        times.append(elapsed)
        print(f"item {item_id}: status {status} listed={'yes' if ok else 'NO'} {elapsed:.1f} s")
    print(
        f"max {max(times):.1f} s, all at most 30 s: {'yes' if max(times) <= 30 else 'NO'}, "
        f"about {10.0 / (sum(times) / len(times)):.2f} MB/s, failures {failures}"
    )
    return 0 if failures == 0 and max(times) <= 30 else 1


def worker(index, args, creds, deadline, stats, lock):
    triagers = [u["login"] for u in creds["users"] if u["role"] == "Triager"]
    reporters = [u["login"] for u in creds["users"] if u["role"] == "Reporter"]
    is_triager = index < len(triagers)
    name = triagers[index] if is_triager else reporters[(index - len(triagers)) % len(reporters)]
    own_items = [i for i in creds["items"] if i % args.users == index]
    upload = None
    if args.upload_file and is_triager:
        with open(args.upload_file, "rb") as handle:
            upload = handle.read()
    session = Session(args.base)
    rng = random.Random(index)
    counter = 0

    def record(kind, status, elapsed, expected):
        with lock:
            stats.setdefault(kind, []).append(elapsed)
            if status not in expected:
                stats.setdefault("FAIL " + kind, []).append(status)

    try:
        session.login(name, creds["password"])
    except RuntimeError as exc:
        with lock:
            stats.setdefault("FAIL login", []).append(str(exc))
        return
    while time.time() < deadline:
        counter += 1
        choice = rng.random()
        if choice < 0.35:
            status, _, _, elapsed = session.request("GET", "/items/")
            record("list", status, elapsed, (200,))
        elif choice < 0.5:
            status, _, _, elapsed = session.request("GET", "/items/?type=requirement")
            record("filtered list", status, elapsed, (200,))
        elif choice < 0.8 and own_items:
            item_id = rng.choice(own_items)
            status, _, _, elapsed = session.request("GET", f"/items/{item_id}/")
            record("item page", status, elapsed, (200,))
        elif is_triager and choice < 0.9:
            token = session.token("/items/new")
            status, _, _, elapsed = session.request(
                "POST",
                "/items/new",
                form={
                    "type": "requirement",
                    "title": f"LOADTEST mixed {index}-{counter}",
                    "description": "generated load-test data",
                    "priority": "Medium",
                    "csrfmiddlewaretoken": token,
                },
            )
            record("capture", status, elapsed, (302,))
        elif is_triager and own_items and choice < 0.97:
            item_id = rng.choice(own_items)
            page = session.request("GET", f"/items/{item_id}/")[2]
            found, tokens = VERSION.search(page), CSRF_META.search(page)
            if found and tokens:
                status, _, _, elapsed = session.request(
                    "POST",
                    f"/items/{item_id}/priority",
                    form={
                        "priority": "High" if counter % 2 else "Medium",
                        "version": found.group(1),
                        "csrfmiddlewaretoken": tokens.group(1),
                    },
                )
                record("priority change", status, elapsed, (200, 302))
        elif upload is not None and creds["items_free_of_files"]:
            item_id = creds["items_free_of_files"][(index * 7 + counter) % len(creds["items_free_of_files"])]
            token = session.token(f"/items/{item_id}/")
            body, headers = multipart("load.jpg", upload, token)
            status, _, _, elapsed = session.request(
                "POST", f"/items/{item_id}/attachments", body=body, headers=headers
            )
            record("upload", status, elapsed, (200, 302, 400))
        time.sleep(rng.uniform(0.5, 1.5))


def cmd_mixed(args):
    creds = load_creds(args.creds)
    if args.users > len(creds["users"]):
        raise SystemExit("--users is larger than the number of seeded accounts")
    deadline = time.time() + args.minutes * 60
    stats, lock = {}, threading.Lock()
    threads = []
    for index in range(args.users):
        thread = threading.Thread(target=worker, args=(index, args, creds, deadline, stats, lock))
        thread.start()
        threads.append(thread)
        time.sleep(1.5)  # one login at a time
    for thread in threads:
        thread.join()
    non_upload = []
    for kind, values in sorted(stats.items()):
        if kind.startswith("FAIL"):
            continue
        summary(kind, values)
        if kind != "upload":
            non_upload += values
    summary("all requests except uploads", non_upload)
    failures = sum(len(v) for k, v in stats.items() if k.startswith("FAIL"))
    for kind, values in sorted(stats.items()):
        if kind.startswith("FAIL"):
            print(f"{kind}: {len(values)} (statuses {sorted(set(map(str, values)))})")
    print(f"failures: {failures}")
    return 0 if failures == 0 else 1


def main():
    top = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = top.add_subparsers(dest="command", required=True)
    for name in ("list", "mixed", "upload"):
        one = sub.add_parser(name)
        one.add_argument("--base", required=True, help="https://tracker.visalia.ch:8443")
        one.add_argument("--creds", required=True, nargs="+", help="seed output file(s), first run first")
        if name == "list":
            one.add_argument("--count", type=int, default=200)
        if name == "mixed":
            one.add_argument("--users", type=int, default=20)
            one.add_argument("--minutes", type=float, default=10)
            one.add_argument("--upload-file")
        if name == "upload":
            one.add_argument("--file", required=True)
            one.add_argument("--count", type=int, default=10)
    args = top.parse_args()
    return {"list": cmd_list, "mixed": cmd_mixed, "upload": cmd_upload}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
