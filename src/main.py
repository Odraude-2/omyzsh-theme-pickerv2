from __future__ import annotations

import argparse
import asyncio
import logging
import os
import random
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widget import MountError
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
    from .preview.fonts import detect_nerd_font_installed
except ImportError:

    def detect_nerd_font_installed() -> bool | None:
        return None


logger = logging.getLogger(__name__)

_THEME_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*\Z")
_TASK_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    LookupError,
    subprocess.SubprocessError,
)


def _xdg_dir(env_var: str, *fallback_parts: str) -> Path:
    raw = os.environ.get(env_var, "").strip()
    base = Path(raw) if raw else Path.home().joinpath(*fallback_parts)
    return base / "omz-theme-picker"


def get_xdg_state_dir() -> Path:
    """Return XDG state directory for omz-theme-picker."""
    return _xdg_dir("XDG_STATE_HOME", ".local", "state")


def get_xdg_cache_dir() -> Path:
    """Return XDG cache directory for omz-theme-picker."""
    return _xdg_dir("XDG_CACHE_HOME", ".cache")


def get_favorites_path() -> Path:
    """Return default favorites persistence file path."""
    return get_xdg_state_dir() / "favorites.txt"


def create_discovery() -> ThemeDiscovery:
    """Instantiate ThemeDiscovery using the XDG cache directory."""
    return ThemeDiscovery(cache_dir=str(get_xdg_cache_dir() / "themes"))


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
        prefix=".favorites_", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def _is_valid_theme_name(theme_name: str) -> bool:
    """Validate theme name against allowlist and '.'/'..' traversal segments."""
    if (
        not theme_name
        or "\x00" in theme_name
        or not _THEME_NAME_RE.fullmatch(theme_name)
    ):
        return False
    return all(part not in ("", ".", "..") for part in theme_name.split("/"))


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

    def action_page_up(self) -> None:
        if isinstance(self.app, ThemePreviewApp):
            self.app.action_page_up()

    def action_page_down(self) -> None:
        if isinstance(self.app, ThemePreviewApp):
            self.app.action_page_down()

    def action_scroll_home(self) -> None:
        if isinstance(self.app, ThemePreviewApp):
            self.app.action_cursor_top()

    def action_scroll_end(self) -> None:
        if isinstance(self.app, ThemePreviewApp):
            self.app.action_cursor_bottom()


