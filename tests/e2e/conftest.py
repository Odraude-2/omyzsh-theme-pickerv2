"""Shared fixtures and opaque-box test harness for E2E tests."""

from __future__ import annotations

import fcntl
import gc
import hashlib
import http.server
import json
import os
import pty
import select
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Capture host paths at module load before any fixture mutates os.environ["HOME"].
REAL_HOME = Path.home()
_SHARED_TMP_OMZ_PREVIEW = Path("/tmp/omz-preview")

_SYNTHETIC_OMZ_SH = r"""# Minimal deterministic Oh My Zsh harness for E2E testing
[[ -n "$ZSH" ]] || export ZSH="${${(%):-%x}:a:h}"
[[ -n "$ZSH_CUSTOM" ]] || ZSH_CUSTOM="$ZSH/custom"
[[ -n "$ZSH_CACHE_DIR" ]] || ZSH_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/oh-my-zsh"

mkdir -p "$ZSH_CACHE_DIR/completions" 2>/dev/null || true

for lib_file in "$ZSH"/lib/*.zsh(N); do
  source "$lib_file"
done

if [[ -d "$ZSH_CUSTOM" ]]; then
  for cfg_file in "$ZSH_CUSTOM"/*.zsh(N); do
    source "$cfg_file"
  done
fi

if [[ -n "$ZSH_THEME" ]]; then
  if [[ -f "$ZSH_CUSTOM/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH_CUSTOM/themes/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/themes/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH_CUSTOM/themes/$ZSH_THEME/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/themes/$ZSH_THEME/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH/themes/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH/themes/$ZSH_THEME.zsh-theme"
  else
    print -u2 "[oh-my-zsh] theme '$ZSH_THEME' not found"
  fi
fi
"""

_SYNTHETIC_THEME_AND_APPEARANCE = r"""autoload -U colors && colors
setopt prompt_subst
"""

_SYNTHETIC_GIT_ZSH = r"""function git_prompt_info() {
  local ref
  ref=$(command git symbolic-ref --short HEAD 2>/dev/null) || \
  ref=$(command git rev-parse --short HEAD 2>/dev/null) || return 0
  echo "${ZSH_THEME_GIT_PROMPT_PREFIX:-git:(}${ref}${$(parse_git_dirty)}${ZSH_THEME_GIT_PROMPT_SUFFIX:-)}"
}

function parse_git_dirty() {
  local dirty_status
  dirty_status=$(command git status --porcelain 2>/dev/null)
  if [[ -n "$dirty_status" ]]; then
    echo "${ZSH_THEME_GIT_PROMPT_DIRTY:-*}"
  else
    echo "${ZSH_THEME_GIT_PROMPT_CLEAN:-}"
  fi
}

function git_current_branch() {
  command git symbolic-ref --short HEAD 2>/dev/null
}
"""

_SYNTHETIC_PROMPT_INFO = r"""function prompt_info_stub() { :; }
"""

_SYNTHETIC_SPECTRUM = r"""typeset -Ag FX FG BG
FX=(reset "%{$reset_color%}" bold "%{$fg_bold[default]%}")
"""

_SYNTHETIC_TERMSUPPORT = r"""function omz_termsupport_precmd() {
  [[ "${DISABLE_AUTO_TITLE:-}" == "true" ]] && return 0
  print -Pn "\e]2;%n@%m: %~\a"
  print -Pn "\e]7;file://%m%d\a"
}
precmd_functions+=(omz_termsupport_precmd)
"""

