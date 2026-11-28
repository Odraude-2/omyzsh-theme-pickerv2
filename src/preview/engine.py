"""Fast isolated Zsh prompt preview engine with bounded LRU caching."""

from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from rich.text import Text

from .fonts import contains_nerd_font_glyphs, theme_uses_nerd_fonts

if TYPE_CHECKING:
    from ..sandbox.manager import SandboxManager
    from ..themes.discovery import ThemeDiscovery

logger = logging.getLogger(__name__)

_PROMPT_START = "<<<OMZ_PROMPT_START>>>"
_RPROMPT_START = "<<<OMZ_RPROMPT_START>>>"
_PREVIEW_END = "<<<OMZ_PREVIEW_END>>>"

_VALID_COLOR_MODES = frozenset({"auto", "truecolor", "256", "8", "mono"})

_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_NON_SGR_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-ln-z~]")
_CHARSET_SHIFT_RE = re.compile(r"\x1b\([A-Z0-9]")
_THEME_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*\Z")

_ZSH_RENDER_SCRIPT = r"""
emulate -L zsh
setopt prompt_subst
unsetopt prompt_sp

autoload -Uz colors && colors
zmodload zsh/terminfo 2>/dev/null || true
zmodload zsh/langinfo 2>/dev/null || true

export DISABLE_AUTO_TITLE="true"
export DISABLE_AUTO_UPDATE="true"
export DISABLE_LS_COLORS="true"
export GIT_OPTIONAL_LOCKS="0"

zstyle ':omz:update' mode disabled
zstyle ':omz:alpha:lib:git' async-prompt no

if [[ -n "$ZSH" && -d "$ZSH/lib" ]]; then
  for _omz_lib in theme-and-appearance.zsh git.zsh spectrum.zsh prompt_info_functions.zsh nvm.zsh bzr.zsh vcs_info.zsh; do
    [[ -r "$ZSH/lib/$_omz_lib" ]] && source "$ZSH/lib/$_omz_lib"
  done
fi

for _stub_fn in \
  git_prompt_info git_prompt_status git_prompt_short_sha parse_git_dirty \
  git_current_branch nvm_prompt_info bzr_prompt_info ruby_prompt_info \
  rvm_prompt_info rbenv_prompt_info chruby_prompt_info hg_prompt_info \
  pyenv_prompt_info svn_prompt_info vi_mode_prompt_info virtualenv_prompt_info \
  jenv_prompt_info azure_prompt_info tf_prompt_info conda_prompt_info \
  go_prompt_info battery_pct_prompt battery_time_remaining work_in_progress \
  kube_ps1
do
  if (( ! $+functions[$_stub_fn] )); then
    eval "function $_stub_fn { return 1 }"
  fi
done

PROMPT=""
RPROMPT=""
PS1=""
RPS1=""

source "$1"
_src_rc=$?
if (( _src_rc != 0 )); then
  exit "$_src_rc"
fi

if (( ! $+functions[vcs_info] )); then
  autoload -Uz vcs_info 2>/dev/null || function vcs_info { return 0 }
fi

[[ -n "$2" ]] && cd "$2"

_preview_exit=${3:-0}
_set_rc() { return $1; }

for _fn in "${precmd_functions[@]}"; do
  if (( $+functions[$_fn] )); then
    _set_rc "$_preview_exit"
    "$_fn" >/dev/null 2>&1 || true
  fi
done

if (( $+functions[precmd] )); then
  _set_rc "$_preview_exit"
  precmd >/dev/null 2>&1 || true
fi

_set_rc "$_preview_exit"
_p_out=$(print -P -- "${PROMPT:-$PS1}")
_set_rc "$_preview_exit"
_rp_out=$(print -P -- "${RPROMPT:-$RPS1}")

print -rn -- "<<<OMZ_PROMPT_START>>>${_p_out}<<<OMZ_RPROMPT_START>>>${_rp_out}<<<OMZ_PREVIEW_END>>>"
""".strip()


