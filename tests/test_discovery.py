"""Tests for src.themes.discovery (ThemeDiscovery)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests


def test_scan_local_themes_no_network(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    themes = discovery.scan_local_themes()

    assert themes == sorted(themes)
    assert "alpha" in themes
    assert "robbyrussell" in themes
    assert "wezm+" in themes
    assert "my_custom" in themes
    assert "powerlevel10k/powerlevel10k" in themes


def test_scan_local_themes_respects_env_vars(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery()
    themes = discovery.scan_local_themes()

    assert discovery.omz_path == isolate_environment.omz
    assert discovery.custom_path == isolate_environment.custom
    assert (
        discovery.cache_dir
        == isolate_environment.xdg_cache / "omz-theme-picker" / "themes"
    )
    assert "alpha" in themes
    assert "powerlevel10k/powerlevel10k" in themes
    assert not (isolate_environment.cwd / ".cache").exists()


def test_get_theme_source_and_precedence(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.themes.discovery import ThemeDiscovery

    cache_dir = isolate_environment.xdg_cache / "themes"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "remote_only.zsh-theme").write_text(
        'PROMPT="REMOTE"\n', encoding="utf-8"
    )

    # Custom theme overriding builtin 'alpha' must win precedence.
    override_path = mock_omz / "custom" / "themes" / "alpha.zsh-theme"
    override_path.write_text('PROMPT="CUSTOM_ALPHA"\n', encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
    )

    assert discovery.get_theme_source("robbyrussell") == "builtin"
    assert discovery.get_theme_source("my_custom") == "custom"
    assert discovery.get_theme_source("powerlevel10k/powerlevel10k") == "custom"
    assert discovery.get_theme_source("remote_only") == "remote"
    assert discovery.get_theme_source("does_not_exist") == "missing"
    assert discovery.get_theme_source("alpha") == "custom"
    assert discovery.get_theme_path("alpha") == override_path


def test_get_theme_path_valid_and_nested(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.themes.discovery import ThemeDiscovery

    cache_dir = isolate_environment.xdg_cache / "themes"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_theme = cache_dir / "cached_demo.zsh-theme"
    cached_theme.write_text('PROMPT="CACHED"\n', encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
    )

    assert discovery.get_theme_path("alpha") == mock_omz / "themes" / "alpha.zsh-theme"
    assert discovery.get_theme_path("wezm+") == mock_omz / "themes" / "wezm+.zsh-theme"
    assert (
        discovery.get_theme_path("my_custom")
        == mock_omz / "custom" / "themes" / "my_custom.zsh-theme"
    )
    assert (
        discovery.get_theme_path("powerlevel10k/powerlevel10k")
        == mock_omz / "custom" / "themes" / "powerlevel10k" / "powerlevel10k.zsh-theme"
    )
    assert discovery.get_theme_path("cached_demo") == cached_theme


@pytest.mark.parametrize(
    "bad_name",
    [
        "../etc/passwd",
        "../../secret",
        "/etc/passwd",
        "sub/../../evil",
        "..\\evil",
        "",
        ".",
        "..",
        "foo\x00bar",
    ],
)
def test_get_theme_path_rejects_path_traversal(
    bad_name: str,
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    calls = 0

    def _spy_get(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        raise AssertionError("Network must not be called for invalid theme names")

    monkeypatch.setattr(requests, "get", _spy_get)

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )

    try:
        resolved = discovery.get_theme_path(bad_name)
    except ValueError:
        resolved = None

    assert resolved is None
    assert calls == 0


def test_is_cached(mock_omz: Path, isolate_environment: SimpleNamespace) -> None:
    from src.themes.discovery import ThemeDiscovery

    cache_dir = isolate_environment.xdg_cache / "themes"
    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
    )

    assert discovery.is_cached("agnoster") is False
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "agnoster.zsh-theme").write_text('PROMPT="AG"\n', encoding="utf-8")
    assert discovery.is_cached("agnoster") is True


def test_fetch_remote_themes_caching_and_ttl(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    call_count = 0

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> list[dict[str, str]]:
            return [
                {"name": "agnoster.zsh-theme"},
                {"name": "bira.zsh-theme"},
                {"name": "README.md"},
            ]

    def _fake_get(*_args: Any, **_kwargs: Any) -> _FakeResp:
        nonlocal call_count
        call_count += 1
        return _FakeResp()

    monkeypatch.setattr(requests, "get", _fake_get)

    cache_dir = isolate_environment.xdg_cache / "themes"
    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
        remote_ttl_seconds=3600,
    )

    first = discovery.fetch_remote_themes(force=False)
    assert first == ["agnoster", "bira"]
    assert call_count == 1

    second = discovery.fetch_remote_themes(force=False)
    assert second == ["agnoster", "bira"]
    assert call_count == 1

    forced = discovery.fetch_remote_themes(force=True)
    assert forced == ["agnoster", "bira"]
    assert call_count == 2

    expired_discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
        remote_ttl_seconds=0,
    )
    expired_res = expired_discovery.fetch_remote_themes(force=False)
    assert expired_res == ["agnoster", "bira"]
    assert call_count == 3


def test_fetch_remote_themes_offline_fallback(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    def _fail_get(*_args: Any, **_kwargs: Any) -> Any:
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", _fail_get)

    cache_dir = isolate_environment.xdg_cache / "themes"
    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
        remote_ttl_seconds=0,
    )
    assert discovery.fetch_remote_themes(force=True) == []

    # With stale cache present, offline fallback returns stale entries.
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "remote_list.txt").write_text("bira\nagnoster\n", encoding="utf-8")
    assert discovery.fetch_remote_themes(force=True) == ["agnoster", "bira"]


def test_scan_themes_include_remote_false_vs_true(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> list[dict[str, str]]:
            return [{"name": "ys.zsh-theme"}]

    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: _FakeResp())

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )

    local_only = discovery.scan_themes(include_remote=False)
    assert "alpha" in local_only
    assert "ys" not in local_only

    with_remote = discovery.scan_themes(include_remote=True)
    assert "alpha" in with_remote
    assert "ys" in with_remote


def test_get_theme_metadata_flags(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )

    robby = discovery.get_theme_metadata("robbyrussell")
    assert robby["uses_git"] is True
    assert robby["uses_rprompt"] is False

    rprompt = discovery.get_theme_metadata("rprompt_demo")
    assert rprompt["uses_rprompt"] is True

    multi = discovery.get_theme_metadata("multiline_precmd")
    assert multi["is_multiline"] is True
    assert multi["has_precmd"] is True

    nf = discovery.get_theme_metadata("nerdfont_demo")
    assert nf["uses_nerd_font"] is True

    plain = discovery.get_theme_metadata("wezm+")
    assert plain == {
        "uses_git": False,
        "uses_rprompt": False,
        "is_multiline": False,
        "uses_nerd_font": False,
        "has_precmd": False,
    }

    missing = discovery.get_theme_metadata("no_such_theme")
    assert all(value is False for value in missing.values())
