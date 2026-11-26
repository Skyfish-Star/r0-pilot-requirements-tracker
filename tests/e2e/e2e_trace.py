"""Diagnostics for a browser test that fails: what the page, the network and HTMX did.

A failing test attaches this text to its error message, so one CI run explains the failure. It
records the console messages and page errors, the responses of the app's own requests (method,
path, status, ``HX-*`` and ``X-Error-Fragment`` headers) with the request failures, and a trace of
the HTMX events with the focused element. The HTMX listeners are added by ``page.evaluate``, which
goes through the browser protocol: the Content-Security-Policy is not touched. Nothing here reads
a typed value; the tests that use it type no password or code in the steps it covers.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

import stack_support as stack

HTMX_EVENTS = (
    "htmx:beforeRequest",
    "htmx:afterRequest",
    "htmx:beforeSwap",
    "htmx:afterSwap",
    "htmx:afterSettle",
    "htmx:responseError",
    "htmx:sendError",
    "htmx:timeout",
)

# Listeners on document.body. Each entry holds the event type, the id of its target, the status of
# the request and the focused element; a second entry "+0" is taken in the next task, after the
# page's own listeners (which run later on document) have had their turn.
INSTALL_TRACE = """(withFocus) => {
  window.__trace = [];
  const t0 = performance.now();
  const info = (el) => el ? {tag: el.tagName, id: el.id, html: el.outerHTML.slice(0, 200)} : null;
  const record = (type, event) => {
    const detail = event.detail || {};
    const entry = {ms: Math.round(performance.now() - t0), type: type,
      target: event.target ? (event.target.id || event.target.tagName) : null,
      status: detail.xhr ? detail.xhr.status : null};
    if (withFocus) { entry.active = info(document.activeElement); }
    window.__trace.push(entry);
    setTimeout(() => {
      const late = {ms: Math.round(performance.now() - t0), type: type + ' +0'};
      if (withFocus) { late.active = info(document.activeElement); }
      window.__trace.push(late);
    }, 0);
  };
  %EVENTS%.forEach((name) => document.body.addEventListener(name, (e) => record(name, e)));
  ["keydown", "keyup"].forEach((name) =>
    document.body.addEventListener(name, (e) => record(name + " " + e.key, e)));
}""".replace("%EVENTS%", json.dumps(list(HTMX_EVENTS)))


class Tracer:
    """Collects what a page does from the moment it is created."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.console: list[str] = []
        self.errors: list[str] = []
        self.responses: list[tuple[str, str, int, dict[str, str], Any]] = []
        self.failures: list[str] = []
        host = stack.public_host()

        def on_response(response: Any) -> None:
            parts = urlsplit(response.url)
            if parts.hostname != host:
                return
            headers = {
                name: value
                for name, value in response.headers.items()
                if name.startswith("hx-") or name == "x-error-fragment"
            }
            method = response.request.method
            self.responses.append((method, parts.path, response.status, headers, response))

        def on_failed(request: Any) -> None:
            parts = urlsplit(request.url)
            if parts.hostname == host:
                self.failures.append(f"{request.method} {parts.path}: {request.failure}")

        page.on("console", lambda m: self.console.append(f"{m.type}: {m.text}"))
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.on("response", on_response)
        page.on("requestfailed", on_failed)

    def htmx(self, *, focus: bool = False) -> None:
        """Start the HTMX event trace of the page as it is now (a new page load clears it)."""
        self.page.evaluate(INSTALL_TRACE, focus)

    def trace(self) -> str:
        try:
            return str(self.page.evaluate("JSON.stringify(window.__trace || [])"))
        except PlaywrightError as error:
            return f"(the trace could not be read: {error})"

    def report(self, *, bodies: str | None = None, probes: dict[str, str] | None = None) -> str:
        """The text for an error message. ``bodies`` is a path fragment: the response bodies of
        the POSTs to such a path are included, cut to 500 characters."""
        lines = [f"console: {self.console}", f"page errors: {self.errors}"]
        for method, path, status, headers, response in self.responses:
            line = f"response {method} {path} {status} {headers}"
            if bodies and method == "POST" and bodies in path:
                try:
                    line += f" body={response.text()[:500]!r}"
                except PlaywrightError as error:
                    line += f" (body not readable: {error})"
            lines.append(line)
        lines.append(f"request failures: {self.failures}")
        for name, expression in (probes or {}).items():
            try:
                lines.append(f"{name}: {self.page.evaluate(expression)!r}")
            except PlaywrightError as error:
                lines.append(f"{name}: (could not be read: {error})")
        lines.append(f"htmx trace: {self.trace()}")
        return "\n".join(lines)


@contextmanager
def diagnosed(
    tracer: Tracer, *, bodies: str | None = None, probes: dict[str, str] | None = None
) -> Iterator[None]:
    """Run a block; if an assertion or a browser step fails, add the diagnostics to the error."""
    try:
        yield
    except (AssertionError, PlaywrightError) as error:
        text = tracer.report(bodies=bodies, probes=probes)
        raise AssertionError(f"{error}\n--- diagnostics ---\n{text}") from None
