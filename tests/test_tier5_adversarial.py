"""Tier 5 adversarial regression and branch-coverage tests across all 7 modules."""

from __future__ import annotations

import asyncio
import gc
import logging
import os
import shutil
import subprocess
import threading
import time
import warnings
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_tui_app(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    *,
    fetch_remote: bool = False,
    dry_run: bool = False,
    no_apply: bool = False,
    preview_engine: Any = None,
    discovery: Any = None,
    apply_engine: Any = None,
) -> Any:
    from src.apply.engine import ApplyEngine
    from src.main import ThemePreviewApp
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    disc = (
        discovery
        if discovery is not None
        else ThemeDiscovery(
            omz_path=isolate_environment.omz,
            custom_path=isolate_environment.custom,
            cache_dir=isolate_environment.xdg_cache / "themes",
        )
    )
    sandbox = SandboxManager(omz_path=isolate_environment.omz)
    prev = (
        preview_engine if preview_engine is not None else PreviewEngine(sandbox, disc)
    )
    app_eng = apply_engine if apply_engine is not None else ApplyEngine(disc)
    return ThemePreviewApp(
        discovery=disc,
        sandbox=sandbox,
        preview_engine=prev,
        apply_engine=app_eng,
        dry_run=dry_run,
        no_apply=no_apply,
        favorites_path=tmp_path / "favorites.txt",
        fetch_remote=fetch_remote,
    )


