"""Async Textual Pilot tests for src.main.ThemePreviewApp."""

from __future__ import annotations

import asyncio
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest


async def _wait_until(
    predicate: Callable[[], bool],
    pilot: Any,
    timeout: float = 4.0,
    step: float = 0.05,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await pilot.pause(step)
        if predicate():
            return
    raise AssertionError("Timed out waiting for TUI condition")


def _make_app(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    *,
    fetch_remote: bool = False,
    dry_run: bool = False,
    no_apply: bool = False,
) -> Any:
    from src.apply.engine import ApplyEngine
    from src.main import ThemePreviewApp
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    sandbox = SandboxManager(omz_path=isolate_environment.omz)
    preview_engine = PreviewEngine(sandbox, discovery)
    apply_engine = ApplyEngine(discovery)
    return ThemePreviewApp(
        discovery=discovery,
        sandbox=sandbox,
        preview_engine=preview_engine,
        apply_engine=apply_engine,
        dry_run=dry_run,
        no_apply=no_apply,
        favorites_path=tmp_path / "favorites.txt",
        fetch_remote=fetch_remote,
    )


def _highlighted_name(app: Any) -> str | None:
    from textual.widgets import ListView

    lv = app.query_one("#theme_list", ListView)
    child = lv.highlighted_child
    return getattr(child, "theme_name", None)


@pytest.mark.asyncio
async def test_tui_mount_initial_preview_and_active_badge(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    from textual.widgets import Label, ListView, Static

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_until(
            lambda: "Theme: " in str(app.query_one("#preview_meta", Static).render())
            and "Rendering" not in str(app.query_one("#preview_meta", Static).render()),
            pilot,
        )

        lv = app.query_one("#theme_list", ListView)
        assert len(lv.children) >= 5
        assert _highlighted_name(app) == "alpha"

        active_labels = [
            str(child.query_one(Label).render())
            for child in lv.children
            if getattr(child, "theme_name", None) == "alpha"
        ]
        assert active_labels
        assert "active" in active_labels[0].lower() or "★" in active_labels[0]

        preview_text = str(app.query_one("#preview_output", Static).render())
        assert preview_text.strip() != ""
        assert list(isolate_environment.cwd.iterdir()) == []


@pytest.mark.asyncio
async def test_tui_navigation_keys(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.widgets import ListView

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        lv = app.query_one("#theme_list", ListView)
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)

        start_idx = lv.index or 0
        await pilot.press("j")
        assert lv.index == start_idx + 1

        await pilot.press("k")
        assert lv.index == start_idx

        await pilot.press("G")
        assert lv.index == len(app.filtered_themes) - 1

        await pilot.press("g")
        assert lv.index == 0

        await pilot.press("pagedown")
        assert (lv.index or 0) > 0

        await pilot.press("pageup")
        assert lv.index == 0

        await pilot.press("r")
        await pilot.pause(0.05)
        assert 0 <= (lv.index or 0) < len(app.filtered_themes)

        await pilot.press("c")
        await _wait_until(lambda: _highlighted_name(app) == "alpha", pilot)


@pytest.mark.asyncio
async def test_tui_live_search_and_filter_modes(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.widgets import Label

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
        initial_count = len(app.filtered_themes)

        # Live search via /
        await pilot.press("slash")
        for ch in "powerlevel":
            await pilot.press(ch)
        await _wait_until(
            lambda: app.filtered_themes == ["powerlevel10k/powerlevel10k"],
            pilot,
        )

        # Clear search via Esc
        await pilot.press("escape")
        await _wait_until(lambda: len(app.filtered_themes) == initial_count, pilot)

        # Mark current theme as favorite with f
        current = _highlighted_name(app)
        assert current is not None
        await pilot.press("f")
        await _wait_until(lambda: current in app.favorites, pilot)

        # Cycle filter modes with t: All -> Installed -> Favorites -> No-NF
        await pilot.press("t")
        await _wait_until(
            lambda: "[Installed]" in str(app.query_one("#theme_count", Label).render()),
            pilot,
        )

        await pilot.press("t")
        await _wait_until(
            lambda: "[Favorites]" in str(app.query_one("#theme_count", Label).render()),
            pilot,
        )
        assert current in app.filtered_themes

        await pilot.press("t")
        await _wait_until(
            lambda: "[No-NF]" in str(app.query_one("#theme_count", Label).render()),
            pilot,
        )
        assert "nerdfont_demo" not in app.filtered_themes


@pytest.mark.asyncio
async def test_tui_preview_toggles_dirty_git_and_exit_code(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    from textual.widgets import Static

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_until(
            lambda: "Exit: 0" in str(app.query_one("#preview_meta", Static).render()),
            pilot,
        )
        assert app.exit_code == 0
        assert app.dirty_git is True

        await pilot.press("s")
        await _wait_until(
            lambda: "Exit: 1" in str(app.query_one("#preview_meta", Static).render()),
            pilot,
        )
        assert app.exit_code == 1
        assert "Exit: 1" in str(app.query_one("#preview_meta", Static).render())

        await pilot.press("d")
        await _wait_until(
            lambda: "Git: clean"
            in str(app.query_one("#preview_meta", Static).render()),
            pilot,
        )
        assert app.dirty_git is False
        assert "Git: clean" in str(app.query_one("#preview_meta", Static).render())


@pytest.mark.asyncio
async def test_tui_nerd_font_warning_banner(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    from textual.widgets import ListView, Static

    import src.main as main_mod
    import src.preview.fonts as fonts_mod

    monkeypatch.setattr(fonts_mod, "detect_nerd_font_installed", lambda: False)
    monkeypatch.setattr(main_mod, "detect_nerd_font_installed", lambda: False)

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_until(lambda: "nerdfont_demo" in app.filtered_themes, pilot)

        lv = app.query_one("#theme_list", ListView)
        lv.index = app.filtered_themes.index("nerdfont_demo")
        await _wait_until(
            lambda: app.query_one("#nf_banner", Static).has_class("visible"),
            pilot,
        )
        banner_text = str(app.query_one("#nf_banner", Static).render())
        assert "Nerd Font" in banner_text

        lv.index = app.filtered_themes.index("alpha")
        await _wait_until(
            lambda: not app.query_one("#nf_banner", Static).has_class("visible"),
            pilot,
        )


@pytest.mark.asyncio
async def test_tui_apply_confirmation_modal_cancel_and_confirm(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.widgets import ListView

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_until(lambda: "robbyrussell" in app.filtered_themes, pilot)
        lv = app.query_one("#theme_list", ListView)
        lv.index = app.filtered_themes.index("robbyrussell")
        await pilot.pause(0.05)

        # Open confirmation modal and cancel via Escape.
        await pilot.press("enter")
        await _wait_until(lambda: len(app.screen_stack) > 1, pilot)
        await pilot.press("escape")
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)
        assert 'ZSH_THEME="alpha"' in isolate_environment.zshrc.read_text(
            encoding="utf-8"
        )

        # Open confirmation modal again and confirm with 'y' (never double-Enter).
        await pilot.press("enter")
        await _wait_until(lambda: len(app.screen_stack) > 1, pilot)
        await pilot.press("y")
        await _wait_until(
            lambda: len(app.screen_stack) == 1
            and 'ZSH_THEME="robbyrussell"'
            in isolate_environment.zshrc.read_text(encoding="utf-8"),
            pilot,
        )


@pytest.mark.asyncio
async def test_tui_help_restore_modals_and_quit_cleanup(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    app = _make_app(isolate_environment, tmp_path)
    sandbox_path: Path | None = None

    async with app.run_test(size=(120, 40)) as pilot:
        await _wait_until(lambda: app.sandbox.base_path.exists(), pilot)
        sandbox_path = app.sandbox.base_path

        await pilot.press("question_mark")
        await _wait_until(lambda: len(app.screen_stack) > 1, pilot)
        await pilot.press("escape")
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        await pilot.press("u")
        await _wait_until(lambda: len(app.screen_stack) > 1, pilot)
        await pilot.press("escape")
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        await pilot.press("q")
        await asyncio.sleep(0.05)

    assert sandbox_path is not None
    assert not sandbox_path.exists()


@pytest.mark.asyncio
async def test_tui_scrollable_paging_and_home_end_keys(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.widgets import ListView

    themes_dir = isolate_environment.omz / "themes"
    for idx in range(25):
        (themes_dir / f"extra_{idx:02d}.zsh-theme").write_text(
            f'PROMPT="E{idx} > "\n', encoding="utf-8"
        )

    app = _make_app(isolate_environment, tmp_path)
    async with app.run_test(size=(80, 14)) as pilot:
        lv = app.query_one("#theme_list", ListView)
        await _wait_until(lambda: len(app.filtered_themes) >= 25, pilot)

        lv.index = 0
        await pilot.pause(0.02)
        await pilot.press("pagedown")
        await pilot.pause(0.05)
        paged_idx = lv.index
        assert paged_idx is not None and paged_idx > 0

        await pilot.press("pageup")
        await pilot.pause(0.05)
        assert lv.index == 0

        await pilot.press("end")
        await pilot.pause(0.05)
        assert lv.index == len(app.filtered_themes) - 1

        await pilot.press("home")
        await pilot.pause(0.05)
        assert lv.index == 0


@pytest.mark.asyncio
async def test_tui_safe_teardown_during_pending_preview_timer(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _make_app(isolate_environment, tmp_path)
    orig_schedule = app._schedule_preview
    scheduled: list[str] = []

    def _schedule_pending_timer(
        theme_name: str, delay: float = 0.08, *, immediate: bool = False
    ) -> None:
        scheduled.append(theme_name)
        orig_schedule(
            theme_name,
            delay=delay if immediate else max(delay, 1.0),
            immediate=immediate,
        )

    monkeypatch.setattr(app, "_schedule_preview", _schedule_pending_timer)
    sandbox_path: Path | None = None

    async with app.run_test(size=(100, 24)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
        sandbox_path = app.sandbox.base_path
        assert sandbox_path.exists()

        scheduled.clear()
        await pilot.press("j")
        assert scheduled
        assert scheduled[-1] == _highlighted_name(app)
        assert app._preview_timer is not None

    assert not app.is_running
    assert not app.screen_stack
    assert app._preview_timer is None
    assert sandbox_path is not None and not sandbox_path.exists()


@pytest.mark.asyncio
async def test_tui_resolve_zshrc_error_shows_error_notification(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _make_app(isolate_environment, tmp_path)

    def _raise_resolve_error() -> Path:
        raise OSError("Too many levels of symbolic links")

    async with app.run_test(size=(100, 24)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
        monkeypatch.setattr(
            app.apply_engine, "resolve_zshrc_path", _raise_resolve_error
        )

        await pilot.press("enter")
        await pilot.pause(0.05)
        assert len(app.screen_stack) == 1

        await pilot.press("u")
        await pilot.pause(0.05)
        assert len(app.screen_stack) == 1
        assert len(app._notifications) >= 2


@pytest.mark.asyncio
async def test_tui_sync_actions_noop_when_inactive(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    app = _make_app(isolate_environment, tmp_path)
    app.filtered_themes = ["alpha", "robbyrussell"]
    assert not app._ui_active()
    assert app._search_has_focus() is False
    assert app._active_theme_list() is None
    app.action_focus_search()
    app.action_random_theme()
    await app.action_clear_or_focus_list()
    await app.action_jump_current()

    async with app.run_test(size=(100, 24)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
        assert app._ui_active()

    assert not app._ui_active()
    assert app._search_has_focus() is False
    assert app._active_theme_list() is None
    app.action_focus_search()
    app.action_random_theme()
    await app.action_clear_or_focus_list()
    await app.action_jump_current()
