"""INC-11 tests: delivery, removal and the attachments panel (API-019 to API-021; MOD-007).

TC-100, TC-144 to TC-146, TC-280, TC-333 and TC-346 are the planned cases; the other tests have no
TC and check what INC-11 builds around them: each response header, the 404 cases, the purge
queue, the checks on the locked rows, the panel, and the CSRF proof of the panel's forms. They
need MariaDB, so they run in CI (CD-01) and are deselected locally with ``-m "not db"``.
Test hooks are the ones of INC-10 (``attachments_support``): a worker stub and a temporary
attachment root. Every value is generated.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import User
from accounts_support import csrf_token_of, make_user, new_client, notice_area, signed_in_client
from admin_support import make_admin
from attachments import files, imgclient, quota, service
from attachments.models import Attachment, PurgeQueueEntry
from attachments_support import (
    FORMAT_NAMES,
    Background,
    WorkerStub,
    add_attachments,
    png,
    stored,
    upload,
)
from audit.models import AuditLog
from items.models import Item
from items_support import edit, ensure_levels, make_item
from tracker.errors import MESSAGES
from tracker.messages import TEXT

pytestmark = [
    pytest.mark.db,
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("clean_ops_tables"),
    pytest.mark.urls("urls_accounts"),
]

SANDBOX = "default-src 'none'; sandbox"
REMOVED = TEXT["msg.attachment_removed"]
UPLOADED = TEXT["msg.attachment_uploaded"]
FORBIDDEN = MESSAGES["msg.err_403"]
NOT_FOUND = MESSAGES["msg.err_404"]


@pytest.fixture(autouse=True)
def priority_levels(transactional_db: None) -> None:
    ensure_levels()


@pytest.fixture(autouse=True)
def volume(settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A temporary attachment root; the worker socket names a file that does not exist."""
    root = tmp_path / "attachments"
    (root / "incoming").mkdir(parents=True)
    locks = tmp_path / "locks"
    locks.mkdir()
    settings.TRACKER_ATTACHMENT_ROOT = str(root)
    settings.TRACKER_UPLOAD_LOCK_DIR = str(locks)
    settings.TRACKER_IMGWORKER_SOCKET = str(tmp_path / "absent.sock")
    monkeypatch.setattr(quota, "free_bytes", lambda: 50_000_000_000)
    yield root


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> WorkerStub:
    stub = WorkerStub()
    monkeypatch.setattr(imgclient, "process", stub)
    return stub


def client_for(user: User, **kwargs: Any) -> Any:
    return signed_in_client(user, raise_request_exception=False, **kwargs)


def reporter(prefix: str = "rep") -> User:
    return make_user("Reporter", prefix=prefix)


def triager(prefix: str = "tri") -> User:
    return make_user("Triager", prefix=prefix)


def body_of(response: Any) -> str:
    return str(response.content.decode())


def urls(item: Item, attachment: Attachment) -> tuple[str, str, str]:
    base = f"/items/{item.pk}/attachments/{attachment.pk}"
    return f"{base}/inline", f"{base}/download", f"{base}/remove"


def queued(attachment: Attachment) -> list[PurgeQueueEntry]:
    return list(PurgeQueueEntry.objects.filter(attachment_uuid=attachment.uuid))


def audit_rows(action: str) -> list[AuditLog]:
    return list(AuditLog.objects.filter(action=action).order_by("id"))


def only_attachment(item: Item) -> Attachment:
    return Attachment.objects.get(item_id=item.pk)


def assert_fragment(response: Any, status: int, text: str) -> None:
    assert response.status_code == status
    assert response["X-Error-Fragment"] == "1"
    body = body_of(response)
    assert "<html" not in body and text in body


# --- TC-144 and the headers of API-019 and API-020 ----------------------------------------------