DEFAULT_PROBE_THEMES: dict[str, str] = {
    "ascii_basic": "PROMPT='%n@%m %~ %# '\n",
    "status_probe": "PROMPT='%(?.OK_ZERO.ERR_ONE) %~ > '\n",
    "git_probe": (
        "ZSH_THEME_GIT_PROMPT_PREFIX='('\n"
        "ZSH_THEME_GIT_PROMPT_SUFFIX=')'\n"
        "ZSH_THEME_GIT_PROMPT_DIRTY='*'\n"
        "ZSH_THEME_GIT_PROMPT_CLEAN='~clean'\n"
        "PROMPT='GIT[$(git_prompt_info)] > '\n"
    ),
    "rprompt_probe": "PROMPT='LEFT_SIDE> '\nRPROMPT='[RIGHT_SIDE]'\n",
    "multiline_probe": "PROMPT=$'\\nLINE_ONE\\nLINE_TWO > '\n",
    "color_probe": "PROMPT='%F{red}RED%f %F{196}X256%f > '\n",
    "echo_literal_probe": "PROMPT='echo literal > '\n",
    "nf_pua_probe": "PROMPT=$'\\ue0b0 \\uf113 NF > '\n",
    "nf_supp_probe": "PROMPT=$'\\U000f02a2 SUPP > '\n",
    "nf_escape_probe": "PROMPT='\\ue0b0 ESC > '\n",
    "wezm+": "PROMPT='wezm-plus > '\n",
    "unicode_clean": "PROMPT='➜ λ ★ > '\n",
    "extra_01": "PROMPT='EXTRA_01 > '\n",
    "extra_02": "PROMPT='EXTRA_02 > '\n",
    "extra_03": "PROMPT='EXTRA_03 > '\n",
    "extra_04": "PROMPT='EXTRA_04 > '\n",
}

DEFAULT_CUSTOM_THEMES: dict[str, str] = {
    "mycustom": "PROMPT='MYCUSTOM > '\n",
    "acme/acme": "PROMPT='ACME_NESTED > '\n",
    "powerlevel10k/powerlevel10k": "PROMPT='P10K_NESTED > '\n",
}


def pytest_configure(config: pytest.Config) -> None:
    """Register custom E2E pytest markers without requiring pyproject.toml."""
    markers = (
        "e2e: End-to-end opaque-box test",
        "tier1: Isolated per-feature E2E test",
        "tier2: Boundary and error-handling E2E test",
        "tier3: Pairwise cross-feature E2E combination test",
        "tier4: Real-world multi-step E2E workflow test",
        "multi_env: Multi-environment compatibility matrix test",
        "tmux: Test requiring host tmux binary",
        "slow: Slow stress or timeout verification test",
    )
    for spec in markers:
        config.addinivalue_line("markers", spec)


def _sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _snapshot_path_state(
    path: Path,
) -> tuple[bool, bool, str | None, int | None, int | None, str | None]:
    is_link = path.is_symlink()
    exists = path.exists()
    link_target = os.readlink(path) if is_link else None
    if exists and path.is_file():
        st = path.stat()
        return (
            exists,
            is_link,
            link_target,
            st.st_mtime_ns,
            st.st_size,
            _sha256_file(path),
        )
    if is_link or exists:
        st = path.lstat()
        return (exists, is_link, link_target, st.st_mtime_ns, st.st_size, None)
    return (False, False, None, None, None, None)


def _snapshot_tree_state(
    root: Path,
    *,
    ignore_dir_names: tuple[str, ...] = (),
) -> list[tuple[str, bool, int, int]]:
    if not root.exists() and not root.is_symlink():
        return []
    entries: list[tuple[str, bool, int, int]] = []
    if root.is_symlink() or not root.is_dir():
        st = root.lstat()
        return [(".", root.is_symlink(), st.st_mtime_ns, st.st_size)]
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if ignore_dir_names:
            dirnames[:] = [d for d in dirnames if d not in ignore_dir_names]
        dirnames.sort()
        filenames.sort()
        rel_dir = Path(dirpath).relative_to(root)
        for name in [*dirnames, *filenames]:
            item = Path(dirpath) / name
            st = item.lstat()
            entries.append(
                (
                    (rel_dir / name).as_posix(),
                    item.is_symlink(),
                    st.st_mtime_ns,
                    st.st_size,
                )
            )
    return entries


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(autouse=True)
def host_safety_canary() -> Iterator[None]:
    """Fail immediately if any test mutates real ~/.zshrc, ~/.oh-my-zsh, or /tmp/omz-preview."""
    zshrc_before = _snapshot_path_state(REAL_HOME / ".zshrc")
    omz_before = _snapshot_tree_state(
        REAL_HOME / ".oh-my-zsh", ignore_dir_names=(".git",)
    )
    shared_tmp_before = _snapshot_tree_state(_SHARED_TMP_OMZ_PREVIEW)

    yield

    zshrc_after = _snapshot_path_state(REAL_HOME / ".zshrc")
    omz_after = _snapshot_tree_state(
        REAL_HOME / ".oh-my-zsh", ignore_dir_names=(".git",)
    )
    shared_tmp_after = _snapshot_tree_state(_SHARED_TMP_OMZ_PREVIEW)

    assert (
        zshrc_after == zshrc_before
    ), f"Host ~/.zshrc was mutated! before={zshrc_before} after={zshrc_after}"
    assert (
        omz_after == omz_before
    ), "Host ~/.oh-my-zsh was mutated during test execution!"
    assert (
        shared_tmp_after == shared_tmp_before
    ), "Shared /tmp/omz-preview directory was created or mutated!"


