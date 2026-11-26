from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import inspect
import logging
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
)
from textual.worker import get_current_worker

from .apply.engine import ApplyEngine
from .sandbox.manager import SandboxManager
from .themes.discovery import ThemeDiscovery

try:
    from .preview.engine import PreviewEngine, PreviewResult
except ImportError:
    from .preview.engine import PreviewEngine

    @dataclass
    class PreviewResult:
        """Fallback preview result compatible with M2 PreviewEngine."""

        output: str
        prompt: str = ""
        rprompt: str = ""
        error: str | None = None
        uses_nerd_font: bool = False
        cached: bool = False
        elapsed_ms: float = 0.0


try:
    from .preview.fonts import (
        contains_nerd_font_glyphs,
        detect_nerd_font_installed,
        theme_uses_nerd_fonts,
    )
except ImportError:

    def contains_nerd_font_glyphs(text: str) -> bool:
        return False

    def theme_uses_nerd_fonts(theme_path: Path | None) -> bool:
        return False

    def detect_nerd_font_installed() -> bool | None:
        return None


logger = logging.getLogger(__name__)

_DEFAULT_VERSION = "0.2.0"
_ZSH_THEME_RE = re.compile(r'^\s*ZSH_THEME\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s#]+))')


def get_version() -> str:
    """Return installed package version or fallback version string."""
    try:
        return importlib.metadata.version("omyzsh-theme-pickerv2")
    except importlib.metadata.PackageNotFoundError:
        return _DEFAULT_VERSION


def get_xdg_state_dir() -> Path:
    """Return XDG state directory for omz-theme-picker."""
    raw = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(raw) if raw else Path.home() / ".local" / "state"
    return base / "omz-theme-picker"


def get_xdg_cache_dir() -> Path:
    """Return XDG cache directory for omz-theme-picker."""
    raw = os.environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(raw) if raw else Path.home() / ".cache"
    return base / "omz-theme-picker"


def get_favorites_path() -> Path:
    """Return default favorites persistence file path."""
    return get_xdg_state_dir() / "favorites.txt"


def configure_logging(log_file: str | Path | None = None) -> Path | None:
    """Configure file logging on demand without creating CWD files on import."""
    target = Path(log_file) if log_file else get_xdg_state_dir() / "omz-preview.log"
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


def load_favorites(path: Path) -> set[str]:
    """Load favorite theme names from disk."""
    if not path.exists():
        return set()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return set()
    return {
        line.strip()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    }