@pytest.mark.tc("TC-144")
def test_every_role_gets_200_and_the_image_bytes_from_the_inline_and_download_urls() -> None:
    rep, rep2 = reporter("rep"), reporter("rep2")
    item = make_item(rep)
    attachment, data = stored(item, rep)
    inline, download, _ = urls(item, attachment)
    for user in (rep, triager(), make_admin(), rep2):
        client = client_for(user)
        for url in (inline, download):
            response = client.get(url)
            assert response.status_code == 200, (user.role, url)
            assert response.content == data


@pytest.mark.tc("TC-139")
def test_the_inline_route_sends_the_headers_of_api_019() -> None:
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    response = client_for(triager()).get(urls(item, attachment)[0])
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Disposition"] == "inline"
    assert response["Content-Security-Policy"] == SANDBOX  # not the page policy
    assert response["Cache-Control"] == "no-store"
    assert response["Referrer-Policy"] == "no-referrer"
    assert str(attachment.uuid) not in str(response.headers)


@pytest.mark.tc("TC-139")
def test_the_download_route_sends_the_headers_of_api_020_with_a_generated_name() -> None:
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    response = client_for(triager()).get(urls(item, attachment)[1])
    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert (
        response["Content-Disposition"] == f'attachment; filename="attachment-{attachment.pk}.png"'
    )
    assert response["Content-Security-Policy"] == SANDBOX
    assert response["Cache-Control"] == "no-store"
    assert str(attachment.uuid) not in str(response.headers)


@pytest.mark.parametrize(
    ("code", "content_type", "extension"),
    [
        (1, "image/png", "png"),
        (2, "image/jpeg", "jpg"),
        (3, "image/webp", "webp"),
        (4, "image/gif", "gif"),
    ],
)
def test_each_stored_format_has_its_allowlisted_type_and_extension(
    code: int, content_type: str, extension: str
) -> None:
    rep = reporter()
    item = make_item(rep)
    attachment, data = stored(item, rep, format_code=code)
    inline, download, _ = urls(item, attachment)
    client = client_for(rep)
    assert client.get(inline)["Content-Type"] == content_type
    response = client.get(download)
    assert response["Content-Type"] == content_type and response.content == data
    assert response["Content-Disposition"] == (
        f'attachment; filename="attachment-{attachment.pk}.{extension}"'
    )


def test_the_type_comes_from_the_stored_format_not_from_the_bytes_or_a_name() -> None:
    """A row that says PNG is served as image/png whatever the file holds (no sniffing)."""
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep, format_code=1, data=b"<html><script>alert(1)</script>")
    response = client_for(rep).get(urls(item, attachment)[0])
    assert response["Content-Type"] == "image/png"
    assert response["X-Content-Type-Options"] == "nosniff"


def test_a_successful_delivery_is_not_audited_and_changes_nothing() -> None:
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    before = (AuditLog.objects.count(), Item.objects.get(pk=item.pk).updated_at)
    client = client_for(rep)
    for url in urls(item, attachment)[:2]:
        assert client.get(url).status_code == 200
    assert (AuditLog.objects.count(), Item.objects.get(pk=item.pk).updated_at) == before


def test_delivery_answers_404_for_every_case_without_a_file_or_a_match(volume: Path) -> None:
    rep = reporter()
    item, other = make_item(rep), make_item(rep)
    attachment, _ = stored(item, rep)
    removed, _ = stored(item, rep)
    Attachment.objects.filter(pk=removed.pk).update(removed_at=timezone.now(), removed_by_id=rep.pk)
    gone, _ = stored(item, rep)
    files.final_path(gone.uuid, gone.format_code).unlink()
    client = client_for(triager())
    base = f"/items/{item.pk}/attachments"
    for kind in ("inline", "download"):
        # an ID of an attachment under another item, an unknown attachment, an unknown item
        assert (
            client.get(f"/items/{other.pk}/attachments/{attachment.pk}/{kind}").status_code == 404
        )
        assert client.get(f"{base}/999999/{kind}").status_code == 404
        assert client.get(f"/items/999999/attachments/{attachment.pk}/{kind}").status_code == 404
        # a removed row is 404 even though its file is still on disk
        assert files.final_path(removed.uuid, removed.format_code).is_file()
        assert client.get(f"{base}/{removed.pk}/{kind}").status_code == 404
        # a committed row whose file is missing: the generic 404 with the message and error ID
        missing = client.get(f"{base}/{gone.pk}/{kind}")
        assert missing.status_code == 404 and NOT_FOUND in body_of(missing)
        assert re.search(r"Error ID: <code>[0-9a-f]+</code>", body_of(missing))
        assert "<html" in body_of(missing)  # not a fragment: this is not an HTMX request


