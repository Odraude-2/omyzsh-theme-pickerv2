"""Nerd Font and Powerline glyph detection utilities."""

from __future__ import annotations

import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

_UNICODE_ESCAPE_RE = re.compile(
    r"\\[uU]\{([0-9a-fA-F]{1,8})\}|\\u([0-9a-fA-F]{4})|\\U([0-9a-fA-F]{8}|[0-9a-fA-F]{4})"
)
_HEX_BYTES_RUN_RE = re.compile(r"(?:\\x[0-9a-fA-F]{2}){3,}")
_FONT_FAMILY_RE = re.compile(
    r"(?i:nerd|powerline|meslolgs|\bnf[mp]?\b)|(?<=[a-z0-9])NF[MP]?\b",
)


def _is_pua_codepoint(codepoint: int) -> bool:
    return (0xE000 <= codepoint <= 0xF8FF) or (0xF0000 <= codepoint <= 0x10FFFF)


def contains_nerd_font_glyphs(text: str) -> bool:
    """Return True if text contains Powerline or Nerd Font PUA glyphs."""
    if not text:
        return False
    return any(_is_pua_codepoint(ord(ch)) for ch in text)


def text_uses_nerd_fonts(content: str) -> bool:
    """Return True if theme source text contains PUA glyphs or Unicode escape literals."""
    if not content:
        return False

    if contains_nerd_font_glyphs(content):
        return True

    for match in _UNICODE_ESCAPE_RE.finditer(content):
        hex_value = match.group(1) or match.group(2) or match.group(3)
        if hex_value and _is_pua_codepoint(int(hex_value, 16)):
            return True

    for match in _HEX_BYTES_RUN_RE.finditer(content):
        raw_hex = match.group(0).replace("\\x", "")
        try:
            decoded = bytes.fromhex(raw_hex).decode("utf-8", errors="ignore")
        except ValueError:
            continue
        if contains_nerd_font_glyphs(decoded):
            return True

    return False


def theme_uses_nerd_fonts(theme_path: Path | str | None) -> bool:
    """Return True if a theme file contains PUA glyphs or Unicode escape literals."""
    if theme_path is None:
        return False

    path = Path(theme_path)
    try:
        if not path.is_file():
            return False
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False

    return text_uses_nerd_fonts(content)


@lru_cache(maxsize=1)
def detect_nerd_font_installed() -> bool | None:
    """Detect whether a Nerd Font or Powerline font is installed via fc-list.

    Returns True if detected, False if fc-list ran and none matched, or None
    if fc-list is unavailable or failed.
    """
    fc_list = shutil.which("fc-list")
    if fc_list is None:
        return None

    try:
        proc = subprocess.run(
            [fc_list, ":", "family"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if proc.returncode != 0:
        return None

    return bool(_FONT_FAMILY_RE.search(proc.stdout))
