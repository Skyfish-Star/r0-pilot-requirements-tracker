"""The scripted suite of every function in a real browser (phase 5, batch 6): TC-204.

NFR-007 lists eight browser targets (current and previous major versions of Chrome, Firefox, Edge
and Safari). CI runs current Chromium and current Firefox: under VD-03 they are the evidence, and
Edge, the previous majors and Safari are an accepted risk (Safari stays under SD-19). The suite
creates its own accounts through the Admin form, so it does not disturb the seeded ones.
"""

from __future__ import annotations

import io
import re
import secrets
from typing import Any

import pytest
from e2e_support import (
    capture_item,
    create_user,
    describe,
    drag_above,
    level_titles,
    log_out,
    row_of,
    totp_code,
    ui_login,
)
from e2e_trace import Tracer, diagnosed
from PIL import Image
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

pytestmark = pytest.mark.e2e

ACTIVE_ELEMENT = (
    "(() => { const a = document.activeElement;"
    " return a ? {tag: a.tagName, id: a.id, html: a.outerHTML.slice(0, 200)} : null; })()"
)


def png_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (24, 16), "#336699").save(output, format="PNG")
    return output.getvalue()


def change_password(page: Any, current: str, new: str) -> None:
    page.get_by_label("Current password", exact=True).fill(current)
    page.get_by_label("New password", exact=True).fill(new)
    page.get_by_label("Repeat new password", exact=True).fill(new)
    page.get_by_role("button", name="Change password").click()


