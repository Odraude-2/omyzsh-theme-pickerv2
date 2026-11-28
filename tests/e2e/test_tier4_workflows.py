"""Tier 4 E2E tests: full real-world multi-step workflows (6 tests)."""

from __future__ import annotations

import os
import shutil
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
    navigate_to_theme,
    run_pty_session,
    run_tui_probe,
    wait_for_condition,
    wait_for_preview_settled,
    wait_for_tui_ready,
    widget_plain_text,
)

pytestmark = [pytest.mark.e2e, pytest.mark.tier4]


def test_t4_workflow_cli_discover_preview_dryrun_apply_restore(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    original_bytes = isolated_env.zshrc.read_bytes()

    check_proc = run_cli(["--check"])
    assert check_proc.returncode == 0

    list_proc = run_cli(["--list"])
    assert list_proc.returncode == 0
    assert "rprompt_probe" in list_proc.stdout

    preview_proc = run_cli(["--theme", "rprompt_probe", "--no-apply"])
    assert preview_proc.returncode == 0
    assert "LEFT_SIDE>" in preview_proc.stdout
    assert isolated_env.zshrc.read_bytes() == original_bytes

    dry_proc = run_cli(["--theme", "rprompt_probe", "--dry-run"])
    assert dry_proc.returncode == 0
    assert '+ZSH_THEME="rprompt_probe"' in dry_proc.stdout
    assert isolated_env.zshrc.read_bytes() == original_bytes

    apply_proc = run_cli(["--theme", "rprompt_probe"])
    assert apply_proc.returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in isolated_env.zshrc.read_text(encoding="utf-8")

    zsh_proc = subprocess.run(
        ["zsh", "-fc", f'source "{isolated_env.zshrc}"; print -r -- "$ZSH_THEME"'],
        env=isolated_env.env_dict(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert zsh_proc.returncode == 0
    assert zsh_proc.stdout.strip() == "rprompt_probe"

    restore_proc = run_cli(["--restore"])
    assert restore_proc.returncode == 0
    assert isolated_env.zshrc.read_bytes() == original_bytes
    assert list(isolated_env.cwd.iterdir()) == []


@pytest.mark.asyncio
async def test_t4_workflow_interactive_tui_browse_search_apply_undo(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    original_bytes = isolated_env.zshrc.read_bytes()
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)

        # Open and close Help modal.
        await pilot.press("?")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("escape")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) == 1)

        # Search and clear with Esc.
        await pilot.press("/")
        for ch in "status":
            await pilot.press(ch)
        assert await wait_for_condition(
            pilot,
            lambda: "1/" in widget_plain_text(app.query_one("#theme_count")),
        )
        assert "1/" in widget_plain_text(app.query_one("#theme_count"))
        await pilot.press("escape")

        # Navigate to status_probe, toggle exit code & git, favorite it.
        assert await navigate_to_theme(app, pilot, "status_probe")
        out0 = await wait_for_preview_settled(app, pilot, expected_substr="OK_ZERO")
        assert "OK_ZERO" in out0
        await pilot.press("s")
        out1 = await wait_for_preview_settled(app, pilot, expected_substr="ERR_ONE")
        assert "ERR_ONE" in out1
        assert "OK_ZERO" not in out1
        await pilot.press("d", "f")

        # Open confirm modal, verify double-Enter cancels safely.
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) == 1)
        assert isolated_env.zshrc.read_bytes() == original_bytes

        # Re-open confirm modal, confirm with 'y', verify .zshrc updated.
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("y")
        assert await wait_for_condition(
            pilot,
            lambda: len(app.screen_stack) == 1
            and 'ZSH_THEME="status_probe"'
            in isolated_env.zshrc.read_text(encoding="utf-8"),
        )
        assert len(app.screen_stack) == 1
        assert 'ZSH_THEME="status_probe"' in isolated_env.zshrc.read_text(
            encoding="utf-8"
        )

        # Undo via 'u' + 'y', verify restored, then quit.
        await pilot.press("u")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("y")
        assert await wait_for_condition(
            pilot,
            lambda: len(app.screen_stack) == 1
            and isolated_env.zshrc.read_bytes() == original_bytes,
        )
        assert len(app.screen_stack) == 1
        assert isolated_env.zshrc.read_bytes() == original_bytes
        await pilot.press("q")

    assert isolated_env.remaining_sandbox_dirs() == []


def test_t4_workflow_pty_interactive_tui_raw_terminal(
    isolated_env: IsolatedEnv,
) -> None:
    before_bytes = isolated_env.zshrc.read_bytes()
    env = isolated_env.env_dict(overrides={"TERM": "xterm-256color"})
    rc, output = run_pty_session(
        [sys.executable, str(REPO_ROOT / "cli.py")],
        env=env,
        cwd=isolated_env.cwd,
        actions=[
            (0.8, b"j"),
            (1.1, b"j"),
            (1.4, b"?"),
            (1.7, b"\x1b"),
            (2.0, b"q"),
        ],
        cols=100,
        rows=30,
        timeout=12.0,
    )
    assert rc == 0, f"PTY exit={rc}, output={output[:400]!r}"
    assert "Interactive TUI requires a TTY" not in output
    assert "\x1b[" in output
    assert isolated_env.zshrc.read_bytes() == before_bytes
    assert isolated_env.remaining_sandbox_dirs() == []


