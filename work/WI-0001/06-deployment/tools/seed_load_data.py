"""Seeds throw-away load-test data on the NAS stack (WI-0001 phase 6, RD-05; TC-148, TC-199 to TC-201).

DEPLOYMENT TOOLING, NOT APPLICATION CODE. It is not in the images, not in the repository's code
paths, and it has not been run. The person reviews it before running it. It is run once, in Stage A
only, through the app's own shell, as the app account (the same way .github/scripts/seed_stack.sh
runs seed_stack.py), so every constraint of the schema and the app's own file functions apply:

    umask 077
    docker compose exec -T -e LOAD_USERS=50 -e LOAD_ITEMS=2000 -e LOAD_ATTACH_BYTES=0 \
        app python manage.py shell < 06-deployment/tools/seed_load_data.py \
        > <LOAD_DIR>/seed-output.txt 2> <LOAD_DIR>/seed-progress.txt

What it creates (all of it generated; no real person, no real address):
  * LOAD_USERS accounts (default 50), login names "loadtest-tri-NN" (5 Triagers) and
    "loadtest-rep-NN" (the rest, Reporters). Role Reporter or Triager only: no Admin, no TOTP.
    Every account has the same generated password; it is hashed once and the plain value goes
    ONLY to standard output, line "LOAD_SEED_RESULT {json}", which the caller keeps in a file of
    mode 0600. Do not paste that file. The progress lines on standard error hold no secret.
  * LOAD_ITEMS items (default 2000), type "requirement", priority Medium, created through
    items.service.capture by the account loadtest-tri-00, titles starting "LOADTEST ".
  * LOAD_ATTACH_BYTES in total (default 0) of attachment files of LOAD_ATTACH_FILE_BYTES each
    (default 5000000), at most 5 per item (the app's limit), written with the app's own
    attachments.files functions. The files are random bytes behind a PNG signature, not images;
    they exist to fill the volume and the backup, not to be decoded.

How the rehearsal removes it: everything above lives in the volumes dbdata (accounts, items,
attachment rows) and attachments (files). "docker compose down --volumes --remove-orphans" of the
rollback plan (R-4) deletes both. The file with the generated password is kept by the person
outside the repository and is deleted at R-6. Nothing here touches the backup folder.

It refuses to run when any account "loadtest-*" exists, except with LOAD_EXTEND=1, which creates no
account and adds LOAD_ITEMS more items and the attachment files (the second run of Stage A:
LOAD_USERS is ignored, the output has "password": null and "users": null, and the first run's
file keeps the password). Each run writes its own output file; timing.py reads both.
"""

import json
import os
import secrets
import sys
import uuid

from django.db import transaction

from accounts.models import User
from accounts.passwords import hash_password
from attachments import files
from attachments.models import Attachment
from items import service

PREFIX = "loadtest"
MAX_PER_ITEM = 5  # attachments.service.MAX_ATTACHMENTS
TRIAGERS = 5


def progress(text):
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


users_n = int(os.environ.get("LOAD_USERS", "50"))
items_n = int(os.environ.get("LOAD_ITEMS", "2000"))
attach_bytes = int(os.environ.get("LOAD_ATTACH_BYTES", "0"))
file_bytes = int(os.environ.get("LOAD_ATTACH_FILE_BYTES", "5000000"))
if users_n < TRIAGERS + 1 or items_n < 1 or file_bytes < 100:
    raise RuntimeError("LOAD_USERS must be at least 6, LOAD_ITEMS at least 1")
extend = os.environ.get("LOAD_EXTEND") == "1"
exists = User.objects.filter(login_name__startswith=PREFIX + "-").exists()
if exists and not extend:
    raise RuntimeError("accounts loadtest-* exist already: nothing was created (LOAD_EXTEND=1 adds items only)")
if extend and not exists:
    raise RuntimeError("LOAD_EXTEND=1 needs the accounts of an earlier run")

# 1. Accounts (skipped with LOAD_EXTEND=1: the second run of Stage A adds items and files to reach
#    10,000 items and 5 GB for TC-201; the password stays in the file of the first run)
password = None
logins = []
objects = []
if extend:
    objects = [User.objects.get(login_name=f"{PREFIX}-tri-00")]
else:
    password = secrets.token_urlsafe(24)
    hashed = hash_password(password)  # one hash for all: Argon2id is slow on this CPU
    for number in range(users_n):
        if number < TRIAGERS:
            role, login = "Triager", f"{PREFIX}-tri-{number:02d}"
        else:
            role, login = "Reporter", f"{PREFIX}-rep-{number - TRIAGERS:02d}"
        user = User.objects.create(
            login_name=login,
            display_name=f"Load {login}",
            role=role,
            is_enabled=True,
            must_change_password=False,
            password=hashed,
            totp_secret_enc=None,
            failed_login_count=0,
            locked_until=None,
        )
        logins.append({"login": login, "role": role})
        objects.append(user)
    progress(f"accounts created: {users_n}")

# 2. Items, by the app's own service, as the first Triager
creator = objects[0]
item_ids = []
for number in range(items_n):
    with transaction.atomic():
        item = service.capture(
            creator,
            {
                "type": "requirement",
                "title": f"LOADTEST item {number:05d} {secrets.token_hex(3)}",
                "description": "generated load-test data",
                "priority": "Medium",
            },
        )
    item_ids.append(int(item.pk))
    if (number + 1) % 500 == 0:
        progress(f"items created: {number + 1}")
progress(f"items created: {items_n}")

# 3. Attachment files and rows, at most 5 per item, on the first items only
files_n = attach_bytes // file_bytes
with_files = []
if files_n:
    needed_items = -(-files_n // MAX_PER_ITEM)
    if needed_items > len(item_ids):
        raise RuntimeError("LOAD_ATTACH_BYTES needs more items: raise LOAD_ITEMS")
    block = secrets.token_bytes(1_000_000)
    for number in range(files_n):
        item_id = item_ids[number // MAX_PER_ITEM]
        token = uuid.uuid4()
        data = b"\x89PNG\r\n\x1a\n" + (block * (file_bytes // len(block) + 1))[: file_bytes - 8]
        part = files.write_part(token, data)
        files.move_into_place(part, files.final_path(token, 1))
        Attachment.objects.create(
            item_id=item_id,
            uuid=token,
            format_code=1,
            size_bytes=len(data),
            uploaded_by=creator,
        )
        if item_id not in with_files:
            with_files.append(item_id)
        if (number + 1) % 100 == 0:
            progress(f"attachment files written: {number + 1}")
    progress(f"attachment files written: {files_n}, {files_n * file_bytes} bytes")

with_files_set = set(with_files)
free_items = [i for i in item_ids if i not in with_files_set]
print(
    "LOAD_SEED_RESULT "
    + json.dumps(
        {
            "password": password,
            "users": logins or None,
            "items": item_ids[-300:],
            "items_free_of_files": free_items[-300:],
            "items_with_files": with_files[:50],
            "counts": {"users": users_n, "items": items_n, "files": files_n},
        }
    )
)
progress("done; the line LOAD_SEED_RESULT on standard output holds the password: keep it, never paste it")
