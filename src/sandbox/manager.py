"""Isolated temporary sandbox manager for safe Oh My Zsh theme previewing."""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Self

logger = logging.getLogger(__name__)

_OMZ_READONLY_ASSETS = (
    "lib",
    "themes",
    "functions",
    "completions",
    "tools",
    "oh-my-zsh.sh",
)


class SandboxManager:
    """Manages an isolated temporary sandbox environment for Zsh theme previews."""

    def __init__(
        self,
        base_path: Path | str | None = None,
        omz_path: Path | str | None = None,
    ) -> None:
        self._explicit_base = base_path is not None and str(base_path) != ""
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = (
            None
            if self._explicit_base
            else tempfile.TemporaryDirectory(prefix="omz-picker-")
        )
        self.base_path: Path = (
            Path(base_path).expanduser()
            if self._explicit_base
            else Path(self._temp_dir.name)
        )

        if omz_path is not None and str(omz_path) != "":
            self.source_omz_path = Path(omz_path).expanduser()
        else:
            env_zsh = os.environ.get("ZSH")
            self.source_omz_path = (
                Path(env_zsh).expanduser() if env_zsh else Path.home() / ".oh-my-zsh"
            )

        self._init_paths()

    def _init_paths(self) -> None:
        self.omz_path: Path = self.base_path / "oh-my-zsh"
        self.custom_dir: Path = self.base_path / "custom"
        self.custom_themes_path: Path = self.custom_dir / "themes"
        self.cache_dir: Path = self.base_path / "cache"
        self.zshrc_path: Path = self.base_path / ".zshrc"
        self.repo_dir: Path = self.base_path / "repo"

    def __enter__(self) -> Self:
        self.setup()
        return self

    def __exit__(self, *args: object) -> None:
        self.cleanup()

    @staticmethod
    def _is_safe_rel_theme_name(theme_name: str) -> bool:
        if not isinstance(theme_name, str) or not theme_name:
            return False
        if "\x00" in theme_name or "\\" in theme_name:
            return False
        if theme_name.startswith(("/", "~")):
            return False
        parts = theme_name.split("/")
        return not any(part in ("", ".", "..") for part in parts)

    def _ensure_sample_repo(self) -> None:
        if (self.repo_dir / ".git").exists():
            return

        self.repo_dir.mkdir(parents=True, exist_ok=True)
        readme = self.repo_dir / "README.md"
        readme.write_text("sample\n", encoding="utf-8")

        git_bin = shutil.which("git")
        if git_bin is None:
            logger.warning("git not found; sample repository not initialized.")
            return

        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.base_path),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "OMZ Picker",
            "GIT_AUTHOR_EMAIL": "picker@example.com",
            "GIT_COMMITTER_NAME": "OMZ Picker",
            "GIT_COMMITTER_EMAIL": "picker@example.com",
        }
        commands = [
            [git_bin, "init"],
            [git_bin, "symbolic-ref", "HEAD", "refs/heads/main"],
            [git_bin, "config", "user.name", "OMZ Picker"],
            [git_bin, "config", "user.email", "picker@example.com"],
            [git_bin, "add", "README.md"],
            [git_bin, "commit", "--no-gpg-sign", "-m", "Initial commit"],
        ]
        for cmd in commands:
            proc = subprocess.run(
                cmd,
                cwd=self.repo_dir,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                logger.warning(
                    "Git command %s failed in sandbox: %s",
                    cmd,
                    proc.stderr.strip(),
                )
                break

    def setup(self) -> None:
        """Create the sandbox directory structure and link read-only OMZ assets."""
        if not self._explicit_base and self._temp_dir is None:
            self._temp_dir = tempfile.TemporaryDirectory(prefix="omz-picker-")
            self.base_path = Path(self._temp_dir.name)
            self._init_paths()

        self.base_path.mkdir(parents=True, exist_ok=True)
        self.omz_path.mkdir(parents=True, exist_ok=True)
        (self.custom_dir / "themes").mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # Prevent OMZ check_for_upgrade.sh from moving user's ~/.zsh-update.
        (self.cache_dir / ".zsh-update").touch(exist_ok=True)

        if self.source_omz_path.is_dir():
            for entry in _OMZ_READONLY_ASSETS:
                src = self.source_omz_path / entry
                dst = self.omz_path / entry
                if src.exists() and not dst.exists() and not dst.is_symlink():
                    os.symlink(src, dst)
        else:
            logger.warning(
                "Source .oh-my-zsh not found at %s; continuing without OMZ assets.",
                self.source_omz_path,
            )

        self._ensure_sample_repo()

    def set_git_dirty(self, dirty: bool) -> None:
        """Toggle dirty working-tree state in the ephemeral sandbox git repo."""
        self._ensure_sample_repo()
        readme = self.repo_dir / "README.md"
        readme.write_text(
            "sample\ndirty\n" if dirty else "sample\n",
            encoding="utf-8",
        )

    def create_zshrc(
        self,
        theme_name: str,
        theme_path: Path | None = None,
        dirty_git: bool = True,
    ) -> Path:
        """Generate an isolated sandbox .zshrc loading the specified theme safely."""
        if (
            not isinstance(theme_name, str)
            or not theme_name
            or not theme_name.strip()
            or "\x00" in theme_name
            or "\n" in theme_name
            or "\r" in theme_name
        ):
            raise ValueError(f"Invalid theme name: {theme_name!r}")

        custom_themes_dir = self.custom_dir / "themes"
        self.omz_path.mkdir(parents=True, exist_ok=True)
        custom_themes_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / ".zsh-update").touch(exist_ok=True)

        if theme_path is not None:
            if not self._is_safe_rel_theme_name(theme_name):
                raise ValueError(f"Unsafe theme name: {theme_name!r}")
            src_theme = Path(theme_path)
            if src_theme.is_file():
                dest = custom_themes_dir / f"{theme_name}.zsh-theme"
                base_abs = os.path.abspath(os.fspath(custom_themes_dir))
                dest_abs = os.path.abspath(os.fspath(dest))
                if os.path.commonpath([base_abs, dest_abs]) != base_abs:
                    raise ValueError(
                        f"Theme path escapes sandbox custom dir: {theme_name!r}"
                    )
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.resolve() != src_theme.resolve():
                    dest.unlink(missing_ok=True)
                    shutil.copy2(src_theme, dest)
                    os.chmod(dest, 0o644)

        self.set_git_dirty(dirty_git)

        content = "\n".join(
            [
                "# Sandbox .zshrc (auto-generated)",
                "skip_global_compinit=1",
                'export ZSH_DISABLE_COMPFIX="true"',
                'export DISABLE_AUTO_TITLE="true"',
                'export DISABLE_AUTO_UPDATE="true"',
                f"export ZSH={shlex.quote(str(self.omz_path))}",
                f"export ZSH_CUSTOM={shlex.quote(str(self.custom_dir))}",
                f"export ZSH_CACHE_DIR={shlex.quote(str(self.cache_dir))}",
                (
                    "export ZSH_COMPDUMP="
                    f"{shlex.quote(str(self.cache_dir / '.zcompdump'))}"
                ),
                f"export ZSH_THEME={shlex.quote(theme_name)}",
                "",
                "zstyle ':omz:update' mode disabled",
                "zstyle ':omz:alpha:lib:git' async-prompt no",
                "",
                'if [[ -f "$ZSH/oh-my-zsh.sh" ]]; then',
                '  source "$ZSH/oh-my-zsh.sh"',
                "fi",
                "",
                "unsetopt PROMPT_SP",
                "",
            ]
        )
        self.zshrc_path.write_text(content, encoding="utf-8")
        return self.zshrc_path

    def cleanup(self) -> None:
        """Remove the sandbox directory idempotently."""
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None
        elif self.base_path.exists():
            shutil.rmtree(self.base_path, ignore_errors=True)
