"""Tier 3 E2E tests: pairwise cross-feature combination scenarios (10 tests)."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable
from typing import Any

import pytest

from .conftest import (
    IsolatedEnv,
    LocalGitHubServer,
    current_child_pids,
    current_fd_count,
    navigate_to_theme,
    wait_for_condition,
    wait_for_preview_settled,
    wait_for_tui_ready,
    widget_plain_text,
)

pytestmark = [pytest.mark.e2e, pytest.mark.tier3]

_ANSI_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")


@pytest.mark.asyncio
async def test_t3_search_filter_preview_apply_pipeline(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        # Cycle filter to No-NF, then search for "acme", preview, and apply with 'y'.
        for _ in range(4):
            if "No-NF" in widget_plain_text(app.query_one("#theme_count")):
                break
            await pilot.press("t")
            await pilot.pause(0.05)
        assert "No-NF" in widget_plain_text(app.query_one("#theme_count"))

        await pilot.press("/")
        for ch in "acme":
            await pilot.press(ch)
        assert await wait_for_condition(
            pilot,
            lambda: "1/" in widget_plain_text(app.query_one("#theme_count")),
        )
        assert "1/" in widget_plain_text(app.query_one("#theme_count"))
        await pilot.press("enter")
        out = await wait_for_preview_settled(app, pilot, expected_substr="ACME_NESTED")
        assert "ACME_NESTED" in out

        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("y")
        assert await wait_for_condition(
            pilot,
            lambda: len(app.screen_stack) == 1
            and 'ZSH_THEME="acme/acme"'
            in isolated_env.zshrc.read_text(encoding="utf-8"),
        )
        assert len(app.screen_stack) == 1
        assert 'ZSH_THEME="acme/acme"' in isolated_env.zshrc.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_t3_dirty_git_exit1_rprompt_nerd_font(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    combo = isolated_env.omz / "themes" / "combo_probe.zsh-theme"
    combo.write_text(
        "ZSH_THEME_GIT_PROMPT_PREFIX='('\n"
        "ZSH_THEME_GIT_PROMPT_SUFFIX=')'\n"
        "ZSH_THEME_GIT_PROMPT_DIRTY='*'\n"
        "ZSH_THEME_GIT_PROMPT_CLEAN='~clean'\n"
        "PROMPT=$'\\ue0b0 %(?.OK0.ERR1) $(git_prompt_info) > '\n"
        "RPROMPT='[RCOMBO]'\n",
        encoding="utf-8",
    )

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(110, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "combo_probe")
        out_dirty_0 = await wait_for_preview_settled(app, pilot, expected_substr="OK0")
        assert "*" in out_dirty_0
        assert "[RCOMBO]" in out_dirty_0
        assert app.query_one("#nf_banner").has_class("visible")

        await pilot.press("s", "d")
        out_clean_1 = await wait_for_preview_settled(app, pilot, expected_substr="ERR1")
        assert "ERR1" in out_clean_1
        assert "~clean" in out_clean_1
        assert "[RCOMBO]" in out_clean_1


def test_t3_dry_run_zdotdir_symlinked_zshrc(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    real_target = isolated_env.root / "real_target.zshrc"
    real_target.write_text(
        f'export ZSH="{isolated_env.omz}"\nZSH_THEME="ascii_basic"\nsource $ZSH/oh-my-zsh.sh\n',
        encoding="utf-8",
    )
    isolated_env.zshrc.unlink()
    isolated_env.zshrc.symlink_to(real_target)
    before_bytes = real_target.read_bytes()

    proc = run_cli(["--theme", "rprompt_probe", "--dry-run"])
    assert proc.returncode == 0
    assert '-ZSH_THEME="ascii_basic"' in proc.stdout
    assert '+ZSH_THEME="rprompt_probe"' in proc.stdout
    assert real_target.read_bytes() == before_bytes
    assert list(isolated_env.root.glob("real_target.zshrc.backup_*")) == []


@pytest.mark.asyncio
async def test_t3_tui_key_sequence_s_d_f_slash_c_u(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    original = isolated_env.zshrc.read_bytes()
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "status_probe")
        await pilot.press("s")
        err_out = await wait_for_preview_settled(app, pilot, expected_substr="ERR_ONE")
        assert "ERR_ONE" in err_out

        assert await navigate_to_theme(app, pilot, "git_probe")
        await pilot.press("d")
        clean_out = await wait_for_preview_settled(app, pilot, expected_substr="~clean")
        assert "~clean" in clean_out

        await pilot.press("f")
        fav_file = isolated_env.xdg_state / "omz-theme-picker" / "favorites.txt"
        assert await wait_for_condition(pilot, fav_file.exists)
        assert "git_probe" in fav_file.read_text(encoding="utf-8")

        await pilot.press("/")
        for ch in "rprompt":
            await pilot.press(ch)
        assert await wait_for_condition(
            pilot,
            lambda: "1/" in widget_plain_text(app.query_one("#theme_count")),
        )
        assert "1/" in widget_plain_text(app.query_one("#theme_count"))
        await pilot.press("escape")
        await pilot.press("c")
        await pilot.pause(0.05)
        highlighted = app.query_one("#theme_list").highlighted_child
        assert highlighted is not None
        assert widget_plain_text(highlighted.query_one("Label")).startswith(
            "ascii_basic"
        )

        # Apply rprompt_probe then undo via 'u'.
        assert await navigate_to_theme(app, pilot, "rprompt_probe")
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


@pytest.mark.asyncio
async def test_t3_rapid_navigation_no_pty_fd_or_proc_leaks(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    fd_before = current_fd_count()
    children_before = current_child_pids()

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        for _ in range(10):
            await pilot.press("j")
        for _ in range(5):
            await pilot.press("k")
        await pilot.press("G", "g", "pagedown", "pageup")
        settled = await wait_for_preview_settled(app, pilot)
        assert settled.strip()
        assert "Rendering preview" not in widget_plain_text(
            app.query_one("#preview_meta")
        )
        await pilot.press("q")

    fd_after = current_fd_count()
    children_after = current_child_pids()
    assert fd_after - fd_before <= 3
    assert children_after <= children_before
    assert isolated_env.remaining_sandbox_dirs() == []


def test_t3_custom_nested_theme_discover_preview_apply_zsh_verify(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    list_proc = run_cli(["--list"])
    assert list_proc.returncode == 0
    assert "acme/acme" in list_proc.stdout

    apply_proc = run_cli(["--theme", "acme/acme"])
    assert apply_proc.returncode == 0
    assert "ACME_NESTED" in apply_proc.stdout
    assert 'ZSH_THEME="acme/acme"' in isolated_env.zshrc.read_text(encoding="utf-8")

    zsh_proc = subprocess.run(
        [
            "zsh",
            "-fc",
            f'source "{isolated_env.zshrc}"; print -Pr -- "$PROMPT"',
        ],
        env=isolated_env.env_dict(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert zsh_proc.returncode == 0
    assert "ACME_NESTED" in zsh_proc.stdout


def test_t3_offline_cached_remote_preview_and_apply_to_custom(
    isolated_env: IsolatedEnv,
    local_github_server: LocalGitHubServer,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.write_sitecustomize(
        local_github_server.repo_api_url,
        local_github_server.raw_theme_url,
    )
    # Online list + preview caches remote_sky in XDG cache.
    assert run_cli(["--list"], include_site_override=True).returncode == 0
    prev_online = run_cli(
        ["--theme", "remote_sky", "--no-apply"],
        include_site_override=True,
    )
    assert prev_online.returncode == 0
    assert "REMOTE_SKY" in prev_online.stdout

    # Now stop server / drop sitecustomize and verify offline preview + apply works from cache.
    local_github_server.mode = "500"
    apply_offline = run_cli(["--theme", "remote_sky"], include_site_override=False)
    assert apply_offline.returncode == 0
    assert "REMOTE_SKY" in apply_offline.stdout
    installed = isolated_env.omz_custom / "themes" / "remote_sky.zsh-theme"
    assert installed.is_file()
    assert 'ZSH_THEME="remote_sky"' in isolated_env.zshrc.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_t3_color_mode_no_color_and_narrow_width(
    isolated_env: IsolatedEnv,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    cli_proc = run_cli(
        ["--theme", "color_probe", "--no-apply", "--color-mode", "mono"],
        env_overrides={"NO_COLOR": "1"},
    )
    assert cli_proc.returncode == 0
    assert "RED" in cli_proc.stdout
    assert not _ANSI_SGR_RE.search(cli_proc.stdout)

    monkeypatch.setenv("NO_COLOR", "1")
    app_cls = load_app_class()
    app = app_cls(color_mode="mono", fetch_remote=False)
    async with app.run_test(size=(40, 12)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "color_probe")
        out = await wait_for_preview_settled(app, pilot, expected_substr="RED")
        assert "RED" in out
        assert not _ANSI_SGR_RE.search(out)


def test_t3_apply_overwrite_existing_then_restore_chain(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    state_0 = isolated_env.zshrc.read_bytes()
    assert run_cli(["--theme", "status_probe"]).returncode == 0
    state_1 = isolated_env.zshrc.read_bytes()
    assert state_1 != state_0

    # Ensure distinct second/mtime order if filesystem has 1s granularity.
    for backup in isolated_env.zdotdir.glob(".zshrc.backup_*"):
        st = backup.stat()
        os.utime(
            backup, ns=(st.st_atime_ns - 2_000_000_000, st.st_mtime_ns - 2_000_000_000)
        )

    assert run_cli(["--theme", "rprompt_probe"]).returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in isolated_env.zshrc.read_text(encoding="utf-8")

    backups = list(isolated_env.zdotdir.glob(".zshrc.backup_*"))
    assert len(backups) == 2

    assert run_cli(["--restore"]).returncode == 0
    assert isolated_env.zshrc.read_bytes() == state_1


@pytest.mark.asyncio
async def test_t3_favorites_persistence_across_tui_restarts(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app1 = app_cls(fetch_remote=False)
    async with app1.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app1, pilot)
        assert await navigate_to_theme(app1, pilot, "rprompt_probe")
        await pilot.press("f")
        fav_file = isolated_env.xdg_state / "omz-theme-picker" / "favorites.txt"
        assert await wait_for_condition(
            pilot,
            lambda: fav_file.exists()
            and "rprompt_probe" in fav_file.read_text(encoding="utf-8"),
        )
        await pilot.press("q")

    app2 = app_cls(fetch_remote=False)
    async with app2.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app2, pilot)
        for _ in range(4):
            if "Favorites" in widget_plain_text(app2.query_one("#theme_count")):
                break
            await pilot.press("t")
            await pilot.pause(0.05)
        assert "Favorites" in widget_plain_text(app2.query_one("#theme_count"))
        labels = [
            widget_plain_text(lbl)
            for child in app2.query_one("#theme_list").children
            for lbl in child.query("Label")
        ]
        assert len(labels) == 1
        assert "rprompt_probe" in labels[0]