def test_delivery_needs_a_session_and_accepts_only_get() -> None:
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    inline, download, _ = urls(item, attachment)
    anonymous = new_client(raise_request_exception=False)
    for url in (inline, download):
        response = anonymous.get(url)
        assert response.status_code == 302 and response["Location"].startswith("/login")
    client = client_for(rep)
    for url in (inline, download):
        assert client.post(url).status_code == 405
    assert client.get(urls(item, attachment)[2]).status_code == 405  # the uploader may remove


def test_the_path_is_built_from_the_stored_row_only(
    volume: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    seen: list[tuple[Any, int]] = []
    real = files.final_path

    def spy(token: Any, format_code: int) -> Path:
        seen.append((token, format_code))
        return real(token, format_code)

    monkeypatch.setattr(files, "final_path", spy)
    client = client_for(rep)
    assert client.get(urls(item, attachment)[0] + "?name=../../etc/passwd").status_code == 200
    assert seen == [(attachment.uuid, attachment.format_code)]


# --- TC-145, TC-280: removal --------------------------------------------------------------------


@pytest.mark.tc("TC-145")
def test_a_removed_attachment_is_not_listed_both_urls_are_404_and_the_purge_queue_holds_it(
    worker: WorkerStub,
) -> None:
    rep, tri = reporter(), triager()
    item = make_item(rep)
    assert upload(client_for(rep), item, png()).status_code == 302
    attachment = only_attachment(item)
    inline, download, remove = urls(item, attachment)
    assert f"/attachments/{attachment.pk}/inline" in body_of(
        client_for(rep).get(f"/items/{item.pk}/")
    )

    response = client_for(tri).post(remove)
    assert response.status_code == 302

    page = body_of(client_for(rep).get(f"/items/{item.pk}/"))
    assert f"/attachments/{attachment.pk}/" not in page and TEXT["msg.no_attachments"] in page
    for client in (client_for(rep), client_for(tri)):
        assert client.get(inline).status_code == 404 and client.get(download).status_code == 404
    entries = queued(attachment)
    assert [(entry.attachment_uuid, entry.format_code) for entry in entries] == [
        (attachment.uuid, attachment.format_code)
    ]
    attachment.refresh_from_db()
    assert attachment.removed_at is not None and attachment.removed_by_id == tri.pk
    # The file stays: only the purge job deletes it, 48 hours later (DAT-006).
    assert files.final_path(attachment.uuid, attachment.format_code).is_file()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT TIMESTAMPDIFF(HOUR, queued_at, purge_after) FROM "
            "`tracker_ops`.`attachment_purge_queue` WHERE attachment_uuid = %s",
            [str(attachment.uuid)],
        )
        assert cursor.fetchone()[0] == 48


def test_a_removal_is_audited_with_the_attachment_and_changes_the_item_date(clock: Any) -> None:
    rep, tri = reporter(), triager()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    clock.advance(minutes=3)
    assert client_for(tri).post(urls(item, attachment)[2]).status_code == 302
    rows = audit_rows("attachment_remove")
    assert len(rows) == 1
    entry = rows[0]
    assert (entry.actor_user_id, entry.target_type, entry.target_id) == (
        tri.pk,
        "attachment",
        attachment.pk,
    )
    assert (entry.outcome, entry.detail) == ("success", None)
    stored_item = Item.objects.get(pk=item.pk)
    assert stored_item.updated_at == clock.current and stored_item.version == item.version


