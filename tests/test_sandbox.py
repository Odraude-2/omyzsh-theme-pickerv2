"""Tests for src.sandbox.manager (SandboxManager)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def _set_tree_permissions(root: Path, dir_mode: int, file_mode: int) -> None:
    for dirpath, _dirnames, filenames in os.walk(root, topdown=False):
        for fname in filenames:
            os.chmod(Path(dirpath) / fname, file_mode)
        os.chmod(dirpath, dir_mode)


def test_default_base_path_is_isolated_tempdir(mock_omz: Path) -> None:
    from src.sandbox.manager import SandboxManager

    sb1 = SandboxManager(omz_path=mock_omz)
    sb2 = SandboxManager(omz_path=mock_omz)
    try:
        assert sb1.base_path != Path("/tmp/omz-preview")
        assert sb2.base_path != Path("/tmp/omz-preview")
        assert sb1.base_path != sb2.base_path
    finally:
        sb1.cleanup()
        sb2.cleanup()


def test_setup_is_idempotent_and_never_mutates_omz(
    mock_omz: Path, tmp_path: Path
) -> None:
    from src.sandbox.manager import SandboxManager

    external_theme = tmp_path / "ext_theme.zsh-theme"
    external_theme.write_text('PROMPT="EXT %~ %# "\n', encoding="utf-8")

    _set_tree_permissions(mock_omz, 0o555, 0o444)
    sandbox = SandboxManager(omz_path=mock_omz)
    try:
        sandbox.setup()
        sandbox.setup()
        sandbox.create_zshrc("ext_theme", theme_path=external_theme)

        assert (sandbox.custom_dir / "themes" / "ext_theme.zsh-theme").is_file()
        assert not (mock_omz / "custom" / "themes" / "ext_theme.zsh-theme").exists()
    finally:
        sandbox.cleanup()
        _set_tree_permissions(mock_omz, 0o755, 0o644)


def test_create_zshrc_supports_special_chars_and_nested_themes(
    mock_omz: Path,
) -> None:
    from src.sandbox.manager import SandboxManager

    zsh_bin = shutil.which("zsh")
    if zsh_bin is None:
        pytest.skip("zsh binary is not installed")

    with SandboxManager(omz_path=mock_omz) as sandbox:
        zshrc_special = sandbox.create_zshrc(
            "wezm+", theme_path=mock_omz / "themes" / "wezm+.zsh-theme"
        )
        proc1 = subprocess.run(
            [zsh_bin, "-n", str(zshrc_special)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc1.returncode == 0, proc1.stderr

        nested_src = (
            mock_omz / "custom" / "themes" / "powerlevel10k" / "powerlevel10k.zsh-theme"
        )
        zshrc_nested = sandbox.create_zshrc(
            "powerlevel10k/powerlevel10k", theme_path=nested_src
        )
        assert (
            sandbox.custom_dir / "themes" / "powerlevel10k" / "powerlevel10k.zsh-theme"
        ).is_file()
        proc2 = subprocess.run(
            [zsh_bin, "-n", str(zshrc_nested)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc2.returncode == 0, proc2.stderr


def test_create_zshrc_prevents_command_injection(
    mock_omz: Path, tmp_path: Path
) -> None:
    from src.sandbox.manager import SandboxManager

    zsh_bin = shutil.which("zsh")
    pwned1 = tmp_path / "pwned1"
    pwned2 = tmp_path / "pwned2"
    dummy_theme = tmp_path / "dummy.zsh-theme"
    dummy_theme.write_text('PROMPT="OK"\n', encoding="utf-8")

    with SandboxManager(omz_path=mock_omz) as sandbox:
        with pytest.raises(ValueError):
            sandbox.create_zshrc("../evil", theme_path=dummy_theme)

        for payload in (
            f'evil"; touch {pwned1} #',
            f"$(touch {pwned2})",
        ):
            zshrc = sandbox.create_zshrc(payload)
            if zsh_bin is not None:
                proc = subprocess.run(
                    [zsh_bin, "-fc", f"source {zshrc}"],
                    cwd=tmp_path,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert proc.returncode == 0, proc.stderr

    assert not pwned1.exists()
    assert not pwned2.exists()


def test_set_git_dirty_toggles_repo_state(mock_omz: Path) -> None:
    from src.sandbox.manager import SandboxManager

    git_bin = shutil.which("git")
    if git_bin is None:
        pytest.skip("git binary is not installed")

    with SandboxManager(omz_path=mock_omz) as sandbox:
        assert (sandbox.repo_dir / ".git").exists()

        sandbox.set_git_dirty(True)
        dirty_status = subprocess.run(
            [git_bin, "status", "--porcelain"],
            cwd=sandbox.repo_dir,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert dirty_status != ""

        sandbox.set_git_dirty(False)
        clean_status = subprocess.run(
            [git_bin, "status", "--porcelain"],
            cwd=sandbox.repo_dir,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert clean_status == ""


def test_cleanup_removes_sandbox_and_is_idempotent(mock_omz: Path) -> None:
    from src.sandbox.manager import SandboxManager

    sandbox = SandboxManager(omz_path=mock_omz)
    sandbox.setup()
    base = sandbox.base_path
    assert base.exists()

    sandbox.cleanup()
    assert not base.exists()

    # Second cleanup must be a safe no-op.
    sandbox.cleanup()
    assert not base.exists()
