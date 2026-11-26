"""Helpers of the browser tests (phase 5, batch 6): contexts, logins, items, drag, screens.

The tests drive the real stack of the CI job ``stack`` in a real browser (Chromium and Firefox)
against the real Content-Security-Policy: nothing here weakens it. The only TLS relaxation is
``ignore_https_errors`` for the stack's own certificate (Caddy's internal CA, VD-02), which exists
only in CI. Seeded users and their generated passwords come from the stack harness
(``stack_support``); the code of an Admin's authenticator app is computed from the seeded secret.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import Any

import pyotp
from playwright.sync_api import Browser, BrowserContext, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

import stack_support as stack

# Records every CSP violation of a page. Playwright injects this script through the browser
# protocol, so the policy itself is not touched.
CSP_COLLECTOR = (
    "window.__csp = [];"
    "document.addEventListener('securitypolicyviolation', function (e) {"
    " window.__csp.push(e.violatedDirective + ' ' + e.blockedURI); });"
)
CSP_WORDS = ("content security policy", "content-security-policy", "refused to")

_last_step: dict[str, int] = {}


def server_step(login: str) -> int:
    """The last TOTP step the server accepted for an account (read as root, test data only)."""
    value = stack.root_sql(
        "SELECT COALESCE(last_totp_step, -1) FROM tracker.user_account "  # noqa: S608
        f"WHERE login_name = '{login}'"
    ).strip()
    return int(value)


def totp_code(secret: str, login: str | None = None) -> str:
    """A valid code for an authenticator secret that the server has not seen used.

    With ``login`` the step the server last accepted is read from the database, so a step used by
    any other process (a stack test, the other browser) is never used again (replay protection,
    TC-024).

    The server accepts the previous, the current and the next 30 second step, each once. This
    takes the first step later than the last one used here; only when that step is beyond the
    next one does it wait for the clock, so a second login within the same step does not wait.
    """
    now = int(time.time() // 30)
    used = _last_step.get(secret, -1)
    if login is not None:
        used = max(used, server_step(login))
    step = max(now, used + 1)
    if step > now + 1:
        time.sleep((step - 1) * 30 - time.time() + 1)  # the clock must reach step - 1
    _last_step[secret] = step
    return pyotp.TOTP(secret).at(step * 30)


def open_context(
    browser: Browser, base_url: str, *, state: Any = None, **options: Any
) -> BrowserContext:
    context = browser.new_context(
        base_url=base_url, ignore_https_errors=True, storage_state=state, **options
    )
    context.add_init_script(CSP_COLLECTOR)
    return context


def watch(page: Page) -> Page:
    """Record the console messages and page errors of a page on the page object."""
    page.e2e_console = []  # type: ignore[attr-defined]
    page.e2e_errors = []  # type: ignore[attr-defined]
    page.e2e_dialogs = []  # type: ignore[attr-defined]

    def on_console(message: Any) -> None:
        page.e2e_console.append((message.type, message.text))  # type: ignore[attr-defined]

    def on_dialog(dialog: Any) -> None:
        page.e2e_dialogs.append(dialog.message)  # type: ignore[attr-defined]
        dialog.dismiss()

    page.on("console", on_console)
    page.on("pageerror", lambda error: page.e2e_errors.append(str(error)))  # type: ignore[attr-defined]
    page.on("dialog", on_dialog)
    return page


def csp_messages(page: Page) -> list[str]:
    """The console lines of a page that report a Content Security Policy violation."""
    return [
        text
        for kind, text in page.e2e_console  # type: ignore[attr-defined]
        if kind == "error" and any(word in text.lower() for word in CSP_WORDS)
    ]


def console_errors(page: Page) -> list[str]:
    return [text for kind, text in page.e2e_console if kind == "error"]  # type: ignore[attr-defined]


def describe(page: Page) -> str:
    """Where a page is and what it says, for a failure message: the address, the heading, the
    notice or error text and the field labels. Never a typed value, a password or a code."""

    def text(selector: str) -> str:
        found = page.locator(selector)
        return " | ".join(t.strip() for t in found.all_inner_texts()) if found.count() else ""

    labels = page.evaluate(
        "Array.from(document.querySelectorAll('label')).map((l) => l.textContent.trim())"
    )
    return (
        f"url={page.url} h1={text('h1')!r} notice={text('#notice-area')!r} "
        f"alert={text('[role=alert], .alert')!r} labels={labels}"
    )


def wait_for(page: Page, selector: str, step: str) -> None:
    """Wait for an element; if it never comes, say where the page is (no secret in the text)."""
    try:
        page.wait_for_selector(selector, timeout=15000)
    except PlaywrightTimeoutError:
        raise AssertionError(f"{step}: {selector!r} did not appear; {describe(page)}") from None


def ui_login(page: Page, login: str, password: str, secret: str | None = None) -> None:
    page.goto("/login")
    page.get_by_label("Login name").fill(login)
    page.get_by_label("Password", exact=True).fill(password)
    page.get_by_role("button", name="Log in").click()
    if secret is not None:
        wait_for(page, "input#id_code", "the password step")
        page.get_by_label("Code", exact=True).fill(totp_code(secret, login))
        page.get_by_role("button", name="Continue").click()
    wait_for(page, "h1:has-text('Items')", "the login")


def account(key: str) -> dict[str, Any]:
    """The browser tests' own seeded account for a role key (``adm``, ``tri``, ``rep``, ``rep2``):
    the stack tests change the plain ones, so these are never shared with them."""
    found: dict[str, Any] = stack.user(f"{key}_e2e")
    return found


def user_login(page: Page, key: str) -> None:
    """Log in as the seeded account of a role key; a failure names the key, never a secret."""
    who = account(key)
    try:
        ui_login(page, who["login"], who["password"], who["totp"])
    except AssertionError as error:
        raise AssertionError(
            f"the login of the seeded browser-test account {key + '_e2e'!r} failed: {error}"
        ) from None


def log_out(page: Page) -> None:
    page.locator("details.account-menu summary").click()
    page.get_by_role("button", name="Log out", exact=True).click()
    page.wait_for_selector("h1:has-text('Log in')")


def capture_item(
    page: Page,
    title: str,
    *,
    description: str = "Generated description",
    kind: str = "requirement",
    priority: str = "High",
    details: tuple[str, str, str] | None = None,
) -> int:
    """Capture an item through the form; return its ID."""
    page.goto("/items/new")
    page.get_by_label("Title", exact=True).fill(title)
    page.get_by_label("Description", exact=True).fill(description)
    page.get_by_label(kind.capitalize(), exact=True).check()
    page.get_by_label("Priority", exact=True).select_option(priority)
    if details is not None:
        page.get_by_label("Steps to reproduce").fill(details[0])
        page.get_by_label("Expected behaviour").fill(details[1])
        page.get_by_label("Actual behaviour").fill(details[2])
    page.get_by_role("button", name="Capture item").click()
    page.wait_for_url(re.compile(r"/items/\d+/"))
    found = re.search(r"/items/(\d+)/", page.url)
    assert found is not None
    return int(found.group(1))


LEVEL_TITLES = """(level) => Array.from(document.querySelectorAll('tr[data-item-id]'))
    .filter((row) => row.cells[0].textContent.trim() === level)
    .map((row) => row.cells[2].textContent.trim())"""


def level_titles(page: Page, level: str) -> list[str]:
    titles: list[str] = page.evaluate(LEVEL_TITLES, level)
    return titles


def row_of(page: Page, title: str) -> Any:
    return page.locator("tr[data-item-id]").filter(has_text=title).first


SYNTHETIC_DRAG = """([sourceId, targetId]) => {
    const source = document.querySelector('tr[data-item-id="' + sourceId + '"]');
    const target = document.querySelector('tr[data-item-id="' + targetId + '"]');
    const transfer = new DataTransfer();
    source.setAttribute('draggable', 'true');
    const start = {bubbles: true, cancelable: true, dataTransfer: transfer};
    source.dispatchEvent(new DragEvent('dragstart', start));
    const box = target.getBoundingClientRect();
    const point = {bubbles: true, cancelable: true, dataTransfer: transfer,
                   clientX: box.left + 20, clientY: box.top + 3};
    target.dispatchEvent(new DragEvent('dragover', point));
    target.dispatchEvent(new DragEvent('drop', point));
    source.dispatchEvent(new DragEvent('dragend', {bubbles: true, dataTransfer: transfer}));
}"""
ABOVE_IS = """([level, source, target]) => {
    const titles = Array.from(document.querySelectorAll('tr[data-item-id]'))
        .filter((row) => row.cells[0].textContent.trim() === level)
        .map((row) => row.cells[2].textContent.trim());
    const at = titles.indexOf(source);
    return at >= 0 && titles.indexOf(target) === at + 1;
}"""


def drag_above(page: Page, level: str, source_title: str, target_title: str) -> str:
    """Drag one row directly above another with the mouse (the target need not be the first of
    its level); return "native" when the browser's own drag
    and drop did it, or "dispatched" when the drag events had to be dispatched to the handler of
    app.js (Firefox does not start a native drag from a button)."""
    source, target = row_of(page, source_title), row_of(page, target_title)
    source.locator("[data-drag-handle]").drag_to(target, target_position={"x": 20, "y": 3})
    try:
        page.wait_for_function(ABOVE_IS, arg=[level, source_title, target_title], timeout=4000)
        return "native"
    except PlaywrightTimeoutError:  # the native drag did not reorder: dispatch the events
        source_id = source.get_attribute("data-item-id")
        target_id = target.get_attribute("data-item-id")
        page.evaluate(SYNTHETIC_DRAG, [source_id, target_id])
        page.wait_for_function(ABOVE_IS, arg=[level, source_title, target_title], timeout=10000)
        return "dispatched"


def create_user(page: Page, login: str, display: str, role: str) -> str:
    """Create an account through the Admin form; return its temporary password."""
    page.goto("/manage/users/new")
    page.get_by_label("Login name").fill(login)
    page.get_by_label("Display name").fill(display)
    page.get_by_label(role, exact=True).check()
    page.get_by_role("button", name="Create account").click()
    page.wait_for_selector("#temp-password")
    return page.locator("#temp-password").inner_text().strip()


def open_screens(open_page: Callable[..., Page]) -> Iterator[tuple[str, Page]]:
    """Visit the 17 screens SCR-001 to SCR-017 in a real browser and yield each one.

    The caller checks the page it is given before asking for the next one. Accounts and items
    come from the seed; the account of SCR-013 and the pending secret of SCR-004 are new.
    """
    seed = stack.seed()
    items, attachment = seed["items"], seed["attachment"]
    adm = account("adm")

    anonymous = open_page(None)
    anonymous.goto("/login")
    yield "SCR-001 login", anonymous

    second = open_page(None)
    second.goto("/login")
    second.get_by_label("Login name").fill(adm["login"])
    second.get_by_label("Password", exact=True).fill(adm["password"])
    second.get_by_role("button", name="Log in").click()
    second.wait_for_selector("h1:has-text('Enter your code')")
    yield "SCR-002 login code", second

    rep = open_page("rep")
    rep.goto("/account/password")
    yield "SCR-003 change password", rep

    enrolling = open_page("rep2")
    enrolling.goto("/account/mfa/enrol")
    start = enrolling.get_by_role("button", name="Start enrolment")
    if start.count():  # a run in the other browser may have started it: the secret shows then
        start.click()
    wait_for(enrolling, "#id_secret", "the enrolment screen")
    yield "SCR-004 enrolment", enrolling

    rep.goto("/items/")
    rep.locator("details.account-menu summary").click()
    yield "SCR-005 page shell with the account menu open", rep

    rep.goto("/items/")
    yield "SCR-006 item list", rep
    rep.goto("/items/new")
    yield "SCR-007 capture item", rep
    rep.goto(f"/items/{items[2]}/")
    yield "SCR-008 item view", rep

    staff = open_page("tri")
    staff.goto(f"/items/{items[1]}/edit")
    yield "SCR-009 edit item", staff
    rep.goto(f"/items/{attachment['item']}/")
    rep.wait_for_selector("#attachments-panel img")
    yield "SCR-010 attachments panel", rep

    admin = open_page("adm")
    admin.goto("/manage/users/")
    yield "SCR-011 user list", admin
    admin.goto("/manage/users/new")
    yield "SCR-012 create account", admin
    create_user(admin, f"e2e-{time.time_ns():x}", "E2E Screen User", "Reporter")
    yield "SCR-013 temporary password", admin
    admin.goto("/manage/audit")
    yield "SCR-014 audit log", admin
    admin.goto("/manage/status")
    yield "SCR-015 admin status", admin
    admin.goto("/items/999999/")
    yield "SCR-016 error page", admin
    disabled = stack.user("dis")
    admin.goto(f"/manage/users/{disabled['id']}/confirm/anonymise")
    yield "SCR-017 confirmation", admin
