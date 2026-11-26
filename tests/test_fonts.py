"""Tests for src.preview.fonts (Nerd Font / PUA glyph detection)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("\ue0b0", True),
        ("\ue0b2", True),
        ("\ue000", True),
        ("\uf8ff", True),
        ("\uf07b", True),
        ("\U000f0001", True),
        ("\U00100001", True),
        ("", False),
        ("user@host ~ % ", False),
        ("➜ ✗ ⚡ λ \u276f ★", False),
        ("日本語", False),
        ("🚀", False),
    ],
)
def test_contains_nerd_font_glyphs_pua_ranges(text: str, expected: bool) -> None:
    from src.preview.fonts import contains_nerd_font_glyphs

    assert contains_nerd_font_glyphs(text) is expected


def test_theme_uses_nerd_fonts(mock_omz: Path, tmp_path: Path) -> None:
    from src.preview.fonts import theme_uses_nerd_fonts

    assert (
        theme_uses_nerd_fonts(mock_omz / "themes" / "nerdfont_demo.zsh-theme") is True
    )
    assert theme_uses_nerd_fonts(mock_omz / "themes" / "alpha.zsh-theme") is False
    assert (
        theme_uses_nerd_fonts(mock_omz / "themes" / "robbyrussell.zsh-theme") is False
    )
    assert theme_uses_nerd_fonts(None) is False
    assert theme_uses_nerd_fonts(tmp_path / "does_not_exist.zsh-theme") is False

    binary_theme = tmp_path / "binary.zsh-theme"
    binary_theme.write_bytes(b"PROMPT='\xff\xfe%# '\n")
    assert theme_uses_nerd_fonts(binary_theme) is False


def test_detect_nerd_font_installed_mocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.preview import fonts

    def _clear_cache() -> None:
        if hasattr(fonts.detect_nerd_font_installed, "cache_clear"):
            fonts.detect_nerd_font_installed.cache_clear()

    try:
        _clear_cache()
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        assert fonts.detect_nerd_font_installed() is None

        monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/fc-list")

        for font_output in (
            "JetBrainsMono Nerd Font:style=Regular\n",
            "MesloLGS NF:style=Regular\n",
            "Symbols Nerd Font Mono:style=Regular\n",
        ):
            _clear_cache()
            monkeypatch.setattr(
                subprocess,
                "run",
                lambda *_a, _out=font_output, **_kw: subprocess.CompletedProcess(
                    args=["fc-list"], returncode=0, stdout=_out, stderr=""
                ),
            )
            assert fonts.detect_nerd_font_installed() is True

        _clear_cache()
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_a, **_kw: subprocess.CompletedProcess(
                args=["fc-list"],
                returncode=0,
                stdout="DejaVu Sans:style=Book\nUbuntu Mono:style=Regular\n",
                stderr="",
            ),
        )
        assert fonts.detect_nerd_font_installed() is False

        def _timeout(*_a: Any, **_kw: Any) -> Any:
            raise subprocess.TimeoutExpired(cmd="fc-list", timeout=2)

        _clear_cache()
        monkeypatch.setattr(subprocess, "run", _timeout)
        assert fonts.detect_nerd_font_installed() is None

        def _os_error(*_a: Any, **_kw: Any) -> Any:
            raise OSError("fc-list failed")

        _clear_cache()
        monkeypatch.setattr(subprocess, "run", _os_error)
        assert fonts.detect_nerd_font_installed() is None
    finally:
        _clear_cache()
