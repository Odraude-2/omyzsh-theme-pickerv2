#!/usr/bin/env python3
"""Isolated, fresh-subprocess benchmark suite for omyzsh-theme-pickerv2."""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import os
import resource
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

DEFAULT_THEMES = "robbyrussell,agnoster,bira,ys,bureau"

_MINIMAL_OMZ_SH = """# Minimal offline Oh My Zsh bootstrap for benchmarking
export ZSH="${ZSH:-$HOME/.oh-my-zsh}"
export ZSH_CUSTOM="${ZSH_CUSTOM:-$ZSH/custom}"
export ZSH_CACHE_DIR="${ZSH_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/oh-my-zsh}"
mkdir -p "$ZSH_CACHE_DIR" 2>/dev/null || true

for lib_file in "$ZSH"/lib/*.zsh(N); do
  source "$lib_file"
done

if [[ -n "$ZSH_THEME" ]]; then
  if [[ -f "$ZSH_CUSTOM/themes/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/themes/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH_CUSTOM/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH_CUSTOM/$ZSH_THEME.zsh-theme"
  elif [[ -f "$ZSH/themes/$ZSH_THEME.zsh-theme" ]]; then
    source "$ZSH/themes/$ZSH_THEME.zsh-theme"
  fi
fi
"""

_MINIMAL_LIB_FILES: dict[str, str] = {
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

_SAMPLE_THEMES: dict[str, str] = {
    "robbyrussell": (
        "PROMPT='%(?:%{$fg_bold[green]%}➜ :%{$fg_bold[red]%}➜ ) "
        "%{$fg[cyan]%}%c%{$reset_color%} $(git_prompt_info)'\n"
        'ZSH_THEME_GIT_PROMPT_PREFIX="%{$fg_bold[blue]%}git:(%{$fg[red]%}"\n'
        'ZSH_THEME_GIT_PROMPT_SUFFIX="%{$reset_color%} "\n'
        'ZSH_THEME_GIT_PROMPT_DIRTY="%{$fg[blue]%}) %{$fg[yellow]%}✗"\n'
        'ZSH_THEME_GIT_PROMPT_CLEAN="%{$fg[blue]%})"\n'
    ),
    "agnoster": (
        'PROMPT="%{$fg[blue]%}%n@%m %{$fg[cyan]%}%~ %{$reset_color%}$(git_prompt_info)  "\n'
    ),
    "bira": (
        "PROMPT=$'%{$fg[cyan]%}%n%{$reset_color%}@%m %{$fg[yellow]%}%~%{$reset_color%} "
        "$(git_prompt_info)\\n%# '\n"
    ),
    "ys": (
        "PROMPT=$'%{$fg[cyan]%}%#%{$reset_color%} %{$fg[green]%}%n%{$reset_color%} in "
        "%{$fg[yellow]%}%~%{$reset_color%} $(git_prompt_info)\\n$ '\n"
    ),
    "bureau": (
        'PROMPT="%{$fg[green]%}%n%{$reset_color%} %{$fg[cyan]%}%~%{$reset_color%} > "\n'
        'RPROMPT="%{$fg[yellow]%}$(git_prompt_info)%{$reset_color%}"\n'
    ),
}


def _count_open_fds() -> int | None:
    fd_dir = Path("/proc/self/fd")
    if not fd_dir.is_dir():
        return None
    try:
        return len(list(fd_dir.iterdir()))
    except OSError:
        return None


def _count_child_pids() -> int | None:
    task_dir = Path("/proc/self/task")
    if not task_dir.is_dir():
        return None
    pids: set[str] = set()
    try:
        for tid_dir in task_dir.iterdir():
            children_file = tid_dir / "children"
            if children_file.is_file():
                text = children_file.read_text(encoding="utf-8", errors="ignore")
                for tok in text.split():
                    if tok:
                        pids.add(tok)
    except OSError:
        return None
    return len(pids)


def _read_proc_status_kb() -> dict[str, int | None]:
    status_path = Path("/proc/self/status")
    result: dict[str, int | None] = {"vm_rss_kb": None, "vm_hwm_kb": None}
    if not status_path.is_file():
        return result
    try:
        for line in status_path.read_text(
            encoding="utf-8", errors="ignore"
        ).splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    result["vm_rss_kb"] = int(parts[1])
            elif line.startswith("VmHWM:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    result["vm_hwm_kb"] = int(parts[1])
    except OSError:
        pass
    return result


def _supports_cli_help(repo_root: Path) -> bool:
    """Inspect AST without executing cli.py/src.main to avoid launching TUI on baseline."""
    main_py = repo_root / "src" / "main.py"
    if not main_py.is_file():
        return False
    try:
        tree = ast.parse(main_py.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError):
        return False
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in ("main", "build_parser"):
            return True
    return False


def _prepare_isolated_omz(
    home_dir: Path,
    themes: list[str],
    real_home: Path,
) -> Path:
    """Create an isolated Oh My Zsh tree in home_dir/.oh-my-zsh without mutating host."""
    omz_dir = home_dir / ".oh-my-zsh"
    host_omz = real_home / ".oh-my-zsh"

    if host_omz.is_dir() and (host_omz / "lib").is_dir():
        omz_dir.mkdir(parents=True, exist_ok=True)
        for subdir in ("lib", "themes", "functions", "completions", "tools"):
            src = host_omz / subdir
            dst = omz_dir / subdir
            if src.is_dir():
                shutil.copytree(
                    src,
                    dst,
                    symlinks=False,
                    ignore_dangling_symlinks=True,
                    ignore=shutil.ignore_patterns(".git"),
                    dirs_exist_ok=True,
                )
        omz_sh = host_omz / "oh-my-zsh.sh"
        if omz_sh.is_file():
            shutil.copy2(omz_sh, omz_dir / "oh-my-zsh.sh")
    else:
        (omz_dir / "lib").mkdir(parents=True, exist_ok=True)
        (omz_dir / "themes").mkdir(parents=True, exist_ok=True)
        (omz_dir / "tools").mkdir(parents=True, exist_ok=True)
        (omz_dir / "oh-my-zsh.sh").write_text(_MINIMAL_OMZ_SH, encoding="utf-8")
        (omz_dir / "tools" / "check_for_upgrade.sh").write_text(
            "# offline benchmark stub\n", encoding="utf-8"
        )
        for fname, content in _MINIMAL_LIB_FILES.items():
            (omz_dir / "lib" / fname).write_text(content, encoding="utf-8")

    (omz_dir / "themes").mkdir(parents=True, exist_ok=True)
    (omz_dir / "custom" / "themes").mkdir(parents=True, exist_ok=True)

    for theme in themes:
        theme_file = omz_dir / "themes" / f"{theme}.zsh-theme"
        if not theme_file.is_file():
            content = _SAMPLE_THEMES.get(
                theme,
                f'PROMPT="%n@%m %~ [{theme}] %# "\n',
            )
            theme_file.write_text(content, encoding="utf-8")

    zshrc = home_dir / ".zshrc"
    zshrc.write_text(
        'export ZSH="$HOME/.oh-my-zsh"\n'
        'ZSH_THEME="robbyrussell"\n'
        'source "$ZSH/oh-my-zsh.sh"\n',
        encoding="utf-8",
    )
    return omz_dir


def _run_worker(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve()
    omz_dir = Path(args.omz_dir).resolve()
    cwd_dir = Path(args.cwd_dir).resolve()
    xdg_cache = Path(args.xdg_cache).resolve()
    sandbox_dir = Path(args.sandbox_dir).resolve()
    themes = [t.strip() for t in args.themes.split(",") if t.strip()]

    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    custom_themes_dir = omz_dir / "custom" / "themes"
    cwd_before = {p.name for p in cwd_dir.iterdir()} if cwd_dir.is_dir() else set()
    custom_before = (
        {p.name for p in custom_themes_dir.iterdir()}
        if custom_themes_dir.is_dir()
        else set()
    )

    tracemalloc.start()
    t0_import = time.perf_counter()
    import requests

    from src.apply.engine import ApplyEngine
    from src.main import ThemePreviewApp
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    cold_import_ms = (time.perf_counter() - t0_import) * 1000.0
    _ = (ApplyEngine, ThemePreviewApp)

    cwd_after_import = (
        {p.name for p in cwd_dir.iterdir()} if cwd_dir.is_dir() else set()
    )
    cwd_files_after_import = sorted(cwd_after_import - cwd_before)

    cli_help_supported = _supports_cli_help(repo_root)
    cli_help_ms: float | None = None
    if cli_help_supported:
        t0_cli = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, str(repo_root / "cli.py"), "--help"],
            cwd=str(cwd_dir),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        elapsed_cli = (time.perf_counter() - t0_cli) * 1000.0
        if proc.returncode == 0:
            cli_help_ms = elapsed_cli

    disc_params = inspect.signature(ThemeDiscovery.__init__).parameters
    if "omz_path" in disc_params:
        discovery = ThemeDiscovery(
            omz_path=omz_dir,
            custom_path=omz_dir / "custom",
            cache_dir=xdg_cache / "omz-theme-picker" / "themes",
        )
    else:
        discovery = ThemeDiscovery(cache_dir=str(xdg_cache / "omz-themes"))

    orig_requests_get = requests.get

    def _offline_get(*_args: Any, **_kwargs: Any) -> Any:
        raise requests.ConnectionError("benchmark-offline")

    requests.get = _offline_get  # type: ignore[assignment]
    try:
        t0_scan = time.perf_counter()
        if hasattr(discovery, "scan_local_themes"):
            discovered = discovery.scan_local_themes()
        elif "include_remote" in inspect.signature(discovery.scan_themes).parameters:
            discovered = discovery.scan_themes(include_remote=False)
        else:
            discovered = discovery.scan_themes()
        discovery_scan_ms = (time.perf_counter() - t0_scan) * 1000.0
    finally:
        requests.get = orig_requests_get  # type: ignore[assignment]

    sb_params = inspect.signature(SandboxManager.__init__).parameters
    if "omz_path" in sb_params:
        sandbox = SandboxManager(base_path=sandbox_dir, omz_path=omz_dir)
    else:
        sandbox = SandboxManager(base_path=str(sandbox_dir))

    cold_per_theme_ms: dict[str, float] = {}
    warm_per_theme_ms: dict[str, float] = {}
    cold_non_empty = 0
    warm_non_empty = 0
    cache_stats: dict[str, int] | None = None
    fds_before = _count_open_fds()
    children_before = _count_child_pids()

    sandbox.setup()
    try:
        preview = PreviewEngine(sandbox, discovery)
        if hasattr(preview, "clear_cache"):
            preview.clear_cache()

        t0_cold = time.perf_counter()
        for theme in themes:
            t_start = time.perf_counter()
            out = preview.generate_preview(theme)
            cold_per_theme_ms[theme] = (time.perf_counter() - t_start) * 1000.0
            if out and not out.startswith("Error:"):
                cold_non_empty += 1
        cold_preview_total_ms = (time.perf_counter() - t0_cold) * 1000.0

        t0_warm = time.perf_counter()
        for theme in themes:
            t_start = time.perf_counter()
            out = preview.generate_preview(theme)
            warm_per_theme_ms[theme] = (time.perf_counter() - t_start) * 1000.0
            if out and not out.startswith("Error:"):
                warm_non_empty += 1
        warm_preview_total_ms = (time.perf_counter() - t0_warm) * 1000.0

        if hasattr(preview, "cache_info"):
            cache_stats = dict(preview.cache_info())
    finally:
        sandbox.cleanup()

    fds_after = _count_open_fds()
    children_after = _count_child_pids()
    _, traced_peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    proc_mem = _read_proc_status_kb()
    ru_self = resource.getrusage(resource.RUSAGE_SELF)
    ru_child = resource.getrusage(resource.RUSAGE_CHILDREN)

    cwd_after = {p.name for p in cwd_dir.iterdir()} if cwd_dir.is_dir() else set()
    custom_after = (
        {p.name for p in custom_themes_dir.iterdir()}
        if custom_themes_dir.is_dir()
        else set()
    )

    fd_delta = (
        (fds_after - fds_before)
        if (fds_before is not None and fds_after is not None)
        else None
    )
    child_delta = (
        (children_after - children_before)
        if (children_before is not None and children_after is not None)
        else None
    )

    payload = {
        "cold_import_ms": round(cold_import_ms, 3),
        "cli_help_supported": cli_help_supported,
        "cli_help_ms": round(cli_help_ms, 3) if cli_help_ms is not None else None,
        "discovery_count": len(discovered),
        "discovery_scan_ms": round(discovery_scan_ms, 3),
        "cold_preview_total_ms": round(cold_preview_total_ms, 3),
        "cold_per_theme_ms": {k: round(v, 3) for k, v in cold_per_theme_ms.items()},
        "cold_non_empty": cold_non_empty,
        "warm_preview_total_ms": round(warm_preview_total_ms, 3),
        "warm_per_theme_ms": {k: round(v, 3) for k, v in warm_per_theme_ms.items()},
        "warm_non_empty": warm_non_empty,
        "cache_info": cache_stats,
        "tracemalloc_peak_kb": round(traced_peak_bytes / 1024.0, 2),
        "vm_rss_kb": proc_mem["vm_rss_kb"],
        "vm_hwm_kb": proc_mem["vm_hwm_kb"],
        "rusage_self_maxrss_kb": int(ru_self.ru_maxrss),
        "rusage_child_maxrss_kb": int(ru_child.ru_maxrss),
        "rusage_self_cpu_ms": round((ru_self.ru_utime + ru_self.ru_stime) * 1000.0, 3),
        "rusage_child_cpu_ms": round(
            (ru_child.ru_utime + ru_child.ru_stime) * 1000.0, 3
        ),
        "fds_before": fds_before,
        "fds_after": fds_after,
        "fd_delta": fd_delta,
        "child_pids_delta": child_delta,
        "cwd_files_after_import": cwd_files_after_import,
        "cwd_files_added": sorted(cwd_after - cwd_before),
        "omz_custom_files_added": sorted(custom_after - custom_before),
    }
    print(json.dumps(payload))
    return 0


def _summarize(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "min": round(min(values), 3),
        "median": round(statistics.median(values), 3),
        "mean": round(statistics.mean(values), 3),
        "max": round(max(values), 3),
    }


def _aggregate_trials(trials: list[dict[str, Any]]) -> dict[str, Any]:
    numeric_keys = [
        "cold_import_ms",
        "cli_help_ms",
        "discovery_scan_ms",
        "cold_preview_total_ms",
        "warm_preview_total_ms",
        "tracemalloc_peak_kb",
        "vm_rss_kb",
        "vm_hwm_kb",
        "rusage_self_maxrss_kb",
        "rusage_child_maxrss_kb",
        "rusage_self_cpu_ms",
        "rusage_child_cpu_ms",
        "fd_delta",
        "child_pids_delta",
    ]
    summary: dict[str, Any] = {}
    for key in numeric_keys:
        vals = [float(t[key]) for t in trials if t.get(key) is not None]
        summary[key] = _summarize(vals)

    summary["cli_help_supported"] = any(t.get("cli_help_supported") for t in trials)
    summary["max_cwd_files_added"] = max(
        len(t.get("cwd_files_added", [])) for t in trials
    )
    summary["max_omz_custom_files_added"] = max(
        len(t.get("omz_custom_files_added", [])) for t in trials
    )
    return summary


def _run_benchmark(
    repo_root: Path,
    runs: int,
    themes: list[str],
) -> dict[str, Any]:
    real_home = Path(os.path.expanduser("~")).resolve()
    script_path = Path(__file__).resolve()
    trials: list[dict[str, Any]] = []

    for run_idx in range(1, runs + 1):
        with tempfile.TemporaryDirectory(prefix="omz-bench-") as tmp_str:
            tmp_dir = Path(tmp_str)
            home_dir = tmp_dir / "home"
            cwd_dir = tmp_dir / "cwd"
            xdg_cache = tmp_dir / "xdg_cache"
            xdg_state = tmp_dir / "xdg_state"
            sandbox_dir = tmp_dir / "sandbox"

            for d in (home_dir, cwd_dir, xdg_cache, xdg_state, sandbox_dir):
                d.mkdir(parents=True, exist_ok=True)

            omz_dir = _prepare_isolated_omz(home_dir, themes, real_home)

            env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": str(home_dir),
                "ZDOTDIR": str(home_dir),
                "ZSH": str(omz_dir),
                "ZSH_CUSTOM": str(omz_dir / "custom"),
                "XDG_CACHE_HOME": str(xdg_cache),
                "XDG_STATE_HOME": str(xdg_state),
                "PYTHONPATH": str(repo_root),
                "TERM": "xterm-256color",
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
            }

            cmd = [
                sys.executable,
                str(script_path),
                "--_worker",
                "--repo-root",
                str(repo_root),
                "--_omz-dir",
                str(omz_dir),
                "--_cwd-dir",
                str(cwd_dir),
                "--_xdg-cache",
                str(xdg_cache),
                "--_sandbox-dir",
                str(sandbox_dir),
                "--themes",
                ",".join(themes),
            ]
            proc = subprocess.run(
                cmd,
                env=env,
                cwd=str(cwd_dir),
                capture_output=True,
                text=True,
                check=True,
            )
            trial_data = json.loads(proc.stdout.strip().splitlines()[-1])
            trial_data["run"] = run_idx
            trials.append(trial_data)

    return {
        "repo_root": str(repo_root),
        "python_version": sys.version.split()[0],
        "runs": runs,
        "themes": themes,
        "summary": _aggregate_trials(trials),
        "trials": trials,
    }


def _format_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Benchmark Report",
        "",
        f"- Repo root: `{report['repo_root']}`",
        f"- Python: `{report['python_version']}`",
        f"- Runs (fresh subprocess per trial): `{report['runs']}`",
        f"- Themes: `{', '.join(report['themes'])}`",
        "",
        "| Metric | Min | Median | Mean | Max |",
        "|---|---:|---:|---:|---:|",
    ]
    rows = [
        ("Cold import (ms)", "cold_import_ms"),
        ("CLI `--help` (ms)", "cli_help_ms"),
        ("Local discovery scan (ms)", "discovery_scan_ms"),
        ("Cold 5-theme preview (ms)", "cold_preview_total_ms"),
        ("Warm 5-theme preview (ms)", "warm_preview_total_ms"),
        ("Python tracemalloc peak (KB)", "tracemalloc_peak_kb"),
        ("Worker VmRSS (KB)", "vm_rss_kb"),
        ("Worker VmHWM (KB)", "vm_hwm_kb"),
        ("Child max RSS (KB)", "rusage_child_maxrss_kb"),
        ("FD delta", "fd_delta"),
        ("Child PID delta", "child_pids_delta"),
    ]
    for label, key in rows:
        stat = summary.get(key)
        if stat is None:
            lines.append(f"| {label} | n/a | n/a | n/a | n/a |")
        else:
            lines.append(
                f"| {label} | {stat['min']} | {stat['median']} | "
                f"{stat['mean']} | {stat['max']} |"
            )

    lines.extend(
        [
            "",
            f"- `cli_help_supported`: `{summary['cli_help_supported']}`",
            f"- `max_cwd_files_added`: `{summary['max_cwd_files_added']}`",
            f"- `max_omz_custom_files_added`: `{summary['max_omz_custom_files_added']}`",
        ]
    )
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run isolated startup, discovery, preview, and resource benchmarks."
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=3,
        help="Number of independent fresh-subprocess trials (default: 3).",
    )
    parser.add_argument(
        "--themes",
        default=DEFAULT_THEMES,
        help=f"Comma-separated theme names (default: {DEFAULT_THEMES}).",
    )
    parser.add_argument(
        "--format",
        choices=("both", "markdown", "json"),
        default="both",
        help="Output format (default: both).",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write full JSON benchmark report.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root to benchmark.",
    )
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_omz-dir", dest="omz_dir", help=argparse.SUPPRESS)
    parser.add_argument("--_cwd-dir", dest="cwd_dir", help=argparse.SUPPRESS)
    parser.add_argument("--_xdg-cache", dest="xdg_cache", help=argparse.SUPPRESS)
    parser.add_argument("--_sandbox-dir", dest="sandbox_dir", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args._worker:
        return _run_worker(args)

    if args.runs < 1:
        parser.error("--runs must be >= 1")

    themes = [t.strip() for t in args.themes.split(",") if t.strip()]
    if not themes:
        parser.error("--themes must contain at least one theme name")

    report = _run_benchmark(
        repo_root=args.repo_root.resolve(),
        runs=args.runs,
        themes=themes,
    )

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.format in ("markdown", "both"):
        print(_format_markdown(report))
    if args.format == "both":
        print()
    if args.format in ("json", "both"):
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
