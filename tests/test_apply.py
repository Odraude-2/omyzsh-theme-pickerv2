"""Tests for src.apply.engine (ApplyEngine)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_resolve_zshrc_path_zdotdir_and_home_fallback(
    isolate_environment: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    assert (
        engine.resolve_zshrc_path() == isolate_environment.zdotdir.resolve() / ".zshrc"
    )

    monkeypatch.delenv("ZDOTDIR", raising=False)
    assert engine.resolve_zshrc_path() == isolate_environment.home.resolve() / ".zshrc"


def test_resolve_zshrc_path_preserves_symlink_target(
    isolate_environment: SimpleNamespace, tmp_path: Path
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    dotfiles_dir = tmp_path / "dotfiles"
    dotfiles_dir.mkdir()
    real_zshrc = dotfiles_dir / ".zshrc"
    real_zshrc.write_text(
        'export ZSH="$ZSH"\nZSH_THEME="alpha"\nsource "$ZSH/oh-my-zsh.sh"\n',
        encoding="utf-8",
    )

    link_zshrc = isolate_environment.zdotdir / ".zshrc"
    link_zshrc.unlink()
    link_zshrc.symlink_to(real_zshrc)

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    assert engine.resolve_zshrc_path() == real_zshrc.resolve()
    engine.apply_theme("robbyrussell")

    assert link_zshrc.is_symlink()
    assert link_zshrc.resolve() == real_zshrc.resolve()
    assert 'ZSH_THEME="robbyrussell"' in real_zshrc.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('ZSH_THEME="alpha"\n', "alpha"),
        ("ZSH_THEME='alpha'\n", "alpha"),
        ("ZSH_THEME=alpha\n", "alpha"),
        ('  export ZSH_THEME="alpha"  # comment\n', "alpha"),
        ('# ZSH_THEME="other"\nZSH_THEME="alpha"\n', "alpha"),
        ('# ZSH_THEME="alpha"\nexport PATH="/bin:$PATH"\n', None),
        ("", None),
    ],
)
def test_get_current_theme_variants(
    content: str,
    expected: str | None,
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    isolate_environment.zshrc.write_text(content, encoding="utf-8")
    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    assert engine.get_current_theme() == expected


def test_apply_theme_updates_only_first_active_line_and_preserves_comments(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    original = (
        '# ZSH_THEME="commented"\n'
        'ZSH_THEME_RANDOM_CANDIDATES=("a" "b")\n'
        "ZSH_THEME='alpha'\n"
        'source "$ZSH/oh-my-zsh.sh"\n'
    )
    isolate_environment.zshrc.write_text(original, encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)
    msg = engine.apply_theme("robbyrussell")

    assert "robbyrussell" in msg
    updated = isolate_environment.zshrc.read_text(encoding="utf-8")
    assert '# ZSH_THEME="commented"' in updated
    assert 'ZSH_THEME_RANDOM_CANDIDATES=("a" "b")' in updated
    assert 'ZSH_THEME="robbyrussell"' in updated
    assert "ZSH_THEME='alpha'" not in updated

    backups = list(isolate_environment.zdotdir.glob(".zshrc.backup_*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == original


def test_apply_theme_inserts_before_source_omz_when_absent_or_commented(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    isolate_environment.zshrc.write_text(
        '# ZSH_THEME="old"\nsource "$ZSH/oh-my-zsh.sh"\n',
        encoding="utf-8",
    )
    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)
    engine.apply_theme("robbyrussell")

    updated = isolate_environment.zshrc.read_text(encoding="utf-8")
    assert updated.index('ZSH_THEME="robbyrussell"') < updated.index("oh-my-zsh.sh")


def test_apply_theme_nested_and_special_chars(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    zsh_bin = shutil.which("zsh")
    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    for theme_name in ("powerlevel10k/powerlevel10k", "wezm+"):
        engine.apply_theme(theme_name)
        assert engine.get_current_theme() == theme_name
        if zsh_bin is not None:
            proc = subprocess.run(
                [zsh_bin, "-n", str(isolate_environment.zshrc)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stderr


def test_apply_theme_zsh_syntax_validation_and_rollback(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    broken = 'ZSH_THEME="alpha"\nif [[ broken\nsource "$ZSH/oh-my-zsh.sh"\n'
    isolate_environment.zshrc.write_text(broken, encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    with pytest.raises(ValueError, match="rolled back"):
        engine.apply_theme("robbyrussell")

    assert isolate_environment.zshrc.read_text(encoding="utf-8") == broken


def test_preview_diff_and_dry_run_make_no_changes(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    original_bytes = isolate_environment.zshrc.read_bytes()
    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    diff = engine.preview_diff("robbyrussell")
    assert '-ZSH_THEME="alpha"' in diff
    assert '+ZSH_THEME="robbyrussell"' in diff

    dry_msg = engine.apply_theme("robbyrussell", dry_run=True)
    assert '+ZSH_THEME="robbyrussell"' in dry_msg
    assert isolate_environment.zshrc.read_bytes() == original_bytes
    assert list(isolate_environment.zdotdir.glob(".zshrc.backup_*")) == []


def test_restore_latest_backup(isolate_environment: SimpleNamespace) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    with pytest.raises(FileNotFoundError):
        engine.restore_latest_backup()

    b1 = isolate_environment.zdotdir / ".zshrc.backup_20260101_000001"
    b2 = isolate_environment.zdotdir / ".zshrc.backup_20260101_000002"
    b1.write_text('ZSH_THEME="old1"\n', encoding="utf-8")
    b2.write_text('ZSH_THEME="old2"\n', encoding="utf-8")

    msg = engine.restore_latest_backup()
    assert "old2" in isolate_environment.zshrc.read_text(encoding="utf-8")
    assert engine.get_current_theme() == "old2"
    assert b2.name in msg


def test_apply_remote_cached_theme_copies_to_custom(
    isolate_environment: SimpleNamespace,
) -> None:
    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    cache_dir = isolate_environment.xdg_cache / "themes"
    cache_dir.mkdir(parents=True, exist_ok=True)
    remote_content = 'PROMPT="REMOTE_ONLY %~ %# "\n'
    (cache_dir / "remote_only.zsh-theme").write_text(remote_content, encoding="utf-8")

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=cache_dir,
    )
    engine = ApplyEngine(discovery)
    engine.apply_theme("remote_only")

    installed = isolate_environment.custom / "themes" / "remote_only.zsh-theme"
    assert installed.is_file()
    assert installed.read_text(encoding="utf-8") == remote_content
    assert engine.get_current_theme() == "remote_only"


def test_apply_errors_on_missing_zshrc_or_missing_theme(
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import requests

    from src.apply.engine import ApplyEngine
    from src.themes.discovery import ThemeDiscovery

    def _offline_get(*_args: object, **_kwargs: object) -> object:
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", _offline_get)

    discovery = ThemeDiscovery(
        omz_path=isolate_environment.omz,
        custom_path=isolate_environment.custom,
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    engine = ApplyEngine(discovery)

    original = isolate_environment.zshrc.read_text(encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        engine.apply_theme("no_such_theme")
    assert isolate_environment.zshrc.read_text(encoding="utf-8") == original
    assert list(isolate_environment.zdotdir.glob(".zshrc.backup_*")) == []

    isolate_environment.zshrc.unlink()
    with pytest.raises(FileNotFoundError):
        engine.apply_theme("robbyrussell")
