from __future__ import annotations

import argparse
import importlib.metadata
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

_DEFAULT_VERSION = "2.0.0"


def _ensure_repo_root() -> None:
    """Ensure repository root is on sys.path so `src.*` imports cleanly from any CWD."""
    repo_root = str(Path(__file__).resolve().parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def get_version() -> str:
    """Return installed package version or fallback version string."""
    try:
        return importlib.metadata.version("omyzsh-theme-pickerv2")
    except importlib.metadata.PackageNotFoundError:
        return _DEFAULT_VERSION


def configure_logging(log_file: str | Path | None = None) -> Path | None:
    """Configure file logging on demand without creating CWD files on import."""
    if log_file:
        target = Path(log_file)
    else:
        _ensure_repo_root()
        from src.main import get_xdg_state_dir

        target = get_xdg_state_dir() / "omz-preview.log"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(target, encoding="utf-8")
        handler.setLevel(logging.ERROR)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        pkg_logger = logging.getLogger("src")
        for existing in list(pkg_logger.handlers):
            pkg_logger.removeHandler(existing)
            existing.close()
        pkg_logger.setLevel(logging.ERROR)
        pkg_logger.addHandler(handler)
        return target
    except OSError:
        return None


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for omz-preview."""
    parser = argparse.ArgumentParser(
        prog="omz-preview",
        description="Discover, safely preview, and apply Oh My Zsh themes.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {get_version()}",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List discovered themes one per line and exit.",
    )
    parser.add_argument(
        "--theme",
        metavar="NAME",
        help="Preview (and apply unless --no-apply/--dry-run) a specific theme.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview .zshrc changes without modifying files.",
    )
    parser.add_argument(
        "--no-apply",
        action="store_true",
        help="Disable modifications to .zshrc.",
    )
    parser.add_argument(
        "--restore",
        action="store_true",
        help="Restore the most recent .zshrc backup and exit.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check environment dependencies (zsh, Oh My Zsh, Nerd Fonts, XDG).",
    )
    parser.add_argument(
        "--color-mode",
        choices=("auto", "truecolor", "256", "8", "mono"),
        default="auto",
        help="Terminal color output mode for previews (default: auto).",
    )
    parser.add_argument(
        "--log-file",
        metavar="PATH",
        help="Override error log file path (default: XDG state directory).",
    )
    return parser


def _run_check() -> int:
    _ensure_repo_root()
    from src.apply.engine import ApplyEngine
    from src.main import (
        create_discovery,
        detect_nerd_font_installed,
        get_xdg_cache_dir,
        get_xdg_state_dir,
    )

    discovery = create_discovery()
    apply_engine = ApplyEngine(discovery)
    zsh_bin = shutil.which("zsh")
    zsh_ver = "missing"
    if zsh_bin:
        try:
            proc = subprocess.run(
                [zsh_bin, "--version"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            zsh_ver = proc.stdout.strip() or zsh_bin
        except (OSError, subprocess.SubprocessError):
            zsh_ver = zsh_bin

    omz_path = Path(discovery.omz_path)
    try:
        custom_path = Path(discovery.custom_path)
    except AttributeError:
        env_custom = os.environ.get("ZSH_CUSTOM", "").strip()
        custom_path = Path(env_custom) if env_custom else omz_path / "custom"

    try:
        raw_zshrc_path = apply_engine._raw_zshrc_path()
    except AttributeError:
        zdotdir = os.environ.get("ZDOTDIR", "")
        raw_zshrc_path = (
            Path(zdotdir).expanduser() if zdotdir else Path.home()
        ) / ".zshrc"

    try:
        zshrc_path = apply_engine.resolve_zshrc_path()
    except AttributeError:
        zshrc_path = Path(apply_engine.zshrc_path)
    except OSError:
        zshrc_path = raw_zshrc_path

    nf_installed = detect_nerd_font_installed()
    nf_label = (
        "detected"
        if nf_installed is True
        else ("not detected" if nf_installed is False else "unknown")
    )

    print(f"zsh: {zsh_ver} ({zsh_bin or 'NOT FOUND'})")
    print(f"oh-my-zsh: {omz_path} ({'present' if omz_path.exists() else 'missing'})")
    print(
        f"custom_dir: {custom_path} ({'present' if custom_path.exists() else 'missing'})"
    )
    print(f"zshrc: {zshrc_path} ({'present' if zshrc_path.exists() else 'missing'})")
    if raw_zshrc_path.is_symlink():
        print(f"zshrc_target: {zshrc_path}")
    print(f"nerd_font: {nf_label}")
    print(f"xdg_state: {get_xdg_state_dir()}")
    print(f"xdg_cache: {get_xdg_cache_dir()}")
    return 0 if zsh_bin else 1


def _run_list() -> int:
    _ensure_repo_root()
    from src.main import create_discovery

    discovery = create_discovery()
    themes = set(discovery.scan_local_themes())
    try:
        themes.update(discovery.fetch_remote_themes())
    except (OSError, RuntimeError, ValueError) as exc:
        logger.warning("Remote theme listing failed: %s", exc)
    for name in sorted(themes):
        print(name)
    return 0


def _run_restore(dry_run: bool, no_apply: bool) -> int:
    if no_apply:
        print("Error: --restore cannot be combined with --no-apply.", file=sys.stderr)
        return 1
    _ensure_repo_root()
    from src.apply.engine import ApplyEngine
    from src.main import create_discovery

    discovery = create_discovery()
    apply_engine = ApplyEngine(discovery)
    try:
        msg = apply_engine.restore_latest_backup(dry_run=dry_run)
    except (
        OSError,
        RuntimeError,
        ValueError,
        LookupError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"Error restoring backup: {exc}", file=sys.stderr)
        return 1
    print(msg)
    if not dry_run:
        print("Run 'omz reload' or 'exec zsh' to reload your shell.")
    return 0


def _run_headless_theme(
    theme_name: str,
    *,
    dry_run: bool,
    no_apply: bool,
    color_mode: str,
) -> int:
    _ensure_repo_root()
    from rich.text import Text

    from src.apply.engine import ApplyEngine
    from src.main import _is_valid_theme_name, create_discovery
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager

    if not _is_valid_theme_name(theme_name):
        print(f"Error: Invalid theme name '{theme_name}'.", file=sys.stderr)
        return 1

    discovery = create_discovery()
    try:
        theme_path = discovery.get_theme_path(theme_name)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Error resolving theme '{theme_name}': {exc}", file=sys.stderr)
        return 1

    if theme_path is None or not Path(theme_path).is_file():
        print(f"Error: Theme '{theme_name}' not found.", file=sys.stderr)
        return 1

    sandbox = SandboxManager()
    preview_engine = PreviewEngine(sandbox, discovery)
    apply_engine = ApplyEngine(discovery)
    width = max(40, shutil.get_terminal_size((80, 24)).columns)

    try:
        sandbox.setup()
        result = preview_engine.generate_preview_details(
            theme_name,
            width=width,
            exit_code=0,
            dirty_git=True,
            color_mode=color_mode,
        )
    finally:
        try:
            sandbox.cleanup()
        except OSError as exc:
            logger.warning("Sandbox cleanup error: %s", exc)

    if result.error and not result.output:
        print(f"Error generating preview: {result.error}", file=sys.stderr)
        return 1

    rendered = (
        Text.from_ansi(result.output).plain if color_mode == "mono" else result.output
    )
    print(rendered)

    if no_apply:
        return 0

    try:
        msg = apply_engine.apply_theme(theme_name, dry_run=dry_run)
    except (
        OSError,
        RuntimeError,
        ValueError,
        LookupError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"Error applying theme '{theme_name}': {exc}", file=sys.stderr)
        return 1

    print(msg)
    if not dry_run:
        print("Run 'omz reload' or 'exec zsh' to reload your shell.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Main CLI and TUI entrypoint."""
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_file)

    if args.check:
        return _run_check()
    if args.list:
        return _run_list()
    if args.restore:
        return _run_restore(dry_run=args.dry_run, no_apply=args.no_apply)
    if args.theme is not None:
        return _run_headless_theme(
            args.theme,
            dry_run=args.dry_run,
            no_apply=args.no_apply,
            color_mode=args.color_mode,
        )

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(
            "Error: Interactive TUI requires a TTY terminal. "
            "Use --list, --theme, --check, or --help for non-interactive usage.",
            file=sys.stderr,
        )
        return 1

    _ensure_repo_root()
    from src.main import ThemePreviewApp

    app = ThemePreviewApp(
        dry_run=args.dry_run,
        no_apply=args.no_apply,
        color_mode=args.color_mode,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
