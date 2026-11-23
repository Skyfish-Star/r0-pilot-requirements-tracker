"""TC-210 (``safe_next``), TC-212 (``client_address``) and the message-code allowlists (MOD-003).

The test module is its own URL configuration so ``resolve()`` has routes to resolve: a list
page, a catch-all that makes a 201-character path routable (so only the length rule refuses
it), the login pages and logout.
"""

from __future__ import annotations

import pytest
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings
from django.urls import path

from sessions_app.helpers import client_address, message_code, pack_address, safe_next

PROXY = "172.30.0.2"


def _view(request: HttpRequest, **kwargs: str) -> HttpResponse:
    return HttpResponse("x")


urlpatterns = [
    path("items/", _view, name="items"),
    path("login", _view, name="login"),
    path("login/code", _view, name="login_code"),
    path("logout", _view, name="logout"),
    path("long/<path:rest>", _view, name="long"),
    path("", _view, name="home"),
]

INVALID_NEXT = [
    "//evil.example",
    "/\\evil.example",
    "https://evil.example",
    "/a\\b",
    "/items/\x00",
    "/items/\nX-Injected: 1",
    "/items/\x7f",
    "/no-such-path",
    "/login",
    "/login/code",
    "/logout",
    "/" + "a" * 200,  # 201 characters
    "javascript:alert(1)",
    "items/",
    "",
    None,
    42,
]


@pytest.mark.tc("TC-210")
@override_settings(ROOT_URLCONF=__name__)
@pytest.mark.parametrize("value", INVALID_NEXT)
def test_every_invalid_next_value_returns_the_home_path(value: object) -> None:
    assert safe_next(value) == "/"


@pytest.mark.tc("TC-210")
@override_settings(ROOT_URLCONF=__name__)
def test_valid_next_values_are_returned_unchanged() -> None:
    long_path = "/long/" + "a" * 194  # exactly 200 characters
    assert len(long_path) == 200
    assert safe_next(long_path) == long_path
    assert safe_next("/items/") == "/items/"
    assert safe_next("/items/?status=New") == "/items/?status=New"


@pytest.mark.tc("TC-210")
@override_settings(ROOT_URLCONF=__name__)
def test_a_201_character_routable_path_is_refused_by_length_only() -> None:
    routable = "/long/" + "a" * 195
    assert len(routable) == 201
    assert safe_next(routable) == "/"


def _request(peer: str | None, forwarded: str | None) -> HttpRequest:
    extra: dict[str, str] = {}
    if peer is not None:
        extra["REMOTE_ADDR"] = peer
    if forwarded is not None:
        extra["HTTP_X_FORWARDED_FOR"] = forwarded
    return RequestFactory().get("/", **extra)


@pytest.mark.tc("TC-212")
@override_settings(TRACKER_PROXY_ADDRESS=PROXY)
def test_header_is_used_only_when_the_peer_is_the_proxy() -> None:
    assert client_address(_request(PROXY, "203.0.113.7")) == "203.0.113.7"
    assert client_address(_request(PROXY, "2001:db8::1")) == "2001:db8::1"


@pytest.mark.tc("TC-212")
@override_settings(TRACKER_PROXY_ADDRESS=PROXY)
def test_forged_header_from_another_peer_is_ignored() -> None:
    assert client_address(_request("198.51.100.20", "203.0.113.9")) == "198.51.100.20"


@pytest.mark.tc("TC-212")
@override_settings(TRACKER_PROXY_ADDRESS=PROXY)
def test_no_header_gives_the_connection_address() -> None:
    assert client_address(_request(PROXY, None)) == PROXY
    assert client_address(_request("198.51.100.20", None)) == "198.51.100.20"


@pytest.mark.tc("TC-212")
@override_settings(TRACKER_PROXY_ADDRESS=PROXY)
@pytest.mark.parametrize("header", ["not-an-address", "1.2.3.4, 5.6.7.8", "", "1.2.3"])
def test_malformed_header_from_the_proxy_falls_back_to_the_peer(header: str) -> None:
    assert client_address(_request(PROXY, header)) == PROXY


@pytest.mark.tc("TC-212")
@override_settings(TRACKER_PROXY_ADDRESS="")
def test_without_a_configured_proxy_nobody_is_trusted() -> None:
    assert client_address(_request(PROXY, "203.0.113.7")) == PROXY


def test_pack_address_gives_4_or_16_bytes() -> None:
    assert len(pack_address("203.0.113.7")) == 4
    assert len(pack_address("2001:db8::1")) == 16


def test_message_codes_come_from_the_allowlists_only() -> None:
    assert message_code("reason", "session_expired") == "msg.session_expired"
    assert message_code("reason", "<script>") is None
    assert message_code("notice", "others_ended") == "msg.others_ended"
    assert message_code("notice", "session_expired") is None
    assert message_code("other", "others_ended") is None
    assert message_code("notice", None) is None