def test_removing_one_attachment_keeps_the_file_and_the_listing_of_the_others() -> None:
    rep, tri = reporter(), triager()
    item = make_item(rep)
    first, first_data = stored(item, rep)
    second, second_data = stored(item, rep)
    assert client_for(tri).post(urls(item, first)[2]).status_code == 302
    assert files.final_path(first.uuid, first.format_code).read_bytes() == first_data
    assert files.final_path(second.uuid, second.format_code).read_bytes() == second_data
    assert client_for(rep).get(urls(item, second)[0]).content == second_data
    assert queued(second) == []
    assert PurgeQueueEntry.objects.count() == 1


@pytest.mark.tc("TC-280")
def test_a_plain_removal_redirects_to_the_item_page_that_shows_the_notice_once() -> None:
    tri = triager()
    item = make_item(reporter())
    attachment, _ = stored(item, tri)
    client = client_for(tri)
    response = client.post(urls(item, attachment)[2])
    assert response.status_code == 302
    assert response["Location"] == f"/items/{item.pk}/?notice=attachment_removed"
    page = body_of(client.get(response["Location"]))
    assert page.count(REMOVED) == 1
    assert REMOVED in notice_area(page)


def test_an_htmx_removal_answers_the_panel_with_the_notice() -> None:
    tri = triager()
    item = make_item(reporter())
    first, _ = stored(item, tri)
    second, _ = stored(item, tri)
    response = client_for(tri).post(urls(item, first)[2], HTTP_HX_REQUEST="true")
    assert response.status_code == 200 and "X-Error-Fragment" not in response
    body = body_of(response)
    assert "<html" not in body and "HX-Redirect" not in response
    assert body.count(REMOVED) == 1 and 'hx-swap-oob="outerHTML"' in body
    assert 'id="attachments-panel"' in body and "(1 of 5)" in body
    assert f"/attachments/{first.pk}/" not in body and f"/attachments/{second.pk}/inline" in body
    assert response["Cache-Control"] == "no-store"


def test_a_second_removal_and_the_removal_of_an_unknown_or_foreign_attachment_are_404() -> None:
    tri = triager()
    rep = reporter()
    item, other = make_item(rep), make_item(rep)
    attachment, _ = stored(item, rep)
    client = client_for(tri)
    assert client.get(f"/items/{item.pk}/attachments/{attachment.pk}/remove").status_code == 405
    assert client.post(f"/items/{other.pk}/attachments/{attachment.pk}/remove").status_code == 404
    assert client.post(f"/items/{item.pk}/attachments/999999/remove").status_code == 404
    assert client.post(urls(item, attachment)[2]).status_code == 302
    assert client.post(urls(item, attachment)[2]).status_code == 404
    assert PurgeQueueEntry.objects.count() == 1 and len(audit_rows("attachment_remove")) == 1
    # No 403 audit entry for a 404: nothing was refused by the policy.
    assert audit_rows("access_denied") == []


