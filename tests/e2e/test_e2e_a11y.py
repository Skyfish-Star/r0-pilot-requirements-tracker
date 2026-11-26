"""Accessibility of every screen with axe-core in a real browser (phase 5, batch 6): TC-205.

axe-core comes from the pinned PyPI package ``axe-playwright-python`` (it bundles axe-core 4.14.0).
The rule sets are WCAG 2.0 A and AA and WCAG 2.1 A and AA, colour contrast included. Every one of
the 17 screens is checked, and so are the empty and the error states.
"""

from __future__ import annotations

from typing import Any

import pytest
from axe_playwright_python.sync_playwright import Axe
from e2e_support import open_screens

import stack_support as stack

pytestmark = pytest.mark.e2e

OPTIONS = {
    "runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]},
    "resultTypes": ["violations"],
}


def violations_of(page: Any) -> list[str]:
    results = Axe().run(page, options=OPTIONS)
    return [
        f"{item['id']} ({item['impact']}): "
        + "; ".join(str(node["target"]) for node in item["nodes"][:3])
        for item in results.response["violations"]
    ]


@pytest.mark.tc("TC-205")
def test_axe_finds_no_violation_on_any_screen(open_page: Any) -> None:
    found: dict[str, list[str]] = {}
    for label, page in open_screens(open_page):
        page.wait_for_load_state("networkidle")
        found[label] = violations_of(page)
    # The empty and error states of the item list and the pages of refused requests.
    rep = open_page("rep")
    rep.goto("/items/?status=Completed")
    rep.wait_for_selector("#item-list")
    found["SCR-006 empty filter result"] = violations_of(rep)
    rep.goto("/manage/users/")  # a refusal for a Reporter (403)
    found["SCR-016 refusal page (403)"] = violations_of(rep)
    anonymous = open_page(None)
    anonymous.goto("/login")
    anonymous.get_by_label("Login name").fill("nobody")
    anonymous.get_by_label("Password", exact=True).fill(stack.user("rep")["password"] + "x")
    anonymous.get_by_role("button", name="Log in").click()
    anonymous.wait_for_selector("#notice-area .alert")
    found["SCR-001 login failed"] = violations_of(anonymous)
    assert len(found) >= 17
    assert {label: items for label, items in found.items() if items} == {}
