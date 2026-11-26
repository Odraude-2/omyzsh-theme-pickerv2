"""Theme discovery, caching, path validation, and static metadata inspection."""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

_THEME_SUFFIX = ".zsh-theme"
_THEME_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*$")
_GIT_META_RE = re.compile(
    r"git_prompt_info|git_prompt_status|_omz_git_|parse_git_dirty|"
    r"vcs_info|git_current_branch|git_repo_name|ZSH_THEME_GIT_PROMPT_|"
    r"\$\(\s*git\b"
)
_RPROMPT_META_RE = re.compile(r"\b(?:RPROMPT|RPS1)\s*\+?=")
_MULTILINE_META_RE = re.compile(
    r"(?:^|[;\s])(?:PROMPT|PS1)\s*\+?=\s*(?:"
    r"[^\n]*\$'[^']*\\n"
    r'|"[^"\n]*\n[^"]*"'
    r"|'[^'\n]*\n[^']*'"
    r")",
    re.MULTILINE,
)
_PUA_ESCAPE_RE = re.compile(
    r"\\u[eEfF][0-9a-fA-F]{3}|\\U000[fF][0-9a-fA-F]{4}|\\U0010[0-9a-fA-F]{4}"
)
_PRECMD_META_RE = re.compile(
    r"\bprecmd\s*\(\)|function\s+precmd\b|"
    r"add-zsh-hook\s+(?:-d\s+)?precmd\b|precmd_functions\+?="
)


