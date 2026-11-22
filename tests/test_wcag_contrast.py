"""TC-208: contrast of the theme pairings, computed from the values in app.css (MOD-016)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS_PATH = (
    Path(__file__).resolve().parent.parent / "src" / "static_client" / "static" / "css" / "app.css"
)
BRAND = "#00A2E8"


def _css() -> str:
    return CSS_PATH.read_text(encoding="utf-8")


def _custom_properties(css: str) -> dict[str, str]:
    root = re.search(r":root\s*\{(.*?)\}", css, re.DOTALL)
    assert root, ":root block missing in app.css"
    return {
        name: value.strip().upper()
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", root.group(1))
    }


def _channel(value: int) -> float:
    srgb = value / 255
    return srgb / 12.92 if srgb <= 0.03928 else ((srgb + 0.055) / 1.055) ** 2.4


def _luminance(colour: str) -> float:
    assert re.fullmatch(r"#[0-9A-F]{6}", colour), colour
    r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def _ratio(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# (foreground, background, minimum ratio, label). Names starting with "--" are read from app.css.
TEXT_PAIRS = [
    ("#FFFFFF", "--tr-600", "white on #0077AA (primary button, badge)"),
    ("--tr-600", "#FFFFFF", "#0077AA on white (link)"),
    ("#FFFFFF", "--tr-800", "white on #00608A (button hover)"),
    ("--tr-800", "--tr-100", "#00608A on #E6F6FD"),
    ("#FFFFFF", "--tr-900", "white on #003F5C (button active)"),
    ("--tr-text", "--tr-500", "#212529 on #00A2E8 (navbar)"),
    ("--tr-text", "#FFFFFF", "body text on white"),
    ("--tr-text", "--tr-inactive", "#212529 on #C3C3C3 (inactive control label)"),
]
NON_TEXT_PAIRS = [
    ("--tr-800", "#FFFFFF", "focus ring on white"),
    ("--tr-800", "--tr-100", "focus ring on #E6F6FD"),
    ("--tr-900", "--tr-500", "focus ring on the navbar"),
    ("--tr-input-border", "#FFFFFF", "input border on white"),
]


def _resolve(token: str, props: dict[str, str]) -> str:
    return props[token] if token.startswith("--") else token


@pytest.mark.tc("TC-208")
@pytest.mark.parametrize(("fg", "bg", "label"), TEXT_PAIRS)
def test_text_pairings_reach_4_5_to_1(fg: str, bg: str, label: str) -> None:
    props = _custom_properties(_css())
    assert _ratio(_resolve(fg, props), _resolve(bg, props)) >= 4.5, label


@pytest.mark.tc("TC-208")
@pytest.mark.parametrize(("fg", "bg", "label"), NON_TEXT_PAIRS)
def test_non_text_pairings_reach_3_to_1(fg: str, bg: str, label: str) -> None:
    props = _custom_properties(_css())
    assert _ratio(_resolve(fg, props), _resolve(bg, props)) >= 3.0, label


@pytest.mark.tc("TC-208")
def test_brand_colour_fails_with_white_so_it_is_never_paired_that_way() -> None:
    props = _custom_properties(_css())
    assert props["--tr-500"] == BRAND
    assert _ratio("#FFFFFF", BRAND) < 4.5


@pytest.mark.tc("TC-208")
def test_no_rule_sets_white_text_on_the_brand_colour() -> None:
    css = _css()
    props = _custom_properties(css)
    white = {"#FFFFFF", "#FFF", "WHITE", "VAR(--TR-WHITE)"}
    brand = {BRAND, "VAR(--TR-500)"}
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if selector.strip().startswith(":root"):
            continue
        declarations = {
            name.strip().lower(): value.strip().upper()
            for name, value in re.findall(r"([\w-]+)\s*:\s*([^;]+);", body)
        }
        colour = declarations.get("color") or declarations.get("--bs-btn-color")
        background = (
            declarations.get("background-color")
            or declarations.get("background")
            or declarations.get("--bs-btn-bg")
        )
        if colour in white and background in brand:
            pytest.fail(f"white text on the brand colour in rule {selector.strip()!r}")
    assert props["--tr-white"] == "#FFFFFF"
