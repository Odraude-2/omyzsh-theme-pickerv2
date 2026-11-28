"""Multi-environment compatibility matrix E2E tests (23 parameterized cases)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

import pytest

from .conftest import (
    REAL_HOME,
    REPO_ROOT,
    IsolatedEnv,
    navigate_to_theme,
    run_pty_session,
    wait_for_preview_settled,
    wait_for_tui_ready,
)

pytestmark = [pytest.mark.e2e, pytest.mark.multi_env]

_ANSI_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")


def test_me_env_i_minimal_environment(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    check_proc = run_cli(["--check"], minimal=True)
    assert check_proc.returncode == 0
    assert "zsh" in check_proc.stdout.lower()

    list_proc = run_cli(["--list"], minimal=True)
    assert list_proc.returncode == 0
    assert "ascii_basic" in list_proc.stdout

    prev_proc = run_cli(
        ["--theme", "rprompt_probe", "--no-apply"],
        minimal=True,
    )
    assert prev_proc.returncode == 0
    assert "LEFT_SIDE>" in prev_proc.stdout
    assert list(isolated_env.cwd.iterdir()) == []


@pytest.mark.parametrize(
    "profile",
    ["home_default", "custom_zdotdir", "symlinked_zdotdir"],
)
def test_me_zdotdir_profiles(
    profile: str,
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    if profile == "home_default":
        target_zshrc = isolated_env.home / ".zshrc"
        target_zshrc.write_text(
            f'export ZSH="{isolated_env.omz}"\nZSH_THEME="ascii_basic"\nsource $ZSH/oh-my-zsh.sh\n',
            encoding="utf-8",
        )
        overrides: dict[str, str | None] = {"ZDOTDIR": None}
        verify_target = target_zshrc
    elif profile == "custom_zdotdir":
        home_sentinel = isolated_env.home / ".zshrc"
        home_sentinel.write_text('ZSH_THEME="sentinel"\n', encoding="utf-8")
        overrides = {"ZDOTDIR": str(isolated_env.zdotdir)}
        verify_target = isolated_env.zshrc
    else:
        real_dir = isolated_env.root / "linked_zdot"
        real_dir.mkdir(parents=True, exist_ok=True)
        real_rc = real_dir / "actual.zshrc"
        real_rc.write_text(
            f'export ZSH="{isolated_env.omz}"\nZSH_THEME="ascii_basic"\nsource $ZSH/oh-my-zsh.sh\n',
            encoding="utf-8",
        )
        isolated_env.zshrc.unlink()
        isolated_env.zshrc.symlink_to(real_rc)
        overrides = {"ZDOTDIR": str(isolated_env.zdotdir)}
        verify_target = real_rc

    proc = run_cli(["--theme", "rprompt_probe"], env_overrides=overrides)
    assert proc.returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in verify_target.read_text(encoding="utf-8")
    if profile == "custom_zdotdir":
        assert 'ZSH_THEME="sentinel"' in (isolated_env.home / ".zshrc").read_text(
            encoding="utf-8"
        )


@pytest.mark.parametrize(
    "omz_profile",
    ["missing_omz", "minimal_synthetic_omz", "readonly_real_omz"],
)
def test_me_omz_install_profiles(
    omz_profile: str,
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    if omz_profile == "missing_omz":
        missing = isolated_env.root / "no_omz"
        list_proc = run_cli(["--list"], env_overrides={"ZSH": str(missing)})
        assert list_proc.returncode == 0
        assert "mycustom" in list_proc.stdout
        prev_proc = run_cli(
            ["--theme", "mycustom", "--no-apply"],
            env_overrides={"ZSH": str(missing)},
        )
        assert prev_proc.returncode in (0, 1)
        assert "Traceback" not in prev_proc.stderr
        return

    if omz_profile == "minimal_synthetic_omz":
        proc = run_cli(["--theme", "rprompt_probe", "--no-apply"])
        assert proc.returncode == 0
        assert "LEFT_SIDE>" in proc.stdout
        return

    # readonly_real_omz: exercise real ~/.oh-my-zsh read-only if present on host,
    # otherwise chmod synthetic OMZ read-only (host_safety_canary guards real ~/.oh-my-zsh).
    real_omz = REAL_HOME / ".oh-my-zsh"
    if real_omz.is_dir() and (real_omz / "themes" / "robbyrussell.zsh-theme").is_file():
        list_proc = run_cli(["--list"], env_overrides={"ZSH": str(real_omz)})
        assert list_proc.returncode == 0
        assert "robbyrussell" in list_proc.stdout
        prev_proc = run_cli(
            ["--theme", "robbyrussell", "--no-apply"],
            env_overrides={"ZSH": str(real_omz)},
        )
        assert prev_proc.returncode == 0
        assert prev_proc.stdout.strip()
    else:
        for path in [*isolated_env.omz.rglob("*"), isolated_env.omz]:
            os.chmod(path, 0o555 if path.is_dir() else 0o444)
        try:
            proc = run_cli(["--theme", "ascii_basic", "--no-apply"])
            assert proc.returncode == 0
        finally:
            for path in sorted(
                [*isolated_env.omz.rglob("*"), isolated_env.omz],
                key=lambda p: len(p.parts),
            ):
                os.chmod(path, 0o755 if path.is_dir() else 0o644)


@pytest.mark.parametrize(
    "term_name",
    [
        "dumb",
        "vt100",
        "linux",
        "xterm",
        "xterm-256color",
        "screen-256color",
        "tmux-256color",
        "alacritty",
    ],
)
def test_me_term_profiles(
    term_name: str,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(
        ["--theme", "color_probe", "--no-apply"],
        env_overrides={"TERM": term_name},
    )
    assert proc.returncode == 0
    assert "RED" in proc.stdout
    assert "X256" in proc.stdout
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize("colorterm", ["truecolor", None])
def test_me_colorterm_truecolor_vs_unset(
    colorterm: str | None,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(
        ["--theme", "color_probe", "--no-apply", "--color-mode", "auto"],
        env_overrides={"COLORTERM": colorterm},
    )
    assert proc.returncode == 0
    assert "RED" in proc.stdout
    assert _ANSI_SGR_RE.search(proc.stdout)


def test_me_no_color_env(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(
        ["--theme", "color_probe", "--no-apply", "--color-mode", "auto"],
        env_overrides={"NO_COLOR": "1"},
    )
    assert proc.returncode == 0
    assert "RED" in proc.stdout
    assert "X256" in proc.stdout
    assert not _ANSI_SGR_RE.search(proc.stdout)


@pytest.mark.parametrize(
    ("cols", "rows"),
    [(40, 12), (80, 24), (120, 36), (160, 40)],
)
@pytest.mark.asyncio
async def test_me_terminal_dimensions(
    cols: int,
    rows: int,
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(cols, rows)) as pilot:
        await wait_for_tui_ready(app, pilot)
        preview_size = app.query_one("#preview_output").size
        assert preview_size.width > 0 and preview_size.height > 0
        assert await navigate_to_theme(app, pilot, "rprompt_probe")
        out = await wait_for_preview_settled(app, pilot, expected_substr="LEFT_SIDE>")
        assert "LEFT_SIDE>" in out
        if cols >= 80:
            assert "[RIGHT_SIDE]" in out


def test_me_pty_and_tmux_unicode_locale(
    isolated_env: IsolatedEnv,
) -> None:
    env = isolated_env.env_dict(
        overrides={"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "TERM": "xterm-256color"}
    )
    rc, output = run_pty_session(
        [
            sys.executable,
            str(REPO_ROOT / "cli.py"),
            "--theme",
            "unicode_clean",
            "--no-apply",
        ],
        env=env,
        cwd=isolated_env.cwd,
        actions=[],
        cols=100,
        rows=30,
        timeout=10.0,
    )
    assert rc == 0
    assert "➜" in output

    tmux_bin = shutil.which("tmux")
    if tmux_bin is not None:
        socket_name = f"omz-me-{os.getpid()}"
        try:
            cmd_str = (
                f"'{sys.executable}' '{REPO_ROOT / 'cli.py'}'; "
                f"echo EXIT:$? > '{isolated_env.tmpdir / 'me_tmux_rc.txt'}'"
            )
            start_proc = subprocess.run(
                [
                    tmux_bin,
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
            time.sleep(0.6)
            subprocess.run(
                [tmux_bin, "-L", socket_name, "send-keys", "q"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            rc_file = isolated_env.tmpdir / "me_tmux_rc.txt"
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not rc_file.exists():
                time.sleep(0.1)
            assert rc_file.exists()
            assert "EXIT:0" in rc_file.read_text(encoding="utf-8")
        finally:
            subprocess.run(
                [tmux_bin, "-L", socket_name, "kill-server"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