class ConfirmModal(ModalScreen[bool]):
    """Parameterized confirmation modal for .zshrc mutations."""

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("y", "confirm", "Yes"),
        Binding("n", "cancel", "No"),
        Binding("escape", "cancel", "Cancel"),
    ]

    CSS = """
    ConfirmModal { align: center middle; }
    #confirm_dialog { width: 76; max-width: 90%; height: auto; max-height: 85%; background: $surface; border: thick $primary; padding: 1 2; }
    #confirm_dialog.warning { border: thick $warning; }
    #confirm_title { text-style: bold; color: $primary; margin-bottom: 1; }
    #confirm_title.warning { color: $warning; }
    #confirm_details { background: $surface-darken-1; border: solid $primary-darken-2; padding: 1; margin: 1 0; max-height: 12; overflow-y: auto; }
    #confirm_buttons { height: auto; align-horizontal: right; margin-top: 1; }
    #confirm_buttons Button { margin-left: 1; }
    """

    def __init__(
        self,
        title: str,
        body: str,
        *,
        details: str | None = None,
        confirm_label: str = "Confirm",
        confirm_variant: str = "primary",
    ) -> None:
        super().__init__()
        self.modal_title = title
        self.body = body
        self.details = details
        self.confirm_label = confirm_label
        self.confirm_variant = confirm_variant

    def compose(self) -> ComposeResult:
        cls = "warning" if self.confirm_variant == "warning" else ""
        with Vertical(id="confirm_dialog", classes=cls):
            yield Label(self.modal_title, id="confirm_title", classes=cls, markup=False)
            yield Static(self.body, markup=False)
            if self.details is not None:
                yield Static(self.details, id="confirm_details", markup=False)
            with Horizontal(id="confirm_buttons"):
                yield Button(
                    self.confirm_label, id="confirm", variant=self.confirm_variant
                )
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        # Focus Cancel by default so rapid double-Enter never mutates .zshrc.
        self.query_one("#cancel", Button).focus()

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
    HelpModal { align: center middle; }
    #help_dialog { width: 72; max-width: 90%; height: auto; max-height: 88%; background: $surface; border: thick $primary; padding: 1 2; }
    #help_title { text-style: bold; color: $primary; margin-bottom: 1; }
    #help_body { overflow-y: auto; max-height: 24; }
    #help_buttons { height: auto; align-horizontal: right; margin-top: 1; }
    """

    _HELP_TEXT = (
        "Navigation: j/Down, k/Up, g/Home (top), G/End (bottom), PgUp/PgDn, r (random), c (active)\n"
        "Search & Filters: / (search), Enter in search (list), Esc (clear), t (All/Installed/Favorites/No-NF), f (fav)\n"
        "Preview & Actions: s (exit 0/1), d (git dirty/clean), Enter (apply), u (undo/.zshrc restore), ? (help), q (quit)\n"
        "Badges: ★ (active) = set in .zshrc | ♥ = favorite | [NF] = Nerd Font / Powerline glyphs\n"
        "Reload shell after apply:  omz reload   or   exec zsh"
    )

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

    FILTER_MODES: ClassVar[tuple[str, ...]] = ("all", "installed", "favorites", "no_nf")
    FILTER_LABELS: ClassVar[dict[str, str]] = {
        "all": "All",
        "installed": "Installed",
        "favorites": "Favorites",
        "no_nf": "No-NF",
    }

    CSS = """
    Screen { background: $surface; }
    #nf_banner { height: auto; padding: 0 1; background: $warning-darken-2; color: $text; display: none; }
    #nf_banner.visible { display: block; }
    #nf_banner.detected { background: $primary-darken-2; }
    #main_container { layout: horizontal; height: 1fr; }
    #sidebar { width: 36; max-width: 45%; min-width: 14; height: 100%; background: $surface; border-right: vkey $primary; }
    #search_input { margin: 0 1; }
    #theme_count { padding: 0 1; color: $text-muted; height: auto; }
    #theme_list { height: 1fr; scrollbar-gutter: stable; }
    #preview_container { height: 100%; width: 1fr; padding: 0 1; background: black; color: white; }
    #preview_meta { height: auto; max-height: 3; overflow-y: hidden; color: $text-muted; border-bottom: solid $primary-darken-2; padding: 0; }
    #preview_output { height: 1fr; width: 1fr; padding: 0; }
    ListItem { padding: 0 1; color: $text; }
    ListItem:hover { background: $boost; }
    Header, Footer { background: $surface-darken-1; color: $text-muted; height: 1; }
    Header { dock: top; }
    Footer { dock: bottom; }
    Label.header { background: $surface; color: $primary; text-style: bold; padding: 0 1; border-bottom: solid $primary; }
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
        self.discovery = discovery if discovery is not None else create_discovery()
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
        self.active_theme: str | None = None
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
        try:
            self.active_theme = self.apply_engine.get_current_theme()
        except OSError as exc:
            logger.warning("Could not read current theme from .zshrc: %s", exc)
            self.active_theme = None
        self.themes = sorted(set(self.discovery.scan_local_themes()))
        await self._rebuild_list(preferred_theme=self.active_theme)
        if not self._ui_active():
            return
        try:
            self.query_one("#theme_list", ThemeListView).focus()
        except NoMatches:
            return

        if not self._ui_active():
            return
        self.run_worker(self._detect_nerd_font_task, exclusive=True, group="font_check")
        if self.fetch_remote and self._ui_active():
            self._remote_loading = True
            self._update_theme_count()
            self.run_worker(self._fetch_remote_task, exclusive=True, group="remote")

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
            self._metadata_cache[theme_name] = dict(
                self.discovery.get_theme_metadata(theme_name)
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
            if mode == "installed" and self.discovery.get_theme_source(name) not in (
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

    def _ui_active(self) -> bool:
        return bool(
            self.is_running and not getattr(self, "_exit", False) and self.screen_stack
        )

    def _update_theme_count(self) -> None:
        if not self._ui_active():
            return
        label = self.FILTER_LABELS[self._current_filter_mode()]
        suffix = " (loading remote...)" if self._remote_loading else ""
        try:
            self.query_one("#theme_count", Label).update(
                f"{len(self.filtered_themes)}/{len(self.themes)} [{label}]{suffix}"
            )
        except NoMatches:
            return

    def _get_highlighted_theme(self) -> str | None:
        if not self._ui_active():
            return None
        try:
            child = self.query_one("#theme_list", ThemeListView).highlighted_child
        except NoMatches:
            return None
        return child.theme_name if isinstance(child, ThemeItem) else None

    async def _rebuild_list(
        self,
        *,
        preserve_selection: bool = False,
        preferred_theme: str | None = None,
    ) -> None:
        if not self._ui_active():
            return
        self._list_rebuild_seq += 1
        seq = self._list_rebuild_seq
        target_theme = preferred_theme or (
            self._get_highlighted_theme() if preserve_selection else None
        )

        self.filtered_themes = self._compute_filtered_themes()
        self._update_theme_count()

        try:
            list_view = self.query_one("#theme_list", ThemeListView)
        except NoMatches:
            return
        if not list_view.is_attached:
            return
        await list_view.clear()
        if (
            seq != self._list_rebuild_seq
            or not self._ui_active()
            or not list_view.is_attached
        ):
            return

        if not self.filtered_themes:
            try:
                await list_view.extend(
                    [ListItem(Label("No matching themes", markup=False), disabled=True)]
                )
            except MountError:
                return
            self._clear_preview_empty()
            return

        items = [
            ThemeItem(self._format_item_label(name), theme_name=name)
            for name in self.filtered_themes
        ]
        try:
            await list_view.extend(items)
        except MountError:
            return
        if (
            seq != self._list_rebuild_seq
            or not self._ui_active()
            or not list_view.is_attached
        ):
            return

        list_view.index = (
            self.filtered_themes.index(target_theme)
            if target_theme and target_theme in self.filtered_themes
            else 0
        )

    def _clear_preview_empty(self) -> None:
        if self._preview_timer is not None:
            self._preview_timer.stop()
            self._preview_timer = None
        if not self._ui_active():
            return
        try:
            self.query_one("#preview_meta", Static).update("No matching themes")
            self.query_one("#preview_output", Static).update(
                Text("Adjust search or filter to preview a theme.", style="dim")
            )
            banner = self.query_one("#nf_banner", Static)
        except NoMatches:
            return
        banner.remove_class("visible", "detected")
        banner.update("")

    async def _detect_nerd_font_task(self) -> None:
        detected = await asyncio.to_thread(detect_nerd_font_installed)
        if get_current_worker().is_cancelled or not self._ui_active():
            return
        self._nerd_font_installed = detected
        current = self._get_highlighted_theme()
        if current:
            self._update_nf_banner(current, self._is_nerd_font_theme(current))

    async def _fetch_remote_task(self) -> None:
        worker = get_current_worker()
        try:
            remote = await asyncio.to_thread(self.discovery.fetch_remote_themes)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("Background remote fetch failed: %s", exc)
            remote = []
        if worker.is_cancelled or not self._ui_active():
            return

        self._remote_loading = False
        merged = sorted(set(self.themes) | set(remote))
        try:
            if merged != self.themes:
                self.themes = merged
                await self._rebuild_list(preserve_selection=True)
            else:
                self._update_theme_count()
        except NoMatches:
            return

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        """Schedule debounced preview when cursor moves."""
        if not self._ui_active():
            return
        if isinstance(event.item, ThemeItem):
            self._schedule_preview(event.item.theme_name)

    def on_resize(self) -> None:
        """Re-render preview so RPROMPT adapts to terminal width."""
        current = self._get_highlighted_theme()
        if current and self._ui_active():
            self._schedule_preview(current)

    def _schedule_preview(
        self, theme_name: str, delay: float = 0.08, *, immediate: bool = False
    ) -> None:
        if self._preview_timer is not None:
            self._preview_timer.stop()
            self._preview_timer = None
        if not self._ui_active():
            return
        if immediate:
            self._start_preview_worker(theme_name)
        else:
            self._preview_timer = self.set_timer(
                delay, lambda name=theme_name: self._start_preview_worker(name)
            )

    def _start_preview_worker(self, theme_name: str) -> None:
        self._preview_timer = None
        if not self._ui_active() or self._get_highlighted_theme() != theme_name:
            return
        try:
            self.query_one("#preview_meta", Static).update(
                f"Rendering preview for {theme_name}..."
            )
        except NoMatches:
            return
        self.run_worker(
            partial(self._generate_preview_task, theme_name),
            exclusive=True,
            group="preview",
        )

    def _update_nf_banner(self, theme_name: str, uses_nf: bool) -> None:
        if not self._ui_active():
            return
        try:
            banner = self.query_one("#nf_banner", Static)
        except NoMatches:
            return
        if not uses_nf:
            banner.remove_class("visible", "detected")
            banner.update("")
            return
        banner.set_class(self._nerd_font_installed is True, "detected")
        if self._nerd_font_installed is False:
            msg = f"Warning: '{theme_name}' uses Nerd Font / Powerline glyphs, and no Nerd Font was detected on this system."
        elif self._nerd_font_installed is True:
            msg = f"Info: '{theme_name}' uses Nerd Font / Powerline glyphs (Nerd Font detected)."
        else:
            msg = f"Note: '{theme_name}' uses Nerd Font / Powerline glyphs (host font check unavailable)."
        banner.update(msg)
        banner.add_class("visible")

    async def _generate_preview_task(self, theme_name: str) -> None:
        worker = get_current_worker()
        if not self._ui_active():
            return
        try:
            preview_pane = self.query_one("#preview_output", Static)
        except NoMatches:
            return
        width = max(40, preview_pane.size.width)
        try:
            result = await asyncio.to_thread(
                self.preview_engine.generate_preview_details,
                theme_name,
                width=width,
                exit_code=self.exit_code,
                dirty_git=self.dirty_git,
                color_mode=self.color_mode,
            )
        except _TASK_ERRORS as exc:
            if worker.is_cancelled or not self._ui_active():
                return
            try:
                self.query_one("#preview_meta", Static).update(
                    f"Theme: {theme_name} | Preview failed"
                )
                preview_pane.update(Text(f"Error: {exc}", style="bold red"))
            except NoMatches:
                return
            return

        if worker.is_cancelled or not self._ui_active():
            return
        current = self._get_highlighted_theme()
        if current != theme_name:
            return

        if result.uses_nerd_font and theme_name not in self._runtime_nf_themes:
            self._runtime_nf_themes.add(theme_name)
            self._refresh_visible_item_badge(theme_name)

        uses_nf = result.uses_nerd_font or self._is_nerd_font_theme(theme_name)
        self._update_nf_banner(theme_name, uses_nf)

        source = self.discovery.get_theme_source(theme_name)
        git_state = "dirty" if self.dirty_git else "clean"
        perf = "cached" if result.cached else f"{result.elapsed_ms:.0f}ms"
        try:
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
        except NoMatches:
            return

    def _refresh_visible_item_badge(self, theme_name: str) -> None:
        if not self._ui_active():
            return
        try:
            list_view = self.query_one("#theme_list", ThemeListView)
        except NoMatches:
            return
        for child in list_view.children:
            if isinstance(child, ThemeItem) and child.theme_name == theme_name:
                try:
                    child.update_label(self._format_item_label(theme_name))
                except NoMatches:
                    pass
                break

    def _search_has_focus(self) -> bool:
        if not self._ui_active():
            return False
        try:
            return self.query_one("#search_input", Input).has_focus
        except NoMatches:
            return False

    def _active_theme_list(self) -> ThemeListView | None:
        if (
            not self._ui_active()
            or not self.filtered_themes
            or self._search_has_focus()
        ):
            return None
        try:
            return self.query_one("#theme_list", ThemeListView)
        except NoMatches:
            return None

    def action_cursor_down(self) -> None:
        if (lv := self._active_theme_list()) is not None:
            lv.action_cursor_down()

    def action_cursor_up(self) -> None:
        if (lv := self._active_theme_list()) is not None:
            lv.action_cursor_up()

    def action_cursor_top(self) -> None:
        if (lv := self._active_theme_list()) is not None:
            lv.index = 0

    def action_cursor_bottom(self) -> None:
        if (lv := self._active_theme_list()) is not None:
            lv.index = len(self.filtered_themes) - 1

    def _move_page(self, direction: int) -> None:
        if (lv := self._active_theme_list()) is None:
            return
        step = max(1, lv.size.height - 1) if lv.size.height > 1 else 10
        current = lv.index if lv.index is not None else 0
        lv.index = max(
            0, min(len(self.filtered_themes) - 1, current + direction * step)
        )

    def action_page_up(self) -> None:
        self._move_page(-1)

    def action_page_down(self) -> None:
        self._move_page(1)

    def action_focus_search(self) -> None:
        if not self._ui_active():
            return
        try:
            self.query_one("#search_input", Input).focus()
        except NoMatches:
            return

    async def action_clear_or_focus_list(self) -> None:
        if not self._ui_active():
            return
        try:
            search = self.query_one("#search_input", Input)
        except NoMatches:
            return
        if search.value or self.search_query:
            self.search_query = ""
            search.value = ""
            await self._rebuild_list(preserve_selection=True)
        if not self._ui_active():
            return
        try:
            self.query_one("#theme_list", ThemeListView).focus()
        except NoMatches:
            return

    async def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search_input" and event.value != self.search_query:
            self.search_query = event.value
            await self._rebuild_list(preserve_selection=True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search_input" and self._ui_active():
            try:
                self.query_one("#theme_list", ThemeListView).focus()
            except NoMatches:
                return

    async def action_cycle_filter(self) -> None:
        self.filter_index = (self.filter_index + 1) % len(self.FILTER_MODES)
        await self._rebuild_list(preserve_selection=True)

    async def action_toggle_favorite(self) -> None:
        if not (current := self._get_highlighted_theme()):
            return
        added = current not in self.favorites
        updated = set(self.favorites)
        updated.add(current) if added else updated.remove(current)
        try:
            save_favorites(self.favorites_path, updated)
        except OSError as exc:
            self.notify(
                f"Could not save favorites: {exc}", title="Error", severity="error"
            )
            return
        self.favorites = updated
        if self._current_filter_mode() == "favorites":
            await self._rebuild_list(preserve_selection=True)
        else:
            self._refresh_visible_item_badge(current)
        verb = "Added" if added else "Removed"
        prep = "to" if added else "from"
        self.notify(
            f"{verb} '{current}' {prep} favorites.", title="Favorites", timeout=2
        )

    def action_random_theme(self) -> None:
        if not self._ui_active() or not self.filtered_themes:
            return
        try:
            lv = self.query_one("#theme_list", ThemeListView)
        except NoMatches:
            return
        if len(self.filtered_themes) == 1:
            lv.index = 0
            return
        cur = lv.index if lv.index is not None else -1
        lv.index = random.choice(
            [i for i in range(len(self.filtered_themes)) if i != cur]
        )

    async def action_jump_current(self) -> None:
        if not self._ui_active():
            return
        if not self.active_theme:
            self.notify("No active ZSH_THEME found in .zshrc.", title="Info", timeout=3)
            return
        try:
            list_view = self.query_one("#theme_list", ThemeListView)
        except NoMatches:
            return
        if self.active_theme in self.filtered_themes:
            list_view.index = self.filtered_themes.index(self.active_theme)
            return
        if self.active_theme in self.themes:
            self.filter_index = 0
            self.search_query = ""
            try:
                self.query_one("#search_input", Input).value = ""
            except NoMatches:
                return
            await self._rebuild_list(preferred_theme=self.active_theme)
            return
        self.notify(
            f"Active theme '{self.active_theme}' is not in the theme list.",
            title="Info",
            timeout=3,
        )

    def _refresh_highlighted_preview(self) -> None:
        if (current := self._get_highlighted_theme()) is not None:
            self._schedule_preview(current, immediate=True)

    def action_toggle_exit_code(self) -> None:
        self.exit_code = 1 if self.exit_code == 0 else 0
        self._refresh_highlighted_preview()

    def action_toggle_dirty_git(self) -> None:
        self.dirty_git = not self.dirty_git
        self._refresh_highlighted_preview()

    def action_show_help(self) -> None:
        self.push_screen(HelpModal())

    def _can_modify_zshrc(self, action_label: str) -> bool:
        if self.no_apply:
            msg, title = f"{action_label} disabled (--no-apply mode).", "Read-Only"
        elif self._apply_in_progress:
            msg, title = "An apply or restore task is already running.", "Busy"
        else:
            return True
        self.notify(msg, title=title, severity="warning", timeout=3)
        return False

    def _start_zshrc_mutation(
        self,
        working_msg: str,
        action: Callable[[], str],
        resolve_active: Callable[[], str | None],
        success_title: str,
        error_prefix: str,
    ) -> None:
        if not self._ui_active():
            return
        self._apply_in_progress = True
        self.notify(working_msg, title="Working", timeout=2)

        async def _worker() -> None:
            try:
                msg = await asyncio.to_thread(action)
                if self.dry_run:
                    self.notify(
                        f"Dry-run (no files modified):\n{msg}",
                        title="Dry-Run",
                        severity="information",
                        timeout=8,
                    )
                else:
                    self.active_theme = resolve_active()
                    await self._rebuild_list(preserve_selection=True)
                    self.notify(
                        f"{msg}\nReload shell: omz reload  (or: exec zsh)",
                        title=success_title,
                        severity="information",
                        timeout=8,
                    )
            except _TASK_ERRORS as exc:
                logger.exception("%s", error_prefix)
                self.notify(
                    f"{error_prefix}: {exc}",
                    title="Error",
                    severity="error",
                    timeout=10,
                )
            finally:
                self._apply_in_progress = False

        self.run_worker(_worker, exclusive=True, group="apply")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Open confirmation modal before applying selected theme."""
        if not isinstance(event.item, ThemeItem) or not self._can_modify_zshrc("Apply"):
            return
        name = event.item.theme_name
        try:
            source = self.discovery.get_theme_source(name)
            cached = self.discovery.is_cached(name)
            zshrc = self.apply_engine.resolve_zshrc_path()
        except _TASK_ERRORS as exc:
            self.notify(
                f"Error preparing apply for '{name}': {exc}",
                title="Error",
                severity="error",
                timeout=8,
            )
            return
        remote_note = (
            " (will download from remote first)"
            if source == "remote" and not cached
            else ""
        )
        backup_note = (
            "Dry-run mode: no files will be modified."
            if self.dry_run
            else f"A timestamped backup of {zshrc} will be created first."
        )
        title = f"{'Dry-Run Apply' if self.dry_run else 'Apply Theme'}: {name}"
        if source == "remote" and not cached:
            details: str | None = (
                f"Remote theme '{name}' will be downloaded upon confirmation."
            )
        else:
            try:
                details = self.apply_engine.preview_diff(name) or None
            except _TASK_ERRORS as exc:
                details = f"Diff unavailable: {exc}"
        self.push_screen(
            ConfirmModal(
                title=title,
                body=f"Source: {source}{remote_note}\nTarget: {zshrc}\n{backup_note}",
                details=details,
                confirm_label="Dry-Run" if self.dry_run else "Apply",
            ),
            callback=lambda ok: self._confirm_apply(name, ok),
        )

    def _confirm_apply(self, theme_name: str, confirmed: bool | None) -> None:
        if not confirmed:
            return
        verb = "Simulating dry-run for" if self.dry_run else "Applying"
        self._start_zshrc_mutation(
            f"{verb} '{theme_name}'...",
            lambda: self.apply_engine.apply_theme(theme_name, dry_run=self.dry_run),
            lambda: theme_name,
            "Success",
            f"Error applying '{theme_name}'",
        )

    def action_restore_backup(self) -> None:
        if not self._can_modify_zshrc("Restore"):
            return
        try:
            zshrc_path = self.apply_engine.resolve_zshrc_path()
        except _TASK_ERRORS as exc:
            self.notify(
                f"Restore error: {exc}",
                title="Error",
                severity="error",
                timeout=8,
            )
            return
        body = (
            f"Dry-run mode: restore of {zshrc_path} will be simulated only."
            if self.dry_run
            else f"Restore the newest backup over {zshrc_path}?"
        )
        self.push_screen(
            ConfirmModal(
                title="Restore Latest Backup",
                body=body,
                confirm_label="Restore",
                confirm_variant="warning",
            ),
            callback=self._confirm_restore,
        )

    def _confirm_restore(self, confirmed: bool | None) -> None:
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
        self._start_zshrc_mutation(
            "Restoring latest .zshrc backup...",
            self.apply_engine.restore_latest_backup,
            self.apply_engine.get_current_theme,
            "Restored",
            "Restore error",
        )


def _import_cli() -> Any:
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    import cli

    return cli


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for omz-preview."""
    return _import_cli().build_parser()


def main(argv: list[str] | None = None) -> int:
    """Main CLI and TUI entrypoint."""
    return int(_import_cli().main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