@dataclass
class PreviewResult:
    """Structured prompt preview output and execution metadata."""

    output: str
    prompt: str = ""
    rprompt: str = ""
    error: str | None = None
    uses_nerd_font: bool = False
    cached: bool = False
    elapsed_ms: float = 0.0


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


def _is_within_resolved(base: Path, target: Path) -> bool:
    try:
        base_resolved = base.resolve(strict=False)
        target_resolved = target.resolve(strict=False)
        return target_resolved.is_relative_to(base_resolved)
    except OSError:
        return False


def _resolve_color_mode(color_mode: str) -> str:
    mode = color_mode.lower() if isinstance(color_mode, str) else "auto"
    if mode not in _VALID_COLOR_MODES:
        mode = "auto"
    if mode == "auto" and os.environ.get("NO_COLOR"):
        return "mono"
    return mode


def _sanitize_ansi(text: str, *, mono: bool = False) -> str:
    cleaned = text.replace("\r", "")
    cleaned = _OSC_RE.sub("", cleaned)
    cleaned = _NON_SGR_CSI_RE.sub("", cleaned)
    cleaned = _CHARSET_SHIFT_RE.sub("", cleaned)
    cleaned = cleaned.replace("%{", "").replace("%}", "")
    if mono:
        return Text.from_ansi(cleaned).plain
    return cleaned


def _combine_prompt_rprompt(prompt: str, rprompt: str, width: int) -> str:
    if not rprompt:
        return prompt
    if not prompt:
        return rprompt

    lines = prompt.split("\n")
    rp_line = rprompt.split("\n")[0]
    if not rp_line:
        return prompt

    p_len = Text.from_ansi(lines[-1]).cell_len
    rp_len = Text.from_ansi(rp_line).cell_len

    if p_len + rp_len + 1 <= width:
        lines[-1] = f"{lines[-1]}{' ' * (width - p_len - rp_len)}{rp_line}"
        return "\n".join(lines)
    if rp_len < width:
        return f"{prompt}\n{' ' * (width - rp_len)}{rp_line}"
    return f"{prompt}\n{rp_line}"


def _extract_marked_prompts(stdout: str) -> tuple[str, str] | None:
    start_idx = stdout.find(_PROMPT_START)
    mid_idx = stdout.find(_RPROMPT_START, start_idx + len(_PROMPT_START))
    end_idx = stdout.find(_PREVIEW_END, mid_idx + len(_RPROMPT_START))
    if start_idx == -1 or mid_idx == -1 or end_idx == -1:
        return None
    prompt = stdout[start_idx + len(_PROMPT_START) : mid_idx]
    rprompt = stdout[mid_idx + len(_RPROMPT_START) : end_idx]
    return prompt, rprompt