def save_favorites(path: Path, favorites: set[str]) -> None:
    """Persist favorite theme names atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(sorted(favorites)) + ("\n" if favorites else "")
    fd, tmp_name = tempfile.mkstemp(
        prefix=".favorites_",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _is_valid_theme_name(theme_name: str) -> bool:
    """Reject empty names and path-traversal attempts."""
    if not theme_name or theme_name.startswith("/") or "\\" in theme_name:
        return False
    parts = Path(theme_name).parts
    return bool(parts) and ".." not in parts and "." not in parts


def _make_discovery() -> ThemeDiscovery:
    """Create ThemeDiscovery avoiding CWD .cache pollution on legacy main."""
    try:
        sig = inspect.signature(ThemeDiscovery.__init__)
        param = sig.parameters.get("cache_dir")
        if param is not None and param.default == ".cache/themes":
            return ThemeDiscovery(cache_dir=str(get_xdg_cache_dir() / "themes"))
    except (TypeError, ValueError):
        pass
    return ThemeDiscovery()


def _omz_and_custom_dirs(discovery: Any) -> tuple[Path, Path]:
    """Resolve OMZ and custom themes directories from discovery or env."""
    omz_path = Path(
        getattr(
            discovery,
            "omz_path",
            os.environ.get("ZSH") or str(Path.home() / ".oh-my-zsh"),
        )
    )
    custom_attr = getattr(discovery, "custom_path", None)
    if custom_attr is not None:
        custom_path = Path(custom_attr)
    else:
        env_custom = os.environ.get("ZSH_CUSTOM", "").strip()
        custom_path = Path(env_custom) if env_custom else omz_path / "custom"
    return omz_path, custom_path


def _scan_local_themes(discovery: Any) -> list[str]:
    """Scan locally installed themes without blocking on network requests."""
    if hasattr(discovery, "scan_local_themes"):
        return sorted(set(discovery.scan_local_themes()))

    omz_path, custom_path = _omz_and_custom_dirs(discovery)
    found: set[str] = set()

    std_dir = omz_path / "themes"
    if std_dir.is_dir():
        for file_path in std_dir.glob("*.zsh-theme"):
            found.add(file_path.stem)

    custom_themes_dir = custom_path / "themes"
    if custom_themes_dir.is_dir():
        for file_path in custom_themes_dir.glob("*.zsh-theme"):
            found.add(file_path.stem)
        for sub_dir in custom_themes_dir.iterdir():
            if sub_dir.is_dir():
                nested = sub_dir / f"{sub_dir.name}.zsh-theme"
                if nested.is_file():
                    found.add(f"{sub_dir.name}/{sub_dir.name}")
                for file_path in sub_dir.glob("*.zsh-theme"):
                    if file_path.stem == sub_dir.name:
                        found.add(sub_dir.name)
                    else:
                        found.add(f"{sub_dir.name}/{file_path.stem}")

    return sorted(found)


def _fetch_remote_themes(discovery: Any, force: bool = False) -> list[str]:
    """Fetch remote themes using M1 contract or legacy scan_themes fallback."""
    if hasattr(discovery, "fetch_remote_themes"):
        try:
            sig = inspect.signature(discovery.fetch_remote_themes)
            if "force" in sig.parameters:
                return list(discovery.fetch_remote_themes(force=force))
        except (TypeError, ValueError):
            pass
        return list(discovery.fetch_remote_themes())
    return list(discovery.scan_themes())


def _find_local_theme_file(discovery: Any, theme_name: str) -> Path | None:
    """Locate an already-present theme file without triggering network download."""
    if not _is_valid_theme_name(theme_name):
        return None
    omz_path, custom_path = _omz_and_custom_dirs(discovery)
    candidates = [
        custom_path / "themes" / f"{theme_name}.zsh-theme",
        custom_path / "themes" / theme_name / f"{theme_name}.zsh-theme",
        omz_path / "themes" / f"{theme_name}.zsh-theme",
    ]
    cache_dir = getattr(discovery, "cache_dir", None)
    if cache_dir is not None:
        candidates.append(Path(cache_dir) / f"{theme_name}.zsh-theme")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _get_theme_source(discovery: Any, theme_name: str) -> str:
    """Return 'builtin', 'custom', 'remote', or 'missing' without network."""
    if hasattr(discovery, "get_theme_source"):
        return str(discovery.get_theme_source(theme_name))

    omz_path, custom_path = _omz_and_custom_dirs(discovery)
    if (custom_path / "themes" / f"{theme_name}.zsh-theme").is_file() or (
        custom_path / "themes" / theme_name / f"{theme_name}.zsh-theme"
    ).is_file():
        return "custom"
    if (omz_path / "themes" / f"{theme_name}.zsh-theme").is_file():
        return "builtin"
    return "remote"


def _is_theme_cached(discovery: Any, theme_name: str) -> bool:
    """Return True if a remote theme is already cached locally."""
    if hasattr(discovery, "is_cached"):
        return bool(discovery.is_cached(theme_name))
    cache_dir = getattr(discovery, "cache_dir", None)
    if cache_dir is not None and _is_valid_theme_name(theme_name):
        return (Path(cache_dir) / f"{theme_name}.zsh-theme").is_file()
    return False


def _get_theme_metadata(discovery: Any, theme_name: str) -> dict[str, bool]:
    """Return static theme metadata without triggering HTTP downloads."""
    if hasattr(discovery, "get_theme_metadata"):
        return dict(discovery.get_theme_metadata(theme_name))
    local_file = _find_local_theme_file(discovery, theme_name)
    return {"uses_nerd_font": theme_uses_nerd_fonts(local_file)}


def _resolve_zshrc_path(apply_engine: Any) -> Path:
    """Resolve target .zshrc path honoring ZDOTDIR and symlinks."""
    if hasattr(apply_engine, "resolve_zshrc_path"):
        return Path(apply_engine.resolve_zshrc_path())
    raw = getattr(apply_engine, "zshrc_path", None)
    if raw is not None:
        return Path(raw)
    zdotdir = os.environ.get("ZDOTDIR", "").strip()
    return (Path(zdotdir) if zdotdir else Path.home()) / ".zshrc"


def _get_current_theme(apply_engine: Any) -> str | None:
    """Read the currently configured ZSH_THEME from .zshrc."""
    if hasattr(apply_engine, "get_current_theme"):
        return apply_engine.get_current_theme()
    zshrc = _resolve_zshrc_path(apply_engine)
    if not zshrc.exists():
        return None
    try:
        lines = zshrc.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        match = _ZSH_THEME_RE.match(line)
        if match:
            return match.group(1) or match.group(2) or match.group(3)
    return None


def _preview_diff(apply_engine: Any, theme_name: str) -> str:
    """Generate a concise .zshrc diff preview for confirmation."""
    if hasattr(apply_engine, "preview_diff"):
        return str(apply_engine.preview_diff(theme_name))
    zshrc = _resolve_zshrc_path(apply_engine)
    current = _get_current_theme(apply_engine)
    old_line = f'ZSH_THEME="{current}"' if current is not None else "<unset>"
    new_line = f'ZSH_THEME="{theme_name}"'
    return f"Target: {zshrc}\n- {old_line}\n+ {new_line}"


def _apply_theme(apply_engine: Any, theme_name: str, dry_run: bool = False) -> str:
    """Apply theme or return dry-run diff safely across M1 and legacy engines."""
    try:
        sig = inspect.signature(apply_engine.apply_theme)
        params = sig.parameters
        supports_dry_run = "dry_run" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        supports_dry_run = False

    if supports_dry_run:
        return str(apply_engine.apply_theme(theme_name, dry_run=dry_run))
    if dry_run:
        return _preview_diff(apply_engine, theme_name)
    return str(apply_engine.apply_theme(theme_name))


def _restore_latest_backup(apply_engine: Any) -> str:
    """Restore the most recent .zshrc backup."""
    if hasattr(apply_engine, "restore_latest_backup"):
        return str(apply_engine.restore_latest_backup())

    zshrc = _resolve_zshrc_path(apply_engine)
    resolved = zshrc.resolve() if zshrc.exists() else zshrc
    backups = sorted(
        resolved.parent.glob(f"{resolved.name}.backup_*"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not backups:
        raise FileNotFoundError(f"No backups found for {resolved}")
    latest = backups[0]
    shutil.copy2(latest, resolved)
    return f"Restored {resolved} from {latest.name}"


def _generate_preview_details(
    preview_engine: Any,
    theme_name: str,
    width: int,
    exit_code: int,
    dirty_git: bool,
    color_mode: str,
) -> PreviewResult:
    """Render theme preview using M2 generate_preview_details or fallback."""
    if hasattr(preview_engine, "generate_preview_details"):
        res = preview_engine.generate_preview_details(
            theme_name,
            width=width,
            exit_code=exit_code,
            dirty_git=dirty_git,
            color_mode=color_mode,
        )
        return PreviewResult(
            output=str(getattr(res, "output", "")),
            prompt=str(getattr(res, "prompt", "")),
            rprompt=str(getattr(res, "rprompt", "")),
            error=getattr(res, "error", None),
            uses_nerd_font=bool(getattr(res, "uses_nerd_font", False)),
            cached=bool(getattr(res, "cached", False)),
            elapsed_ms=float(getattr(res, "elapsed_ms", 0.0)),
        )

    kwargs: dict[str, Any] = {}
    try:
        params = inspect.signature(preview_engine.generate_preview).parameters
        accepts_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        candidates = {
            "width": width,
            "exit_code": exit_code,
            "dirty_git": dirty_git,
            "color_mode": color_mode,
        }
        for key, value in candidates.items():
            if accepts_kw or key in params:
                kwargs[key] = value
    except (TypeError, ValueError):
        pass

    output = str(preview_engine.generate_preview(theme_name, **kwargs))
    error = output if output.startswith("Error:") else None
    return PreviewResult(
        output="" if error else output,
        error=error,
        uses_nerd_font=contains_nerd_font_glyphs(output),
    )


class ThemeItem(ListItem):
    """ListItem storing theme_name safely without invalid DOM IDs."""

    def __init__(self, label: str, theme_name: str) -> None:
        super().__init__(Label(label, markup=False))
        self.theme_name = theme_name

    def update_label(self, label: str) -> None:
        self.query_one(Label).update(label)


class ThemeListView(ListView):
    """ListView with explicit Enter binding so Apply appears in Footer once."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("enter", "select_cursor", "Apply", show=True),
        Binding("up", "cursor_up", "Up", show=False),
        Binding("down", "cursor_down", "Down", show=False),
    ]