def test_the_loser_of_a_removal_race_gets_404_and_nothing_is_queued_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other removal commits after the loader read the row and before the locked read."""
    tri, adm = triager(), make_admin()
    item = make_item(reporter())
    attachment, _ = stored(item, tri)
    real_remove = service.remove

    def racing(user: Any, item_id: int, attachment_id: int) -> None:
        def other() -> None:
            with transaction.atomic():
                real_remove(adm, item_id, attachment_id)

        Background(other).result()  # committed on its own connection before this one locks
        real_remove(user, item_id, attachment_id)

    monkeypatch.setattr(service, "remove", racing)
    response = client_for(tri).post(urls(item, attachment)[2])
    assert response.status_code == 404
    attachment.refresh_from_db()
    assert attachment.removed_by_id == adm.pk
    assert PurgeQueueEntry.objects.count() == 1
    assert [row.actor_user_id for row in audit_rows("attachment_remove")] == [adm.pk]


# --- TC-146, TC-346: who may remove ------------------------------------------------------------


@pytest.mark.tc("TC-146")
def test_the_uploader_removes_while_new_and_is_refused_after_the_item_left_new_or_completed(
    worker: WorkerStub,
) -> None:
    rep, asg, tri = reporter("rep"), reporter("asg"), triager()
    own = make_item(rep)
    assigned = make_item(rep, status="In progress", assignee=asg)
    rep_client, asg_client = client_for(rep), client_for(asg)
    assert upload(rep_client, own, png()).status_code == 302
    assert upload(rep_client, own, png()).status_code == 302
    assert upload(asg_client, assigned, png()).status_code == 302
    first, second = Attachment.objects.filter(item_id=own.pk).order_by("id")
    (third,) = Attachment.objects.filter(item_id=assigned.pk)

    # REP removes while the item is New: succeeds.
    assert rep_client.post(urls(own, first)[2]).status_code == 302
    first.refresh_from_db()
    assert first.removed_by_id == rep.pk and len(queued(first)) == 1

    # The item moves to In progress: REP is refused, the attachment stays.
    Item.objects.filter(pk=own.pk).update(status="In progress")
    refused = rep_client.post(urls(own, second)[2])
    assert refused.status_code == 403 and FORBIDDEN in body_of(refused)

    # ASG removes after the item is Completed: refused, the attachment stays.
    Item.objects.filter(pk=assigned.pk).update(status="Completed")
    refused = asg_client.post(urls(assigned, third)[2])
    assert refused.status_code == 403 and FORBIDDEN in body_of(refused)

    for row in (second, third):
        row.refresh_from_db()
        assert row.removed_at is None and queued(row) == []
        assert files.final_path(row.uuid, row.format_code).is_file()
    denied = audit_rows("access_denied")
    assert [(e.actor_user_id, e.target_type, e.target_id) for e in denied] == [
        (rep.pk, "attachment", second.pk),
        (asg.pk, "attachment", third.pk),
    ]
    assert client_for(tri).post(urls(own, second)[2]).status_code == 302  # staff may always


def test_the_right_is_checked_again_on_the_locked_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """The item leaves New between the policy check and the locked read: 403, nothing queued."""
    rep = reporter()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    real_remove = service.remove

    def late(user: Any, item_id: int, attachment_id: int) -> None:
        Item.objects.filter(pk=item_id).update(status="In progress")
        real_remove(user, item_id, attachment_id)

    monkeypatch.setattr(service, "remove", late)
    response = client_for(rep).post(urls(item, attachment)[2])
    assert response.status_code == 403 and FORBIDDEN in body_of(response)
    attachment.refresh_from_db()
    assert attachment.removed_at is None and queued(attachment) == []
    assert Item.objects.get(pk=item.pk).status == "New"  # rolled back with the request
    entry = audit_rows("access_denied")[0]
    assert (entry.actor_user_id, entry.target_type, entry.target_id) == (
        rep.pk,
        "attachment",
        attachment.pk,
    )


def test_a_reporter_cannot_remove_the_attachment_of_another_user_on_their_new_item() -> None:
    rep, asg = reporter("rep"), reporter("asg")
    item = make_item(rep, status="In progress", assignee=asg)
    attachment, _ = stored(item, asg)
    assert client_for(rep).post(urls(item, attachment)[2]).status_code == 403
    attachment.refresh_from_db()
    assert attachment.removed_at is None


@pytest.mark.tc("TC-346")
def test_a_refused_htmx_removal_is_the_403_fragment_and_the_attachment_stays() -> None:
    rep = reporter()
    item = make_item(rep, status="In progress")
    attachment, _ = stored(item, rep)
    response = client_for(rep).post(urls(item, attachment)[2], HTTP_HX_REQUEST="true")
    assert_fragment(response, 403, FORBIDDEN)
    assert 'id="notice-area"' in body_of(response)
    attachment.refresh_from_db()
    assert attachment.removed_at is None and queued(attachment) == []
    assert files.final_path(attachment.uuid, attachment.format_code).is_file()
    entry = audit_rows("access_denied")[0]
    assert (entry.actor_user_id, entry.target_type, entry.target_id) == (
        rep.pk,
        "attachment",
        attachment.pk,
    )


# --- TC-333: a committed row whose file was never moved into place --------------------------------


@pytest.mark.tc("TC-333")
def test_a_row_whose_rename_failed_is_404_to_deliver_logs_once_and_can_be_removed(
    worker: WorkerStub, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    tri = triager()
    item = make_item(reporter())
    client = client_for(tri)

    def disk_fault(part: Path, final: Path) -> None:
        raise OSError("disk fault")

    caplog.set_level(logging.ERROR)
    with monkeypatch.context() as patch:
        patch.setattr(files, "move_into_place", disk_fault)
        assert upload(client, item, png()).status_code == 302
    row = only_attachment(item)
    inline, download, remove = urls(item, row)
    for url in (inline, download):
        response = client.get(url)
        assert response.status_code == 404 and NOT_FOUND in body_of(response)
    removal = client.post(remove)
    assert removal.status_code == 302
    row.refresh_from_db()
    assert row.removed_at is not None and row.removed_by_id == tri.pk

    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1 and f"attachment {row.pk}:" in errors[0].getMessage()
    assert len(queued(row)) == 1


# --- TC-100: updated_at moves exactly with a change ---------------------------------------


@pytest.mark.tc("TC-100")
def test_updated_at_equals_the_time_of_each_change_and_not_of_a_view_or_a_shifted_rank(
    worker: WorkerStub, clock: Any
) -> None:
    tri, rep = triager(), reporter()
    item_i, item_j = make_item(rep), make_item(rep)
    client = client_for(tri)

    def version(item: Item) -> int:
        return int(Item.objects.get(pk=item.pk).version)

    def updated(item: Item) -> Any:
        return Item.objects.get(pk=item.pk).updated_at

    def at_the_time_of(response: Any, expected_status: int = 302) -> None:
        assert response.status_code == expected_status, body_of(response)
        assert updated(item_i) == clock.current

    base = f"/items/{item_i.pk}"
    clock.advance(minutes=1)
    at_the_time_of(edit(client, Item.objects.get(pk=item_i.pk), title="A changed title"))
    clock.advance(minutes=1)
    at_the_time_of(
        client.post(f"{base}/priority", {"priority": "High", "version": version(item_i)})
    )
    clock.advance(minutes=1)
    at_the_time_of(
        client.post(f"{base}/priority", {"priority": "Medium", "version": version(item_i)})
    )
    clock.advance(minutes=1)
    at_the_time_of(client.post(f"{base}/rank", {"position": "1", "version": version(item_i)}))
    clock.advance(minutes=1)
    at_the_time_of(client.post(f"{base}/status", {"to": "In progress", "version": version(item_i)}))
    clock.advance(minutes=1)
    at_the_time_of(
        client.post(f"{base}/assignee", {"assignee": str(rep.pk), "version": version(item_i)})
    )
    clock.advance(minutes=1)
    at_the_time_of(upload(client, item_i, png()))
    attachment = only_attachment(item_i)
    clock.advance(minutes=1)
    at_the_time_of(client.post(urls(item_i, attachment)[2]))

    # A view changes nothing.
    stamp = updated(item_i)
    clock.advance(minutes=1)
    assert client.get(f"{base}/").status_code == 200
    assert updated(item_i) == stamp

    # J moves above I: I only shifts down one place, so its date stays; J's date is the move.
    assert Item.objects.get(pk=item_i.pk).level_rank == 1
    clock.advance(minutes=1)
    moved = client.post(f"/items/{item_j.pk}/move", {"direction": "up", "version": version(item_j)})
    assert moved.status_code == 302, body_of(moved)
    shifted = Item.objects.get(pk=item_i.pk)
    assert shifted.level_rank == 2 and shifted.updated_at == stamp
    assert updated(item_j) == clock.current


# --- the panel (SCR-010) ----------------------------------------------------------------------


def panel_of(page: str) -> str:
    match = re.search(r'<section id="attachments-panel".*?</section>', page, re.S)
    assert match is not None
    return match.group(0)


def test_the_panel_lists_thumbnails_with_alt_text_download_links_and_the_count() -> None:
    rep = reporter()
    item = make_item(rep, title="A <b>bold</b> title")
    first, _ = stored(item, rep)
    second, _ = stored(item, rep)
    page = body_of(client_for(rep).get(f"/items/{item.pk}/"))
    panel = panel_of(page)
    assert "Attachments (2 of 5)" in panel and TEXT["msg.no_attachments"] not in panel
    for number, row in enumerate((first, second), start=1):
        assert f'src="/items/{item.pk}/attachments/{row.pk}/inline"' in panel
        assert f'href="/items/{item.pk}/attachments/{row.pk}/download"' in panel
        assert f'alt="Attachment {number} of A &lt;b&gt;bold&lt;/b&gt; title"' in panel
        assert str(row.uuid) not in page
    assert "<b>bold</b>" not in panel
    assert "style=" not in panel


def test_an_item_without_attachments_shows_the_empty_text_and_the_upload_form_by_right() -> None:
    rep, asg = reporter("rep"), reporter("asg")
    mine = make_item(rep)
    done = make_item(rep, status="Completed", assignee=asg)
    mine_panel = panel_of(body_of(client_for(rep).get(f"/items/{mine.pk}/")))
    assert "Attachments (0 of 5)" in mine_panel and TEXT["msg.no_attachments"] in mine_panel
    assert 'enctype="multipart/form-data"' in mine_panel and 'name="file"' in mine_panel
    assert 'accept="image/png,image/jpeg,image/webp,image/gif"' in mine_panel
    assert (
        "PNG, JPEG, WebP or GIF, up to 10 MB (10,000,000 bytes). At most 5 attachments."
        in mine_panel
    )
    assert ">Upload</button>" in mine_panel and "Uploading, please wait" in mine_panel
    # No rights, no control: the assignee of a Completed item and a Reporter of another's item.
    for user, item in ((asg, done), (reporter("other"), mine)):
        panel = panel_of(body_of(client_for(user).get(f"/items/{item.pk}/")))
        assert "<form" not in panel and 'name="file"' not in panel


def test_the_remove_button_is_shown_exactly_where_the_policy_allows_it() -> None:
    rep, asg, tri = reporter("rep"), reporter("asg"), triager()
    item = make_item(rep)
    attachment, _ = stored(item, rep)
    remove = f'action="/items/{item.pk}/attachments/{attachment.pk}/remove"'
    assert remove in panel_of(body_of(client_for(rep).get(f"/items/{item.pk}/")))
    assert remove in panel_of(body_of(client_for(tri).get(f"/items/{item.pk}/")))
    assert remove in panel_of(body_of(client_for(make_admin()).get(f"/items/{item.pk}/")))
    assert remove not in panel_of(body_of(client_for(asg).get(f"/items/{item.pk}/")))
    Item.objects.filter(pk=item.pk).update(status="In progress")
    assert remove not in panel_of(body_of(client_for(rep).get(f"/items/{item.pk}/")))
    assert remove in panel_of(body_of(client_for(tri).get(f"/items/{item.pk}/")))


def test_with_five_attachments_the_upload_form_is_replaced_by_the_count_message() -> None:
    tri = triager()
    item = make_item(reporter())
    add_attachments(item, tri, 5)
    panel = panel_of(body_of(client_for(tri).get(f"/items/{item.pk}/")))
    assert "Attachments (5 of 5)" in panel and TEXT["msg.upload_count"] in panel
    assert 'name="file"' not in panel
    first = Attachment.objects.filter(item_id=item.pk).order_by("id").first()
    assert first is not None
    Attachment.objects.filter(pk=first.pk).update(removed_at=timezone.now(), removed_by_id=tri.pk)
    assert 'name="file"' in panel_of(body_of(client_for(tri).get(f"/items/{item.pk}/")))


def test_an_htmx_upload_answers_the_panel_with_the_notice_and_the_new_attachment(
    worker: WorkerStub,
) -> None:
    item = make_item(reporter())
    response = upload(client_for(triager()), item, png(), htmx=True)
    row = only_attachment(item)
    assert response.status_code == 200 and "HX-Redirect" not in response
    body = body_of(response)
    assert "<html" not in body and body.count(UPLOADED) == 1
    assert 'hx-swap-oob="outerHTML"' in body and 'id="attachments-panel"' in body
    assert f"/items/{item.pk}/attachments/{row.pk}/inline" in body and "(1 of 5)" in body
    assert response["Cache-Control"] == "no-store"


def test_the_two_forms_of_the_panel_carry_a_csrf_token_on_the_form_line() -> None:
    source = (
        Path(__file__).parent.parent / "src/attachments/templates/attachments/_panel.html"
    ).read_text(encoding="utf-8")
    lines = [line for line in source.splitlines() if "<form" in line]
    assert len(lines) == 2 and all("{% csrf_token %}" in line for line in lines)


def test_the_panel_forms_are_checked_for_csrf_with_the_token_of_their_own_hidden_field(
    worker: WorkerStub,
) -> None:
    """The upload form and the remove form post their hidden token; without it: 403."""
    tri = triager()
    item = make_item(reporter())
    existing, _ = stored(item, tri)
    client = client_for(tri, enforce_csrf_checks=True)
    page = body_of(client.get(f"/items/{item.pk}/"))
    panel = panel_of(page)
    tokens = re.findall(r'name="csrfmiddlewaretoken" value="([^"]+)"', panel)
    assert len(tokens) == 2
    assert tokens[0] and csrf_token_of(page)

    # Upload: the check runs in the view (CD-09). No token: 403 and nothing stored.
    refused = upload(client, item, png(), HTTP_ORIGIN="https://testserver")
    assert refused.status_code == 403
    assert Attachment.objects.filter(item_id=item.pk).count() == 1 and worker.calls == 0
    accepted = client.post(
        f"/items/{item.pk}/attachments",
        {"csrfmiddlewaretoken": tokens[1], "file": SimpleUploadedFile("a.png", png())},
        HTTP_ORIGIN="https://testserver",
    )
    assert accepted.status_code == 302
    assert Attachment.objects.filter(item_id=item.pk).count() == 2

    # Remove: Django's middleware check. No token: 403 and the row stays.
    remove = urls(item, existing)[2]
    assert client.post(remove, HTTP_ORIGIN="https://testserver").status_code == 403
    existing.refresh_from_db()
    assert existing.removed_at is None and queued(existing) == []
    response = client.post(
        remove, {"csrfmiddlewaretoken": tokens[0]}, HTTP_ORIGIN="https://testserver"
    )
    assert response.status_code == 302
    existing.refresh_from_db()
    assert existing.removed_at is not None


def test_every_format_the_worker_can_store_is_in_the_content_type_allowlist() -> None:
    from attachments.views import CONTENT_TYPES

    assert set(CONTENT_TYPES) == set(files.EXTENSIONS) == set(FORMAT_NAMES)
