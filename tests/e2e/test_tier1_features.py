"""Tier 1 E2E tests: isolated per-feature verification across F1-F7 (43 tests)."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from .conftest import (
    REPO_ROOT,
    IsolatedEnv,
    LocalGitHubServer,
    navigate_to_theme,
    run_tui_probe,
    wait_for_condition,
    wait_for_preview_settled,
    wait_for_tui_ready,
    widget_plain_text,
)

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]

_ANSI_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")
_SEMVER_RE = re.compile(r"\b\d+\.\d+\.\d+\b")


def _extract_item_labels(app: Any) -> list[str]:
    list_view = app.query_one("#theme_list")
    return [
        widget_plain_text(label)
        for child in list_view.children
        for label in child.query("Label")
    ]


# ---------------------------------------------------------------------------
# F1: CLI Flags & Entrypoints (9 tests)
# ---------------------------------------------------------------------------


def test_t1_cli_help_flag(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--help"])
    assert proc.returncode == 0
    for flag in (
        "--version",
        "--list",
        "--theme",
        "--dry-run",
        "--no-apply",
        "--restore",
        "--check",
        "--color-mode",
    ):
        assert flag in proc.stdout
    assert isolated_env.zshrc.read_bytes() == before


def test_t1_cli_version_flag(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--version"])
    assert proc.returncode == 0
    combined = f"{proc.stdout}\n{proc.stderr}"
    assert _SEMVER_RE.search(combined)


def test_t1_cli_module_and_script_entrypoints(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    run_module_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    script_proc = run_cli(["--help"])
    mod_proc = run_module_cli(["--help"])
    assert script_proc.returncode == 0
    assert mod_proc.returncode == 0
    for flag in ("--list", "--theme", "--dry-run", "--restore", "--check"):
        assert flag in script_proc.stdout
        assert flag in mod_proc.stdout

    omz_bin = Path(sys.executable).parent / "omz-preview"
    if omz_bin.exists():
        ep_proc = subprocess.run(
            [str(omz_bin), "--help"],
            cwd=isolated_env.cwd,
            env=isolated_env.env_dict(),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert ep_proc.returncode == 0
        assert "--theme" in ep_proc.stdout


def test_t1_cli_list_flag(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--list"])
    assert proc.returncode == 0
    lines = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
    assert "ascii_basic" in lines
    assert "mycustom" in lines
    assert "acme/acme" in lines
    assert "README.md" not in lines
    assert "README" not in lines


def test_t1_cli_theme_no_apply_preview(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--theme", "rprompt_probe", "--no-apply"])
    assert proc.returncode == 0
    assert "LEFT_SIDE>" in proc.stdout
    assert isolated_env.zshrc.read_bytes() == before
    assert list(isolated_env.zdotdir.glob(".zshrc.backup_*")) == []


def test_t1_cli_theme_dry_run_diff(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--theme", "rprompt_probe", "--dry-run"])
    assert proc.returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in proc.stdout
    assert isolated_env.zshrc.read_bytes() == before
    assert list(isolated_env.zdotdir.glob(".zshrc.backup_*")) == []


def test_t1_cli_theme_apply_and_restore(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    original = isolated_env.zshrc.read_bytes()
    apply_proc = run_cli(["--theme", "rprompt_probe"])
    assert apply_proc.returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in isolated_env.zshrc.read_text(encoding="utf-8")
    backups = list(isolated_env.zdotdir.glob(".zshrc.backup_*"))
    assert len(backups) == 1

    restore_proc = run_cli(["--restore"])
    assert restore_proc.returncode == 0
    assert isolated_env.zshrc.read_bytes() == original


def test_t1_cli_check_preflight(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--check"])
    assert proc.returncode == 0
    out = proc.stdout.lower()
    assert "zsh" in out
    assert str(isolated_env.omz) in proc.stdout
    assert str(isolated_env.zshrc) in proc.stdout
    assert "nerd" in out
    assert isolated_env.zshrc.read_bytes() == before


def test_t1_cli_color_mode_flag(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    for mode in ("truecolor", "256", "8", "mono"):
        proc = run_cli(["--theme", "color_probe", "--no-apply", "--color-mode", mode])
        assert proc.returncode == 0, f"mode={mode} stderr={proc.stderr}"
        assert "RED" in proc.stdout
        assert "X256" in proc.stdout
        if mode in ("truecolor", "256"):
            assert _ANSI_SGR_RE.search(proc.stdout)
        elif mode == "mono":
            assert not _ANSI_SGR_RE.search(proc.stdout)


# ---------------------------------------------------------------------------
# F2: Theme Discovery & Metadata (6 tests)
# ---------------------------------------------------------------------------


def test_t1_discovery_builtin_themes(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    (isolated_env.omz / "themes" / "extra_note.txt").write_text(
        "not a theme\n", encoding="utf-8"
    )
    proc = run_cli(["--list"])
    assert proc.returncode == 0
    themes = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
    for expected in ("ascii_basic", "status_probe", "git_probe", "rprompt_probe"):
        assert expected in themes
    assert "extra_note" not in themes
    assert "extra_note.txt" not in themes
    assert "README.md" not in themes


def test_t1_discovery_custom_flat_and_nested(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--list"])
    assert proc.returncode == 0
    themes = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
    assert "mycustom" in themes
    assert "acme/acme" in themes
    assert "powerlevel10k/powerlevel10k" in themes


def test_t1_discovery_offline_fallback(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    start = time.monotonic()
    proc = run_cli(["--list"])
    elapsed = time.monotonic() - start
    assert proc.returncode == 0
    assert elapsed < 3.0
    assert "ascii_basic" in proc.stdout


def test_t1_discovery_remote_fetch_and_xdg_cache(
    isolated_env: IsolatedEnv,
    local_github_server: LocalGitHubServer,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.write_sitecustomize(
        local_github_server.repo_api_url,
        local_github_server.raw_theme_url,
    )
    online_proc = run_cli(["--list"], include_site_override=True)
    assert online_proc.returncode == 0
    online_themes = {
        line.strip() for line in online_proc.stdout.splitlines() if line.strip()
    }
    assert "remote_sky" in online_themes
    assert not (isolated_env.cwd / ".cache").exists()

    cache_files = list(
        (isolated_env.xdg_cache / "omz-theme-picker").rglob("remote_list.txt")
    )
    assert cache_files, "Expected remote_list.txt under XDG_CACHE_HOME"

    # Second run without sitecustomize (hits dead proxy / offline) uses XDG cache.
    offline_proc = run_cli(["--list"], include_site_override=False)
    assert offline_proc.returncode == 0
    offline_themes = {
        line.strip() for line in offline_proc.stdout.splitlines() if line.strip()
    }
    assert "remote_sky" in offline_themes


@pytest.mark.asyncio
async def test_t1_discovery_metadata_tags(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        labels = _extract_item_labels(app)
        nf_labels = [lbl for lbl in labels if "nf_pua_probe" in lbl]
        ascii_labels = [lbl for lbl in labels if "ascii_basic" in lbl]
        assert nf_labels and "[NF]" in nf_labels[0]
        assert ascii_labels and "[NF]" not in ascii_labels[0]


@pytest.mark.asyncio
async def test_t1_discovery_no_cwd_pollution(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    proc_list = run_cli(["--list"])
    assert proc_list.returncode == 0
    proc_prev = run_cli(["--theme", "ascii_basic", "--no-apply"])
    assert proc_prev.returncode == 0

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        await pilot.press("q")

    assert list(isolated_env.cwd.iterdir()) == []
    assert not (REPO_ROOT / "tui_errors.log").exists()


# ---------------------------------------------------------------------------
# F3: Non-Destructive Sandbox Isolation (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t1_sandbox_never_mutates_real_omz_or_home(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    omz_before = sorted(
        p.relative_to(isolated_env.omz) for p in isolated_env.omz.rglob("*")
    )
    assert run_cli(["--theme", "ascii_basic", "--no-apply"]).returncode == 0
    assert run_cli(["--theme", "mycustom", "--no-apply"]).returncode == 0

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        await pilot.press("j", "q")

    omz_after = sorted(
        p.relative_to(isolated_env.omz) for p in isolated_env.omz.rglob("*")
    )
    assert omz_after == omz_before


def test_t1_sandbox_no_shared_tmp_omz_preview(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    shared_tmp = Path("/tmp/omz-preview")
    existed_before = shared_tmp.exists()
    proc = run_cli(["--theme", "ascii_basic", "--no-apply"])
    assert proc.returncode == 0
    if not existed_before:
        assert not shared_tmp.exists()


def test_t1_sandbox_readonly_omz_mount(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    all_paths = [*isolated_env.omz.rglob("*"), isolated_env.omz]
    for path in all_paths:
        mode = 0o555 if path.is_dir() else 0o444
        os.chmod(path, mode)
    try:
        proc1 = run_cli(["--theme", "ascii_basic", "--no-apply"])
        proc2 = run_cli(["--theme", "mycustom", "--no-apply"])
        assert proc1.returncode == 0
        assert proc2.returncode == 0
        assert "MYCUSTOM" in proc2.stdout
    finally:
        for path in sorted(all_paths, key=lambda p: len(p.parts)):
            mode = (
                stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP
                if path.is_dir()
                else stat.S_IRUSR | stat.S_IWUSR
            )
            os.chmod(path, mode)


@pytest.mark.asyncio
async def test_t1_sandbox_cleanup_on_exit(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    proc = run_cli(["--theme", "ascii_basic", "--no-apply"])
    assert proc.returncode == 0
    assert isolated_env.remaining_sandbox_dirs() == []

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        await pilot.press("q")
    assert isolated_env.remaining_sandbox_dirs() == []


def test_t1_sandbox_shell_metachar_safe(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--theme", "wezm+", "--no-apply"])
    assert proc.returncode == 0
    assert "wezm-plus" in proc.stdout
    assert not any(isolated_env.root.rglob("pwned"))


# ---------------------------------------------------------------------------
# F4: Preview Rendering (PROMPT + RPROMPT) (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t1_preview_prompt_and_rprompt_alignment(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    cli_proc = run_cli(["--theme", "rprompt_probe", "--no-apply"])
    assert cli_proc.returncode == 0
    assert "LEFT_SIDE>" in cli_proc.stdout
    assert "[RIGHT_SIDE]" in cli_proc.stdout

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "rprompt_probe")
        rendered = await wait_for_preview_settled(
            app, pilot, expected_substr="LEFT_SIDE>"
        )
        assert "LEFT_SIDE>" in rendered
        assert "[RIGHT_SIDE]" in rendered
        line_with_both = next(
            (ln for ln in rendered.splitlines() if "LEFT_SIDE>" in ln), ""
        )
        assert line_with_both.index("LEFT_SIDE>") < line_with_both.index("[RIGHT_SIDE]")


@pytest.mark.asyncio
async def test_t1_preview_git_clean_vs_dirty(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "git_probe")
        dirty_out = await wait_for_preview_settled(app, pilot, expected_substr="GIT[")
        assert "*" in dirty_out

        await pilot.press("d")
        clean_out = await wait_for_preview_settled(app, pilot, expected_substr="~clean")
        assert clean_out != dirty_out
        assert "~clean" in clean_out


@pytest.mark.asyncio
async def test_t1_preview_exit_code_0_vs_1(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "status_probe")
        zero_out = await wait_for_preview_settled(app, pilot, expected_substr="OK_ZERO")
        assert "OK_ZERO" in zero_out

        await pilot.press("s")
        err_out = await wait_for_preview_settled(app, pilot, expected_substr="ERR_ONE")
        assert "ERR_ONE" in err_out
        assert "OK_ZERO" not in err_out


def test_t1_preview_color_modes_rendering(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    truecolor_proc = run_cli(
        ["--theme", "color_probe", "--no-apply", "--color-mode", "truecolor"]
    )
    c256_proc = run_cli(["--theme", "color_probe", "--no-apply", "--color-mode", "256"])
    mono_proc = run_cli(
        ["--theme", "color_probe", "--no-apply", "--color-mode", "mono"]
    )
    assert truecolor_proc.returncode == 0
    assert c256_proc.returncode == 0
    assert mono_proc.returncode == 0
    assert _ANSI_SGR_RE.search(truecolor_proc.stdout)
    assert _ANSI_SGR_RE.search(c256_proc.stdout)
    assert "RED" in mono_proc.stdout and "X256" in mono_proc.stdout
    assert not _ANSI_SGR_RE.search(mono_proc.stdout)


def test_t1_preview_multiline_and_whitespace(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--theme", "multiline_probe", "--no-apply"])
    assert proc.returncode == 0
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    idx_one = next((i for i, ln in enumerate(lines) if "LINE_ONE" in ln), -1)
    idx_two = next((i for i, ln in enumerate(lines) if "LINE_TWO >" in ln), -1)
    assert idx_one != -1
    assert idx_two == idx_one + 1


def test_t1_preview_osc_and_zle_stripped(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    # Add a theme emitting OSC title/cwd sequences and ZLE bracketed paste markers.
    osc_theme = isolated_env.omz / "themes" / "osc_probe.zsh-theme"
    osc_theme.write_text(
        "precmd() { print -n '\\e]2;TITLE\\a\\e]7;file://host/dir\\a\\e[?2004h'; }\n"
        "PROMPT='OSC_CLEAN > '\n",
        encoding="utf-8",
    )
    proc = run_cli(["--theme", "osc_probe", "--no-apply"])
    assert proc.returncode == 0
    assert "OSC_CLEAN >" in proc.stdout
    for seq in ("\x1b]2;", "\x1b]1;", "\x1b]7;", "\x1b[?2004h"):
        assert seq not in proc.stdout


# ---------------------------------------------------------------------------
# F5: Nerd Font / PUA Glyph Check (Issue #1) (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t1_nf_detects_pua_and_powerline(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        labels = _extract_item_labels(app)
        matching = [lbl for lbl in labels if "nf_pua_probe" in lbl]
        assert matching and "[NF]" in matching[0]
        assert await navigate_to_theme(app, pilot, "nf_pua_probe")
        rendered = await wait_for_preview_settled(app, pilot, expected_substr="NF >")
        assert "NF >" in rendered
        banner = app.query_one("#nf_banner")
        assert banner.has_class("visible")


@pytest.mark.asyncio
async def test_t1_nf_ascii_theme_not_flagged(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "ascii_basic")
        rendered = await wait_for_preview_settled(app, pilot)
        assert rendered.strip()
        assert "Theme: ascii_basic" in widget_plain_text(app.query_one("#preview_meta"))
        labels = _extract_item_labels(app)
        matching = [lbl for lbl in labels if "ascii_basic" in lbl]
        assert matching and "[NF]" not in matching[0]
        banner = app.query_one("#nf_banner")
        assert not banner.has_class("visible")


def test_t1_nf_missing_fc_list_warning(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.install_fc_list_stub("DejaVu Sans:style=Regular\n")
    path_override = f"{isolated_env.bin_dir}{os.pathsep}{isolated_env.base_path}"

    proc = run_cli(["--check"], env_overrides={"PATH": path_override})
    assert proc.returncode == 0
    assert "not detected" in proc.stdout.lower()

    tui_proc, data = run_tui_probe(
        isolated_env,
        env_overrides={"PATH": path_override},
        nf_theme="nf_pua_probe",
        nf_expected="NF >",
    )
    assert tui_proc.returncode == 0, tui_proc.stderr
    assert data["nav_nf"] is True
    assert "NF >" in data["nf_preview"]
    assert data["banner_visible"] is True
    assert "Warning:" in data["banner_text"]


def test_t1_nf_installed_fc_list_check(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.install_fc_list_stub("JetBrainsMono Nerd Font:style=Regular\n")
    proc = run_cli(["--check"])
    assert proc.returncode == 0
    nf_line = next(
        (ln for ln in proc.stdout.splitlines() if "nerd_font" in ln.lower()),
        proc.stdout,
    )
    assert "detected" in nf_line.lower()
    assert "not detected" not in nf_line.lower()


@pytest.mark.asyncio
async def test_t1_nf_filter_no_nerd_font(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        for _ in range(4):
            count_text = widget_plain_text(app.query_one("#theme_count"))
            if "No-NF" in count_text:
                break
            await pilot.press("t")
            await pilot.pause(0.05)

        count_text = widget_plain_text(app.query_one("#theme_count"))
        assert "No-NF" in count_text
        labels = _extract_item_labels(app)
        assert any("ascii_basic" in lbl for lbl in labels)
        assert not any("nf_pua_probe" in lbl for lbl in labels)


# ---------------------------------------------------------------------------
# F6: TUI Usability, Navigation & Search (7 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t1_tui_mount_initial_preview_and_active_badge(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        labels = _extract_item_labels(app)
        active_labels = [lbl for lbl in labels if "ascii_basic" in lbl]
        assert active_labels
        assert "★ (active)" in active_labels[0]
        rendered = await wait_for_preview_settled(app, pilot)
        assert rendered.strip()
        assert "Rendering preview" not in rendered


@pytest.mark.asyncio
async def test_t1_tui_search_slash_and_esc(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        total_before = len(app.query_one("#theme_list").children)
        assert total_before >= 15

        await pilot.press("/")
        for ch in "rprompt":
            await pilot.press(ch)
        assert await wait_for_condition(
            pilot,
            lambda: "1/" in widget_plain_text(app.query_one("#theme_count")),
        )
        labels = _extract_item_labels(app)
        assert len(labels) == 1
        assert "rprompt_probe" in labels[0]

        await pilot.press("escape")
        assert await wait_for_condition(
            pilot,
            lambda: f"{total_before}/{total_before}"
            in widget_plain_text(app.query_one("#theme_count")),
        )
        assert f"{total_before}/{total_before}" in widget_plain_text(
            app.query_one("#theme_count")
        )
        assert app.query_one("#theme_list").has_focus


@pytest.mark.asyncio
async def test_t1_tui_filter_modes_and_favorites(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "ascii_basic")
        await pilot.press("f")
        fav_file = isolated_env.xdg_state / "omz-theme-picker" / "favorites.txt"
        assert await wait_for_condition(pilot, fav_file.exists)
        assert "ascii_basic" in fav_file.read_text(encoding="utf-8")

        for _ in range(4):
            if "Favorites" in widget_plain_text(app.query_one("#theme_count")):
                break
            await pilot.press("t")
            await pilot.pause(0.05)

        assert "Favorites" in widget_plain_text(app.query_one("#theme_count"))
        labels = _extract_item_labels(app)
        assert len(labels) == 1
        assert "ascii_basic" in labels[0]


@pytest.mark.asyncio
async def test_t1_tui_vim_and_paging_nav(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 24)) as pilot:
        await wait_for_tui_ready(app, pilot)
        list_view = app.query_one("#theme_list")
        total = len(list_view.children)
        assert total >= 15

        await pilot.press("g")
        await pilot.pause(0.05)
        assert list_view.index == 0

        await pilot.press("j", "j")
        await pilot.pause(0.05)
        assert list_view.index == 2

        await pilot.press("k")
        await pilot.pause(0.05)
        assert list_view.index == 1

        await pilot.press("G")
        await pilot.pause(0.05)
        assert list_view.index == total - 1

        await pilot.press("g")
        await pilot.pause(0.05)
        assert list_view.index == 0

        await pilot.press("pagedown")
        await pilot.pause(0.05)
        paged_idx = list_view.index
        assert paged_idx is not None and paged_idx > 0

        await pilot.press("pageup")
        await pilot.pause(0.05)
        assert list_view.index == 0


@pytest.mark.asyncio
async def test_t1_tui_context_toggles_s_d_c_r(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "status_probe")
        out0 = await wait_for_preview_settled(app, pilot, expected_substr="OK_ZERO")
        assert "OK_ZERO" in out0
        await pilot.press("s")
        out1 = await wait_for_preview_settled(app, pilot, expected_substr="ERR_ONE")
        assert "ERR_ONE" in out1

        assert await navigate_to_theme(app, pilot, "git_probe")
        dirty_out = await wait_for_preview_settled(app, pilot, expected_substr="GIT[")
        assert "*" in dirty_out
        await pilot.press("d")
        clean_out = await wait_for_preview_settled(app, pilot, expected_substr="~clean")
        assert "~clean" in clean_out

        # 'r' jumps to a different random theme, 'c' jumps back to active theme.
        before_child = app.query_one("#theme_list").highlighted_child
        before_random = (
            widget_plain_text(before_child.query_one("Label"))
            if before_child is not None
            else ""
        )
        await pilot.press("r")
        await pilot.pause(0.05)
        after_child = app.query_one("#theme_list").highlighted_child
        after_random = (
            widget_plain_text(after_child.query_one("Label"))
            if after_child is not None
            else ""
        )
        assert after_random and after_random != before_random

        await pilot.press("c")
        await pilot.pause(0.05)
        current_child = app.query_one("#theme_list").highlighted_child
        current_label = (
            widget_plain_text(current_child.query_one("Label"))
            if current_child is not None
            else ""
        )
        assert current_label.startswith("ascii_basic")


@pytest.mark.asyncio
async def test_t1_tui_help_modal_question_mark(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        await pilot.press("?")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        help_body = widget_plain_text(app.screen.query_one("#help_body"))
        for token in ("j", "k", "/", "Enter", "q", "u", "s", "d", "f", "t", "r", "c"):
            assert token in help_body

        await pilot.press("escape")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) == 1)
        assert len(app.screen_stack) == 1
        assert app.query_one("#theme_list").has_focus


@pytest.mark.asyncio
async def test_t1_tui_confirm_modal_apply_and_undo(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    original = isolated_env.zshrc.read_bytes()
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "rprompt_probe")

        # Double-Enter must cancel safely because #cancel is focused by default.
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        assert app.screen.query_one("#cancel").has_focus
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) == 1)
        assert len(app.screen_stack) == 1
        assert isolated_env.zshrc.read_bytes() == original

        # Confirm with 'y' applies theme and creates exactly 1 backup.
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("y")
        assert await wait_for_condition(
            pilot,
            lambda: len(app.screen_stack) == 1
            and 'ZSH_THEME="rprompt_probe"'
            in isolated_env.zshrc.read_text(encoding="utf-8"),
        )
        assert len(app.screen_stack) == 1
        assert 'ZSH_THEME="rprompt_probe"' in isolated_env.zshrc.read_text(
            encoding="utf-8"
        )
        assert len(list(isolated_env.zdotdir.glob(".zshrc.backup_*"))) == 1

        # 'u' opens restore modal; confirm with 'y' restores original .zshrc.
        await pilot.press("u")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("y")
        assert await wait_for_condition(
            pilot,
            lambda: len(app.screen_stack) == 1
            and isolated_env.zshrc.read_bytes() == original,
        )
        assert len(app.screen_stack) == 1
        assert isolated_env.zshrc.read_bytes() == original


# ---------------------------------------------------------------------------
# F7: Safe .zshrc Apply, Backup & Restore (5 tests)
# ---------------------------------------------------------------------------


def test_t1_apply_standard_zshrc_update(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--theme", "rprompt_probe"])
    assert proc.returncode == 0
    content = isolated_env.zshrc.read_text(encoding="utf-8")
    lines = content.splitlines()
    theme_idx = next(
        i for i, ln in enumerate(lines) if ln.strip() == 'ZSH_THEME="rprompt_probe"'
    )
    source_idx = next(i for i, ln in enumerate(lines) if "oh-my-zsh.sh" in ln)
    assert theme_idx < source_idx
    assert "plugins=(git)" in content
    assert "# Initial test zshrc" in content


def test_t1_apply_creates_timestamped_backup(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    original = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--theme", "rprompt_probe"])
    assert proc.returncode == 0
    backups = list(isolated_env.zdotdir.glob(".zshrc.backup_*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original


def test_t1_apply_dry_run_no_mutation(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before_bytes = isolated_env.zshrc.read_bytes()
    before_mtime = isolated_env.zshrc.stat().st_mtime_ns
    proc = run_cli(["--theme", "rprompt_probe", "--dry-run"])
    assert proc.returncode == 0
    assert '-ZSH_THEME="ascii_basic"' in proc.stdout
    assert '+ZSH_THEME="rprompt_probe"' in proc.stdout
    assert isolated_env.zshrc.read_bytes() == before_bytes
    assert isolated_env.zshrc.stat().st_mtime_ns == before_mtime
    assert list(isolated_env.zdotdir.glob(".zshrc.backup_*")) == []


def test_t1_apply_restore_latest_backup(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    assert run_cli(["--theme", "status_probe"]).returncode == 0
    state_after_a = isolated_env.zshrc.read_bytes()
    assert run_cli(["--theme", "rprompt_probe"]).returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in isolated_env.zshrc.read_text(encoding="utf-8")

    restore_proc = run_cli(["--restore"])
    assert restore_proc.returncode == 0
    assert isolated_env.zshrc.read_bytes() == state_after_a


def test_t1_apply_cached_remote_copies_to_custom(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    cache_themes = isolated_env.xdg_cache / "omz-theme-picker" / "themes"
    cache_themes.mkdir(parents=True, exist_ok=True)
    cached_file = cache_themes / "cached_sky.zsh-theme"
    cached_file.write_text("PROMPT='CACHED_SKY > '\n", encoding="utf-8")

    proc = run_cli(["--theme", "cached_sky"])
    assert proc.returncode == 0
    installed = isolated_env.omz_custom / "themes" / "cached_sky.zsh-theme"
    assert installed.is_file()
    assert "CACHED_SKY" in installed.read_text(encoding="utf-8")
    assert 'ZSH_THEME="cached_sky"' in isolated_env.zshrc.read_text(encoding="utf-8")
