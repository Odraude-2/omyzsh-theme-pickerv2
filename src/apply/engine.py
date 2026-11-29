"""Safe theme application, diff preview, syntax verification, and rollback."""

from __future__ import annotations

import difflib
import errno
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from ..themes.discovery import ThemeDiscovery

logger = logging.getLogger(__name__)

_THEME_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*\Z")
_ZSH_THEME_LINE_RE = re.compile(
    r'^([ \t]*(?:export[ \t]+)?ZSH_THEME=)(?:"([^"]*)"|\'([^\']*)\'|([^#\s"\']*))([ \t]*(?:#.*)?)$'
)
_OMZ_SOURCE_LINE_RE = re.compile(r"^[ \t]*(?:source|\.)[ \t]+.*oh-my-zsh\.sh\b")
_BACKUP_SUFFIX_RE = re.compile(r"\.backup_(\d{8}_\d{6})(?:_(\d+))?$")


class ApplyEngine:
    """Safely updates the user's .zshrc theme with backups, diffing, and rollback."""

    def __init__(
        self,
        discovery_engine: ThemeDiscovery,
        zshrc_path: Path | str | None = None,
        custom_path: Path | str | None = None,
    ) -> None:
        self.discovery = discovery_engine
        self._explicit_zshrc_path = (
            Path(zshrc_path).expanduser()
            if zshrc_path is not None and str(zshrc_path) != ""
            else None
        )
        self._explicit_custom_path = (
            Path(custom_path).expanduser()
            if custom_path is not None and str(custom_path) != ""
            else None
        )

    @property
    def zshrc_path(self) -> Path:
        """Resolved target .zshrc path."""
        return self.resolve_zshrc_path()

    def _raw_zshrc_path(self) -> Path:
        if self._explicit_zshrc_path is not None:
            return self._explicit_zshrc_path
        zdotdir = os.environ.get("ZDOTDIR", "")
        base = Path(zdotdir).expanduser() if zdotdir else Path.home()
        return base / ".zshrc"

    def resolve_zshrc_path(self) -> Path:
        """Resolve ${ZDOTDIR:-$HOME}/.zshrc and follow symlinks."""
        try:
            return self._raw_zshrc_path().resolve()
        except RuntimeError as exc:
            raise OSError(errno.ELOOP, str(exc)) from exc

    def _require_existing_zshrc(self) -> Path:
        raw = self._raw_zshrc_path()
        target = self.resolve_zshrc_path()
        if raw.is_symlink() and not target.exists():
            raise FileNotFoundError(f"Broken .zshrc symlink: {raw} -> {target}")
        if not target.exists():
            raise FileNotFoundError(f".zshrc not found: {target}")
        if target.is_dir():
            raise IsADirectoryError(f".zshrc path is a directory: {target}")
        return target

    def _resolve_custom_path(self) -> Path:
        if self._explicit_custom_path is not None:
            return self._explicit_custom_path
        disc_custom = getattr(self.discovery, "custom_path", None)
        if disc_custom is not None and str(disc_custom) != "":
            return Path(disc_custom).expanduser()
        env_custom = os.environ.get("ZSH_CUSTOM")
        if env_custom:
            return Path(env_custom).expanduser()
        env_zsh = os.environ.get("ZSH")
        omz_root = Path(env_zsh).expanduser() if env_zsh else Path.home() / ".oh-my-zsh"
        return omz_root / "custom"

    def _validate_theme(self, theme_name: str) -> Path:
        if (
            not isinstance(theme_name, str)
            or not theme_name
            or theme_name != theme_name.strip()
        ):
            raise ValueError(f"Invalid theme name: {theme_name!r}")
        if "\x00" in theme_name or not _THEME_NAME_RE.match(theme_name):
            raise ValueError(f"Invalid theme name: {theme_name!r}")
        parts = theme_name.split("/")
        if any(part in ("", ".", "..") for part in parts):
            raise ValueError(f"Invalid theme name: {theme_name!r}")

        theme_path = self.discovery.get_theme_path(theme_name)
        if theme_path is None or not Path(theme_path).is_file():
            raise FileNotFoundError(f"Theme '{theme_name}' not found")
        return Path(theme_path)

    @staticmethod
    def _build_updated_zshrc(content: str, theme_name: str) -> str:
        lines = content.splitlines(keepends=True)

        for idx, line in enumerate(lines):
            body = line.rstrip("\r\n")
            eol = line[len(body) :]
            match = _ZSH_THEME_LINE_RE.match(body)
            if match:
                lines[idx] = f'{match.group(1)}"{theme_name}"{match.group(5)}{eol}'
                return "".join(lines)

        for idx, line in enumerate(lines):
            body = line.rstrip("\r\n")
            eol = line[len(body) :]
            if _OMZ_SOURCE_LINE_RE.match(body):
                indent = body[: len(body) - len(body.lstrip(" \t"))]
                insert_eol = eol or "\n"
                lines.insert(idx, f'{indent}ZSH_THEME="{theme_name}"{insert_eol}')
                return "".join(lines)

        if content and not content.endswith(("\n", "\r")):
            content += "\n"
        return f'{content}ZSH_THEME="{theme_name}"\n'

    def get_current_theme(self) -> str | None:
        """Return the first active uncommented ZSH_THEME value in .zshrc, if any."""
        try:
            target = self.resolve_zshrc_path()
            if not target.is_file():
                return None
            content = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            logger.warning("Unable to read .zshrc for current theme: %s", exc)
            return None
        for line in content.splitlines():
            match = _ZSH_THEME_LINE_RE.match(line)
            if match:
                if match.group(2) is not None:
                    value = match.group(2)
                elif match.group(3) is not None:
                    value = match.group(3)
                else:
                    value = match.group(4) or ""
                return value if value else None
        return None

    def _install_custom_theme(self, theme_name: str, source_path: Path) -> Path:
        custom_themes_dir = self._resolve_custom_path() / "themes"
        dest_path = custom_themes_dir / f"{theme_name}.zsh-theme"
        base_abs = os.path.abspath(os.fspath(custom_themes_dir))
        dest_abs = os.path.abspath(os.fspath(dest_path))
        if os.path.commonpath([base_abs, dest_abs]) != base_abs:
            raise ValueError(
                f"Theme destination escapes custom themes dir: {theme_name!r}"
            )

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if source_path.resolve() != dest_path.resolve():
            dest_path.unlink(missing_ok=True)
            shutil.copy2(source_path, dest_path)
            os.chmod(dest_path, 0o644)
        logger.info("Installed custom theme to %s", dest_path)
        return dest_path

    @staticmethod
    def _create_backup(target: Path) -> Path:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = target.with_name(f"{target.name}.backup_{timestamp}")
        counter = 1
        while backup_path.exists():
            backup_path = target.with_name(
                f"{target.name}.backup_{timestamp}_{counter}"
            )
            counter += 1
        shutil.copy2(target, backup_path)
        return backup_path

    @staticmethod
    def _atomic_write(
        target: Path, content: str, mode_source: Path | None = None
    ) -> None:
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{target.name}.tmp.", dir=target.parent
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            perm_src = mode_source if mode_source is not None else target
            if perm_src.exists():
                shutil.copymode(perm_src, tmp_path)
            os.replace(tmp_path, target)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _validate_zsh_syntax(path: Path) -> None:
        zsh_bin = shutil.which("zsh")
        if zsh_bin is None:
            logger.warning("zsh binary not found; skipping syntax check")
            return
        proc = subprocess.run(
            [zsh_bin, "-n", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise ValueError(f"Zsh syntax error in {path}: {proc.stderr.strip()}")

    def preview_diff(self, theme_name: str) -> str:
        """Return a unified diff of the proposed .zshrc changes without writing."""
        self._validate_theme(theme_name)
        target = self._require_existing_zshrc()
        original = target.read_text(encoding="utf-8", errors="replace")
        updated = self._build_updated_zshrc(original, theme_name)

        diff = "".join(
            difflib.unified_diff(
                original.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=str(target),
                tofile=f"{target} (proposed)",
            )
        )
        if self.discovery.is_cached(theme_name):
            dest = self._resolve_custom_path() / "themes" / f"{theme_name}.zsh-theme"
            note = (
                f"# Note: cached theme '{theme_name}' would be installed "
                f"to {dest}\n"
            )
            diff = f"{diff}{note}" if diff else note
        return diff

    def apply_theme(self, theme_name: str, dry_run: bool = False) -> str:
        """Apply a validated theme atomically with backup and zsh -n rollback."""
        theme_path = self._validate_theme(theme_name)
        target = self._require_existing_zshrc()

        if dry_run:
            diff = self.preview_diff(theme_name)
            if diff:
                return diff
            return (
                f"No changes needed: '{theme_name}' is already active " f"in {target}."
            )

        original = target.read_text(encoding="utf-8", errors="replace")
        updated = self._build_updated_zshrc(original, theme_name)
        if self.discovery.is_cached(theme_name):
            self._install_custom_theme(theme_name, theme_path)

        backup_path = self._create_backup(target)
        logger.info("Backed up .zshrc to %s", backup_path)

        self._atomic_write(target, updated, mode_source=backup_path)
        try:
            self._validate_zsh_syntax(target)
        except Exception as exc:
            self._atomic_write(
                target,
                backup_path.read_text(encoding="utf-8", errors="replace"),
                mode_source=backup_path,
            )
            raise ValueError(f"{exc} (rolled back to {backup_path})") from exc

        return (
            f"Theme '{theme_name}' applied successfully to {target} "
            f"(backup: {backup_path})"
        )

    def restore_latest_backup(self, dry_run: bool = False) -> str:
        """Restore the newest valid .zshrc backup atomically."""
        target = self.resolve_zshrc_path()
        backups = [
            p for p in target.parent.glob(f"{target.name}.backup_*") if p.is_file()
        ]
        if not backups:
            raise FileNotFoundError(f"No backups found for {target}")

        def _backup_sort_key(path: Path) -> tuple[int, str, int, int]:
            match = _BACKUP_SUFFIX_RE.search(path.name)
            if match:
                return (
                    1,
                    match.group(1),
                    int(match.group(2) or 0),
                    path.stat().st_mtime_ns,
                )
            return (0, "", 0, path.stat().st_mtime_ns)

        latest = max(backups, key=_backup_sort_key)
        self._validate_zsh_syntax(latest)
        if dry_run:
            return f"Dry-run: would restore {target} from {latest}"
        self._atomic_write(
            target,
            latest.read_text(encoding="utf-8", errors="replace"),
            mode_source=latest,
        )
        return f"Restored {target} from {latest}"