@dataclass
class IsolatedEnv:
    """Isolated per-test filesystem and environment configuration."""

    root: Path
    home: Path
    zdotdir: Path
    omz: Path
    omz_custom: Path
    xdg_cache: Path
    xdg_state: Path
    tmpdir: Path
    cwd: Path
    zshrc: Path
    bin_dir: Path
    site_override_dir: Path
    dead_proxy_port: int
    base_path: str

    def env_dict(
        self,
        overrides: dict[str, str | None] | None = None,
        *,
        minimal: bool = False,
        exclude_paths: tuple[str, ...] = (),
        include_site_override: bool = False,
    ) -> dict[str, str]:
        """Build an isolated subprocess environment dictionary."""
        path_value = self.base_path
        if exclude_paths:
            kept: list[str] = []
            for entry in path_value.split(os.pathsep):
                if any(
                    Path(entry, exe).exists()
                    for exe in exclude_paths
                    if entry and Path(entry).is_dir()
                ):
                    continue
                kept.append(entry)
            path_value = os.pathsep.join(kept)

        if self.bin_dir.is_dir() and any(self.bin_dir.iterdir()):
            path_value = f"{self.bin_dir}{os.pathsep}{path_value}"

        proxy_url = f"http://127.0.0.1:{self.dead_proxy_port}"
        if minimal:
            env: dict[str, str] = {
                "PATH": path_value,
                "HOME": str(self.home),
                "ZDOTDIR": str(self.zdotdir),
                "ZSH": str(self.omz),
                "ZSH_CUSTOM": str(self.omz_custom),
                "ZSH_CACHE_DIR": str(self.xdg_cache / "oh-my-zsh"),
                "XDG_CACHE_HOME": str(self.xdg_cache),
                "XDG_STATE_HOME": str(self.xdg_state),
                "TMPDIR": str(self.tmpdir),
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "TERM": "xterm-256color",
                "HTTP_PROXY": proxy_url,
                "HTTPS_PROXY": proxy_url,
                "NO_PROXY": "127.0.0.1,localhost",
            }
        else:
            env = dict(os.environ)
            env.update(
                {
                    "PATH": path_value,
                    "HOME": str(self.home),
                    "ZDOTDIR": str(self.zdotdir),
                    "ZSH": str(self.omz),
                    "ZSH_CUSTOM": str(self.omz_custom),
                    "ZSH_CACHE_DIR": str(self.xdg_cache / "oh-my-zsh"),
                    "XDG_CACHE_HOME": str(self.xdg_cache),
                    "XDG_STATE_HOME": str(self.xdg_state),
                    "TMPDIR": str(self.tmpdir),
                    "LANG": "C.UTF-8",
                    "LC_ALL": "C.UTF-8",
                    "TERM": os.environ.get("TERM", "xterm-256color"),
                    "HTTP_PROXY": proxy_url,
                    "HTTPS_PROXY": proxy_url,
                    "NO_PROXY": "127.0.0.1,localhost",
                }
            )
            for key in ("ZSH_THEME", "COLORTERM", "NO_COLOR", "TERM_PROGRAM"):
                env.pop(key, None)

        if include_site_override:
            existing_pp = env.get("PYTHONPATH", "")
            parts = [str(self.site_override_dir), str(REPO_ROOT)]
            if existing_pp:
                parts.append(existing_pp)
            env["PYTHONPATH"] = os.pathsep.join(parts)
        else:
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = (
                f"{REPO_ROOT}{os.pathsep}{existing_pp}"
                if existing_pp
                else str(REPO_ROOT)
            )

        if overrides:
            for key, value in overrides.items():
                if value is None:
                    env.pop(key, None)
                else:
                    env[key] = value
        return env

    def install_fc_list_stub(self, stdout_text: str, exit_code: int = 0) -> Path:
        """Install an executable fc-list stub inside isolated bin_dir."""
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        stub = self.bin_dir / "fc-list"
        escaped = stdout_text.replace("'", "'\"'\"'")
        stub.write_text(
            f"#!/bin/sh\nprintf '%s' '{escaped}'\nexit {exit_code}\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        return stub

    def write_sitecustomize(self, repo_api_url: str, raw_theme_url: str) -> Path:
        """Write a PYTHONPATH sitecustomize.py redirecting ThemeDiscovery URLs locally."""
        self.site_override_dir.mkdir(parents=True, exist_ok=True)
        sc_path = self.site_override_dir / "sitecustomize.py"
        sc_path.write_text(
            "import os\n"
            "try:\n"
            "    from src.themes.discovery import ThemeDiscovery\n"
            f"    ThemeDiscovery.OHMYZSH_REPO_API = {repo_api_url!r}\n"
            f"    ThemeDiscovery.RAW_THEME_URL = {raw_theme_url!r}\n"
            "except Exception:\n"
            "    pass\n",
            encoding="utf-8",
        )
        return sc_path

    def make_git_repo(self, name: str = "sample_repo", dirty: bool = True) -> Path:
        """Create an ephemeral git repository under the isolated root."""
        repo = self.root / name
        repo.mkdir(parents=True, exist_ok=True)
        readme = repo / "README.md"
        readme.write_text("init\n", encoding="utf-8")
        git_env = {
            "PATH": self.base_path,
            "HOME": str(self.home),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "E2E",
            "GIT_AUTHOR_EMAIL": "e2e@example.com",
            "GIT_COMMITTER_NAME": "E2E",
            "GIT_COMMITTER_EMAIL": "e2e@example.com",
        }
        for cmd in (
            ["git", "init"],
            ["git", "symbolic-ref", "HEAD", "refs/heads/main"],
            ["git", "add", "README.md"],
            ["git", "commit", "--no-gpg-sign", "-m", "init"],
        ):
            subprocess.run(
                cmd,
                cwd=repo,
                env=git_env,
                capture_output=True,
                text=True,
                check=True,
            )
        if dirty:
            readme.write_text("init\ndirty\n", encoding="utf-8")
        return repo

    def remaining_sandbox_dirs(self) -> list[Path]:
        """Return any leftover omz sandbox directories in TMPDIR."""
        if not self.tmpdir.is_dir():
            return []
        return [
            p
            for p in self.tmpdir.iterdir()
            if p.name.startswith(("omz-preview", "omz-picker"))
        ]


def populate_synthetic_omz(omz_dir: Path, custom_dir: Path) -> None:
    """Populate a deterministic minimal Oh My Zsh directory tree."""
    lib_dir = omz_dir / "lib"
    themes_dir = omz_dir / "themes"
    cache_dir = omz_dir / "cache"
    custom_themes = custom_dir / "themes"

    lib_dir.mkdir(parents=True, exist_ok=True)
    themes_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    custom_themes.mkdir(parents=True, exist_ok=True)

    (omz_dir / "oh-my-zsh.sh").write_text(_SYNTHETIC_OMZ_SH, encoding="utf-8")
    (lib_dir / "theme-and-appearance.zsh").write_text(
        _SYNTHETIC_THEME_AND_APPEARANCE, encoding="utf-8"
    )
    (lib_dir / "git.zsh").write_text(_SYNTHETIC_GIT_ZSH, encoding="utf-8")
    (lib_dir / "prompt_info_functions.zsh").write_text(
        _SYNTHETIC_PROMPT_INFO, encoding="utf-8"
    )
    (lib_dir / "spectrum.zsh").write_text(_SYNTHETIC_SPECTRUM, encoding="utf-8")
    (lib_dir / "termsupport.zsh").write_text(_SYNTHETIC_TERMSUPPORT, encoding="utf-8")

    for name, body in DEFAULT_PROBE_THEMES.items():
        (themes_dir / f"{name}.zsh-theme").write_text(body, encoding="utf-8")
    (themes_dir / "README.md").write_text("# Non-theme doc\n", encoding="utf-8")

    for name, body in DEFAULT_CUSTOM_THEMES.items():
        dest = custom_themes / f"{name}.zsh-theme"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> IsolatedEnv:
    """Provide strict isolated HOME, ZDOTDIR, ZSH, ZSH_CUSTOM, XDG_*, TMPDIR, and cwd."""
    home = tmp_path / "home"
    zdotdir = tmp_path / "zdotdir"
    omz = tmp_path / "omz"
    omz_custom = tmp_path / "omz_custom"
    xdg_cache = tmp_path / "xdg_cache"
    xdg_state = tmp_path / "xdg_state"
    tmpdir = tmp_path / "tmp"
    cwd = tmp_path / "cwd"
    bin_dir = tmp_path / "bin"
    site_override_dir = tmp_path / "site_override"

    for directory in (
        home,
        zdotdir,
        omz,
        omz_custom,
        xdg_cache,
        xdg_state,
        tmpdir,
        cwd,
        bin_dir,
        site_override_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    populate_synthetic_omz(omz, omz_custom)

    zshrc = zdotdir / ".zshrc"
    zshrc.write_text(
        f"# Initial test zshrc\n"
        f'export ZSH="{omz}"\n'
        f'ZSH_THEME="ascii_basic"\n'
        f"plugins=(git)\n"
        f"source $ZSH/oh-my-zsh.sh\n",
        encoding="utf-8",
    )

    dead_port = _unused_local_port()
    proxy_url = f"http://127.0.0.1:{dead_port}"
    base_path = os.environ.get("PATH", "/usr/bin:/bin")

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ZDOTDIR", str(zdotdir))
    monkeypatch.setenv("ZSH", str(omz))
    monkeypatch.setenv("ZSH_CUSTOM", str(omz_custom))
    monkeypatch.setenv("ZSH_CACHE_DIR", str(xdg_cache / "oh-my-zsh"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg_cache))
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg_state))
    monkeypatch.setenv("TMPDIR", str(tmpdir))
    monkeypatch.setenv("HTTP_PROXY", proxy_url)
    monkeypatch.setenv("HTTPS_PROXY", proxy_url)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    for var in ("ZSH_THEME", "COLORTERM", "NO_COLOR", "TERM_PROGRAM"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(cwd)

    return IsolatedEnv(
        root=tmp_path,
        home=home,
        zdotdir=zdotdir,
        omz=omz,
        omz_custom=omz_custom,
        xdg_cache=xdg_cache,
        xdg_state=xdg_state,
        tmpdir=tmpdir,
        cwd=cwd,
        zshrc=zshrc,
        bin_dir=bin_dir,
        site_override_dir=site_override_dir,
        dead_proxy_port=dead_port,
        base_path=base_path,
    )


@dataclass
class LocalGitHubServer:
    """Ephemeral local HTTP server simulating GitHub contents and raw theme endpoints."""

    server: http.server.ThreadingHTTPServer
    thread: threading.Thread
    port: int
    mode: str = "ok"
    delay_seconds: float = 0.0
    themes: dict[str, str] = field(
        default_factory=lambda: {
            "remote_sky": "PROMPT='REMOTE_SKY > '\n",
            "remote_nebula": "PROMPT='REMOTE_NEBULA > '\nRPROMPT='[NEB]'\n",
        }
    )
    requests_seen: list[str] = field(default_factory=list)

    @property
    def repo_api_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/repos/ohmyzsh/ohmyzsh/contents/themes"

    @property
    def raw_theme_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/ohmyzsh/ohmyzsh/master/themes/{{theme}}.zsh-theme"


@pytest.fixture
def local_github_server() -> Iterator[LocalGitHubServer]:
    """Start a local ThreadingHTTPServer on 127.0.0.1:0 for remote theme tests."""
    holder: dict[str, LocalGitHubServer] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            state = holder["instance"]
            state.requests_seen.append(self.path)
            if state.delay_seconds > 0:
                time.sleep(state.delay_seconds)
            if state.mode == "403":
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"message": "API rate limit exceeded"}')
                return
            if state.mode == "500":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"Internal Server Error")
                return

            if self.path.endswith("/contents/themes"):
                payload = [
                    {"name": f"{name}.zsh-theme", "type": "file"}
                    for name in sorted(state.themes)
                ]
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            prefix = "/ohmyzsh/ohmyzsh/master/themes/"
            if self.path.startswith(prefix) and self.path.endswith(".zsh-theme"):
                stem = self.path[len(prefix) : -len(".zsh-theme")]
                if stem in state.themes:
                    body = state.themes[stem].encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

            self.send_response(404)
            self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    instance = LocalGitHubServer(server=server, thread=thread, port=port)
    holder["instance"] = instance
    thread.start()
    try:
        yield instance
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def run_cli(
    isolated_env: IsolatedEnv,
) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Run cli.py as a real subprocess inside the isolated environment."""

    def _runner(
        args: list[str],
        *,
        env_overrides: dict[str, str | None] | None = None,
        minimal: bool = False,
        exclude_paths: tuple[str, ...] = (),
        include_site_override: bool = False,
        timeout: float = 15.0,
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = isolated_env.env_dict(
            overrides=env_overrides,
            minimal=minimal,
            exclude_paths=exclude_paths,
            include_site_override=include_site_override,
        )
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "cli.py"), *args],
            cwd=cwd or isolated_env.cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    return _runner


@pytest.fixture
def run_module_cli(
    isolated_env: IsolatedEnv,
) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Run `python -m src.main` as a real subprocess inside the isolated environment."""

    def _runner(
        args: list[str],
        *,
        env_overrides: dict[str, str | None] | None = None,
        timeout: float = 15.0,
    ) -> subprocess.CompletedProcess[str]:
        env = isolated_env.env_dict(overrides=env_overrides)
        return subprocess.run(
            [sys.executable, "-m", "src.main", *args],
            cwd=isolated_env.cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    return _runner


@pytest.fixture
def load_app_class(isolated_env: IsolatedEnv) -> Callable[[], type[Any]]:
    """Lazy-import ThemePreviewApp after isolated_env is configured."""

    def _loader() -> type[Any]:
        from src.main import ThemePreviewApp

        return ThemePreviewApp

    return _loader


@pytest.fixture
def load_discovery_class(isolated_env: IsolatedEnv) -> Callable[[], type[Any]]:
    """Lazy-import ThemeDiscovery after isolated_env is configured."""

    def _loader() -> type[Any]:
        from src.themes.discovery import ThemeDiscovery

        return ThemeDiscovery

    return _loader


def widget_plain_text(widget: Any) -> str:
    """Extract plain visible text from a Textual Label/Static widget safely."""
    rendered = widget.render()
    return getattr(rendered, "plain", str(rendered))


async def wait_for_tui_ready(
    app: Any,
    pilot: Any,
    *,
    timeout: float = 5.0,
) -> None:
    """Wait until theme_list is mounted and initial preview has settled."""
    deadline = time.monotonic() + timeout
    meta_text = ""
    while time.monotonic() < deadline:
        await pilot.pause(0.05)
        try:
            list_view = app.query_one("#theme_list")
            meta_text = widget_plain_text(app.query_one("#preview_meta"))
            if (
                len(list_view.children) > 0
                and bool(meta_text.strip())
                and "Rendering preview" not in meta_text
            ):
                return
        except LookupError:
            pass
    raise TimeoutError(f"TUI not ready within {timeout}s (meta={meta_text!r})")


async def wait_for_preview_settled(
    app: Any,
    pilot: Any,
    *,
    expected_substr: str | None = None,
    timeout: float = 5.0,
) -> str:
    """Wait until debounced preview worker completes and returns #preview_output text."""
    deadline = time.monotonic() + timeout
    last_text = ""
    while time.monotonic() < deadline:
        await pilot.pause(0.05)
        meta_text = widget_plain_text(app.query_one("#preview_meta"))
        last_text = widget_plain_text(app.query_one("#preview_output"))
        if (
            "Rendering preview" not in meta_text
            and last_text.strip()
            and (expected_substr is None or expected_substr in last_text)
        ):
            return last_text
    return last_text


def _child_matches_theme(child: Any, theme_name: str) -> bool:
    if getattr(child, "theme_name", None) == theme_name:
        return True
    for label in child.query("Label"):
        text = widget_plain_text(label)
        if text == theme_name or text.startswith(f"{theme_name} "):
            return True
    return False


async def navigate_to_theme(
    app: Any,
    pilot: Any,
    theme_name: str,
    *,
    max_steps: int = 80,
) -> bool:
    """Navigate with g/j keys in #theme_list until theme_name is highlighted."""
    await pilot.press("g")
    await pilot.pause(0.05)
    list_view = app.query_one("#theme_list")
    for _ in range(max_steps):
        child = list_view.highlighted_child
        if child is not None and _child_matches_theme(child, theme_name):
            return True
        await pilot.press("j")
        await pilot.pause(0.03)
    child = list_view.highlighted_child
    return child is not None and _child_matches_theme(child, theme_name)


async def wait_for_condition(
    pilot: Any,
    predicate: Callable[[], bool],
    *,
    timeout: float = 5.0,
) -> bool:
    """Poll predicate while advancing Textual pilot loop."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await pilot.pause(0.05)
    return predicate()


def run_tui_probe(
    isolated_env: IsolatedEnv,
    *,
    env_overrides: dict[str, str | None] | None = None,
    nf_theme: str = "nf_pua_probe",
    nf_expected: str = "NF >",
    clean_theme: str | None = None,
    clean_expected: str | None = None,
    apply_clean: bool = False,
    timeout: float = 20.0,
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
    """Run ThemePreviewApp.run_test() inside a fresh subprocess to isolate process-level caches."""
    script = (
        "import asyncio, json\n"
        "from pathlib import Path\n"
        "from src.main import ThemePreviewApp\n"
        "from tests.e2e.conftest import (\n"
        "    navigate_to_theme,\n"
        "    wait_for_condition,\n"
        "    wait_for_preview_settled,\n"
        "    wait_for_tui_ready,\n"
        "    widget_plain_text,\n"
        ")\n"
        f"NF_THEME = {nf_theme!r}\n"
        f"NF_EXPECTED = {nf_expected!r}\n"
        f"CLEAN_THEME = {clean_theme!r}\n"
        f"CLEAN_EXPECTED = {clean_expected!r}\n"
        f"APPLY_CLEAN = {apply_clean!r}\n"
        f"ZSHRC_PATH = {str(isolated_env.zshrc)!r}\n"
        "\n"
        "async def _run():\n"
        "    app = ThemePreviewApp(fetch_remote=False)\n"
        "    async with app.run_test(size=(100, 30)) as pilot:\n"
        "        await wait_for_tui_ready(app, pilot)\n"
        "        await app.workers.wait_for_complete()\n"
        "        await pilot.pause(0.05)\n"
        "        nav_nf = await navigate_to_theme(app, pilot, NF_THEME)\n"
        "        nf_preview = await wait_for_preview_settled(app, pilot, expected_substr=NF_EXPECTED)\n"
        "        banner = app.query_one('#nf_banner')\n"
        "        result = {\n"
        "            'nav_nf': nav_nf,\n"
        "            'nf_preview': nf_preview,\n"
        "            'banner_visible': banner.has_class('visible'),\n"
        "            'banner_text': widget_plain_text(banner),\n"
        "            'nf_banner_visible': banner.has_class('visible'),\n"
        "            'nf_banner_text': widget_plain_text(banner),\n"
        "        }\n"
        "        if CLEAN_THEME is not None:\n"
        "            for _ in range(4):\n"
        "                if 'No-NF' in widget_plain_text(app.query_one('#theme_count')):\n"
        "                    break\n"
        "                await pilot.press('t')\n"
        "                await pilot.pause(0.05)\n"
        "            result['theme_count'] = widget_plain_text(app.query_one('#theme_count'))\n"
        "            nav_clean = await navigate_to_theme(app, pilot, CLEAN_THEME)\n"
        "            clean_preview = await wait_for_preview_settled(app, pilot, expected_substr=CLEAN_EXPECTED)\n"
        "            clean_banner = app.query_one('#nf_banner')\n"
        "            result['nav_clean'] = nav_clean\n"
        "            result['clean_preview'] = clean_preview\n"
        "            result['clean_banner_visible'] = clean_banner.has_class('visible')\n"
        "            if APPLY_CLEAN:\n"
        "                await pilot.press('enter')\n"
        "                modal_opened = await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)\n"
        "                await pilot.press('y')\n"
        "                applied = await wait_for_condition(\n"
        "                    pilot,\n"
        "                    lambda: len(app.screen_stack) == 1 and f'ZSH_THEME=\"{CLEAN_THEME}\"' in Path(ZSHRC_PATH).read_text(encoding='utf-8'),\n"
        "                )\n"
        "                result['modal_opened'] = modal_opened\n"
        "                result['applied'] = applied\n"
        "                result['screen_stack_len'] = len(app.screen_stack)\n"
        "        return result\n"
        "\n"
        "print(json.dumps(asyncio.run(_run())))\n"
    )
    env = isolated_env.env_dict(overrides=env_overrides)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=isolated_env.cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    data: dict[str, Any] = {}
    if proc.returncode == 0 and proc.stdout.strip():
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    return proc, data


def run_pty_session(
    cmd: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    actions: list[tuple[float, bytes]],
    cols: int = 100,
    rows: int = 30,
    timeout: float = 12.0,
) -> tuple[int, str]:
    """Run a command inside a real PTY with terminal dimensions and keystroke injection."""
    master_fd, slave_fd = pty.openpty()
    fcntl.ioctl(
        slave_fd,
        termios.TIOCSWINSZ,
        struct.pack("HHHH", rows, cols, 0, 0),
    )
    proc = subprocess.Popen(
        cmd,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        cwd=cwd,
        env=env,
        start_new_session=True,
        close_fds=True,
    )
    os.close(slave_fd)

    chunks: list[bytes] = []
    start = time.monotonic()
    next_action = 0

    try:
        while True:
            elapsed = time.monotonic() - start
            while next_action < len(actions) and elapsed >= actions[next_action][0]:
                os.write(master_fd, actions[next_action][1])
                next_action += 1

            ready, _, _ = select.select([master_fd], [], [], 0.05)
            if ready:
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)

            if proc.poll() is not None and not ready:
                break
            if elapsed > timeout:
                proc.kill()
                break

        # Drain any trailing buffered bytes.
        while True:
            ready, _, _ = select.select([master_fd], [], [], 0.05)
            if not ready:
                break
            try:
                data = os.read(master_fd, 4096)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)

        rc = proc.wait(timeout=3)
    finally:
        try:
            os.close(master_fd)
        except OSError:
            pass
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)

    return rc, b"".join(chunks).decode("utf-8", errors="replace")


def current_fd_count() -> int:
    """Return open file descriptor count for the current process."""
    gc.collect()
    fd_dir = Path("/proc/self/fd")
    if fd_dir.is_dir():
        return len(list(fd_dir.iterdir()))
    return 0


def current_child_pids() -> set[int]:
    """Return direct child PIDs of the current process."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return set()
    my_pid = str(os.getpid())
    children: set[int] = set()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        stat_file = entry / "stat"
        try:
            parts = stat_file.read_text(encoding="utf-8", errors="replace").split()
        except OSError:
            continue
        if len(parts) > 3 and parts[3] == my_pid:
            children.add(int(entry.name))
    return children