class ConfirmApplyModal(ModalScreen[bool]):
    """Confirmation dialog shown before modifying .zshrc."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("y", "confirm", "Yes"),
        Binding("n", "cancel", "No"),
        Binding("escape", "cancel", "Cancel"),
    ]

    CSS = """
    ConfirmApplyModal {
        align: center middle;
    }

    #confirm_dialog {
        width: 76;
        max-width: 90%;
        height: auto;
        max-height: 85%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    #confirm_title {
        text-style: bold;
        color: $primary;
        margin-bottom: 1;
    }

    #confirm_diff {
        background: $surface-darken-1;
        border: solid $primary-darken-2;
        padding: 1;
        margin: 1 0;
        max-height: 12;
        overflow-y: auto;
    }

    #confirm_buttons {
        height: auto;
        align-horizontal: right;
        margin-top: 1;
    }

    #confirm_buttons Button {
        margin-left: 1;
    }
    """

    def __init__(
        self,
        theme_name: str,
        zshrc_path: Path,
        source: str,
        cached: bool,
        diff_text: str,
        dry_run: bool = False,
    ) -> None:
        super().__init__()
        self.theme_name = theme_name
        self.zshrc_path = zshrc_path
        self.source = source
        self.cached = cached
        self.diff_text = diff_text
        self.dry_run = dry_run

    def compose(self) -> ComposeResult:
        mode_title = "Dry-Run Apply" if self.dry_run else "Apply Theme"
        remote_note = (
            " (will download from remote first)"
            if self.source == "remote" and not self.cached
            else ""
        )
        backup_note = (
            "Dry-run mode: no files will be modified."
            if self.dry_run
            else f"A timestamped backup of {self.zshrc_path} will be created first."
        )
        with Vertical(id="confirm_dialog"):
            yield Label(
                f"{mode_title}: {self.theme_name}", id="confirm_title", markup=False
            )
            yield Static(
                f"Source: {self.source}{remote_note}\nTarget: {self.zshrc_path}\n{backup_note}",
                markup=False,
            )
            yield Static(self.diff_text, id="confirm_diff", markup=False)
            with Horizontal(id="confirm_buttons"):
                yield Button(
                    "Dry-Run" if self.dry_run else "Apply",
                    id="confirm",
                    variant="primary",
                )
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#confirm", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class ConfirmRestoreModal(ModalScreen[bool]):
    """Confirmation dialog before restoring the latest .zshrc backup."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("y", "confirm", "Yes"),
        Binding("n", "cancel", "No"),
        Binding("escape", "cancel", "Cancel"),
    ]

    CSS = """
    ConfirmRestoreModal {
        align: center middle;
    }

    #restore_dialog {
        width: 66;
        max-width: 90%;
        height: auto;
        background: $surface;
        border: thick $warning;
        padding: 1 2;
    }

    #restore_title {
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }

    #restore_buttons {
        height: auto;
        align-horizontal: right;
        margin-top: 1;
    }

    #restore_buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, zshrc_path: Path, dry_run: bool = False) -> None:
        super().__init__()
        self.zshrc_path = zshrc_path
        self.dry_run = dry_run

    def compose(self) -> ComposeResult:
        with Vertical(id="restore_dialog"):
            yield Label("Restore Latest Backup", id="restore_title", markup=False)
            note = (
                f"Dry-run mode: restore of {self.zshrc_path} will be simulated only."
                if self.dry_run
                else f"Restore the newest backup over {self.zshrc_path}?"
            )
            yield Static(note, markup=False)
            with Horizontal(id="restore_buttons"):
                yield Button("Restore", id="confirm", variant="warning")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#confirm", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class HelpModal(ModalScreen[None]):
    """Modal displaying all keybindings, badges, and shell reload guidance."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close"),
        Binding("question_mark", "close", "Close"),
    ]

    CSS = """
    HelpModal {
        align: center middle;
    }

    #help_dialog {
        width: 72;
        max-width: 90%;
        height: auto;
        max-height: 88%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    #help_title {
        text-style: bold;
        color: $primary;
        margin-bottom: 1;
    }

    #help_body {
        overflow-y: auto;
        max-height: 24;
    }

    #help_buttons {
        height: auto;
        align-horizontal: right;
        margin-top: 1;
    }
    """

    _HELP_TEXT = """Navigation:
  j / Down        Move down one theme
  k / Up          Move up one theme
  g / Home        Jump to first theme
  G / End         Jump to last theme
  PgUp / PgDn     Jump by page
  r               Jump to a random theme
  c               Jump to current active theme

Search & Filters:
  /               Focus live search input
  Enter (search)  Return focus to theme list
  Esc             Clear search and focus theme list
  t               Cycle filter: All -> Installed -> Favorites -> No-NF
  f               Toggle favorite (saved in XDG state)

Preview & Actions:
  s               Toggle simulated exit status (0 / 1)
  d               Toggle simulated git repo state (dirty / clean)
  Enter (list)    Open confirmation modal & apply theme
  u               Restore latest .zshrc backup
  ?               Show this help dialog
  q               Quit

Badges:
  ★ (active)      Currently set in .zshrc
  ♥               Saved favorite
  [NF]            Uses Nerd Font / Powerline glyphs

After applying a theme, reload your shell with:
  omz reload   or   exec zsh"""

    def compose(self) -> ComposeResult:
        with Vertical(id="help_dialog"):
            yield Label("omz-preview Help", id="help_title", markup=False)
            yield Static(self._HELP_TEXT, id="help_body", markup=False)
            with Horizontal(id="help_buttons"):
                yield Button("Close", id="close", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)