def _contains_pua_glyph(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if (
            0xE000 <= code <= 0xF8FF
            or 0xF0000 <= code <= 0xFFFFD
            or 0x100000 <= code <= 0x10FFFD
        ):
            return True
    return bool(_PUA_ESCAPE_RE.search(text))


class ThemeDiscovery:
    """Discovers available Oh My Zsh themes across local, custom, and remote sources."""

    OHMYZSH_REPO_API = "https://api.github.com/repos/ohmyzsh/ohmyzsh/contents/themes"
    RAW_THEME_URL = (
        "https://raw.githubusercontent.com/ohmyzsh/ohmyzsh/master/themes/"
        "{theme}.zsh-theme"
    )

    def __init__(
        self,
        omz_path: Path | str | None = None,
        custom_path: Path | str | None = None,
        cache_dir: Path | str | None = None,
        remote_ttl_seconds: int = 86400,
    ) -> None:
        if omz_path is not None and str(omz_path) != "":
            self.omz_path = Path(omz_path).expanduser()
        else:
            env_zsh = os.environ.get("ZSH")
            self.omz_path = (
                Path(env_zsh).expanduser() if env_zsh else Path.home() / ".oh-my-zsh"
            )

        if custom_path is not None and str(custom_path) != "":
            self.custom_path = Path(custom_path).expanduser()
        else:
            env_custom = os.environ.get("ZSH_CUSTOM")
            self.custom_path = (
                Path(env_custom).expanduser()
                if env_custom
                else self.omz_path / "custom"
            )

        if cache_dir is not None and str(cache_dir) != "":
            self.cache_dir = Path(cache_dir).expanduser()
        else:
            env_xdg = os.environ.get("XDG_CACHE_HOME")
            xdg_cache = (
                Path(env_xdg).expanduser() if env_xdg else Path.home() / ".cache"
            )
            self.cache_dir = xdg_cache / "omz-theme-picker" / "themes"

        self.remote_ttl_seconds = remote_ttl_seconds
        self.themes: list[str] = []
        self._remote_themes: set[str] = set()

    @staticmethod
    def _is_valid_theme_name(theme_name: str) -> bool:
        if not isinstance(theme_name, str) or not theme_name:
            return False
        if theme_name != theme_name.strip():
            return False
        if "\x00" in theme_name or "\\" in theme_name:
            return False
        if theme_name.startswith(("/", "~")):
            return False
        parts = theme_name.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return False
        return bool(_THEME_NAME_RE.match(theme_name))

    @staticmethod
    def _is_within_base(base: Path, target: Path) -> bool:
        base_abs = os.path.abspath(os.fspath(base))
        target_abs = os.path.abspath(os.fspath(target))
        try:
            return os.path.commonpath([base_abs, target_abs]) == base_abs
        except ValueError:
            return False

    def scan_local_themes(self) -> list[str]:
        """Scan built-in and custom theme directories without network access."""
        local_themes: set[str] = set()

        std_themes_dir = self.omz_path / "themes"
        if std_themes_dir.is_dir():
            for entry in std_themes_dir.glob(f"*{_THEME_SUFFIX}"):
                if entry.is_file() and self._is_valid_theme_name(entry.stem):
                    local_themes.add(entry.stem)

        if self.custom_path.is_dir():
            for entry in self.custom_path.glob(f"*{_THEME_SUFFIX}"):
                if entry.is_file() and self._is_valid_theme_name(entry.stem):
                    local_themes.add(entry.stem)

        custom_themes_dir = self.custom_path / "themes"
        if custom_themes_dir.is_dir():
            seen_dirs: set[tuple[int, int]] = set()
            for dirpath, dirnames, filenames in os.walk(
                custom_themes_dir, followlinks=True
            ):
                try:
                    stat_res = os.stat(dirpath)
                except OSError:
                    dirnames[:] = []
                    continue
                dir_key = (stat_res.st_dev, stat_res.st_ino)
                if dir_key in seen_dirs:
                    dirnames[:] = []
                    continue
                seen_dirs.add(dir_key)
                dirnames[:] = [d for d in dirnames if d != ".git"]

                for fname in filenames:
                    if not fname.endswith(_THEME_SUFFIX):
                        continue
                    full_path = Path(dirpath, fname)
                    if not full_path.is_file():
                        continue
                    rel = full_path.relative_to(custom_themes_dir).as_posix()
                    theme_name = rel[: -len(_THEME_SUFFIX)]
                    if self._is_valid_theme_name(theme_name):
                        local_themes.add(theme_name)

        self.themes = sorted(local_themes)
        return self.themes

    def _read_remote_cache_file(self, list_cache: Path) -> set[str] | None:
        try:
            content = list_cache.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning("Failed to read remote theme cache %s: %s", list_cache, exc)
            return None

        themes: set[str] = set()
        for raw_line in content.splitlines():
            name = raw_line.strip()
            if self._is_valid_theme_name(name) and "/" not in name:
                themes.add(name)
        return themes

    def fetch_remote_themes(self, force: bool = False) -> list[str]:
        """Fetch remote Oh My Zsh theme names with TTL caching and offline fallback."""
        list_cache = self.cache_dir / "remote_list.txt"

        if not force and self.remote_ttl_seconds > 0 and list_cache.is_file():
            try:
                age = time.time() - list_cache.stat().st_mtime
            except OSError:
                age = self.remote_ttl_seconds
            if age < self.remote_ttl_seconds:
                cached = self._read_remote_cache_file(list_cache)
                if cached is not None:
                    self._remote_themes = cached
                    return sorted(cached)

        try:
            resp = requests.get(self.OHMYZSH_REPO_API, timeout=5)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                raise TypeError("Unexpected GitHub API payload for themes")

            themes: set[str] = set()
            for item in data:
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if isinstance(name, str) and name.endswith(_THEME_SUFFIX):
                    stem = name[: -len(_THEME_SUFFIX)]
                    if self._is_valid_theme_name(stem) and "/" not in stem:
                        themes.add(stem)

            sorted_themes = sorted(themes)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            list_cache.write_text(
                "\n".join(sorted_themes) + ("\n" if sorted_themes else ""),
                encoding="utf-8",
            )
            self._remote_themes = themes
            return sorted_themes
        except (requests.RequestException, TypeError, ValueError, OSError) as exc:
            logger.warning("Failed to fetch remote themes: %s", exc)
            if list_cache.is_file():
                stale = self._read_remote_cache_file(list_cache)
                if stale is not None:
                    self._remote_themes = stale
                    return sorted(stale)
            return []

    def scan_themes(self, include_remote: bool = True) -> list[str]:
        """Scan local themes and optionally merge remote themes."""
        all_themes = set(self.scan_local_themes())
        if include_remote:
            all_themes.update(self.fetch_remote_themes(force=False))
        self.themes = sorted(all_themes)
        return self.themes

    def _find_local_path(self, theme_name: str) -> tuple[Path, str] | None:
        custom_direct = self.custom_path / f"{theme_name}{_THEME_SUFFIX}"
        if (
            self._is_within_base(self.custom_path, custom_direct)
            and custom_direct.is_file()
        ):
            return custom_direct, "custom"

        custom_themes_dir = self.custom_path / "themes"
        custom_nested = custom_themes_dir / f"{theme_name}{_THEME_SUFFIX}"
        if (
            self._is_within_base(custom_themes_dir, custom_nested)
            and custom_nested.is_file()
        ):
            return custom_nested, "custom"

        std_themes_dir = self.omz_path / "themes"
        std_theme = std_themes_dir / f"{theme_name}{_THEME_SUFFIX}"
        if self._is_within_base(std_themes_dir, std_theme) and std_theme.is_file():
            return std_theme, "builtin"

        return None

    def is_cached(self, theme_name: str) -> bool:
        """Return True if a theme file is already cached locally."""
        if not self._is_valid_theme_name(theme_name) or "/" in theme_name:
            return False
        cached_path = self.cache_dir / f"{theme_name}{_THEME_SUFFIX}"
        if not self._is_within_base(self.cache_dir, cached_path):
            return False
        return cached_path.is_file()

    def get_theme_source(self, theme_name: str) -> str:
        """Return 'custom', 'builtin', 'remote', or 'missing' without network I/O."""
        if not self._is_valid_theme_name(theme_name):
            return "missing"

        local = self._find_local_path(theme_name)
        if local is not None:
            return local[1]

        if self.is_cached(theme_name):
            return "remote"

        if "/" not in theme_name:
            if theme_name in self._remote_themes:
                return "remote"
            list_cache = self.cache_dir / "remote_list.txt"
            if list_cache.is_file():
                cached_themes = self._read_remote_cache_file(list_cache)
                if cached_themes is not None:
                    self._remote_themes = cached_themes
                    if theme_name in self._remote_themes:
                        return "remote"

        return "missing"

    def get_theme_path(self, theme_name: str) -> Path | None:
        """Resolve local or cached theme path, downloading remote themes if needed."""
        if not self._is_valid_theme_name(theme_name):
            return None

        local = self._find_local_path(theme_name)
        if local is not None:
            return local[0]

        if "/" in theme_name:
            return None

        cached_path = self.cache_dir / f"{theme_name}{_THEME_SUFFIX}"
        if not self._is_within_base(self.cache_dir, cached_path):
            return None
        if cached_path.is_file():
            return cached_path

        return self._download_theme(theme_name, cached_path)

    def _download_theme(self, theme_name: str, dest_path: Path) -> Path | None:
        url = self.RAW_THEME_URL.format(theme=theme_name)
        try:
            resp = requests.get(url, timeout=5)
            resp.raise_for_status()
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            if not dest_path.resolve().is_relative_to(self.cache_dir.resolve()):
                return None
            dest_path.write_text(resp.text, encoding="utf-8")
            return dest_path
        except (requests.RequestException, OSError) as exc:
            logger.error("Error downloading theme %s: %s", theme_name, exc)
            return None

    def get_theme_metadata(self, theme_name: str) -> dict[str, bool]:
        """Extract static metadata from local or cached theme file without network."""
        metadata = {
            "uses_git": False,
            "uses_rprompt": False,
            "is_multiline": False,
            "uses_nerd_font": False,
            "has_precmd": False,
        }
        if not self._is_valid_theme_name(theme_name):
            return metadata

        local = self._find_local_path(theme_name)
        if local is not None:
            path: Path | None = local[0]
        elif self.is_cached(theme_name):
            path = self.cache_dir / f"{theme_name}{_THEME_SUFFIX}"
        else:
            path = None

        if path is None or not path.is_file():
            return metadata

        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return metadata

        metadata["uses_git"] = bool(_GIT_META_RE.search(text))
        metadata["uses_rprompt"] = bool(_RPROMPT_META_RE.search(text))
        metadata["is_multiline"] = bool(_MULTILINE_META_RE.search(text))
        metadata["uses_nerd_font"] = _contains_pua_glyph(text)
        metadata["has_precmd"] = bool(_PRECMD_META_RE.search(text))
        return metadata