async def _wait_until(
    predicate: Any,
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


# ---------------------------------------------------------------------------
# GAP-1..GAP-12 Regression Tests
# ---------------------------------------------------------------------------


def test_gap1_symlinked_custom_theme_file_and_nested_dir_preview(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    outside = tmp_path / "external_dotfiles"
    (outside / "ext_nested").mkdir(parents=True)
    sym_file_target = outside / "sym_custom.zsh-theme"
    sym_file_target.write_text('PROMPT="SYM_FILE > "\n', encoding="utf-8")
    sym_dir_target = outside / "ext_nested"
    (sym_dir_target / "ext_nested.zsh-theme").write_text(
        'PROMPT="SYM_DIR > "\n', encoding="utf-8"
    )

    custom_themes = mock_omz / "custom" / "themes"
    (custom_themes / "sym_custom.zsh-theme").symlink_to(sym_file_target)
    (custom_themes / "ext_nested").symlink_to(sym_dir_target)

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    local = discovery.scan_local_themes()
    assert "sym_custom" in local
    assert "ext_nested/ext_nested" in local

    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        res_file = engine.generate_preview_details("sym_custom")
        assert res_file.error is None
        assert "SYM_FILE >" in res_file.output

        res_dir = engine.generate_preview_details("ext_nested/ext_nested")
        assert res_dir.error is None
        assert "SYM_DIR >" in res_dir.output

        # Discovery=None fallback must also accept symlinked custom themes.
        (sandbox.custom_dir / "themes" / "sym_custom.zsh-theme").symlink_to(
            sym_file_target
        )
        engine_no_disc = PreviewEngine(sandbox, discovery=None)
        res_fallback = engine_no_disc.generate_preview_details("sym_custom")
        assert res_fallback.error is None
        assert "SYM_FILE >" in res_fallback.output

        # Path traversal must remain blocked.
        res_bad = engine.generate_preview_details("../external_dotfiles/sym_custom")
        assert res_bad.error is not None
        assert "Invalid theme name" in res_bad.error


@pytest.mark.asyncio
async def test_gap2_early_exit_mid_mount_no_mount_error_or_runtime_warning(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from src.apply.engine import ApplyEngine
    from src.main import ThemePreviewApp
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    class EarlyExitApp(ThemePreviewApp):
        async def on_mount(self) -> None:
            self.exit()
            await super().on_mount()

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    sandbox = SandboxManager(omz_path=isolate_environment.omz)
    app = EarlyExitApp(
        discovery=discovery,
        sandbox=sandbox,
        preview_engine=PreviewEngine(sandbox, discovery),
        apply_engine=ApplyEngine(discovery),
        favorites_path=tmp_path / "favorites.txt",
        fetch_remote=True,
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        async with app.run_test(size=(100, 30)):
            pass
        assert not app._ui_active()
        app._start_preview_worker("alpha")
        await app._rebuild_list()
        gc.collect()

    unawaited = [
        str(w.message)
        for w in caught
        if issubclass(w.category, RuntimeWarning)
        and "was never awaited" in str(w.message)
    ]
    assert unawaited == []


@pytest.mark.asyncio
async def test_gap3_stale_preview_worker_does_not_overwrite_empty_search(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.widgets import Input, Static

    from src.preview.engine import PreviewResult

    started = threading.Event()
    release = threading.Event()

    class SlowPreviewEngine:
        def generate_preview_details(
            self,
            theme_name: str,
            width: int = 80,
            exit_code: int = 0,
            dirty_git: bool = True,
            color_mode: str = "auto",
        ) -> PreviewResult:
            started.set()
            release.wait(timeout=2.0)
            return PreviewResult(
                output=f"STALE_PROMPT:{theme_name}",
                prompt=f"STALE_PROMPT:{theme_name}",
                cached=False,
                elapsed_ms=50.0,
            )

    app = _make_tui_app(
        isolate_environment,
        tmp_path,
        preview_engine=SlowPreviewEngine(),
    )
    try:
        async with app.run_test(size=(100, 30)) as pilot:
            await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
            app._start_preview_worker("alpha")
            assert await asyncio.to_thread(started.wait, 2.0)

            search = app.query_one("#search_input", Input)
            search.value = "zzz_no_such_theme"
            app.search_query = "zzz_no_such_theme"
            await app._rebuild_list(preserve_selection=True)
            assert app.filtered_themes == []
            assert (
                str(app.query_one("#preview_meta", Static).render())
                == "No matching themes"
            )

            release.set()
            await pilot.pause(0.15)
            assert (
                str(app.query_one("#preview_meta", Static).render())
                == "No matching themes"
            )
            assert "STALE_PROMPT" not in str(
                app.query_one("#preview_output", Static).render()
            )
    finally:
        release.set()


def test_gap4_false_conditional_theme_renders_while_syntax_and_explicit_errors_fail(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    themes_dir = mock_omz / "themes"
    (themes_dir / "cond_ok.zsh-theme").write_text(
        'PROMPT="COND_OK > "\n[[ -n "$UNSET_VAR_XYZ" ]] && PROMPT+="extra"\n',
        encoding="utf-8",
    )
    (themes_dir / "syntax_err.zsh-theme").write_text(
        'PROMPT="BROKEN > "\nif [[ broken\n',
        encoding="utf-8",
    )
    (themes_dir / "explicit_err.zsh-theme").write_text(
        'print -u2 "error: plugin required"\nreturn 1\n',
        encoding="utf-8",
    )

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)

        ok = engine.generate_preview_details("cond_ok")
        assert ok.error is None
        assert "COND_OK >" in ok.output

        bad_syntax = engine.generate_preview_details("syntax_err")
        assert bad_syntax.output == ""
        assert bad_syntax.error is not None
        assert "parse error" in bad_syntax.error.lower()

        explicit = engine.generate_preview_details("explicit_err")
        assert explicit.output == ""
        assert explicit.error is not None
        assert "plugin required" in explicit.error


@pytest.mark.asyncio
async def test_gap5_unreadable_zshrc_does_not_crash_get_current_theme_or_tui(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    zshrc = isolate_environment.zshrc
    os.chmod(zshrc, 0o000)
    try:
        discovery = ThemeDiscovery(
            omz_path=isolate_environment.omz,
            custom_path=isolate_environment.custom,
            cache_dir=isolate_environment.xdg_cache / "themes",
        )
        engine = ApplyEngine(discovery)
        if os.geteuid() != 0:
            assert engine.get_current_theme() is None

        app = _make_tui_app(isolate_environment, tmp_path)
        async with app.run_test(size=(100, 30)) as pilot:
            await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
            if os.geteuid() != 0:
                assert app.active_theme is None
    finally:
        os.chmod(zshrc, 0o644)

    # Also test symlink loop (triggers OSError regardless of UID).
    loop_a = isolate_environment.zdotdir / "loop_a"
    loop_b = isolate_environment.zdotdir / "loop_b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    loop_engine = ApplyEngine(discovery, zshrc_path=loop_a)
    assert loop_engine.get_current_theme() is None


def test_gap6_non_utf8_zshrc_and_unwritable_custom_themes_atomic(
    isolate_environment: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    isolate_environment.zshrc.write_bytes(
        b'# Latin1 comment \xff\xfe\nZSH_THEME="alpha"\nsource "$ZSH/oh-my-zsh.sh"\n'
    )
    cache_dir = isolate_environment.xdg_cache / "themes"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "rem_ro.zsh-theme").write_text('PROMPT="REM > "\n', encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=cache_dir,
    )
    engine = ApplyEngine(discovery)

    diff = engine.preview_diff("robbyrussell")
    assert '-ZSH_THEME="alpha"' in diff
    assert '+ZSH_THEME="robbyrussell"' in diff

    engine.apply_theme("robbyrussell")
    assert engine.get_current_theme() == "robbyrussell"
    restore_msg = engine.restore_latest_backup()
    assert "Restored" in restore_msg
    assert engine.get_current_theme() == "alpha"

    # If _install_custom_theme fails, .zshrc must remain untouched and no backup created.
    before_bytes = isolate_environment.zshrc.read_bytes()
    for old_b in isolate_environment.zdotdir.glob(".zshrc.backup_*"):
        old_b.unlink()

    def _fail_install(*_args: Any, **_kwargs: Any) -> Path:
        raise PermissionError("read-only custom themes")

    monkeypatch.setattr(engine, "_install_custom_theme", _fail_install)
    with pytest.raises(PermissionError):
        engine.apply_theme("rem_ro")

    assert isolate_environment.zshrc.read_bytes() == before_bytes
    assert list(isolate_environment.zdotdir.glob(".zshrc.backup_*")) == []


@pytest.mark.parametrize(
    "bad_name",
    ["alpha\n", " alpha", "alpha ", "\talpha", "alpha\r"],
)
def test_gap7_apply_engine_rejects_trailing_newline_and_whitespace(
    bad_name: str,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    fake_theme = isolate_environment.omz / "themes" / "alpha.zsh-theme"
    monkeypatch.setattr(discovery, "get_theme_path", lambda _name: fake_theme)
    engine = ApplyEngine(discovery)

    with pytest.raises(ValueError, match="Invalid theme name"):
        engine.apply_theme(bad_name)


def test_gap8_fetch_remote_themes_returns_results_when_cache_dir_unwritable(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> list[dict[str, str]]:
            return [{"name": "agnoster.zsh-theme"}, {"name": "bira.zsh-theme"}]

    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: _FakeResp())

    ro_parent = isolate_environment.root / "ro_cache_parent"
    ro_parent.mkdir()
    os.chmod(ro_parent, 0o555)
    try:
        unwritable_cache = ro_parent / "themes"
        if os.geteuid() == 0:
            monkeypatch.setattr(
                Path,
                "mkdir",
                lambda self, *a, **kw: (_ for _ in ()).throw(PermissionError("ro")),
            )
        discovery = ThemeDiscovery(
            omz_path=mock_omz,
            custom_path=mock_omz / "custom",
            cache_dir=unwritable_cache,
        )
        assert discovery.fetch_remote_themes(force=True) == ["agnoster", "bira"]
        assert discovery.get_theme_source("agnoster") == "remote"
    finally:
        os.chmod(ro_parent, 0o755)


def test_gap9_discovery_metadata_pua_escape_parity_with_fonts(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.fonts import theme_uses_nerd_fonts
    from src.themes.discovery import ThemeDiscovery

    themes_dir = mock_omz / "themes"
    cases = {
        "nf_brace": (r"PROMPT=$'\u{e0b0} %~ '", True),
        "nf_wide": (r"PROMPT=$'\U0000e0b0 %~ '", True),
        "nf_utf8hex": (r"PROMPT=$'\xee\x82\xb0 %~ '", True),
        "nf_clean_esc": (r"PROMPT=$'\u{276f} %~ '", False),
    }
    for name, (body, _expected) in cases.items():
        (themes_dir / f"{name}.zsh-theme").write_text(body + "\n", encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    for name, (_body, expected) in cases.items():
        meta = discovery.get_theme_metadata(name)
        font_flag = theme_uses_nerd_fonts(themes_dir / f"{name}.zsh-theme")
        assert meta["uses_nerd_font"] is expected
        assert font_flag is expected


@pytest.mark.asyncio
async def test_gap10_post_unmount_highlight_and_schedule_preview_noop(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.widgets import ListView

    from src.main import ThemeItem

    app = _make_tui_app(isolate_environment, tmp_path)
    async with app.run_test(size=(100, 30)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
        lv = app.query_one("#theme_list", ListView)

    assert not app._ui_active()
    app._schedule_preview("alpha", delay=0.05, immediate=False)
    assert app._preview_timer is None

    app.on_list_view_highlighted(ListView.Highlighted(lv, ThemeItem("alpha", "alpha")))
    assert app._preview_timer is None


@pytest.mark.asyncio
async def test_gap11_on_mount_missing_theme_list_no_nomatches_or_warnings(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from textual.app import ComposeResult
    from textual.widgets import Static

    from src.apply.engine import ApplyEngine
    from src.main import ThemePreviewApp
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    class MissingListApp(ThemePreviewApp):
        def compose(self) -> ComposeResult:
            yield Static("", id="nf_banner")

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    sandbox = SandboxManager(omz_path=isolate_environment.omz)
    app = MissingListApp(
        discovery=discovery,
        sandbox=sandbox,
        preview_engine=PreviewEngine(sandbox, discovery),
        apply_engine=ApplyEngine(discovery),
        favorites_path=tmp_path / "favorites.txt",
        fetch_remote=True,
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause(0.05)
        gc.collect()

    unawaited = [
        str(w.message)
        for w in caught
        if issubclass(w.category, RuntimeWarning)
        and "was never awaited" in str(w.message)
    ]
    assert unawaited == []


@pytest.mark.asyncio
async def test_gap12_check_symlink_restore_dry_run_sandbox_cleanup_and_fav_error(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import cli
    import src.main as main_mod
    from src.sandbox.manager import SandboxManager

    # 1. _run_check reports zshrc_target for symlinked .zshrc
    real_rc = tmp_path / "dotfiles_zshrc"
    real_rc.write_text('ZSH_THEME="alpha"\n', encoding="utf-8")
    isolate_environment.zshrc.unlink()
    isolate_environment.zshrc.symlink_to(real_rc)

    assert cli.main(["--check"]) == 0
    check_out = capsys.readouterr().out
    assert f"zshrc_target: {real_rc.resolve()}" in check_out

    # 2. --restore --dry-run fails when no backups exist, succeeds when valid backup exists
    assert cli.main(["--restore", "--dry-run"]) == 1
    no_bak_err = capsys.readouterr().err
    assert "No backups found" in no_bak_err

    bak = real_rc.with_name(f"{real_rc.name}.backup_20260101_000001")
    bak.write_text('ZSH_THEME="robbyrussell"\n', encoding="utf-8")
    assert cli.main(["--restore", "--dry-run"]) == 0
    dry_out = capsys.readouterr().out
    assert "Dry-run:" in dry_out
    assert 'ZSH_THEME="alpha"' in real_rc.read_text(encoding="utf-8")

    # 3. _run_headless_theme cleans up sandbox even if setup() raises midway
    cleaned = False
    orig_cleanup = SandboxManager.cleanup

    def _failing_setup(self: SandboxManager) -> None:
        self.base_path.mkdir(parents=True, exist_ok=True)
        raise OSError("disk full during setup")

    def _tracked_cleanup(self: SandboxManager) -> None:
        nonlocal cleaned
        cleaned = True
        orig_cleanup(self)

    with monkeypatch.context() as mp:
        mp.setattr(SandboxManager, "setup", _failing_setup)
        mp.setattr(SandboxManager, "cleanup", _tracked_cleanup)
        with pytest.raises(OSError, match="disk full"):
            cli.main(["--theme", "alpha", "--no-apply"])
    assert cleaned is True

    # 4. action_toggle_favorite preserves self.favorites when save_favorites fails
    app = _make_tui_app(isolate_environment, tmp_path)

    def _fail_save(_path: Path, _favs: set[str]) -> None:
        raise OSError("readonly favorites")

    monkeypatch.setattr(main_mod, "save_favorites", _fail_save)
    async with app.run_test(size=(100, 30)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)
        assert app.favorites == set()
        await pilot.press("f")
        await pilot.pause(0.05)
        assert app.favorites == set()
        assert any("Could not save favorites" in n.message for n in app._notifications)


# ---------------------------------------------------------------------------
# §1.2 Untested Branch & Edge-Case Tests Across All 7 Modules
# ---------------------------------------------------------------------------


def test_cli_untested_branches_restore_no_apply_empty_theme_logging_and_list_error(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import cli
    from src.themes.discovery import ThemeDiscovery

    assert cli.main(["--restore", "--no-apply"]) == 1
    assert "--restore" in capsys.readouterr().err

    assert cli.main(["--theme", ""]) == 1
    assert "Invalid theme name" in capsys.readouterr().err

    custom_log = tmp_path / "logs" / "custom.log"
    res_path = cli.configure_logging(custom_log)
    assert res_path == custom_log
    assert custom_log.is_file()

    # Close pkg_logger handlers before testing unwritable log path.
    pkg_logger = logging.getLogger("src")
    for h in list(pkg_logger.handlers):
        pkg_logger.removeHandler(h)
        h.close()

    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    assert cli.configure_logging(blocker / "sub" / "app.log") is None

    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    assert cli.configure_logging(None) is None

    monkeypatch.setattr(
        ThemeDiscovery,
        "fetch_remote_themes",
        lambda _self, force=False: (_ for _ in ()).throw(RuntimeError("net fail")),
    )
    assert cli._run_list() == 0
    listed = capsys.readouterr().out.splitlines()
    assert "alpha" in listed


def test_discovery_malformed_json_binary_cache_cycle_and_download_escape(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.themes.discovery import ThemeDiscovery

    cache_dir = isolate_environment.xdg_cache / "themes"
    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=cache_dir,
        remote_ttl_seconds=0,
    )

    # Non-list JSON payload ({}), malformed JSON, and mixed list items.
    class _ObjResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {"message": "rate limit"}

    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: _ObjResp())
    assert discovery.fetch_remote_themes(force=True) == []

    class _BadJsonResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> Any:
            raise ValueError("bad json")

    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: _BadJsonResp())
    assert discovery.fetch_remote_themes(force=True) == []

    class _MixedResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> list[Any]:
            return [
                "not-a-dict",
                {"name": 123},
                {"name": "../evil.zsh-theme"},
                {"name": "README.md"},
                {"name": "ys.zsh-theme"},
            ]

    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: _MixedResp())
    assert discovery.fetch_remote_themes(force=True) == ["ys"]

    # _read_remote_cache_file with binary bytes and traversal lines.
    cache_file = cache_dir / "remote_list.txt"
    cache_file.write_bytes(b"\xff\xfe\x00invalid")
    assert discovery._read_remote_cache_file(cache_file) is None

    cache_file.write_text("../evil\nsub/nested\ngood_one\n", encoding="utf-8")
    assert discovery._read_remote_cache_file(cache_file) == {"good_one"}

    # scan_local_themes with symlink directory cycle and unreadable entries.
    custom_themes = mock_omz / "custom" / "themes"
    (custom_themes / "loop_to_parent").symlink_to(custom_themes)
    ro_dir = custom_themes / "unreadable_dir"
    ro_dir.mkdir()
    (ro_dir / "hidden.zsh-theme").write_text('PROMPT="X"\n', encoding="utf-8")
    ro_file = custom_themes / "unreadable_file.zsh-theme"
    ro_file.write_text('PROMPT="Y"\n', encoding="utf-8")
    os.chmod(ro_dir, 0o000)
    os.chmod(ro_file, 0o000)
    try:
        scanned = discovery.scan_local_themes()
        assert "alpha" in scanned
        meta = discovery.get_theme_metadata("unreadable_file")
        if os.geteuid() != 0:
            assert all(v is False for v in meta.values())
    finally:
        os.chmod(ro_dir, 0o755)
        os.chmod(ro_file, 0o644)

    # _download_theme HTTP error and pre-existing symlink escape.
    outside_target = tmp_path / "outside_secret.txt"
    outside_target.write_text("ORIGINAL_SECRET", encoding="utf-8")
    escaped_dest = cache_dir / "evil_link.zsh-theme"
    escaped_dest.symlink_to(outside_target)

    class _RawThemeResp:
        text = 'PROMPT="OVERWRITTEN"\n'

        def raise_for_status(self) -> None:
            return None

    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: _RawThemeResp())
    assert discovery._download_theme("evil_link", escaped_dest) is None
    assert outside_target.read_text(encoding="utf-8") == "ORIGINAL_SECRET"

    monkeypatch.setattr(
        requests,
        "get",
        lambda *_a, **_kw: (_ for _ in ()).throw(requests.Timeout("timed out")),
    )
    assert (
        discovery._download_theme(
            "missing_remote", cache_dir / "missing_remote.zsh-theme"
        )
        is None
    )


def test_sandbox_explicit_base_reinit_invalid_names_and_git_toggles(
    mock_omz: Path, tmp_path: Path
) -> None:
    from src.sandbox.manager import SandboxManager

    explicit = tmp_path / "explicit_sb"
    sb = SandboxManager(base_path=explicit, omz_path=mock_omz)
    sb.setup()
    assert explicit.is_dir()
    assert sb.zshrc_path == explicit / ".zshrc"

    sb.cleanup()
    assert not explicit.exists()

    sb.setup()
    assert explicit.is_dir()

    for bad in (None, "", "   ", "bad\nname", "bad\rname", "bad\x00name"):
        with pytest.raises(ValueError):
            sb.create_zshrc(bad)  # type: ignore[arg-type]

    if shutil.which("git") is not None:
        sb.set_git_dirty(True)
        assert "dirty" in (sb.repo_dir / "README.md").read_text(encoding="utf-8")
        sb.set_git_dirty(False)
        assert "dirty" not in (sb.repo_dir / "README.md").read_text(encoding="utf-8")
        sb.set_git_dirty(True)
        assert "dirty" in (sb.repo_dir / "README.md").read_text(encoding="utf-8")

    sb.cleanup()
    assert not explicit.exists()


def test_preview_and_fonts_untested_branches(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.preview import fonts
    from src.preview.engine import PreviewEngine

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    # Minimal sandbox object with no repo_dir/set_git_dirty triggers _ensure_fallback_repo.
    custom_dir = tmp_path / "minimal_custom"
    (custom_dir / "themes").mkdir(parents=True)
    (custom_dir / "themes" / "fallback_demo.zsh-theme").write_text(
        'PROMPT="FALLBACK %~ > "\n', encoding="utf-8"
    )
    minimal_sb = SimpleNamespace(custom_dir=custom_dir)
    engine = PreviewEngine(minimal_sb, discovery=None, cache_size=0, timeout=0.3)  # type: ignore[arg-type]
    try:
        res1 = engine.generate_preview_details(
            "fallback_demo", width=0, color_mode="bogus"
        )
        assert res1.error is None
        assert "FALLBACK" in res1.output
        assert res1.cached is False

        res2 = engine.generate_preview_details("fallback_demo", width=-5)
        assert res2.cached is False
        assert engine.cache_info()["size"] == 0

        # width=1 with rprompt wraps cleanly without crash.
        (custom_dir / "themes" / "rp_narrow.zsh-theme").write_text(
            'PROMPT="LEFT"\nRPROMPT="RIGHT"\n', encoding="utf-8"
        )
        narrow = engine.generate_preview_details("rp_narrow", width=1)
        assert narrow.error is None
        assert "LEFT" in narrow.output and "RIGHT" in narrow.output

        # Raw non-UTF-8 bytes in stdout are decoded safely with errors="replace".
        (custom_dir / "themes" / "bin_out.zsh-theme").write_text(
            "PROMPT=$'BIN_\\xff_END > '\n", encoding="utf-8"
        )
        bin_res = engine.generate_preview_details("bin_out")
        assert bin_res.error is None
        assert "BIN_" in bin_res.output and "_END" in bin_res.output

        # TimeoutExpired kills process group and returns timeout error.
        (custom_dir / "themes" / "hang.zsh-theme").write_text(
            "sleep 5\nPROMPT='NEVER'\n", encoding="utf-8"
        )
        hang_res = engine.generate_preview_details("hang")
        assert hang_res.output == ""
        assert hang_res.error is not None
        assert "timed out" in hang_res.error.lower()
    finally:
        fallback_dir = engine._fallback_dir
        engine.close()
        if fallback_dir is not None:
            assert not Path(fallback_dir.name).exists()

    # fonts.py: escape formats + fc-list non-zero exit code.
    esc_theme = tmp_path / "esc_nf.zsh-theme"
    for literal in (r"\u{e0b0}", r"\U0000e0b0", r"\xee\x82\xb0"):
        esc_theme.write_text(f"PROMPT=$'{literal} > '\n", encoding="utf-8")
        assert fonts.theme_uses_nerd_fonts(esc_theme) is True

    fonts.detect_nerd_font_installed.cache_clear()
    try:
        monkeypatch.setattr(shutil, "which", lambda _n: "/usr/bin/fc-list")
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_a, **_kw: subprocess.CompletedProcess(
                args=["fc-list"], returncode=1, stdout="", stderr="err"
            ),
        )
        assert fonts.detect_nerd_font_installed() is None
    finally:
        fonts.detect_nerd_font_installed.cache_clear()


def test_apply_same_second_backups_corrupt_restore_perms_and_no_omz_line(
    isolate_environment: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    import src.apply.engine as apply_mod
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    class _FixedDatetime:
        @classmethod
        def now(cls) -> datetime:
            return datetime(2026, 5, 1, 12, 0, 0)

    monkeypatch.setattr(apply_mod, "datetime", _FixedDatetime)

    zshrc = isolate_environment.zshrc
    # No source oh-my-zsh.sh line and no trailing newline, 0o600 perms.
    zshrc.write_text('export FOO="bar"', encoding="utf-8")
    os.chmod(zshrc, 0o600)

    cache_dir = isolate_environment.xdg_cache / "themes"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "cached_x.zsh-theme").write_text('PROMPT="CX"\n', encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=cache_dir,
    )
    engine = ApplyEngine(discovery)

    engine.apply_theme("alpha")
    assert (zshrc.stat().st_mode & 0o777) == 0o600
    assert zshrc.read_text(encoding="utf-8") == 'export FOO="bar"\nZSH_THEME="alpha"\n'
    assert engine.preview_diff("alpha") == ""

    # Cached theme still emits note in preview_diff even before apply.
    assert "# Note: cached theme 'cached_x'" in engine.preview_diff("cached_x")

    # Same-second backup collision creates _1 and _2.
    engine.apply_theme("robbyrussell")
    engine.apply_theme("wezm+")
    b0 = isolate_environment.zdotdir / ".zshrc.backup_20260501_120000"
    b1 = isolate_environment.zdotdir / ".zshrc.backup_20260501_120000_1"
    b2 = isolate_environment.zdotdir / ".zshrc.backup_20260501_120000_2"
    assert b0.is_file() and b1.is_file() and b2.is_file()

    # Corrupt latest backup (_2) must be rejected by zsh -n without overwriting .zshrc.
    b2.write_text('ZSH_THEME="alpha"\nif [[ broken\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Zsh syntax error"):
        engine.restore_latest_backup()
    assert engine.get_current_theme() == "wezm+"

    # Replace _2 with valid syntax and confirm restore picks _2 and preserves 0o600.
    b2.write_text('ZSH_THEME="robbyrussell"\n', encoding="utf-8")
    msg = engine.restore_latest_backup()
    assert b2.name in msg
    assert engine.get_current_theme() == "robbyrussell"
    assert (zshrc.stat().st_mode & 0o777) == 0o600


@pytest.mark.asyncio
async def test_tui_modals_resize_jump_current_favorites_and_remote_branches(
    isolate_environment: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from textual.widgets import Button, Input, ListView, Static

    from src.main import ConfirmModal, HelpModal

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    # Test ConfirmModal ('n', Cancel button, Confirm button) and HelpModal ('q', '?', Close button).
    app = _make_tui_app(isolate_environment, tmp_path)
    async with app.run_test(size=(100, 30)) as pilot:
        await _wait_until(lambda: len(app.filtered_themes) >= 5, pilot)

        # HelpModal: 'q', '?', and Close button
        await pilot.press("question_mark")
        await _wait_until(lambda: isinstance(app.screen, HelpModal), pilot)
        await pilot.press("q")
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        await pilot.press("question_mark")
        await _wait_until(lambda: isinstance(app.screen, HelpModal), pilot)
        await pilot.press("question_mark")
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        await pilot.press("question_mark")
        await _wait_until(lambda: isinstance(app.screen, HelpModal), pilot)
        app.screen.query_one("#close", Button).press()
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        # ConfirmModal: 'n' and Cancel button
        lv = app.query_one("#theme_list", ListView)
        lv.index = app.filtered_themes.index("robbyrussell")
        await pilot.pause(0.05)

        await pilot.press("enter")
        await _wait_until(lambda: isinstance(app.screen, ConfirmModal), pilot)
        await pilot.press("n")
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        await pilot.press("enter")
        await _wait_until(lambda: isinstance(app.screen, ConfirmModal), pilot)
        app.screen.query_one("#cancel", Button).press()
        await _wait_until(lambda: len(app.screen_stack) == 1, pilot)

        # Confirm button applies theme
        await pilot.press("enter")
        await _wait_until(lambda: isinstance(app.screen, ConfirmModal), pilot)
        app.screen.query_one("#confirm", Button).press()
        await _wait_until(
            lambda: len(app.screen_stack) == 1 and app.active_theme == "robbyrussell",
            pilot,
        )

        # Search Enter focuses list
        await pilot.press("slash")
        search = app.query_one("#search_input", Input)
        assert search.has_focus
        await pilot.press("r", "o", "b")
        await _wait_until(lambda: app.filtered_themes == ["robbyrussell"], pilot)
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert lv.has_focus

        # action_jump_current resets filter & clears search when active_theme is filtered out
        app.filter_index = 2  # Favorites (empty)
        await app._rebuild_list()
        assert app.filtered_themes == []
        await pilot.press("c")
        await _wait_until(
            lambda: app.filter_index == 0
            and app.search_query == ""
            and getattr(lv.highlighted_child, "theme_name", None) == "robbyrussell",
            pilot,
        )

        # action_jump_current when active_theme is None or missing from themes
        saved_active = app.active_theme
        app.active_theme = None
        await app.action_jump_current()
        await pilot.pause(0.05)
        assert any("No active ZSH_THEME" in n.message for n in app._notifications)

        app.active_theme = "not_in_list_xyz"
        await app.action_jump_current()
        await pilot.pause(0.05)
        assert any("not in the theme list" in n.message for n in app._notifications)
        app.active_theme = saved_active

        # Favorite toggle inside Favorites filter mode removes item cleanly
        await pilot.press("f")
        await _wait_until(lambda: "robbyrussell" in app.favorites, pilot)
        app.filter_index = app.FILTER_MODES.index("favorites")
        await app._rebuild_list(preserve_selection=True)
        assert app.filtered_themes == ["robbyrussell"]
        await pilot.press("f")
        await _wait_until(lambda: app.filtered_themes == [], pilot)
        assert "robbyrussell" not in app.favorites

        # on_resize re-renders RPROMPT with updated terminal width
        app.filter_index = 0
        await app._rebuild_list(preferred_theme="rprompt_demo")
        await _wait_until(
            lambda: "Theme: rprompt_demo"
            in str(app.query_one("#preview_meta", Static).render())
            and "Rendering" not in str(app.query_one("#preview_meta", Static).render()),
            pilot,
        )
        meta_before_resize = str(app.query_one("#preview_meta", Static).render())
        await pilot.resize_terminal(60, 30)
        await _wait_until(
            lambda: str(app.query_one("#preview_meta", Static).render())
            != meta_before_resize
            and "Theme: rprompt_demo"
            in str(app.query_one("#preview_meta", Static).render())
            and "Rendering" not in str(app.query_one("#preview_meta", Static).render()),
            pilot,
        )
        meta_after_resize = str(app.query_one("#preview_meta", Static).render())
        assert "Theme: rprompt_demo" in meta_after_resize
        assert meta_after_resize != meta_before_resize

        # _can_modify_zshrc blocks when _apply_in_progress is True
        app._apply_in_progress = True
        assert app._can_modify_zshrc("Apply") is False
        app._apply_in_progress = False

    # --no-apply blocks _can_modify_zshrc
    ro_app = _make_tui_app(isolate_environment, tmp_path / "ro", no_apply=True)
    async with ro_app.run_test(size=(100, 30)) as pilot:
        await _wait_until(lambda: len(ro_app.filtered_themes) >= 5, pilot)
        assert ro_app._can_modify_zshrc("Apply") is False

    # _fetch_remote_task merge + uncached remote selection modal
    class _RemoteMergeDiscovery:
        def __init__(self, base: Any) -> None:
            self._base = base

        def __getattr__(self, item: str) -> Any:
            return getattr(self._base, item)

        def fetch_remote_themes(self, force: bool = False) -> list[str]:
            return ["remote_new_demo"]

        def get_theme_source(self, name: str) -> str:
            if name == "remote_new_demo":
                return "remote"
            return self._base.get_theme_source(name)

        def is_cached(self, name: str) -> bool:
            if name == "remote_new_demo":
                return False
            return self._base.is_cached(name)

        def get_theme_path(self, name: str) -> Path | None:
            if name == "remote_new_demo":
                return None
            return self._base.get_theme_path(name)

    from src.themes.discovery import ThemeDiscovery

    base_disc = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    remote_app = _make_tui_app(
        isolate_environment,
        tmp_path / "rem",
        fetch_remote=True,
        discovery=_RemoteMergeDiscovery(base_disc),
    )
    async with remote_app.run_test(size=(100, 30)) as pilot:
        await _wait_until(
            lambda: "remote_new_demo" in remote_app.filtered_themes, pilot
        )
        lv = remote_app.query_one("#theme_list", ListView)
        lv.index = remote_app.filtered_themes.index("remote_new_demo")
        await pilot.pause(0.05)
        await pilot.press("enter")
        await _wait_until(lambda: isinstance(remote_app.screen, ConfirmModal), pilot)
        assert "will download from remote first" in remote_app.screen.body
        await pilot.press("escape")
        await _wait_until(lambda: len(remote_app.screen_stack) == 1, pilot)

    # _fetch_remote_task handles exceptions cleanly
    monkeypatch.setattr(
        base_disc,
        "fetch_remote_themes",
        lambda force=False: (_ for _ in ()).throw(RuntimeError("remote boom")),
    )
    err_app = _make_tui_app(
        isolate_environment,
        tmp_path / "err_rem",
        fetch_remote=True,
        discovery=base_disc,
    )
    async with err_app.run_test(size=(100, 30)) as pilot:
        await _wait_until(lambda: not err_app._remote_loading, pilot)
        assert "alpha" in err_app.filtered_themes
