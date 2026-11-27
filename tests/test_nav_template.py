"""D-15 (UAT step 8, SCR-005, TC-216): the menu links sit in ``ul.navbar-nav > li.nav-item``.

Bootstrap 5 pads ``.nav-link`` only inside ``.navbar-expand .navbar-nav``; outside it the links
run together ("ItemsCapture itemUsersAudit logStatus"). No database: the base template is rendered
with a generated account menu. The e2e test ``test_the_admin_menu_links_do_not_touch`` checks the
gap in a real browser.
"""

from __future__ import annotations

from html.parser import HTMLParser

from django.template.loader import render_to_string

MENU = {
    "display_name": "Generated Admin",
    "items_url": "/items/",
    "capture_url": "/items/new",
    "users_url": "/manage/users/",
    "audit_url": "/manage/audit",
    "status_url": "/manage/status",
    "forced": False,
    "change_password_url": "/account/password",
    "enrol_url": "/account/mfa/enrol",
    "end_others_url": "/account/sessions/end-others",
    "logout_url": "/logout",
}


class _Links(HTMLParser):
    """Records, for each ``a.nav-link``, whether it is in ``ul.navbar-nav > li.nav-item``."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str]] = []
        self.links: list[tuple[str, bool]] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = (dict(attrs).get("class") or "").split()
        if tag == "a" and "nav-link" in classes:
            inside = (
                len(self.stack) >= 2
                and self.stack[-1] == ("li", "nav-item")
                and self.stack[-2] == ("ul", "navbar-nav")
            )
            self.links.append(("", inside))
            self._text = []
        if tag in ("ul", "li"):
            marked = (
                "navbar-nav"
                if "navbar-nav" in classes
                else "nav-item"
                if "nav-item" in classes
                else ""
            )
            self.stack.append((tag, marked))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._text is not None:
            self.links[-1] = ("".join(self._text), self.links[-1][1])
            self._text = None
        if tag in ("ul", "li") and self.stack:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)


def test_the_admin_menu_links_are_list_items_of_the_navbar_nav() -> None:
    page = render_to_string("base.html", {"account": MENU})
    parser = _Links()
    parser.feed(page)
    assert [text for text, _ in parser.links] == [
        "Items",
        "Capture item",
        "Users",
        "Audit log",
        "Status",
    ]
    assert all(inside for _, inside in parser.links)


def test_a_reporter_menu_has_only_the_two_item_links_and_the_account_menu_stays() -> None:
    menu = {k: v for k, v in MENU.items() if k not in ("users_url", "audit_url", "status_url")}
    page = render_to_string("base.html", {"account": menu})
    parser = _Links()
    parser.feed(page)
    assert [text for text, _ in parser.links] == ["Items", "Capture item"]
    assert all(inside for _, inside in parser.links)
    assert page.index("</ul>") < page.index('<details class="account-menu')
