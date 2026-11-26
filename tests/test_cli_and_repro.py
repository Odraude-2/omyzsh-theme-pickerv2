"""CLI, non-TTY safety, XDG hygiene, and reproducibility subprocess tests."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _clean_env(env_ns: SimpleNamespace) -> dict[str, str]:
    """Build a minimal deterministic environment for subprocess CLI tests."""
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(env_ns.home),
        "ZDOTDIR": str(env_ns.zdotdir),
        "ZSH": str(env_ns.omz),
        "ZSH_CUSTOM": str(env_ns.custom),
        "XDG_CACHE_HOME": str(env_ns.xdg_cache),
        "XDG_STATE_HOME": str(env_ns.xdg_state),
        "XDG_CONFIG_HOME": str(env_ns.xdg_config),
        "PYTHONPATH": str(REPO_ROOT),
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }


def _seed_empty_remote_cache(xdg_cache: Path) -> None:
    cache_themes = xdg_cache / "omz-theme-picker" / "themes"
    cache_themes.mkdir(parents=True, exist_ok=True)
    (cache_themes / "remote_list.txt").write_text("", encoding="utf-8")


def test_cli_help_and_version(isolate_environment: SimpleNamespace) -> None:
    env = _clean_env(isolate_environment)

    help_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py"), "--help"],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert help_proc.returncode == 0, help_proc.stderr
    for flag in (
        "--list",
        "--theme",
        "--dry-run",
        "--no-apply",
        "--restore",
        "--check",
        "--color-mode",
        "--version",
    ):
        assert flag in help_proc.stdout

    ver_proc = subprocess.run(
        [sys.executable, "-m", "src.main", "--version"],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert ver_proc.returncode == 0, ver_proc.stderr
    assert ver_proc.stdout.strip() != ""


def test_cli_list_deterministic_across_clean_envs(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    outputs: list[str] = []
    for idx in range(2):
        env = _clean_env(isolate_environment)
        sub_cache = tmp_path / f"cache_{idx}"
        sub_state = tmp_path / f"state_{idx}"
        sub_cwd = tmp_path / f"cwd_{idx}"
        for d in (sub_cache, sub_state, sub_cwd):
            d.mkdir(parents=True, exist_ok=True)
        _seed_empty_remote_cache(sub_cache)
        env["XDG_CACHE_HOME"] = str(sub_cache)
        env["XDG_STATE_HOME"] = str(sub_state)

        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "cli.py"), "--list"],
            env=env,
            cwd=str(sub_cwd),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        outputs.append(proc.stdout)

    assert outputs[0] == outputs[1]
    lines = outputs[0].splitlines()
    assert lines == sorted(lines)
    assert "alpha" in lines
    assert "powerlevel10k/powerlevel10k" in lines


def test_cli_check_command(isolate_environment: SimpleNamespace) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    env = _clean_env(isolate_environment)
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py"), "--check"],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "zsh:" in proc.stdout
    assert "oh-my-zsh:" in proc.stdout
    assert "zshrc:" in proc.stdout
    assert "nerd_font:" in proc.stdout


def test_cli_theme_dry_run_apply_and_restore(
    isolate_environment: SimpleNamespace,
) -> None:
    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    env = _clean_env(isolate_environment)
    zshrc = isolate_environment.zshrc

    dry = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "cli.py"),
            "--theme",
            "robbyrussell",
            "--dry-run",
        ],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert 'ZSH_THEME="alpha"' in zshrc.read_text(encoding="utf-8")

    no_apply = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "cli.py"),
            "--theme",
            "robbyrussell",
            "--no-apply",
            "--color-mode",
            "mono",
        ],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert no_apply.returncode == 0, no_apply.stderr
    assert "\x1b[" not in no_apply.stdout
    assert 'ZSH_THEME="alpha"' in zshrc.read_text(encoding="utf-8")

    apply_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py"), "--theme", "robbyrussell"],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert apply_proc.returncode == 0, apply_proc.stderr
    assert 'ZSH_THEME="robbyrussell"' in zshrc.read_text(encoding="utf-8")
    assert len(list(isolate_environment.zdotdir.glob(".zshrc.backup_*"))) == 1

    restore_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py"), "--restore"],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert restore_proc.returncode == 0, restore_proc.stderr
    assert 'ZSH_THEME="alpha"' in zshrc.read_text(encoding="utf-8")


def test_cli_non_tty_guard(isolate_environment: SimpleNamespace) -> None:
    env = _clean_env(isolate_environment)
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py")],
        env=env,
        cwd=str(isolate_environment.cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert proc.returncode != 0
    combined = (proc.stdout + proc.stderr).lower()
    assert "tty" in combined or "interactive" in combined


def test_xdg_logging_no_cwd_pollution(isolate_environment: SimpleNamespace) -> None:
    env = _clean_env(isolate_environment)
    _seed_empty_remote_cache(isolate_environment.xdg_cache)

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "cli.py"), "--list"],
        env=env,
        cwd=str(isolate_environment.cwd),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert list(isolate_environment.cwd.iterdir()) == []
    assert (isolate_environment.xdg_state / "omz-theme-picker").exists()
