"""A small HTTP and HTTPS client for the stack tests (phase 5), standard library only.

It runs in two places: on the CI runner, against the proxy over HTTPS (the internal CA of the CI
stack is the trusted root), and inside a container, where the tests send its source text to
``python -`` (to talk to the app directly, or to reach the proxy from another address). That is why
it imports nothing from the project and keeps no state outside the ``Client`` object.

A ``Client`` keeps cookies by hand, sends an ``Origin`` header with every POST (the CSRF check of
Django compares it with the host) and opens one connection per request, so a response never
depends on an earlier connection.
"""

from __future__ import annotations

import contextlib
import http.client
import re
import socket
import ssl
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlencode

CSRF_META = re.compile(r'<meta name="csrf-token" content="([^"]+)">')


@dataclass
class Response:
    status: int
    headers: list[tuple[str, str]]
    body: bytes

    def all(self, name: str) -> list[str]:
        """Every value of a header, in the order received (header names compare in lower case)."""
        return [value for key, value in self.headers if key.lower() == name.lower()]

    def header(self, name: str) -> str | None:
        found = self.all(name)
        return found[0] if found else None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


class _TlsConnection(http.client.HTTPSConnection):
    """HTTPS to ``connect_to`` (an address) while the TLS server name and the Host header stay
    ``host``, so a test can reach the proxy by its address on another network."""

    def __init__(self, host: str, port: int, *, connect_to: str | None, **kwargs: object) -> None:
        super().__init__(host, port, **kwargs)  # type: ignore[arg-type]
        self._connect_to = connect_to or host

    def connect(self) -> None:
        sock = socket.create_connection((self._connect_to, self.port), timeout=self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]


class Client:
    def __init__(
        self,
        *,
        host: str = "tracker.localhost",
        port: int = 8443,
        scheme: str = "https",
        cafile: str | None = None,
        connect_to: str | None = None,
        host_header: str | None = None,
        origin: str | None = None,
        extra_headers: Mapping[str, str | list[str]] | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.host, self.port, self.scheme = host, port, scheme
        self.cafile, self.connect_to, self.host_header = cafile, connect_to, host_header
        self.origin = origin
        self.extra_headers = dict(extra_headers or {})
        self.timeout = timeout
        self.cookies: dict[str, str] = {}

    def _connection(self) -> http.client.HTTPConnection:
        if self.scheme == "https":
            context = ssl.create_default_context(cafile=self.cafile)
            return _TlsConnection(
                self.host,
                self.port,
                connect_to=self.connect_to,
                timeout=self.timeout,
                context=context,
            )
        return http.client.HTTPConnection(
            self.connect_to or self.host, self.port, timeout=self.timeout
        )

    def _remember(self, headers: list[tuple[str, str]]) -> None:
        for key, value in headers:
            if key.lower() != "set-cookie":
                continue
            pair, _, rest = value.partition(";")
            name, _, cookie = pair.partition("=")
            if cookie == "" or "max-age=0" in rest.lower():
                self.cookies.pop(name.strip(), None)
            else:
                self.cookies[name.strip()] = cookie.strip()

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str | list[str]] | None = None,
        body: bytes | None = None,
        form: dict[str, str] | None = None,
        chunked: bool = False,
    ) -> Response:
        """Send one request. A header value that is a list is sent as one header line per value
        (two ``X-Forwarded-For`` lines). ``chunked`` sends the body with ``Transfer-Encoding:
        chunked`` in blocks of 64 KiB and no ``Content-Length`` (the proxy buffers it)."""
        sent: dict[str, str | list[str]] = {**self.extra_headers, **(headers or {})}
        if self.host_header:
            sent.setdefault("Host", self.host_header)
        if self.cookies:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        if form is not None:
            body = urlencode(form).encode()
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        if method == "POST" and self.origin:
            sent.setdefault("Origin", self.origin)
        connection = self._connection()
        try:
            # A server may answer (413) before it has read the whole body.
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                if chunked:
                    assert body is not None
                    sent["Transfer-Encoding"] = "chunked"
                    blocks = [body[at : at + 65536] for at in range(0, len(body), 65536)]
                    plain = {k: v for k, v in sent.items() if isinstance(v, str)}
                    connection.request(
                        method, path, body=iter(blocks), headers=plain, encode_chunked=True
                    )
                elif any(isinstance(value, list) for value in sent.values()):
                    connection.putrequest(
                        method, path, skip_host="Host" in sent, skip_accept_encoding=True
                    )
                    for name, value in sent.items():
                        for one in value if isinstance(value, list) else [value]:
                            connection.putheader(name, one)
                    if body is not None:
                        connection.putheader("Content-Length", str(len(body)))
                    connection.endheaders(body)
                else:
                    plain = {k: v for k, v in sent.items() if isinstance(v, str)}
                    connection.request(method, path, body=body, headers=plain)
            response = connection.getresponse()
            data = response.read()
            received = response.getheaders()
        finally:
            connection.close()
        self._remember(received)
        return Response(response.status, received, data)

    def csrf_token(self, path: str = "/login") -> str:
        found = CSRF_META.search(self.request("GET", path).text)
        if found is None:
            raise AssertionError(f"no CSRF token on {path}")
        return found.group(1)

    def login(self, login_name: str, password: str) -> Response:
        token = self.csrf_token("/login")
        return self.request(
            "POST",
            "/login",
            form={"login_name": login_name, "password": password, "csrfmiddlewaretoken": token},
        )

    def post_form(self, path: str, form: dict[str, str], *, token_from: str) -> Response:
        """POST a form with the CSRF token of the page ``token_from``."""
        token = self.csrf_token(token_from)
        return self.request("POST", path, form={**form, "csrfmiddlewaretoken": token})

    def upload(
        self,
        path: str,
        name: str,
        data: bytes,
        content_type: str,
        *,
        token: str,
        chunked: bool = False,
    ) -> Response:
        """POST one file part named ``file`` with the CSRF token as a form field."""
        boundary = uuid.uuid4().hex
        lines = [
            f"--{boundary}",
            'Content-Disposition: form-data; name="csrfmiddlewaretoken"',
            "",
            token,
            f"--{boundary}",
            f'Content-Disposition: form-data; name="file"; filename="{name}"',
            f"Content-Type: {content_type}",
            "",
        ]
        head = ("\r\n".join(lines) + "\r\n").encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        return self.request(
            "POST",
            path,
            body=head + data + tail,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            chunked=chunked,
        )