class ThemePreviewApp(App[None]):
    """ZSH Theme Preview TUI."""

    FILTER_MODES: ClassVar[tuple[str, ...]] = (
        "all",
        "installed",
        "favorites",
        "no_nf",
    )
    FILTER_LABELS: ClassVar[dict[str, str]] = {
        "all": "All",
        "installed": "Installed",
        "favorites": "Favorites",
        "no_nf": "No-NF",
    }

    CSS = """
    Screen {
        background: $surface;
    }

    #nf_banner {
        height: auto;
        padding: 0 1;
        background: $warning-darken-2;
        color: $text;
        display: none;
    }

    #nf_banner.visible {
        display: block;
    }

    #nf_banner.detected {
        background: $primary-darken-2;
    }

    #main_container {
        layout: horizontal;
        height: 1fr;
    }

    #sidebar {
        width: 36;
        height: 100%;
        background: $surface;
        border-right: vkey $primary;
    }

    #search_input {
        margin: 0 1;
    }

    #theme_count {
        padding: 0 1;
        color: $text-muted;
        height: auto;
    }

    #theme_list {
        height: 1fr;
        scrollbar-gutter: stable;
    }

    #preview_container {
        height: 100%;
        width: 1fr;
        padding: 0 1;
        background: black;
        color: white;
    }

    #preview_meta {
        height: auto;
        color: $text-muted;
        border-bottom: solid $primary-darken-2;
        padding: 0 0 1 0;
    }

    #preview_output {
        height: 1fr;
        width: 1fr;
        padding: 1 0;
    }

    ListItem {
        padding: 0 1;
        color: $text;
    }

    ListItem:hover {
        background: $boost;
    }

    Header {
        background: $surface-darken-1;
        color: $text-muted;
        dock: top;
        height: 1;
    }

    Footer {
        background: $surface-darken-1;
        color: $text-muted;
        dock: bottom;
        height: 1;
    }

    Label.header {
        background: $surface;
        color: $primary;
        text-style: bold;
        padding: 0 1;
        border-bottom: solid $primary;
    }
    """

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("q", "quit", "Quit"),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("g,home", "cursor_top", "Top", show=False),
        Binding("G,end", "cursor_bottom", "Bottom", show=False),
        Binding("pageup", "page_up", "PgUp", show=False),
        Binding("pagedown", "page_down", "PgDn", show=False),
        Binding("slash", "focus_search", "Search"),
        Binding("escape", "clear_or_focus_list", "Clear", show=False),
        Binding("t", "cycle_filter", "Filter"),
        Binding("f", "toggle_favorite", "Fav"),
        Binding("r", "random_theme", "Random", show=False),
        Binding("c", "jump_current", "Current", show=False),
        Binding("s", "toggle_exit_code", "Exit 0/1"),
        Binding("d", "toggle_dirty_git", "Git Dirty"),
        Binding("u", "restore_backup", "Undo"),
        Binding("question_mark", "show_help", "Help"),
    ]

    def __init__(
        self,
        discovery: ThemeDiscovery | None = None,
        sandbox: SandboxManager | None = None,
        preview_engine: PreviewEngine | None = None,
        apply_engine: ApplyEngine | None = None,
        dry_run: bool = False,
        no_apply: bool = False,
        color_mode: str = "auto",
        favorites_path: Path | str | None = None,
        fetch_remote: bool = True,
    ) -> None:
        super().__init__()
        self.sandbox = sandbox if sandbox is not None else SandboxManager()
        self.discovery = discovery if discovery is not None else _make_discovery()
        self.preview_engine = (
            preview_engine
            if preview_engine is not None
            else PreviewEngine(self.sandbox, self.discovery)
        )
        self.apply_engine = (
            apply_engine if apply_engine is not None else ApplyEngine(self.discovery)
        )
        self.dry_run = dry_run
        self.no_apply = no_apply
        self.color_mode = color_mode
        self.favorites_path = (
            Path(favorites_path) if favorites_path is not None else get_favorites_path()
        )
        self.fetch_remote = fetch_remote

        self.themes: list[str] = []
        self.filtered_themes: list[str] = []
        self.favorites: set[str] = load_favorites(self.favorites_path)
        self.active_theme: str | None = _get_current_theme(self.apply_engine)
        self.exit_code: int = 0
        self.dirty_git: bool = True
        self.filter_index: int = 0
        self.search_query: str = ""

        self._preview_timer: Timer | None = None
        self._nerd_font_installed: bool | None = None
        self._metadata_cache: dict[str, dict[str, bool]] = {}
        self._runtime_nf_themes: set[str] = set()
        self._remote_loading: bool = False
        self._apply_in_progress: bool = False
        self._list_rebuild_seq: int = 0

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header()
        yield Static("", id="nf_banner", markup=False)
        with Horizontal(id="main_container"):
            with Vertical(id="sidebar"):
                yield Label("Themes", classes="header")
                yield Input(placeholder="/ Search themes...", id="search_input")
                yield Label("", id="theme_count", markup=False)
                yield ThemeListView(id="theme_list")
            with Vertical(id="preview_container"):
                yield Label("Preview", classes="header")
                yield Static("", id="preview_meta", markup=False)
                yield Static("", id="preview_output", expand=True)
        yield Footer()

    async def on_mount(self) -> None:
        """Load local themes immediately and start background workers."""
        self.sandbox.setup()
        self.themes = _scan_local_themes(self.discovery)
        await self._rebuild_list(preferred_theme=self.active_theme)
        self.query_one("#theme_list", ThemeListView).focus()

        self.run_worker(
            self._detect_nerd_font_task(),
            exclusive=True,
            group="font_check",
        )
        if self.fetch_remote:
            self._remote_loading = True
            self._update_theme_count()
            self.run_worker(
                self._fetch_remote_task(),
                exclusive=True,
                group="remote",
            )

    def on_unmount(self) -> None:
        """Cancel pending timers and clean up sandbox on exit."""
        if self._preview_timer is not None:
            self._preview_timer.stop()
            self._preview_timer = None
        try:
            self.sandbox.cleanup()
        except OSError as exc:
            logger.warning("Sandbox cleanup error: %s", exc)

    def _current_filter_mode(self) -> str:
        return self.FILTER_MODES[self.filter_index]

    def _is_nerd_font_theme(self, theme_name: str) -> bool:
        if theme_name in self._runtime_nf_themes:
            return True
        if theme_name not in self._metadata_cache:
            self._metadata_cache[theme_name] = _get_theme_metadata(
                self.discovery, theme_name
            )
        return bool(self._metadata_cache[theme_name].get("uses_nerd_font", False))

    def _format_item_label(self, theme_name: str) -> str:
        badges: list[str] = []
        if theme_name == self.active_theme:
            badges.append("★ (active)")
        if theme_name in self.favorites:
            badges.append("♥")
        if self._is_nerd_font_theme(theme_name):
            badges.append("[NF]")
        return f"{theme_name} {' '.join(badges)}" if badges else theme_name

    def _compute_filtered_themes(self) -> list[str]:
        mode = self._current_filter_mode()
        query = self.search_query.strip().lower()
        result: list[str] = []
        for name in self.themes:
            if query and query not in name.lower():
                continue
            if mode == "installed" and _get_theme_source(self.discovery, name) not in (
                "builtin",
                "custom",
            ):
                continue
            if mode == "favorites" and name not in self.favorites:
                continue
            if mode == "no_nf" and self._is_nerd_font_theme(name):
                continue
            result.append(name)
        return result

    def _update_theme_count(self) -> None:
        if not self.is_mounted:
            return
        mode_label = self.FILTER_LABELS[self._current_filter_mode()]
        suffix = " (loading remote...)" if self._remote_loading else ""
        text = f"{len(self.filtered_themes)}/{len(self.themes)} [{mode_label}]{suffix}"
        self.query_one("#theme_count", Label).update(text)

    def _get_highlighted_theme(self) -> str | None:
        if not self.is_mounted:
            return None
        list_view = self.query_one("#theme_list", ThemeListView)
        child = list_view.highlighted_child
        if isinstance(child, ThemeItem):
            return child.theme_name
        return None

    async def _rebuild_list(
        self,
        *,
        preserve_selection: bool = False,
        preferred_theme: str | None = None,
    ) -> None:
        self._list_rebuild_seq += 1
        seq = self._list_rebuild_seq
        target_theme = preferred_theme or (
            self._get_highlighted_theme() if preserve_selection else None
        )

        self.filtered_themes = self._compute_filtered_themes()
        self._update_theme_count()

        list_view = self.query_one("#theme_list", ThemeListView)
        await list_view.clear()
        if seq != self._list_rebuild_seq:
            return

        if not self.filtered_themes:
            await list_view.extend(
                [ListItem(Label("No matching themes", markup=False), disabled=True)]
            )
            self._clear_preview_empty()
            return

        items = [
            ThemeItem(self._format_item_label(name), theme_name=name)
            for name in self.filtered_themes
        ]
        await list_view.extend(items)
        if seq != self._list_rebuild_seq:
            return

        target_index = 0
        if target_theme and target_theme in self.filtered_themes:
            target_index = self.filtered_themes.index(target_theme)
        list_view.index = target_index

    def _clear_preview_empty(self) -> None:
        self.query_one("#preview_meta", Static).update("No matching themes")
        self.query_one("#preview_output", Static).update(
            Text("Adjust search or filter to preview a theme.", style="dim")
        )
        banner = self.query_one("#nf_banner", Static)
        banner.remove_class("visible", "detected")
        banner.update("")

    async def _detect_nerd_font_task(self) -> None:
        detected = await asyncio.to_thread(detect_nerd_font_installed)
        if get_current_worker().is_cancelled:
            return
        self._nerd_font_installed = detected
        current = self._get_highlighted_theme()
        if current:
            self._update_nf_banner(current, self._is_nerd_font_theme(current))

    async def _fetch_remote_task(self) -> None:
        worker = get_current_worker()
        try:
            remote = await asyncio.to_thread(_fetch_remote_themes, self.discovery)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("Background remote fetch failed: %s", exc)
            remote = []
        if worker.is_cancelled:
            return

        self._remote_loading = False
        merged = sorted(set(self.themes) | set(remote))
        if merged != self.themes:
            self.themes = merged
            await self._rebuild_list(preserve_selection=True)
        else:
            self._update_theme_count()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        """Schedule debounced preview when cursor moves."""
        if isinstance(event.item, ThemeItem):
            self._schedule_preview(event.item.theme_name)

    def on_resize(self) -> None:
        """Re-render preview so RPROMPT adapts to terminal width."""
        current = self._get_highlighted_theme()
        if current and self.is_mounted:
            self._schedule_preview(current)

    def _schedule_preview(
        self,
        theme_name: str,
        delay: float = 0.08,
        *,
        immediate: bool = False,
    ) -> None:
        if self._preview_timer is not None:
            self._preview_timer.stop()
            self._preview_timer = None
        if immediate:
            self._start_preview_worker(theme_name)
        else:
            self._preview_timer = self.set_timer(
                delay,
                lambda name=theme_name: self._start_preview_worker(name),
            )

    def _start_preview_worker(self, theme_name: str) -> None:
        self._preview_timer = None
        if not self.is_mounted:
            return
        self.query_one("#preview_meta", Static).update(
            f"Rendering preview for {theme_name}..."
        )
        self.run_worker(
            self._generate_preview_task(theme_name),
            exclusive=True,
            group="preview",
        )

    def _update_nf_banner(self, theme_name: str, uses_nf: bool) -> None:
        banner = self.query_one("#nf_banner", Static)
        if not uses_nf:
            banner.remove_class("visible", "detected")
            banner.update("")
            return
        if self._nerd_font_installed is False:
            banner.remove_class("detected")
            banner.update(
                f"Warning: '{theme_name}' uses Nerd Font / Powerline glyphs, "
                "and no Nerd Font was detected on this system."
            )
        elif self._nerd_font_installed is True:
            banner.add_class("detected")
            banner.update(
                f"Info: '{theme_name}' uses Nerd Font / Powerline glyphs (Nerd Font detected)."
            )
        else:
            banner.remove_class("detected")
            banner.update(
                f"Note: '{theme_name}' uses Nerd Font / Powerline glyphs "
                "(host font check unavailable)."
            )
        banner.add_class("visible")

    async def _generate_preview_task(self, theme_name: str) -> None:
        worker = get_current_worker()
        preview_pane = self.query_one("#preview_output", Static)
        width = max(40, preview_pane.size.width)
        try:
            result = await asyncio.to_thread(
                _generate_preview_details,
                self.preview_engine,
                theme_name,
                width,
                self.exit_code,
                self.dirty_git,
                self.color_mode,
            )
        except (
            OSError,
            RuntimeError,
            ValueError,
            LookupError,
            subprocess.SubprocessError,
        ) as exc:
            if worker.is_cancelled:
                return
            self.query_one("#preview_meta", Static).update(
                f"Theme: {theme_name} | Preview failed"
            )
            preview_pane.update(Text(f"Error: {exc}", style="bold red"))
            return

        if worker.is_cancelled:
            return
        current = self._get_highlighted_theme()
        if current is not None and current != theme_name:
            return

        if result.uses_nerd_font and theme_name not in self._runtime_nf_themes:
            self._runtime_nf_themes.add(theme_name)
            self._refresh_visible_item_badge(theme_name)

        uses_nf = result.uses_nerd_font or self._is_nerd_font_theme(theme_name)
        self._update_nf_banner(theme_name, uses_nf)

        source = _get_theme_source(self.discovery, theme_name)
        git_state = "dirty" if self.dirty_git else "clean"
        perf = "cached" if result.cached else f"{result.elapsed_ms:.0f}ms"
        self.query_one("#preview_meta", Static).update(
            f"Theme: {theme_name} [{source}] | Exit: {self.exit_code} | "
            f"Git: {git_state} | Width: {width} | {perf}"
        )

        if result.error and not result.output:
            preview_pane.update(Text(f"Error: {result.error}", style="bold red"))
        elif self.color_mode == "mono":
            preview_pane.update(Text(Text.from_ansi(result.output).plain))
        else:
            preview_pane.update(Text.from_ansi(result.output))

    def _refresh_visible_item_badge(self, theme_name: str) -> None:
        list_view = self.query_one("#theme_list", ThemeListView)
        for child in list_view.children:
            if isinstance(child, ThemeItem) and child.theme_name == theme_name:
                child.update_label(self._format_item_label(theme_name))
                break

    def _search_has_focus(self) -> bool:
        return self.query_one("#search_input", Input).has_focus

    def action_cursor_down(self) -> None:
        if self.filtered_themes and not self._search_has_focus():
            self.query_one("#theme_list", ThemeListView).action_cursor_down()

    def action_cursor_up(self) -> None:
        if self.filtered_themes and not self._search_has_focus():
            self.query_one("#theme_list", ThemeListView).action_cursor_up()

    def action_cursor_top(self) -> None:
        if self.filtered_themes and not self._search_has_focus():
            self.query_one("#theme_list", ThemeListView).index = 0

    def action_cursor_bottom(self) -> None:
        if self.filtered_themes and not self._search_has_focus():
            list_view = self.query_one("#theme_list", ThemeListView)
            list_view.index = len(self.filtered_themes) - 1

    def action_page_up(self) -> None:
        if not self.filtered_themes or self._search_has_focus():
            return
        list_view = self.query_one("#theme_list", ThemeListView)
        step = max(1, list_view.size.height - 1) if list_view.size.height > 1 else 10
        current = list_view.index if list_view.index is not None else 0
        list_view.index = max(0, current - step)

    def action_page_down(self) -> None:
        if not self.filtered_themes or self._search_has_focus():
            return
        list_view = self.query_one("#theme_list", ThemeListView)
        step = max(1, list_view.size.height - 1) if list_view.size.height > 1 else 10
        current = list_view.index if list_view.index is not None else 0
        list_view.index = min(len(self.filtered_themes) - 1, current + step)

    def action_focus_search(self) -> None:
        self.query_one("#search_input", Input).focus()

    async def action_clear_or_focus_list(self) -> None:
        search = self.query_one("#search_input", Input)
        if search.value:
            search.value = ""
            await self._rebuild_list(preserve_selection=True)
        self.query_one("#theme_list", ThemeListView).focus()

    async def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search_input":
            self.search_query = event.value
            await self._rebuild_list(preserve_selection=True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search_input":
            self.query_one("#theme_list", ThemeListView).focus()

    async def action_cycle_filter(self) -> None:
        self.filter_index = (self.filter_index + 1) % len(self.FILTER_MODES)
        await self._rebuild_list(preserve_selection=True)

    async def action_toggle_favorite(self) -> None:
        current = self._get_highlighted_theme()
        if not current:
            return
        if current in self.favorites:
            self.favorites.remove(current)
            msg = f"Removed '{current}' from favorites."
        else:
            self.favorites.add(current)
            msg = f"Added '{current}' to favorites."

        try:
            save_favorites(self.favorites_path, self.favorites)
        except OSError as exc:
            self.notify(
                f"Could not save favorites: {exc}",
                title="Warning",
                severity="warning",
            )

        if self._current_filter_mode() == "favorites":
            await self._rebuild_list(preserve_selection=True)
        else:
            self._refresh_visible_item_badge(current)
        self.notify(msg, title="Favorites", timeout=2)

    def action_random_theme(self) -> None:
        if not self.filtered_themes:
            return
        list_view = self.query_one("#theme_list", ThemeListView)
        current_idx = list_view.index if list_view.index is not None else -1
        if len(self.filtered_themes) == 1:
            list_view.index = 0
            return
        choices = [i for i in range(len(self.filtered_themes)) if i != current_idx]
        list_view.index = random.choice(choices)

    async def action_jump_current(self) -> None:
        if not self.active_theme:
            self.notify("No active ZSH_THEME found in .zshrc.", title="Info", timeout=3)
            return
        list_view = self.query_one("#theme_list", ThemeListView)
        if self.active_theme in self.filtered_themes:
            list_view.index = self.filtered_themes.index(self.active_theme)
            return
        if self.active_theme in self.themes:
            self.filter_index = 0
            self.search_query = ""
            self.query_one("#search_input", Input).value = ""
            await self._rebuild_list(preferred_theme=self.active_theme)
            return
        self.notify(
            f"Active theme '{self.active_theme}' is not in the theme list.",
            title="Info",
            timeout=3,
        )

    def action_toggle_exit_code(self) -> None:
        self.exit_code = 1 if self.exit_code == 0 else 0
        current = self._get_highlighted_theme()
        if current:
            self._schedule_preview(current, immediate=True)

    def action_toggle_dirty_git(self) -> None:
        self.dirty_git = not self.dirty_git
        current = self._get_highlighted_theme()
        if current:
            self._schedule_preview(current, immediate=True)

    def action_show_help(self) -> None:
        self.push_screen(HelpModal())

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Open confirmation modal before applying selected theme."""
        if not isinstance(event.item, ThemeItem):
            return
        if self.no_apply:
            self.notify(
                "Apply disabled (--no-apply mode).",
                title="Read-Only",
                severity="warning",
                timeout=3,
            )
            return
        if self._apply_in_progress:
            self.notify(
                "An apply or restore task is already running.",
                title="Busy",
                severity="warning",
                timeout=3,
            )
            return

        theme_name = event.item.theme_name
        source = _get_theme_source(self.discovery, theme_name)
        cached = _is_theme_cached(self.discovery, theme_name)
        zshrc_path = _resolve_zshrc_path(self.apply_engine)
        diff_text = _preview_diff(self.apply_engine, theme_name)

        self.push_screen(
            ConfirmApplyModal(
                theme_name=theme_name,
                zshrc_path=zshrc_path,
                source=source,
                cached=cached,
                diff_text=diff_text,
                dry_run=self.dry_run,
            ),
            callback=lambda confirmed: self._handle_apply_confirm(
                theme_name, confirmed
            ),
        )

    def _handle_apply_confirm(self, theme_name: str, confirmed: bool | None) -> None:
        if not confirmed:
            return
        self._apply_in_progress = True
        verb = "Simulating dry-run for" if self.dry_run else "Applying"
        self.notify(f"{verb} '{theme_name}'...", title="Working", timeout=2)
        self.run_worker(
            self._apply_theme_task(theme_name),
            exclusive=True,
            group="apply",
        )

    async def _apply_theme_task(self, theme_name: str) -> None:
        try:
            msg = await asyncio.to_thread(
                _apply_theme, self.apply_engine, theme_name, self.dry_run
            )
            if self.dry_run:
                self.notify(
                    f"Dry-run (no files modified):\n{msg}",
                    title="Dry-Run",
                    severity="information",
                    timeout=8,
                )
            else:
                self.active_theme = theme_name
                await self._rebuild_list(preserve_selection=True)
                self.notify(
                    f"{msg}\nReload shell: omz reload  (or: exec zsh)",
                    title="Success",
                    severity="information",
                    timeout=8,
                )
        except (
            OSError,
            RuntimeError,
            ValueError,
            LookupError,
            subprocess.SubprocessError,
        ) as exc:
            logger.exception("Error applying theme %s", theme_name)
            self.notify(
                f"Error applying '{theme_name}': {exc}",
                title="Error",
                severity="error",
                timeout=10,
            )
        finally:
            self._apply_in_progress = False

    def action_restore_backup(self) -> None:
        if self.no_apply:
            self.notify(
                "Restore disabled (--no-apply mode).",
                title="Read-Only",
                severity="warning",
                timeout=3,
            )
            return
        if self._apply_in_progress:
            self.notify(
                "An apply or restore task is already running.",
                title="Busy",
                severity="warning",
                timeout=3,
            )
            return
        zshrc_path = _resolve_zshrc_path(self.apply_engine)
        self.push_screen(
            ConfirmRestoreModal(zshrc_path=zshrc_path, dry_run=self.dry_run),
            callback=self._handle_restore_confirm,
        )

    def _handle_restore_confirm(self, confirmed: bool | None) -> None:
        if not confirmed:
            return
        if self.dry_run:
            self.notify(
                "Dry-run mode: backup restore skipped (no files modified).",
                title="Dry-Run",
                severity="information",
                timeout=5,
            )
            return
        self._apply_in_progress = True
        self.notify("Restoring latest .zshrc backup...", title="Working", timeout=2)
        self.run_worker(
            self._restore_backup_task(),
            exclusive=True,
            group="apply",
        )

    async def _restore_backup_task(self) -> None:
        try:
            msg = await asyncio.to_thread(_restore_latest_backup, self.apply_engine)
            self.active_theme = _get_current_theme(self.apply_engine)
            await self._rebuild_list(preserve_selection=True)
            self.notify(
                f"{msg}\nReload shell: omz reload  (or: exec zsh)",
                title="Restored",
                severity="information",
                timeout=8,
            )
        except (
            OSError,
            RuntimeError,
            ValueError,
            LookupError,
            subprocess.SubprocessError,
        ) as exc:
            logger.exception("Error restoring .zshrc backup")
            self.notify(
                f"Restore error: {exc}",
                title="Error",
                severity="error",
                timeout=10,
            )
        finally:
            self._apply_in_progress = False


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
    discovery = _make_discovery()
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

    omz_path, custom_path = _omz_and_custom_dirs(discovery)
    zshrc_path = _resolve_zshrc_path(apply_engine)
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
    if zshrc_path.is_symlink():
        print(f"zshrc_target: {zshrc_path.resolve()}")
    print(f"nerd_font: {nf_label}")
    print(f"xdg_state: {get_xdg_state_dir()}")
    print(f"xdg_cache: {get_xdg_cache_dir()}")
    return 0 if zsh_bin else 1


def _run_list() -> int:
    discovery = _make_discovery()
    themes = set(_scan_local_themes(discovery))
    try:
        themes.update(_fetch_remote_themes(discovery))
    except (OSError, RuntimeError, ValueError) as exc:
        logger.warning("Remote theme listing failed: %s", exc)
    for name in sorted(themes):
        print(name)
    return 0


def _run_restore(dry_run: bool, no_apply: bool) -> int:
    if no_apply:
        print("Error: --restore cannot be combined with --no-apply.", file=sys.stderr)
        return 1
    discovery = _make_discovery()
    apply_engine = ApplyEngine(discovery)
    if dry_run:
        zshrc = _resolve_zshrc_path(apply_engine)
        print(f"Dry-run: would restore latest backup for {zshrc}")
        return 0
    try:
        msg = _restore_latest_backup(apply_engine)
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
    print("Run 'omz reload' or 'exec zsh' to reload your shell.")
    return 0


def _run_headless_theme(
    theme_name: str,
    *,
    dry_run: bool,
    no_apply: bool,
    color_mode: str,
) -> int:
    if not _is_valid_theme_name(theme_name):
        print(f"Error: Invalid theme name '{theme_name}'.", file=sys.stderr)
        return 1

    discovery = _make_discovery()
    local_themes = set(_scan_local_themes(discovery))
    theme_path: Path | None = _find_local_theme_file(discovery, theme_name)
    if theme_path is None and theme_name not in local_themes:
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

    sandbox.setup()
    try:
        result = _generate_preview_details(
            preview_engine,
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
        msg = _apply_theme(apply_engine, theme_name, dry_run=dry_run)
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

    app = ThemePreviewApp(
        dry_run=args.dry_run,
        no_apply=args.no_apply,
        color_mode=args.color_mode,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
