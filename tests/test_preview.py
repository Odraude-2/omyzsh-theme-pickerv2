"""Tests for src.preview.engine (PreviewEngine & PreviewResult)."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

_ANSI_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")


def test_zsh_preflight_missing_binary(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    orig_which = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda name: None if name == "zsh" else orig_which(name)
    )

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        result = engine.generate_preview_details("alpha")
        assert result.error is not None
        assert "zsh" in result.error.lower()


def test_render_builtin_and_nested_custom_themes(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)

        alpha = engine.generate_preview_details("alpha")
        assert alpha.error is None
        assert alpha.prompt.strip() != ""
        assert alpha.elapsed_ms >= 0
        assert alpha.cached is False

        p10k = engine.generate_preview_details("powerlevel10k/powerlevel10k")
        assert p10k.error is None
        assert "P10K:" in p10k.output
        assert p10k.elapsed_ms >= 0


def test_exit_code_0_vs_1(mock_omz: Path, isolate_environment: SimpleNamespace) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        res_ok = engine.generate_preview_details("robbyrussell", exit_code=0)
        res_err = engine.generate_preview_details("robbyrussell", exit_code=1)
        assert res_ok.error is None
        assert res_err.error is None
        assert res_ok.output != res_err.output


def test_dirty_git_true_vs_false(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        dirty = engine.generate_preview_details("robbyrussell", dirty_git=True)
        clean = engine.generate_preview_details("robbyrussell", dirty_git=False)

        assert dirty.error is None
        assert clean.error is None
        assert "main" in dirty.output
        assert "main" in clean.output
        assert "✗" in dirty.output
        assert "✗" not in clean.output


def test_rprompt_and_width_alignment(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        narrow = engine.generate_preview_details("rprompt_demo", width=50)
        wide = engine.generate_preview_details("rprompt_demo", width=100)

        assert narrow.error is None
        assert "LEFT>" in narrow.prompt
        assert "<RIGHT" in narrow.rprompt

        narrow_plain = _ANSI_SGR_RE.sub("", narrow.output)
        wide_plain = _ANSI_SGR_RE.sub("", wide.output)
        assert len(wide_plain) > len(narrow_plain)


def test_multiline_and_precmd_hook(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        res = engine.generate_preview_details("multiline_precmd")
        assert res.error is None
        assert "PRECMD_OK" in res.output
        assert "\n" in res.output


def test_osc_and_zle_markers_stripped_preserving_sgr(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        res = engine.generate_preview_details("osc_zle", color_mode="auto")
        assert res.error is None
        assert "OSC_OK" in res.output
        assert "\x1b]0;" not in res.output
        assert "title" not in res.output
        assert "%{" not in res.output
        assert "%}" not in res.output
        assert _ANSI_SGR_RE.search(res.output) is not None


def test_color_mode_mono_strips_ansi(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        res = engine.generate_preview_details("alpha", color_mode="mono")
        assert res.error is None
        assert "\x1b[" not in res.output


def test_uses_nerd_font_flag(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        nf = engine.generate_preview_details("nerdfont_demo")
        plain = engine.generate_preview_details("alpha")
        assert nf.uses_nerd_font is True
        assert plain.uses_nerd_font is False


def test_missing_theme_returns_error_result(
    mock_omz: Path,
    isolate_environment: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import requests

    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    def _offline_get(*_args: object, **_kwargs: object) -> object:
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", _offline_get)

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        res = engine.generate_preview_details("missing_xyz")
        assert res.error is not None


def test_lru_cache_hits_misses_key_isolation_and_eviction(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery, cache_size=2)

        r1 = engine.generate_preview_details(
            "alpha", width=80, exit_code=0, dirty_git=True
        )
        assert r1.cached is False

        r2 = engine.generate_preview_details(
            "alpha", width=80, exit_code=0, dirty_git=True
        )
        assert r2.cached is True
        assert engine.cache_info()["hits"] >= 1

        r3 = engine.generate_preview_details(
            "alpha", width=80, exit_code=1, dirty_git=True
        )
        assert r3.cached is False

        engine.clear_cache()
        cleared_info = engine.cache_info()
        assert cleared_info.get("size", cleared_info.get("currsize")) == 0
        r4 = engine.generate_preview_details(
            "alpha", width=80, exit_code=0, dirty_git=True
        )
        assert r4.cached is False

        engine.generate_preview_details("robbyrussell")
        engine.generate_preview_details("wezm+")
        evicted_info = engine.cache_info()
        assert evicted_info.get("size", evicted_info.get("currsize")) <= 2


def test_no_leaked_fds_or_child_processes(
    mock_omz: Path, isolate_environment: SimpleNamespace
) -> None:
    from src.preview.engine import PreviewEngine
    from src.sandbox.manager import SandboxManager
    from src.themes.discovery import ThemeDiscovery

    if shutil.which("zsh") is None:
        pytest.skip("zsh binary is not installed")

    discovery = ThemeDiscovery(
        omz_path=mock_omz,
        custom_path=mock_omz / "custom",
        cache_dir=isolate_environment.xdg_cache / "themes",
    )
    fd_dir = Path("/proc/self/fd")
    before_fds = len(list(fd_dir.iterdir())) if fd_dir.is_dir() else None

    with SandboxManager(omz_path=mock_omz) as sandbox:
        engine = PreviewEngine(sandbox, discovery)
        for theme in (
            "alpha",
            "robbyrussell",
            "wezm+",
            "rprompt_demo",
            "multiline_precmd",
        ):
            engine.generate_preview(theme)
            engine.generate_preview(theme)

    if before_fds is not None:
        after_fds = len(list(fd_dir.iterdir()))
        assert after_fds <= before_fds + 1

    # Ensure no lingering zombie children remain waitable.
    with pytest.raises(ChildProcessError):
        os.waitpid(-1, os.WNOHANG)