@pytest.mark.tc("TC-204")
def test_the_scripted_suite_of_every_function(open_page: Any) -> None:
    mark = secrets.token_hex(3)
    adm = open_page("adm")

    # User management: an Admin creates a Reporter and an Admin; each gets a temporary password.
    reporter_login, reporter_name = f"e2e-rep-{mark}", f"E2E Reporter {mark}"
    admin_login, admin_name = f"e2e-adm-{mark}", f"E2E Admin {mark}"
    reporter_temp = create_user(adm, reporter_login, reporter_name, "Reporter")
    admin_temp = create_user(adm, admin_login, admin_name, "Admin")
    assert len(reporter_temp) == 16 and len(admin_temp) == 16

    # Login without TOTP, forced password change, then the item list.
    rep = open_page(None)
    rep.goto("/login")
    rep.get_by_label("Login name").fill(reporter_login)
    rep.get_by_label("Password", exact=True).fill(reporter_temp)
    rep.get_by_role("button", name="Log in").click()
    rep.wait_for_selector("h1:has-text('Set a new password')")
    new_reporter_password = secrets.token_urlsafe(18)
    change_password(rep, reporter_temp, new_reporter_password)
    rep.wait_for_selector("h1:has-text('Items')")

    # An Admin: forced password change, forced enrolment of the authenticator app, then a login
    # that needs the password and a code.
    adm2 = open_page(None)
    adm2.goto("/login")
    adm2.get_by_label("Login name").fill(admin_login)
    adm2.get_by_label("Password", exact=True).fill(admin_temp)
    adm2.get_by_role("button", name="Log in").click()
    adm2.wait_for_selector("h1:has-text('Set a new password')")
    new_admin_password = secrets.token_urlsafe(18)
    change_password(adm2, admin_temp, new_admin_password)
    adm2.wait_for_selector("h1:has-text('Authenticator app')")
    adm2.get_by_role("button", name="Start enrolment").click()
    secret = adm2.locator("#id_secret").input_value().replace(" ", "")
    adm2.get_by_label("Code from the app").fill(totp_code(secret, admin_login))
    adm2.get_by_role("button", name="Confirm").click()
    adm2.wait_for_selector("li.font-monospace")
    assert adm2.locator("li.font-monospace").count() == 10  # ten recovery codes, shown once
    log_out(adm2)
    ui_login(adm2, admin_login, new_admin_password, secret)  # password, then code

    # Capture, edit, list and filters as the Reporter.
    requirement = f"Requirement {mark}"
    bug = f"Bug {mark}"
    requirement_id = capture_item(rep, requirement, priority="Medium")
    bug_id = capture_item(
        rep, bug, kind="bug", priority="Medium", details=("steps", "expected", "actual")
    )
    rep.goto(f"/items/{requirement_id}/edit")
    edited = f"{requirement} edited"
    rep.get_by_label("Title", exact=True).fill(edited)
    rep.get_by_role("button", name="Save changes").click()
    rep.wait_for_selector(f"h1:has-text('{edited}')")
    rep.goto("/items/")
    rep.get_by_label("Type", exact=True).select_option("bug")
    rep.get_by_label("Status", exact=True).select_option("New")
    rep.get_by_role("button", name="Apply filter").click()
    rep.wait_for_function(
        "(title) => document.getElementById('item-list').textContent.includes(title)", arg=bug
    )
    assert rep.locator("tr[data-item-id]").filter(has_text=edited).count() == 0
    assert rep.locator("tr[data-item-id]").filter(has_text=bug).count() == 1

    # Status moves, priority, attachments and rank as a Triager.
    tri = open_page("tri")
    tri.goto(f"/items/{requirement_id}/")
    for target in ("In progress", "Ready for testing", "Completed"):
        tri.get_by_role("button", name=f"Move to {target}").click()
        tri.wait_for_function(
            "(status) => document.getElementById('item-facts').textContent.includes(status)",
            arg=target,
        )
    tri.get_by_role("button", name="Move to New").click()
    tri.wait_for_function("() => document.getElementById('item-facts').textContent.includes('New')")
    tri.goto(f"/items/{bug_id}/")
    tracer = Tracer(tri)
    tracer.htmx()  # the HTMX events and the app's requests, for a failure message
    tri.get_by_label("Priority", exact=True).select_option("Critical")
    tri.get_by_role("button", name="Change priority").click()
    tri.wait_for_function(
        "() => document.getElementById('item-facts').textContent.includes('Critical')"
    )
    tri.get_by_label("Image file").set_input_files(
        {"name": "shot.png", "mimeType": "image/png", "buffer": png_bytes()}
    )
    tri.get_by_role("button", name="Upload").click()
    probes = {
        "notice area": "document.getElementById('notice-area').textContent.trim()",
        "file input holds a file": (
            "(() => { const f = document.getElementById('id_file');"
            " return f ? f.files.length : null; })()"
        ),
        "upload form state": (
            "(() => { const f = document.querySelector('#attachments-panel form');"
            " return f ? {submitting: f.hasAttribute('data-submitting'),"
            " requesting: f.classList.contains('htmx-request')} : null; })()"
        ),
    }
    with diagnosed(tracer, bodies="/attachments", probes=probes):
        try:
            tri.wait_for_selector("#attachments-panel li", timeout=15000)
            tri.wait_for_function(
                "() => { const i = document.querySelector('#attachments-panel img');"
                " return i !== null && i.complete && i.naturalWidth > 0; }",
                timeout=15000,
            )
        except PlaywrightTimeoutError:
            panel = tri.locator("#attachments-panel").inner_text().replace("\n", " | ")
            raise AssertionError(
                f"the uploaded image did not show in the panel; panel={panel!r}; {describe(tri)}"
            ) from None
    assert tri.locator("#attachments-heading").inner_text() == "Attachments (1 of 5)"
    assert tri.evaluate("document.querySelector('#attachments-panel img').naturalWidth") > 0
    tri.get_by_role("button", name=re.compile("Remove")).click()
    tri.wait_for_function(
        "() => document.getElementById('attachments-heading').textContent.includes('0 of 5')"
    )

    with diagnosed(tracer, probes={"active element": ACTIVE_ELEMENT}):
        # Drag and keyboard rank: two items in a level, the second dragged above the first, then the
        # first moved back with the arrow keys.
        first, second = f"Rank one {mark}", f"Rank two {mark}"
        capture_item(tri, first, priority="Low")
        capture_item(tri, second, priority="Low")
        tri.goto("/items/")
        tracer.htmx(focus=True)  # a page load clears the trace
        drag_above(tri, "Low", second, first)
        order = level_titles(tri, "Low")
        assert order.index(second) < order.index(first)
        first_id = row_of(tri, first).get_attribute("data-item-id")
        tri.locator(f"#move-down-{first_id}").focus()
        tri.keyboard.press("ArrowUp")
        tri.wait_for_function(
            "([level, title, other]) => {"
            " const t = Array.from(document.querySelectorAll('tr[data-item-id]'))"
            ".filter((r) => r.cells[0].textContent.trim() === level)"
            ".map((r) => r.cells[2].textContent.trim());"
            " return t.indexOf(title) < t.indexOf(other); }",
            arg=["Low", first, second],
        )

    admin_tracer = Tracer(adm)
    with diagnosed(admin_tracer, probes={"page": "location.pathname"}):
        # User management with confirmations, as the seeded Admin.
        adm.goto("/manage/users/")
        row = adm.locator("tr").filter(has_text=reporter_name)
        row.get_by_role("link", name=re.compile("^Disable")).click()
        adm.wait_for_selector("h1:has-text('Confirm')")
        adm.get_by_role("button", name="Confirm disable").click()
        adm.wait_for_selector("h1:has-text('Users')")
        assert "Disabled" in adm.locator("tr").filter(has_text=reporter_name).inner_text()
        adm.locator("tr").filter(has_text=reporter_name).get_by_role(
            "button", name=re.compile("^Enable")
        ).click()
        adm.wait_for_selector("h1:has-text('Users')")
        assert "Enabled" in adm.locator("tr").filter(has_text=reporter_name).inner_text()
        adm.locator("tr").filter(has_text=reporter_name).get_by_role(
            "link", name=re.compile("^Reset password")
        ).click()
        adm.wait_for_selector("h1:has-text('Confirm')")
        adm.get_by_role("button", name="Confirm reset password").click()
        adm.wait_for_selector("#temp-password")  # a new temporary password, shown once
        adm.goto("/manage/users/")
        adm.locator("tr").filter(has_text=reporter_name).get_by_role(
            "link", name=re.compile("^Disable")
        ).click()
        adm.get_by_role("button", name="Confirm disable").click()
        adm.wait_for_selector("h1:has-text('Users')")
        adm.locator("tr").filter(has_text=reporter_name).get_by_role(
            "link", name=re.compile("^Anonymise")
        ).click()
        adm.wait_for_selector("h1:has-text('Confirm')")
        adm.get_by_label("I confirm").check()
        adm.get_by_role("button", name="Confirm anonymise").click()
        adm.wait_for_selector("h1:has-text('Users')")
        assert adm.locator("tr").filter(has_text="Anonymised user").count() >= 1

        # The audit log and the status screen.
        adm.goto("/manage/audit")
        assert adm.locator("h1").inner_text() == "Audit log"
        assert adm.locator("table tbody tr").count() >= 5
        adm.goto("/manage/status")
        assert adm.locator("h1").inner_text() == "Status"
        assert adm.get_by_role("heading", name="Backup").is_visible()
