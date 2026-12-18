"""Row 118: every admin colour is a variable, with a dark set kept in step."""

from __future__ import annotations

import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[2] / "app" / "admin" / "static" / "admin.css").read_text()

LIGHT = ":root {"
DARK = ':root[data-theme="dark"] {'
MEDIA = "@media (prefers-color-scheme: dark) {"
MEDIA_SELECTOR = ':root:not([data-theme="light"]) {'


def _block(start: str, text: str = CSS) -> str:
    """The text between *start* and its matching closing brace."""
    i = text.index(start) + len(start)
    depth = 1
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i:j]
    raise AssertionError(f"unclosed block {start}")


def _names(block: str) -> set[str]:
    return set(re.findall(r"(--[a-z0-9-]+)\s*:", block))


def _without_variable_blocks() -> str:
    rest = CSS
    for start in (MEDIA, DARK, LIGHT):
        i = rest.index(start)
        body = _block(start, rest)
        rest = rest[:i] + rest[i + len(start) + len(body) + 1 :]
    return re.sub(r"/\*.*?\*/", "", rest, flags=re.S)


def test_no_colour_outside_variable_blocks() -> None:
    rest = _without_variable_blocks()
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", rest)
    assert not re.findall(r"rgba?\(\s*\d", rest)
    assert not re.findall(r":\s*[^;{}]*\b(white|black)\b(?!-)", rest)


def test_dark_set_defines_every_light_variable() -> None:
    light = _names(_block(LIGHT))
    dark = _names(_block(DARK))
    media = _names(_block(MEDIA_SELECTOR, _block(MEDIA)))
    assert light, "no variables in :root"
    assert dark == light
    assert media == dark


def test_light_wins_over_dark_device() -> None:
    assert MEDIA_SELECTOR in _block(MEDIA)


def test_color_scheme_follows() -> None:
    assert "color-scheme: light" in _block(LIGHT)
    assert "color-scheme: dark" in _block(DARK)
    assert "color-scheme: dark" in _block(MEDIA_SELECTOR, _block(MEDIA))


def test_dark_blocks_are_identical() -> None:
    norm = lambda b: sorted(line.strip() for line in b.strip().splitlines() if line.strip())  # noqa: E731
    assert norm(_block(DARK)) == norm(_block(MEDIA_SELECTOR, _block(MEDIA)))


def test_theme_switch_rule_beats_form_inline() -> None:
    """The switch is <form class="inline theme-switch">: `form.inline` (0,1,1) would win
    over a bare `.theme-switch` (0,1,0) and the buttons would touch (row 118 review)."""
    css = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    rule = re.search(r"([^{}]*\btheme-switch\b[^{}]*)\{([^}]*gap[^}]*)\}", css)
    assert rule, "no theme-switch rule with a gap"
    selector = rule.group(1).strip()
    assert selector.startswith("form.") or ".inline.theme-switch" in selector, selector


def test_live_controls_sit_on_one_line_without_beating_hidden() -> None:
    """Row 120: Pause, Every and the bar wrap as one row; `display` on #log-live must not
    override its `hidden` attribute (an older page keeps the controls hidden)."""
    css = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    rules = re.findall(r"([^{}]*#log-live[^{}]*)\{([^}]*)\}", css)
    shown = [sel.strip() for sel, body in rules if re.search(r"display\s*:\s*flex", body)]
    assert shown == ["#log-live:not([hidden])"], shown
    for sel, body in rules:
        if "display" in body and "label" not in sel:
            assert ":not([hidden])" in sel, sel
    assert any("#log-live label" in sel and "display: inline" in body for sel, body in rules)
