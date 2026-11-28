"""Tier 2 E2E tests: boundary, corner-case, and error-handling verification (40 tests)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from .conftest import (
    REPO_ROOT,
    IsolatedEnv,
    LocalGitHubServer,
    current_child_pids,
    navigate_to_theme,
    run_tui_probe,
    wait_for_condition,
    wait_for_preview_settled,
    wait_for_tui_ready,
    widget_plain_text,
)

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def _extract_item_labels(app: Any) -> list[str]:
    list_view = app.query_one("#theme_list")
    return [
        widget_plain_text(label)
        for child in list_view.children
        for label in child.query("Label")
    ]


# ---------------------------------------------------------------------------
# F1: CLI Flag Boundaries (5 tests)
# ---------------------------------------------------------------------------


def test_t2_cli_unknown_flag_exits_nonzero(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--bogus-flag"])
    assert proc.returncode != 0
    assert "Traceback" not in proc.stderr
    assert "usage:" in proc.stderr.lower() or "unrecognized" in proc.stderr.lower()


def test_t2_cli_missing_theme_name_error(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--theme", "does_not_exist_999"])
    assert proc.returncode != 0
    assert "Traceback" not in proc.stderr
    assert "not found" in proc.stderr.lower() or "error" in proc.stderr.lower()
    assert isolated_env.zshrc.read_bytes() == before


def test_t2_cli_invalid_color_mode_rejected(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--theme", "ascii_basic", "--no-apply", "--color-mode", "neon"])
    assert proc.returncode != 0
    assert "invalid choice" in proc.stderr.lower()
    assert "truecolor" in proc.stderr


def test_t2_cli_no_apply_with_missing_zshrc(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.zshrc.unlink()
    proc = run_cli(["--theme", "rprompt_probe", "--no-apply"])
    assert proc.returncode == 0
    assert "LEFT_SIDE>" in proc.stdout
    assert not isolated_env.zshrc.exists()


def test_t2_cli_restore_without_backups(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    before = isolated_env.zshrc.read_bytes()
    proc = run_cli(["--restore"])
    assert proc.returncode != 0
    assert "backup" in proc.stderr.lower() or "error" in proc.stderr.lower()
    assert isolated_env.zshrc.read_bytes() == before


# ---------------------------------------------------------------------------
# F2: Discovery Boundaries (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t2_discovery_missing_omz_dir(
    isolated_env: IsolatedEnv,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    missing_omz = str(isolated_env.root / "nonexistent_omz")
    proc = run_cli(["--list"], env_overrides={"ZSH": missing_omz})
    assert proc.returncode == 0
    assert "Traceback" not in proc.stderr

    monkeypatch.setenv("ZSH", missing_omz)
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert len(app.query_one("#theme_list").children) >= 1


def test_t2_discovery_empty_zsh_and_zsh_custom_env(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    decoy = isolated_env.cwd / "themes" / "evil_decoy.zsh-theme"
    decoy.parent.mkdir(parents=True, exist_ok=True)
    decoy.write_text("PROMPT='EVIL > '\n", encoding="utf-8")

    proc = run_cli(["--list"], env_overrides={"ZSH": "", "ZSH_CUSTOM": ""})
    assert proc.returncode == 0
    lines = {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}
    assert "evil_decoy" not in lines


def test_t2_discovery_path_traversal_rejected(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    outside = isolated_env.root / "secret_outside.zsh-theme"
    outside.write_text("PROMPT='SECRET_LEAK > '\n", encoding="utf-8")

    for bad_name in ("../../etc/passwd", "../secret_outside", "/etc/passwd"):
        proc = run_cli(["--theme", bad_name, "--no-apply"])
        assert proc.returncode != 0
        assert "SECRET_LEAK" not in proc.stdout


def test_t2_discovery_special_chars_and_spaces(
    isolated_env: IsolatedEnv,
    monkeypatch: pytest.MonkeyPatch,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
    load_app_class: Callable[[], type[Any]],
) -> None:
    spaced_custom = isolated_env.root / "custom themes dir"
    (spaced_custom / "themes").mkdir(parents=True, exist_ok=True)
    (spaced_custom / "themes" / "spaced+one.zsh-theme").write_text(
        "PROMPT='SPACED_CUSTOM > '\n", encoding="utf-8"
    )
    overrides = {"ZSH_CUSTOM": str(spaced_custom)}
    list_proc = run_cli(["--list"], env_overrides=overrides)
    assert list_proc.returncode == 0
    assert "wezm+" in list_proc.stdout
    assert "spaced+one" in list_proc.stdout

    prev_proc = run_cli(["--theme", "wezm+", "--no-apply"], env_overrides=overrides)
    assert prev_proc.returncode == 0
    assert "wezm-plus" in prev_proc.stdout

    monkeypatch.setenv("ZSH_CUSTOM", str(spaced_custom))
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)

    async def _run_tui() -> None:
        async with app.run_test(size=(100, 30)) as pilot:
            await wait_for_tui_ready(app, pilot)
            assert await navigate_to_theme(app, pilot, "spaced+one")
            out = await wait_for_preview_settled(
                app, pilot, expected_substr="SPACED_CUSTOM"
            )
            assert "SPACED_CUSTOM" in out

    import asyncio

    asyncio.run(_run_tui())


def test_t2_discovery_http_403_github_api(
    isolated_env: IsolatedEnv,
    local_github_server: LocalGitHubServer,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    local_github_server.mode = "403"
    isolated_env.write_sitecustomize(
        local_github_server.repo_api_url,
        local_github_server.raw_theme_url,
    )
    proc = run_cli(["--list"], include_site_override=True)
    assert proc.returncode == 0
    assert "Traceback" not in proc.stderr
    assert "ascii_basic" in proc.stdout


def test_t2_discovery_corrupt_or_empty_cache_recovers(
    isolated_env: IsolatedEnv,
    local_github_server: LocalGitHubServer,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    cache_dir = isolated_env.xdg_cache / "omz-theme-picker" / "themes"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "remote_list.txt"
    cache_file.write_text("", encoding="utf-8")
    expired = time.time() - 200000
    os.utime(cache_file, (expired, expired))

    isolated_env.write_sitecustomize(
        local_github_server.repo_api_url,
        local_github_server.raw_theme_url,
    )
    proc = run_cli(["--list"], include_site_override=True)
    assert proc.returncode == 0
    assert "remote_sky" in proc.stdout
    assert "remote_sky" in cache_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# F3: Sandbox Isolation Boundaries (5 tests)
# ---------------------------------------------------------------------------


def test_t2_sandbox_missing_omz_graceful(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    missing_omz = isolated_env.root / "missing_omz"
    proc = run_cli(
        ["--theme", "mycustom", "--no-apply"],
        env_overrides={"ZSH": str(missing_omz)},
    )
    assert "Traceback" not in proc.stderr
    assert proc.returncode in (0, 1)


def test_t2_sandbox_broken_real_omz_symlink(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    dangling = isolated_env.home / ".oh-my-zsh"
    dangling.symlink_to(isolated_env.root / "nonexistent_target")
    proc = run_cli(["--theme", "ascii_basic", "--no-apply"])
    assert proc.returncode == 0
    assert "Traceback" not in proc.stderr


def test_t2_sandbox_spaces_in_all_paths(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    spaced_root = isolated_env.root / "dir with spaces"
    spaced_omz = spaced_root / "omz dir"
    spaced_custom = spaced_root / "custom dir"
    spaced_zdot = spaced_root / "zdot dir"
    spaced_tmp = spaced_root / "tmp dir"
    for d in (spaced_omz, spaced_custom, spaced_zdot, spaced_tmp):
        d.mkdir(parents=True, exist_ok=True)
    for item in isolated_env.omz.iterdir():
        dest = spaced_omz / item.name
        if item.is_dir():
            import shutil

            shutil.copytree(item, dest)
        else:
            import shutil

            shutil.copy2(item, dest)
    (spaced_zdot / ".zshrc").write_text('ZSH_THEME="ascii_basic"\n', encoding="utf-8")

    proc = run_cli(
        ["--theme", "ascii_basic", "--no-apply"],
        env_overrides={
            "ZSH": str(spaced_omz),
            "ZSH_CUSTOM": str(spaced_custom),
            "ZDOTDIR": str(spaced_zdot),
            "TMPDIR": str(spaced_tmp),
        },
    )
    assert proc.returncode == 0
    assert "omz-host" in proc.stdout


def test_t2_sandbox_injection_in_theme_name(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    marker = isolated_env.cwd / "pwned"
    payload = f'x";touch {marker};#'
    proc = run_cli(["--theme", payload, "--no-apply"])
    assert proc.returncode != 0
    assert not marker.exists()
    assert not any(isolated_env.root.rglob("pwned"))


def test_t2_sandbox_concurrent_isolated_runs(
    isolated_env: IsolatedEnv,
) -> None:
    env = isolated_env.env_dict()
    p1 = subprocess.Popen(
        [
            sys.executable,
            str(REPO_ROOT / "cli.py"),
            "--theme",
            "rprompt_probe",
            "--no-apply",
        ],
        cwd=isolated_env.cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p2 = subprocess.Popen(
        [
            sys.executable,
            str(REPO_ROOT / "cli.py"),
            "--theme",
            "status_probe",
            "--no-apply",
        ],
        cwd=isolated_env.cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out1, err1 = p1.communicate(timeout=15)
    out2, err2 = p2.communicate(timeout=15)
    assert p1.returncode == 0, err1
    assert p2.returncode == 0, err2
    assert "LEFT_SIDE>" in out1
    assert "OK_ZERO" in out2
    assert isolated_env.remaining_sandbox_dirs() == []


# ---------------------------------------------------------------------------
# F4: Preview Engine Boundaries (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t2_preview_narrow_width_40x12(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(40, 12)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "rprompt_probe")
        out = await wait_for_preview_settled(app, pilot, expected_substr="LEFT_SIDE>")
        assert "LEFT_SIDE>" in out


@pytest.mark.asyncio
async def test_t2_preview_wide_width_160x40(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "rprompt_probe")
        out = await wait_for_preview_settled(app, pilot, expected_substr="LEFT_SIDE>")
        assert "LEFT_SIDE>" in out
        assert "[RIGHT_SIDE]" in out


@pytest.mark.asyncio
async def test_t2_preview_exit_code_1_explicit(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "status_probe")
        out0 = await wait_for_preview_settled(app, pilot, expected_substr="OK_ZERO")
        assert "OK_ZERO" in out0
        await pilot.press("s")
        out = await wait_for_preview_settled(app, pilot, expected_substr="ERR_ONE")
        assert "ERR_ONE" in out
        assert "OK_ZERO" not in out


def test_t2_preview_missing_zsh_binary(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    check_proc = run_cli(["--check"], exclude_paths=("zsh",))
    assert check_proc.returncode != 0
    assert (
        "not found" in check_proc.stdout.lower()
        or "missing" in check_proc.stdout.lower()
    )

    prev_proc = run_cli(
        ["--theme", "ascii_basic", "--no-apply"],
        exclude_paths=("zsh",),
    )
    assert prev_proc.returncode != 0
    assert "Traceback" not in prev_proc.stderr
    assert "zsh" in f"{prev_proc.stdout}\n{prev_proc.stderr}".lower()


@pytest.mark.slow
def test_t2_preview_hanging_theme_timeout(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    slow_theme = isolated_env.omz / "themes" / "slow_probe.zsh-theme"
    slow_theme.write_text(
        "precmd() { sleep 10; }\nPROMPT='SLOW > '\n", encoding="utf-8"
    )
    before_children = current_child_pids()
    start = time.monotonic()
    proc = run_cli(["--theme", "slow_probe", "--no-apply"], timeout=8.0)
    elapsed = time.monotonic() - start
    assert elapsed < 6.5
    combined = f"{proc.stdout}\n{proc.stderr}".lower()
    assert proc.returncode != 0 or "timed out" in combined or "timeout" in combined
    after_children = current_child_pids()
    assert after_children <= before_children


def test_t2_preview_prompt_with_echo_literal(
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    proc = run_cli(["--theme", "echo_literal_probe", "--no-apply"])
    assert proc.returncode == 0
    assert "echo literal >" in proc.stdout


# ---------------------------------------------------------------------------
# F5: Nerd Font Detection Boundaries (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t2_nf_escape_sequence_in_source(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        labels = _extract_item_labels(app)
        matching = [lbl for lbl in labels if "nf_escape_probe" in lbl]
        assert matching and "[NF]" in matching[0]


@pytest.mark.asyncio
async def test_t2_nf_supplementary_pua_planes(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        labels = _extract_item_labels(app)
        matching = [lbl for lbl in labels if "nf_supp_probe" in lbl]
        assert matching and "[NF]" in matching[0]


def test_t2_nf_missing_fc_list_binary(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    # Build a PATH containing zsh/git/python but excluding fc-list.
    isolated_env.bin_dir.mkdir(parents=True, exist_ok=True)
    for exe in ("zsh", "git"):
        import shutil

        found = shutil.which(exe)
        if found:
            dst = isolated_env.bin_dir / exe
            if not dst.exists():
                dst.symlink_to(found)

    check_proc = run_cli(
        ["--check"],
        env_overrides={"PATH": str(isolated_env.bin_dir)},
    )
    assert check_proc.returncode == 0
    assert "Traceback" not in check_proc.stderr

    tui_proc, data = run_tui_probe(
        isolated_env,
        env_overrides={"PATH": str(isolated_env.bin_dir)},
        nf_theme="nf_pua_probe",
        nf_expected="NF >",
    )
    assert tui_proc.returncode == 0, tui_proc.stderr
    assert data["nav_nf"] is True
    assert "NF >" in data["nf_preview"]
    assert data["banner_visible"] is True
    assert "Note:" in data["banner_text"]


@pytest.mark.asyncio
async def test_t2_nf_non_pua_unicode_no_false_positive(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        labels = _extract_item_labels(app)
        matching = [lbl for lbl in labels if "unicode_clean" in lbl]
        assert matching and "[NF]" not in matching[0]


@pytest.mark.asyncio
async def test_t2_nf_filter_all_nf_empty_state(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    for theme_file in (isolated_env.omz / "themes").glob("*.zsh-theme"):
        if theme_file.stem != "nf_pua_probe":
            theme_file.unlink()
    for theme_file in (isolated_env.omz_custom / "themes").rglob("*.zsh-theme"):
        theme_file.unlink()

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        for _ in range(4):
            if "No-NF" in widget_plain_text(app.query_one("#theme_count")):
                break
            await pilot.press("t")
            await pilot.pause(0.05)
        assert "No-NF" in widget_plain_text(app.query_one("#theme_count"))
        assert "0/" in widget_plain_text(app.query_one("#theme_count"))
        await pilot.press("j", "k", "enter")
        await pilot.pause(0.05)
        assert len(app.screen_stack) == 1


# ---------------------------------------------------------------------------
# F6: TUI Boundaries (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_t2_tui_empty_theme_list_navigation(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    for theme_file in (isolated_env.omz / "themes").glob("*.zsh-theme"):
        theme_file.unlink()
    for theme_file in (isolated_env.omz_custom / "themes").rglob("*.zsh-theme"):
        theme_file.unlink()

    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause(0.15)
        assert "0/0" in widget_plain_text(app.query_one("#theme_count"))
        await pilot.press("j", "k", "g", "G", "enter", "/")
        await pilot.pause(0.05)
        assert len(app.screen_stack) == 1


@pytest.mark.asyncio
async def test_t2_tui_search_zero_matches_and_recovery(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        total = len(app.query_one("#theme_list").children)
        await pilot.press("/")
        for ch in "no_such_theme_xyz":
            await pilot.press(ch)
        assert await wait_for_condition(
            pilot,
            lambda: f"0/{total}" in widget_plain_text(app.query_one("#theme_count")),
        )
        assert f"0/{total}" in widget_plain_text(app.query_one("#theme_count"))
        assert "No matching themes" in widget_plain_text(app.query_one("#preview_meta"))
        await pilot.press("enter")
        await pilot.pause(0.05)
        assert len(app.screen_stack) == 1

        await pilot.press("escape")
        assert await wait_for_condition(
            pilot,
            lambda: f"{total}/{total}"
            in widget_plain_text(app.query_one("#theme_count")),
        )
        assert f"{total}/{total}" in widget_plain_text(app.query_one("#theme_count"))
        assert app.query_one("#theme_list").has_focus


@pytest.mark.asyncio
async def test_t2_tui_cursor_clamp_top_bottom(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        list_view = app.query_one("#theme_list")
        total = len(list_view.children)
        await pilot.press("g", "k", "pageup")
        await pilot.pause(0.05)
        assert list_view.index == 0

        await pilot.press("G", "j", "pagedown")
        await pilot.pause(0.05)
        assert list_view.index == total - 1


@pytest.mark.asyncio
async def test_t2_tui_narrow_40x12_layout(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(40, 12)) as pilot:
        await wait_for_tui_ready(app, pilot)
        preview_size = app.query_one("#preview_output").size
        assert preview_size.width > 0 and preview_size.height > 0
        assert app.query_one("#sidebar").size.width > 0
        total = len(app.query_one("#theme_list").children)
        assert total >= 15

        await pilot.press("j", "/")
        await pilot.press("a", "s", "c", "i", "i")
        assert await wait_for_condition(
            pilot,
            lambda: "1/" in widget_plain_text(app.query_one("#theme_count")),
        )
        assert "1/" in widget_plain_text(app.query_one("#theme_count"))

        await pilot.press("escape")
        assert await wait_for_condition(
            pilot,
            lambda: f"{total}/{total}"
            in widget_plain_text(app.query_one("#theme_count")),
        )
        assert app.query_one("#theme_list").has_focus

        await pilot.press("?")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        assert "omz-preview Help" in widget_plain_text(
            app.screen.query_one("#help_title")
        )
        await pilot.press("escape")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) == 1)
        assert len(app.screen_stack) == 1


@pytest.mark.asyncio
async def test_t2_tui_wide_160x40_layout(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert app.query_one("#preview_output").size.width >= 100
        assert await navigate_to_theme(app, pilot, "rprompt_probe")
        out = await wait_for_preview_settled(app, pilot, expected_substr="[RIGHT_SIDE]")
        assert "[RIGHT_SIDE]" in out


@pytest.mark.asyncio
async def test_t2_tui_single_apply_no_duplicate_backup(
    isolated_env: IsolatedEnv,
    load_app_class: Callable[[], type[Any]],
) -> None:
    app_cls = load_app_class()
    app = app_cls(fetch_remote=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await wait_for_tui_ready(app, pilot)
        assert await navigate_to_theme(app, pilot, "status_probe")
        await pilot.press("enter")
        assert await wait_for_condition(pilot, lambda: len(app.screen_stack) > 1)
        await pilot.press("y")
        assert await wait_for_condition(
            pilot,
            lambda: len(app.screen_stack) == 1
            and 'ZSH_THEME="status_probe"'
            in isolated_env.zshrc.read_text(encoding="utf-8"),
        )
        assert len(app.screen_stack) == 1
        assert 'ZSH_THEME="status_probe"' in isolated_env.zshrc.read_text(
            encoding="utf-8"
        )
        assert len(list(isolated_env.zdotdir.glob(".zshrc.backup_*"))) == 1


# ---------------------------------------------------------------------------
# F7: Apply Safety Boundaries (7 tests)
# ---------------------------------------------------------------------------


def test_t2_apply_zdotdir_profile(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    home_zshrc = isolated_env.home / ".zshrc"
    home_zshrc.write_text('# HOME_SENTINEL\nZSH_THEME="sentinel"\n', encoding="utf-8")
    proc = run_cli(["--theme", "rprompt_probe"])
    assert proc.returncode == 0
    assert 'ZSH_THEME="rprompt_probe"' in isolated_env.zshrc.read_text(encoding="utf-8")
    assert "HOME_SENTINEL" in home_zshrc.read_text(encoding="utf-8")
    assert 'ZSH_THEME="sentinel"' in home_zshrc.read_text(encoding="utf-8")


def test_t2_apply_symlinked_zshrc_relative_and_nested(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    real_dir = isolated_env.zdotdir / "real"
    sub_dir = isolated_env.zdotdir / "sub"
    real_dir.mkdir(parents=True, exist_ok=True)
    sub_dir.mkdir(parents=True, exist_ok=True)

    target = real_dir / "target.zshrc"
    target.write_text(
        f'export ZSH="{isolated_env.omz}"\nZSH_THEME="ascii_basic"\nsource $ZSH/oh-my-zsh.sh\n',
        encoding="utf-8",
    )
    link1 = sub_dir / "link1"
    link1.symlink_to(Path("..") / "real" / "target.zshrc")
    isolated_env.zshrc.unlink()
    isolated_env.zshrc.symlink_to(Path("sub") / "link1")

    proc = run_cli(["--theme", "rprompt_probe"])
    assert proc.returncode == 0
    assert isolated_env.zshrc.is_symlink()
    assert 'ZSH_THEME="rprompt_probe"' in target.read_text(encoding="utf-8")
    assert list(real_dir.glob("target.zshrc.backup_*"))


def test_t2_apply_commented_and_missing_zsh_theme(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.zshrc.write_text(
        f'# ZSH_THEME="old"\nexport ZSH="{isolated_env.omz}"\nsource $ZSH/oh-my-zsh.sh\n',
        encoding="utf-8",
    )
    proc = run_cli(["--theme", "rprompt_probe"])
    assert proc.returncode == 0
    content = isolated_env.zshrc.read_text(encoding="utf-8")
    assert '# ZSH_THEME="old"' in content
    lines = content.splitlines()
    theme_idx = next(
        i for i, ln in enumerate(lines) if ln.strip() == 'ZSH_THEME="rprompt_probe"'
    )
    source_idx = next(i for i, ln in enumerate(lines) if "oh-my-zsh.sh" in ln)
    assert theme_idx < source_idx

    zsh_check = subprocess.run(
        ["zsh", "-fc", f'source "{isolated_env.zshrc}"; print -r -- "$ZSH_THEME"'],
        env=isolated_env.env_dict(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert zsh_check.returncode == 0
    assert zsh_check.stdout.strip() == "rprompt_probe"

    # Also test .zshrc with NO ZSH_THEME line at all.
    isolated_env.zshrc.write_text(
        f'export ZSH="{isolated_env.omz}"\nsource $ZSH/oh-my-zsh.sh\n',
        encoding="utf-8",
    )
    proc2 = run_cli(["--theme", "status_probe"])
    assert proc2.returncode == 0
    lines2 = isolated_env.zshrc.read_text(encoding="utf-8").splitlines()
    assert lines2.index('ZSH_THEME="status_probe"') < next(
        i for i, ln in enumerate(lines2) if "oh-my-zsh.sh" in ln
    )


def test_t2_apply_indented_and_exported_zsh_theme(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.zshrc.write_text(
        f'  ZSH_THEME="old"\nexport ZSH="{isolated_env.omz}"\nsource $ZSH/oh-my-zsh.sh\n',
        encoding="utf-8",
    )
    assert run_cli(["--theme", "rprompt_probe"]).returncode == 0
    lines_indented = isolated_env.zshrc.read_text(encoding="utf-8").splitlines()
    assert lines_indented[0] == '  ZSH_THEME="rprompt_probe"'
    assert sum(1 for ln in lines_indented if "ZSH_THEME=" in ln) == 1

    isolated_env.zshrc.write_text(
        f'export ZSH_THEME="old"\nexport ZSH="{isolated_env.omz}"\nsource $ZSH/oh-my-zsh.sh\n',
        encoding="utf-8",
    )
    assert run_cli(["--theme", "status_probe"]).returncode == 0
    lines_exported = isolated_env.zshrc.read_text(encoding="utf-8").splitlines()
    assert lines_exported[0] == 'export ZSH_THEME="status_probe"'
    assert sum(1 for ln in lines_exported if "ZSH_THEME=" in ln) == 1


def test_t2_apply_broken_zshrc_zsh_n_rollback(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    broken_content = 'ZSH_THEME="old"\nif true; then\n'
    isolated_env.zshrc.write_text(broken_content, encoding="utf-8")
    proc = run_cli(["--theme", "ascii_basic"])
    assert proc.returncode != 0
    assert (
        "syntax" in proc.stderr.lower()
        or "rollback" in proc.stderr.lower()
        or "rolled back" in proc.stderr.lower()
    )
    assert isolated_env.zshrc.read_text(encoding="utf-8") == broken_content


def test_t2_apply_dangling_symlink_zshrc_error(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    isolated_env.zshrc.unlink()
    missing_target = isolated_env.zdotdir / "nonexistent_target.zshrc"
    isolated_env.zshrc.symlink_to(missing_target)

    proc = run_cli(["--theme", "ascii_basic"])
    assert proc.returncode != 0
    assert isolated_env.zshrc.is_symlink()
    assert not missing_target.exists()


def test_t2_apply_empty_zsh_custom_fallback(
    isolated_env: IsolatedEnv,
    run_cli: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    cache_themes = isolated_env.xdg_cache / "omz-theme-picker" / "themes"
    cache_themes.mkdir(parents=True, exist_ok=True)
    (cache_themes / "cached_fallback.zsh-theme").write_text(
        "PROMPT='CACHED_FALLBACK > '\n", encoding="utf-8"
    )
    proc = run_cli(["--theme", "cached_fallback"], env_overrides={"ZSH_CUSTOM": ""})
    assert proc.returncode == 0
    installed = isolated_env.omz / "custom" / "themes" / "cached_fallback.zsh-theme"
    assert installed.is_file()
    assert not (isolated_env.cwd / "themes").exists()
