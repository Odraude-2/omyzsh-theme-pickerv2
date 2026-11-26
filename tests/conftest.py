"""Shared pytest fixtures providing strict offline and filesystem isolation."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


_OMZ_SH = """# Offline mock oh-my-zsh.sh for tests
export ZSH="${ZSH:-$HOME/.oh-my-zsh}"
export ZSH_CUSTOM="${ZSH_CUSTOM:-$ZSH/custom}"
export ZSH_CACHE_DIR="${ZSH_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/oh-my-zsh}"
if ! mkdir -p "$ZSH_CACHE_DIR" 2>/dev/null; then
  export ZSH_CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/oh-my-zsh"
  mkdir -p "$ZSH_CACHE_DIR" 2>/dev/null || true
fi

if [[ -f "$ZSH/tools/check_for_upgrade.sh" ]]; then
  source "$ZSH/tools/check_for_upgrade.sh"
fi

for lib_file in "$ZSH"/lib/*.zsh(N); do
  source "$lib_file"
done

for custom_cfg in "$ZSH_CUSTOM"/*.zsh(N); do
  source "$custom_cfg"
done

if [[ -n "$ZSH_THEME" ]]; then
  if [[ -f "$ZSH_CUSTOM/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH_CUSTOM/themes/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/themes/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH/themes/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH/themes/$ZSH_THEME.zsh-theme"
  fi
fi
"""

_LIB_FILES: dict[str, str] = {
    "compfix.zsh": "handle_completion_insecurities() { :; }\n",
    "functions.zsh": "zsh_stats() { :; }\n",
    "theme-and-appearance.zsh": (
        "autoload -U colors && colors\n"
        "setopt prompt_subst\n"
        'ZSH_THEME_GIT_PROMPT_PREFIX="git:("\n'
        'ZSH_THEME_GIT_PROMPT_SUFFIX=")"\n'
        'ZSH_THEME_GIT_PROMPT_DIRTY="*"\n'
        'ZSH_THEME_GIT_PROMPT_CLEAN=""\n'
    ),
    "git.zsh": (
        "git_current_branch() {\n"
        "  GIT_OPTIONAL_LOCKS=0 command git symbolic-ref --short HEAD 2>/dev/null || "
        "GIT_OPTIONAL_LOCKS=0 command git rev-parse --short HEAD 2>/dev/null\n"
        "}\n"
        "parse_git_dirty() {\n"
        "  local status_out\n"
        "  status_out=$(GIT_OPTIONAL_LOCKS=0 command git status --porcelain 2>/dev/null | tail -n 1)\n"
        '  if [[ -n "$status_out" ]]; then\n'
        '    echo "$ZSH_THEME_GIT_PROMPT_DIRTY"\n'
        "  else\n"
        '    echo "$ZSH_THEME_GIT_PROMPT_CLEAN"\n'
        "  fi\n"
        "}\n"
        "git_prompt_info() {\n"
        "  local ref\n"
        "  ref=$(git_current_branch) || return 0\n"
        '  echo "${ZSH_THEME_GIT_PROMPT_PREFIX}${ref}$(parse_git_dirty)${ZSH_THEME_GIT_PROMPT_SUFFIX}"\n'
        "}\n"
        "git_prompt_status() { :; }\n"
    ),
    "prompt_info_functions.zsh": (
        "virtualenv_prompt_info() { return 1; }\n"
        "ruby_prompt_info() { return 1; }\n"
        "nvm_prompt_info() { return 1; }\n"
        "pyenv_prompt_info() { return 1; }\n"
    ),
    "spectrum.zsh": (
        "typeset -Ag FX FG BG\n"
        'FX=(reset "%{\\e[00m%}" bold "%{\\e[01m%}" no-bold "%{\\e[22m%}")\n'
        "for color in {000..255}; do\n"
        '  FG[$color]="%{\\e[38;5;${color}m%}"\n'
        '  BG[$color]="%{\\e[48;5;${color}m%}"\n'
        "done\n"
    ),
}

_BUILTIN_THEMES: dict[str, str] = {
    "alpha.zsh-theme": (
        'PROMPT="%{$fg_bold[green]%}%n%{$reset_color%} '
        '%{$fg[cyan]%}%c%{$reset_color%} $(git_prompt_info) %# "\n'
    ),
    "robbyrussell.zsh-theme": (
        'PROMPT="%(?:%{$fg_bold[green]%}➜ :%{$fg_bold[red]%}➜ ) '
        '%{$fg[cyan]%}%c%{$reset_color%} $(git_prompt_info)"\n'
        'ZSH_THEME_GIT_PROMPT_PREFIX="%{$fg_bold[blue]%}git:(%{$fg[red]%}"\n'
        'ZSH_THEME_GIT_PROMPT_SUFFIX="%{$reset_color%} "\n'
        'ZSH_THEME_GIT_PROMPT_DIRTY="%{$fg[blue]%}) %{$fg[yellow]%}✗"\n'
        'ZSH_THEME_GIT_PROMPT_CLEAN="%{$fg[blue]%})"\n'
    ),
    "wezm+.zsh-theme": 'PROMPT="[wezm+] %~ > "\n',
    "rprompt_demo.zsh-theme": (
        'PROMPT="%{$fg[cyan]%}LEFT>%{$reset_color%} "\n'
        'RPROMPT="%{$fg[yellow]%}<RIGHT%{$reset_color%}"\n'
    ),
    "multiline_precmd.zsh-theme": (
        'precmd() { _MY_PRECMD="PRECMD_OK" }\n'
        "PROMPT=$'%{\\e[32m%}[$_MY_PRECMD]%{\\e[0m%}\\n> '\n"
    ),
    "nerdfont_demo.zsh-theme": 'PROMPT="\ue0b0 \uf07b %~ %# "\n',
    "osc_zle.zsh-theme": (
        "PROMPT=$'\\e]0;title\\a%{%}%{\\e[36m%}OSC_OK%{\\e[0m%}%{%G%} > '\n"
    ),
}

_CUSTOM_THEMES: dict[str, str] = {
    "my_custom.zsh-theme": 'PROMPT="CUSTOM:%~ %# "\n',
    "powerlevel10k/powerlevel10k.zsh-theme": 'PROMPT="P10K:%~ %# "\n',
}


def build_mock_omz(omz_root: Path) -> Path:
    """Create a fast, deterministic, offline mock Oh My Zsh directory tree."""
    (omz_root / "lib").mkdir(parents=True, exist_ok=True)
    (omz_root / "tools").mkdir(parents=True, exist_ok=True)
    (omz_root / "themes").mkdir(parents=True, exist_ok=True)
    (omz_root / "custom" / "themes").mkdir(parents=True, exist_ok=True)

    (omz_root / "oh-my-zsh.sh").write_text(_OMZ_SH, encoding="utf-8")
    (omz_root / "tools" / "check_for_upgrade.sh").write_text(
        "# no-op offline stub\n", encoding="utf-8"
    )
    for fname, content in _LIB_FILES.items():
        (omz_root / "lib" / fname).write_text(content, encoding="utf-8")

    for fname, content in _BUILTIN_THEMES.items():
        (omz_root / "themes" / fname).write_text(content, encoding="utf-8")

    for rel_path, content in _CUSTOM_THEMES.items():
        dest = omz_root / "custom" / "themes" / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")

    return omz_root


@pytest.fixture(autouse=True)
def isolate_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    """Isolate HOME, ZDOTDIR, XDG dirs, ZSH, ZSH_CUSTOM, and CWD for every test."""
    work_dir = tmp_path / "work"
    home_dir = tmp_path / "home"
    zdotdir = tmp_path / "zdotdir"
    xdg_cache = tmp_path / "xdg_cache"
    xdg_state = tmp_path / "xdg_state"
    xdg_config = tmp_path / "xdg_config"
    omz_dir = build_mock_omz(tmp_path / "oh-my-zsh")
    custom_dir = omz_dir / "custom"

    for directory in (
        work_dir,
        home_dir,
        zdotdir,
        xdg_cache,
        xdg_state,
        xdg_config,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    zshrc_path = zdotdir / ".zshrc"
    zshrc_path.write_text(
        'export ZSH="$ZSH"\n' 'ZSH_THEME="alpha"\n' 'source "$ZSH/oh-my-zsh.sh"\n',
        encoding="utf-8",
    )

    monkeypatch.chdir(work_dir)
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("ZDOTDIR", str(zdotdir))
    monkeypatch.setenv("XDG_CACHE_HOME", str(xdg_cache))
    monkeypatch.setenv("XDG_STATE_HOME", str(xdg_state))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_config))
    monkeypatch.setenv("ZSH", str(omz_dir))
    monkeypatch.setenv("ZSH_CUSTOM", str(custom_dir))
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("ZSH_THEME", raising=False)

    return SimpleNamespace(
        root=tmp_path,
        cwd=work_dir,
        home=home_dir,
        zdotdir=zdotdir,
        zshrc=zshrc_path,
        omz=omz_dir,
        custom=custom_dir,
        xdg_cache=xdg_cache,
        xdg_state=xdg_state,
        xdg_config=xdg_config,
    )


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block accidental real network calls unless explicitly mocked by a test."""
    import urllib.request

    import requests

    def _blocked(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Unexpected real network call in unit test")

    monkeypatch.setattr(requests, "get", _blocked)
    monkeypatch.setattr(requests.Session, "get", _blocked)
    monkeypatch.setattr(urllib.request, "urlopen", _blocked)


@pytest.fixture
def mock_omz(isolate_environment: SimpleNamespace) -> Path:
    """Return the isolated mock Oh My Zsh directory tree."""
    return isolate_environment.omz


@pytest.fixture
def sample_git_repo(tmp_path: Path) -> SimpleNamespace:
    """Create an isolated git repository with clean/dirty toggling."""
    git_bin = shutil.which("git")
    if git_bin is None:
        pytest.skip("git binary is not installed")

    repo_dir = tmp_path / "sample_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    readme = repo_dir / "README.md"
    readme.write_text("clean\n", encoding="utf-8")

    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    for cmd in (
        [git_bin, "init"],
        [git_bin, "symbolic-ref", "HEAD", "refs/heads/main"],
        [git_bin, "config", "user.name", "Test User"],
        [git_bin, "config", "user.email", "test@example.com"],
        [git_bin, "add", "README.md"],
        [git_bin, "commit", "--no-gpg-sign", "-m", "Initial commit"],
    ):
        subprocess.run(cmd, cwd=repo_dir, env=env, capture_output=True, check=True)

    def _set_dirty(dirty: bool) -> None:
        readme.write_text("clean\ndirty\n" if dirty else "clean\n", encoding="utf-8")

    return SimpleNamespace(path=repo_dir, set_dirty=_set_dirty)