class PreviewEngine:
    """Renders Zsh theme prompts rapidly in an isolated subprocess."""

    def __init__(
        self,
        sandbox_manager: SandboxManager,
        discovery: ThemeDiscovery | None = None,
        cache_size: int = 256,
        timeout: float = 2.0,
    ) -> None:
        self.sandbox = sandbox_manager
        self.discovery = discovery
        self.cache_size = max(0, int(cache_size))
        self.timeout = float(timeout)
        self._cache: OrderedDict[tuple[str, int, int, bool, str], PreviewResult] = (
            OrderedDict()
        )
        self._hits = 0
        self._misses = 0
        self._cache_generation = 0
        self._cache_lock = threading.Lock()
        self._repo_lock = threading.Lock()
        self._fallback_dir: tempfile.TemporaryDirectory[str] | None = None

    def close(self) -> None:
        """Clean up any lazily created fallback temporary directory."""
        fallback = getattr(self, "_fallback_dir", None)
        if fallback is not None:
            self._fallback_dir = None
            try:
                fallback.cleanup()
            except OSError:
                pass

    def __del__(self) -> None:
        self.close()

    def clear_cache(self) -> None:
        """Clear all cached preview results and reset cache counters."""
        with self._cache_lock:
            self._cache.clear()
            self._hits = 0
            self._misses = 0
            self._cache_generation += 1

    def cache_info(self) -> dict[str, int]:
        """Return bounded LRU cache statistics."""
        with self._cache_lock:
            return {
                "size": len(self._cache),
                "maxsize": self.cache_size,
                "hits": self._hits,
                "misses": self._misses,
            }

    def _resolve_theme_path(self, theme_name: str) -> Path | None:
        if not _is_valid_theme_name(theme_name):
            return None

        if self.discovery is not None and hasattr(self.discovery, "get_theme_path"):
            resolved = self.discovery.get_theme_path(theme_name)
            if resolved is not None:
                path = Path(resolved)
                if path.is_file():
                    discovery_bases: list[Path] = []
                    for attr in ("custom_path", "omz_path", "cache_dir"):
                        raw = getattr(self.discovery, attr, None)
                        if isinstance(raw, (str, os.PathLike)) and os.fspath(raw) != "":
                            base = Path(raw)
                            discovery_bases.append(base)
                            if attr in ("custom_path", "omz_path"):
                                discovery_bases.append(base / "themes")
                            if attr == "omz_path":
                                discovery_bases.append(base / "custom" / "themes")
                    if discovery_bases:
                        if any(
                            _is_within_resolved(base, path) for base in discovery_bases
                        ):
                            return path
                        return None
                    if not path.is_symlink() or _is_within_resolved(path.parent, path):
                        return path
                    return None

        candidate_dirs: list[Path] = []
        has_explicit_roots = False

        for attr in ("custom_dir", "custom_themes_path", "omz_path"):
            raw = getattr(self.sandbox, attr, None)
            if not isinstance(raw, (str, os.PathLike)) or os.fspath(raw) == "":
                continue
            has_explicit_roots = True
            p = Path(raw)
            if attr == "custom_themes_path":
                candidate_dirs.append(p)
            elif attr == "custom_dir":
                candidate_dirs.append(p / "themes")
            else:
                candidate_dirs.append(p / "custom" / "themes")
                candidate_dirs.append(p / "themes")

        if self.discovery is not None:
            raw_custom = getattr(self.discovery, "custom_path", None)
            if (
                isinstance(raw_custom, (str, os.PathLike))
                and os.fspath(raw_custom) != ""
            ):
                has_explicit_roots = True
                candidate_dirs.append(Path(raw_custom) / "themes")
                candidate_dirs.append(Path(raw_custom))
            raw_omz = getattr(self.discovery, "omz_path", None)
            if isinstance(raw_omz, (str, os.PathLike)) and os.fspath(raw_omz) != "":
                has_explicit_roots = True
                candidate_dirs.append(Path(raw_omz) / "themes")

        if not has_explicit_roots:
            env_custom = os.environ.get("ZSH_CUSTOM", "").strip()
            if env_custom:
                candidate_dirs.append(Path(env_custom) / "themes")
            env_zsh = os.environ.get("ZSH", "").strip()
            if env_zsh:
                candidate_dirs.append(Path(env_zsh) / "themes")

        for base_dir in candidate_dirs:
            direct = base_dir / f"{theme_name}.zsh-theme"
            if direct.is_file() and _is_within_resolved(base_dir, direct):
                return direct
            if "/" not in theme_name:
                nested = base_dir / theme_name / f"{theme_name}.zsh-theme"
                if nested.is_file() and _is_within_resolved(base_dir, nested):
                    return nested

        return None

    def _ensure_fallback_repo(self, dirty_git: bool) -> tuple[Path, Path]:
        sandbox_base = getattr(self.sandbox, "base_path", None)
        if sandbox_base is not None and Path(sandbox_base).is_dir():
            root_dir = Path(sandbox_base)
        else:
            if self._fallback_dir is None:
                self._fallback_dir = tempfile.TemporaryDirectory(
                    prefix="omz-preview-ctx-"
                )
            root_dir = Path(self._fallback_dir.name)

        repo_dir = root_dir / "repo"
        cache_dir = root_dir / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / ".zsh-update").touch(exist_ok=True)

        if not (repo_dir / ".git").exists():
            repo_dir.mkdir(parents=True, exist_ok=True)
            (repo_dir / "README.md").write_text("sample\n", encoding="utf-8")
            git_bin = shutil.which("git")
            if git_bin is not None:
                git_env = {
                    "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                    "HOME": str(root_dir),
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
                        cwd=repo_dir,
                        env=git_env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if proc.returncode != 0:
                        break

        (repo_dir / "README.md").write_text(
            "sample\ndirty\n" if dirty_git else "sample\n",
            encoding="utf-8",
        )
        return repo_dir, cache_dir

    def _prepare_context(self, dirty_git: bool) -> tuple[Path, Path | None, Path]:
        repo_dir_attr = getattr(self.sandbox, "repo_dir", None)
        set_git_dirty = getattr(self.sandbox, "set_git_dirty", None)
        cache_dir_attr = getattr(self.sandbox, "cache_dir", None)

        if repo_dir_attr is not None and callable(set_git_dirty):
            set_git_dirty(dirty_git)
            repo_dir = Path(repo_dir_attr)
            if cache_dir_attr is not None:
                cache_dir = Path(cache_dir_attr)
            else:
                cache_dir = repo_dir.parent / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / ".zsh-update").touch(exist_ok=True)
        else:
            repo_dir, cache_dir = self._ensure_fallback_repo(dirty_git)

        omz_path: Path | None = None
        sandbox_omz = getattr(self.sandbox, "omz_path", None)
        if sandbox_omz is not None:
            cand = Path(sandbox_omz)
            if (cand / "lib").is_dir():
                omz_path = cand
        elif self.discovery is not None:
            disc_omz = getattr(self.discovery, "omz_path", None)
            if disc_omz is not None:
                cand = Path(disc_omz)
                if (cand / "lib").is_dir():
                    omz_path = cand

        return repo_dir, omz_path, cache_dir

    def _build_env(
        self,
        *,
        repo_dir: Path,
        omz_path: Path | None,
        cache_dir: Path,
        width: int,
        color_mode: str,
    ) -> dict[str, str]:
        raw_lang = os.environ.get("LANG", "")
        lang = raw_lang if "utf" in raw_lang.lower() else "C.UTF-8"
        user = os.environ.get("USER", "user")

        env: dict[str, str] = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(repo_dir.parent),
            "USER": user,
            "LOGNAME": os.environ.get("LOGNAME", user),
            "HOST": "omz-host",
            "LANG": lang,
            "LC_CTYPE": "C.UTF-8",
            "COLUMNS": str(width),
            "LINES": "24",
            "ZSH": str(omz_path) if omz_path is not None else "",
            "ZSH_CACHE_DIR": str(cache_dir),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
        }

        if color_mode == "truecolor":
            env["TERM"] = "xterm-256color"
            env["COLORTERM"] = "truecolor"
        elif color_mode == "auto":
            env["TERM"] = "xterm-256color"
            if os.environ.get("COLORTERM"):
                env["COLORTERM"] = os.environ["COLORTERM"]
        elif color_mode == "256":
            env["TERM"] = "xterm-256color"
        elif color_mode == "8":
            env["TERM"] = "xterm"
        elif color_mode == "mono":
            env["TERM"] = "xterm"
            env["NO_COLOR"] = "1"

        return env

    def _run_zsh(
        self,
        *,
        zsh_bin: str,
        theme_path: Path,
        repo_dir: Path,
        omz_path: Path | None,
        cache_dir: Path,
        width: int,
        exit_code: int,
        color_mode: str,
    ) -> tuple[str, str, str | None]:
        env = self._build_env(
            repo_dir=repo_dir,
            omz_path=omz_path,
            cache_dir=cache_dir,
            width=width,
            color_mode=color_mode,
        )

        with subprocess.Popen(
            [
                zsh_bin,
                "-fc",
                _ZSH_RENDER_SCRIPT,
                "omz-preview",
                str(theme_path),
                str(repo_dir),
                str(exit_code),
            ],
            env=env,
            cwd=repo_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        ) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate()
                return "", "", f"Preview timed out after {self.timeout:.1f}s"

        extracted = _extract_marked_prompts(stdout)
        if extracted is not None:
            prompt_raw, rprompt_raw = extracted
            error_msg = (
                stderr.strip() or f"zsh exited with status {proc.returncode}"
                if proc.returncode != 0
                else None
            )
            return prompt_raw, rprompt_raw, error_msg

        err = (
            stderr.strip()
            or stdout.strip()
            or f"Failed to render theme (exit {proc.returncode})"
        )
        return "", "", err

    def generate_preview_details(
        self,
        theme_name: str,
        width: int = 80,
        exit_code: int = 0,
        dirty_git: bool = True,
        color_mode: str = "auto",
    ) -> PreviewResult:
        """Render a theme preview with full metadata and LRU caching."""
        start = time.perf_counter()
        safe_width = max(1, int(width))
        safe_exit = int(exit_code)
        safe_dirty = bool(dirty_git)
        effective_color = _resolve_color_mode(color_mode)

        cache_key = (theme_name, safe_width, safe_exit, safe_dirty, effective_color)
        with self._cache_lock:
            generation = self._cache_generation
            cached_entry = self._cache.get(cache_key)
            if cached_entry is not None:
                self._cache.move_to_end(cache_key)
                self._hits += 1
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                return replace(cached_entry, cached=True, elapsed_ms=elapsed_ms)
            self._misses += 1

        if not _is_valid_theme_name(theme_name):
            return PreviewResult(
                output="",
                error=f"Invalid theme name: {theme_name!r}",
                elapsed_ms=(time.perf_counter() - start) * 1000.0,
            )

        zsh_bin = shutil.which("zsh")
        if zsh_bin is None:
            return PreviewResult(
                output="",
                error="zsh binary not found in PATH",
                elapsed_ms=(time.perf_counter() - start) * 1000.0,
            )

        theme_path = self._resolve_theme_path(theme_name)
        if theme_path is None or not theme_path.is_file():
            return PreviewResult(
                output="",
                error=f"Theme '{theme_name}' not found",
                elapsed_ms=(time.perf_counter() - start) * 1000.0,
            )

        with self._repo_lock:
            repo_dir, omz_path, cache_dir = self._prepare_context(safe_dirty)
            prompt_raw, rprompt_raw, error = self._run_zsh(
                zsh_bin=zsh_bin,
                theme_path=theme_path,
                repo_dir=repo_dir,
                omz_path=omz_path,
                cache_dir=cache_dir,
                width=safe_width,
                exit_code=safe_exit,
                color_mode=effective_color,
            )

        mono = effective_color == "mono"
        prompt = _sanitize_ansi(prompt_raw, mono=mono)
        rprompt = _sanitize_ansi(rprompt_raw, mono=mono)
        output = _combine_prompt_rprompt(prompt, rprompt, safe_width)
        uses_nf = theme_uses_nerd_fonts(theme_path) or contains_nerd_font_glyphs(output)
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        result = PreviewResult(
            output=output,
            prompt=prompt,
            rprompt=rprompt,
            error=error,
            uses_nerd_font=uses_nf,
            cached=False,
            elapsed_ms=elapsed_ms,
        )

        if error is None and self.cache_size > 0:
            with self._cache_lock:
                if generation == self._cache_generation:
                    self._cache[cache_key] = result
                    self._cache.move_to_end(cache_key)
                    while len(self._cache) > self.cache_size:
                        self._cache.popitem(last=False)

        return result

    def generate_preview(
        self,
        theme_name: str,
        width: int = 80,
        exit_code: int = 0,
        dirty_git: bool = True,
        color_mode: str = "auto",
    ) -> str:
        """Render a theme preview and return the formatted ANSI string."""
        result = self.generate_preview_details(
            theme_name,
            width=width,
            exit_code=exit_code,
            dirty_git=dirty_git,
            color_mode=color_mode,
        )
        if result.error and not result.output:
            return f"Error: {result.error}"
        return result.output
