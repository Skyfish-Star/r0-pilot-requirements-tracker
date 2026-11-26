"""Seeds the CI stack with test users and items; run by seed_stack.sh in ``manage.py shell``.

It uses the app's own models and services under the real app database account, so every
constraint of the schema applies. Every password and TOTP secret is generated here, for this run
only, and printed in one ``SEED_RESULT`` line that seed_stack.sh keeps in the runner's folder.
"""

import json
import secrets
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from accounts import crypto, totp
from accounts.models import User
from accounts.passwords import hash_password
from attachments import files
from attachments.models import Attachment
from items import service


def make_user(key, role, *, totp_enabled=False, enabled=True, locked=False):
    password = secrets.token_urlsafe(24)
    secret = totp.new_secret() if totp_enabled else None
    user = User.objects.create(
        login_name=f"stack-{key}-{secrets.token_hex(3)}",
        display_name=f"Stack {key} {secrets.token_hex(3)}",
        role=role,
        is_enabled=enabled,
        must_change_password=False,
        password=hash_password(password),
        totp_secret_enc=crypto.encrypt(secret) if secret else None,
        failed_login_count=5 if locked else 0,
        locked_until=timezone.now() + timedelta(days=1) if locked else None,
    )
    return user, {
        "id": int(user.pk),
        "login": user.login_name,
        "display": user.display_name,
        "password": password,
        "totp": secret,
    }


users = {}
objects = {}
for key, role, extra in (
    ("adm", "Admin", {"totp_enabled": True}),
    ("tri", "Triager", {}),
    ("rep", "Reporter", {}),
    ("rep2", "Reporter", {}),
    ("dis", "Reporter", {"enabled": False}),
    ("lock", "Reporter", {"locked": True}),
    # The browser tests have their own accounts: the stack tests change the ones above (a
    # password change, failed logins, locks), and nothing else touches these four.
    ("adm_e2e", "Admin", {"totp_enabled": True}),
    ("tri_e2e", "Triager", {}),
    ("rep_e2e", "Reporter", {}),
    ("rep2_e2e", "Reporter", {}),
    # The DAST runs (ZAP baseline, VD-05) sign in as these two and nothing else uses them: a
    # Reporter without a second step, and an Admin with TOTP for the admin pages.
    ("dast_user", "Reporter", {}),
    ("dast_admin", "Admin", {"totp_enabled": True}),
):
    objects[key], users[key] = make_user(key, role, **extra)

item_ids = []
for number in range(3):
    with transaction.atomic():
        item = service.capture(
            objects["adm"],
            {
                "type": "requirement",
                "title": f"Stack item {number} {secrets.token_hex(3)}",
                "description": "generated",
                "priority": "Medium",
            },
        )
        item_ids.append(int(item.pk))

token = uuid.uuid4()
path = files.final_path(token, 1)
path.parent.mkdir(exist_ok=True)
png = b"\x89PNG\r\n\x1a\n generated"
path.write_bytes(png)
attachment = Attachment.objects.create(
    item_id=item_ids[0],
    uuid=token,
    format_code=1,
    size_bytes=len(png),
    uploaded_by=objects["adm"],
)

print(
    "SEED_RESULT "
    + json.dumps(
        {
            "users": users,
            "items": item_ids,
            "attachment": {"item": item_ids[0], "id": int(attachment.pk)},
        }
    )
)