@pytest.mark.tmux
@pytest.mark.skipif(
    shutil.which("tmux") is None,
    reason="tmux binary not installed on host",
)
def test_t4_workflow_tmux_real_session_browse_and_quit(
    isolated_env: IsolatedEnv,
) -> None:
    socket_name = f"omz-e2e-{os.getpid()}"
    env = isolated_env.env_dict(overrides={"TERM": "tmux-256color"})
    cmd_str = (
        f"'{sys.executable}' '{REPO_ROOT / 'cli.py'}'; "
        f"echo EXIT:$? > '{isolated_env.tmpdir / 'tmux_rc.txt'}'"
    )
    try:
        start_proc = subprocess.run(
            [
                "tmux",
                "-L",
                socket_name,
                "new-session",
                "-d",
                "-x",
                "100",
                "-y",
                "30",
                "-c",
                str(isolated_env.cwd),
                "sh",
                "-c",
                cmd_str,
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert start_proc.returncode == 0, start_proc.stderr

        captured = ""
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            cap = subprocess.run(
                ["tmux", "-L", socket_name, "capture-pane", "-p"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            captured = cap.stdout
            if "Themes" in captured and "Preview" in captured:
                break
            time.sleep(0.1)

        assert "Themes" in captured
        assert "Preview" in captured

        for key in ("j", "?", "Escape", "q"):
            subprocess.run(
                ["tmux", "-L", socket_name, "send-keys", key],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            time.sleep(0.15)

        rc_file = isolated_env.tmpdir / "tmux_rc.txt"
        wait_deadline = time.monotonic() + 5.0
        while time.monotonic() < wait_deadline and not rc_file.exists():
            time.sleep(0.1)

        assert rc_file.exists()
        assert "EXIT:0" in rc_file.read_text(encoding="utf-8")
    finally:
        subprocess.run(
            ["tmux", "-L", socket_name, "kill-server"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )


def test_t4_workflow_nerd_font_audit_and_ascii_selection(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.install_fc_list_stub("Liberation Mono:style=Regular\n")
    path_override = f"{isolated_env.bin_dir}{os.pathsep}{isolated_env.base_path}"

    check_proc = run_cli(["--check"], env_overrides={"PATH": path_override})
    assert check_proc.returncode == 0
    assert "not detected" in check_proc.stdout.lower()

    tui_proc, data = run_tui_probe(
        isolated_env,
        env_overrides={"PATH": path_override},
        nf_theme="nf_pua_probe",
        nf_expected="NF >",
        clean_theme="unicode_clean",
        clean_expected="➜",
        apply_clean=True,
    )
    assert tui_proc.returncode == 0, tui_proc.stderr
    assert data["nav_nf"] is True
    assert "NF >" in data["nf_preview"]
    assert data["nf_banner_visible"] is True
    assert "Warning:" in data["nf_banner_text"]
    assert "No-NF" in data["theme_count"]
    assert data["nav_clean"] is True
    assert "➜" in data["clean_preview"]
    assert data["clean_banner_visible"] is False
    assert data["modal_opened"] is True
    assert data["applied"] is True
    assert data["screen_stack_len"] == 1
    assert 'ZSH_THEME="unicode_clean"' in isolated_env.zshrc.read_text(encoding="utf-8")


def test_t4_workflow_custom_zdotdir_symlink_and_nested_theme_end_to_end(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    targets_dir = isolated_env.root / "targets"
    targets_dir.mkdir(parents=True, exist_ok=True)
    real_zshrc = targets_dir / "my.zshrc"
    original = (
        f'export ZSH="{isolated_env.omz}"\n'
        f'ZSH_THEME="ascii_basic"\n'
        f"source $ZSH/oh-my-zsh.sh\n"
    )
    real_zshrc.write_text(original, encoding="utf-8")

    isolated_env.zshrc.unlink()
    rel_target = Path(os.path.relpath(real_zshrc, isolated_env.zdotdir))
    isolated_env.zshrc.symlink_to(rel_target)

    assert "acme/acme" in run_cli(["--list"]).stdout
    dry_proc = run_cli(["--theme", "acme/acme", "--dry-run"])
    assert dry_proc.returncode == 0
    assert '+ZSH_THEME="acme/acme"' in dry_proc.stdout
    assert real_zshrc.read_text(encoding="utf-8") == original

    apply_proc = run_cli(["--theme", "acme/acme"])
    assert apply_proc.returncode == 0
    assert isolated_env.zshrc.is_symlink()
    assert 'ZSH_THEME="acme/acme"' in real_zshrc.read_text(encoding="utf-8")

    zsh_proc = subprocess.run(
        ["zsh", "-fc", f'source "{isolated_env.zshrc}"; print -Pr -- "$PROMPT"'],
        env=isolated_env.env_dict(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert zsh_proc.returncode == 0
    assert "ACME_NESTED" in zsh_proc.stdout

    restore_proc = run_cli(["--restore"])
    assert restore_proc.returncode == 0
    assert real_zshrc.read_text(encoding="utf-8") == original
