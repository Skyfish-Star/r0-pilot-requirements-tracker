"""Fixtures of the browser tests (phase 5, batch 6); they run only in the CI job ``stack``.

``--base-url`` names the HTTPS address of the proxy (the profile's ``e2e`` command passes it);
without it the stack's own address is used. One login per seeded account and browser gives a
storage state, so a test starts signed in without typing a password; a test that needs a login
screen opens a context without state. Screenshots of a failed test are the only artifact (a
Playwright trace would record every typed value, so none is kept).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from e2e_support import open_context, user_login, watch
from playwright.sync_api import Browser, BrowserContext, Page

import stack_support as stack


@pytest.fixture(scope="session")
def base_url(pytestconfig: pytest.Config) -> str:
    given = pytestconfig.getoption("base_url", default=None)
    return str(given or f"https://{stack.public_host()}:8443")


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    """The stack's certificate comes from Caddy's internal CA: trusted for the CI host name only."""
    return {**browser_context_args, "ignore_https_errors": True}


@pytest.fixture(scope="session")
def states(browser: Browser, base_url: str) -> dict[str, Any]:
    """Storage states of the seeded accounts, logged in through the login form."""
    # The stack tests ran from this same address before: they leave the address throttle
    # (SEC-005) and some account counters set (TC-013 and TC-015 fail logins on purpose). They are
    # cleared here as TC-015 clears them, with root SQL in the harness, never a changed setting.
    stack.reset_limits()
    found: dict[str, Any] = {}
    for key in ("adm", "tri", "rep", "rep2"):
        context = open_context(browser, base_url)
        page = context.new_page()
        user_login(page, key)
        found[key] = context.storage_state()
        context.close()
    return found


@pytest.fixture
def open_context_for(
    browser: Browser, base_url: str, states: dict[str, Any]
) -> Iterator[Callable[..., BrowserContext]]:
    made: list[BrowserContext] = []

    def make(key: str | None, **options: Any) -> BrowserContext:
        context = open_context(browser, base_url, state=states[key] if key else None, **options)
        made.append(context)
        return context

    yield make
    for context in made:
        context.close()


@pytest.fixture
def open_page(open_context_for: Callable[..., BrowserContext]) -> Callable[..., Page]:
    """``open_page("tri")`` is a new page that is signed in as that seeded account;
    ``open_page(None)`` is a new page with no session. Extra options go to the context."""

    def make(key: str | None, **options: Any) -> Page:
        return watch(open_context_for(key, **options).new_page())

    return make
