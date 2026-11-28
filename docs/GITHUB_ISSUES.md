# GitHub Issues & API Write Probe — `Odraude-2/omyzsh-theme-pickerv2`

## 1. Existing Repository Issues Check

Queried `https://api.github.com/repos/Odraude-2/omyzsh-theme-pickerv2/issues?state=all` on `2026-11-26T06:47:25Z`:
- **Existing Issue #1 (Open):**
  - **URL:** `https://github.com/Odraude-2/omyzsh-theme-pickerv2/issues/1`
  - **Title:** `nerd fonts or fonts check`
  - **Author:** `Odraude-2` (opened `2026-02-05T04:36:47Z`)
  - **Body:** `"at the time if the theme uses nerd fonts or any other in the preview you may see some weird characters "`
  - **Resolution Plan:** Addressed directly by Issue Draft #5 below (`src/preview/fonts.py`, static PUA/Powerline glyph detection, `fc-list` font check, UI `[NF]` badge, warning banner, and `No-NF` filter).

---

## 2. GitHub Write Access Probe (Exact Command & Output)

No `gh` CLI binary, `GH_TOKEN`/`GITHUB_TOKEN` environment variables, `~/.config/gh` session, or git HTTPS credentials are present in this environment. Both initial (`2026-11-26T06:47:25Z`) and final closeout (`2026-11-28T05:07:56Z`) non-destructive probes confirmed that remote write permissions for **GitHub Issues**, **git push**, and **Pull Request creation** are unavailable:

### 2.1 Final Closeout Re-Verification (`2026-11-28T05:07:54Z`)

```text
$ which gh 2>&1 || echo "gh: not installed"
which: no gh in (/home/eduardo/.gemini/antigravity/bin:/home/eduardo/.config/Antigravity/bin:/home/eduardo/.local/bin:/home/eduardo/.local/bin:/home/eduardo/.opencode/bin:/home/eduardo/.cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/lib/jvm/default/bin:/usr/bin/site_perl:/usr/bin/vendor_perl:/usr/bin/core_perl:/home/eduardo/.spicetify:/home/eduardo/.npm-global/bin:/home/eduardo/.local/flutter/bin)
gh: not installed

$ gh auth status 2>&1 || true
bash: line 5: gh: command not found

$ env | grep -iE '^(gh|github)_' || echo "no GH_*/GITHUB_* env vars"
no GH_*/GITHUB_* env vars

$ ls -la ~/.config/gh 2>&1 || true
ls: cannot access '/home/eduardo/.config/gh': No such file or directory

$ GIT_TERMINAL_PROMPT=0 git credential fill <<'EOF' 2>&1 || true
protocol=https
host=github.com
EOF
fatal: could not read Username for 'https://github.com': terminal prompts disabled

$ GIT_TERMINAL_PROMPT=0 git -C /home/eduardo/teamwork_projects/omyzsh_theme_pickerv2 ls-remote origin 2>&1 || true
6f732f84f6f59fd1d977b7d58f891e2f44828e0b	HEAD
6f732f84f6f59fd1d977b7d58f891e2f44828e0b	refs/heads/main
516a713639a7a6009d96679226cef99bdba3a258	refs/tags/v1.0.0

$ GIT_TERMINAL_PROMPT=0 git -C /home/eduardo/teamwork_projects/omyzsh_theme_pickerv2 push --dry-run origin main 2>&1 || true
fatal: could not read Username for 'https://github.com': terminal prompts disabled

$ curl -sS -i -X POST https://api.github.com/repos/Odraude-2/omyzsh-theme-pickerv2/issues -H "Accept: application/vnd.github+json" -d '{}'
HTTP/2 401 
content-type: application/json; charset=utf-8
x-github-media-type: github.v3; format=json
access-control-expose-headers: ETag, Link, Location, Retry-After, X-GitHub-OTP, X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Used, X-RateLimit-Resource, X-RateLimit-Reset, X-OAuth-Scopes, X-Accepted-OAuth-Scopes, X-Poll-Interval, X-GitHub-Media-Type, X-GitHub-SSO, X-GitHub-Request-Id, X-GitHub-Edge-Region, Deprecation, Sunset
access-control-allow-origin: *
strict-transport-security: max-age=31536000; includeSubdomains; preload
x-frame-options: deny
x-content-type-options: nosniff
x-xss-protection: 0
referrer-policy: origin-when-cross-origin, strict-origin-when-cross-origin
content-security-policy: default-src 'none'
vary: Accept-Encoding, Accept, X-Requested-With
server: github.com
date: Sat, 28 Nov 2026 05:07:56 GMT
x-ratelimit-limit: 60
x-ratelimit-remaining: 55
x-ratelimit-used: 5
x-ratelimit-resource: core
x-ratelimit-reset: 1795843343
content-length: 120
x-github-request-id: 1AC2:6648C:A30CB8:201D0B5:6B0A61AB
x-github-edge-region: iad

{
  "message": "Requires authentication",
  "documentation_url": "https://docs.github.com/rest",
  "status": "401"
}
```

### 2.2 Initial M0 Probe (`2026-11-26T06:47:25Z`)

```text
$ curl -sS -i -X POST https://api.github.com/repos/Odraude-2/omyzsh-theme-pickerv2/issues -H "Accept: application/vnd.github+json" -d '{}'
HTTP/2 401 
date: Thu, 26 Nov 2026 06:47:25 GMT
x-github-request-id: F7C2:119885:2BBEC1E:8A06E1D:6B07D5FC

{
  "message": "Requires authentication",
  "documentation_url": "https://docs.github.com/rest",
  "status": "401"
}
```

Because remote GitHub write permissions (for both `POST /issues` and `git push` / Pull Requests) remain unavailable, all 8 prioritized, ready-to-submit issue payloads are documented below, and all 6 workstream branches plus the cleanly integrated `main` branch are preserved locally.

---

## 3. Ready-to-Submit Issue Payloads

### Issue Draft 1: Fix Sandbox Isolation Breach, Shared `/tmp` Race, and Shell Injection
- **Title:** `[P0][Security/Bug] SandboxManager symlinks and mutates real ~/.oh-my-zsh/custom/themes, races on /tmp/omz-preview, and allows shell injection`
- **Labels:** `bug`, `security`, `priority: P0`
- **Priority:** P0 (Critical Safety / Correctness)
- **Context:**
  - `src/sandbox/manager.py:31-36` creates `os.symlink(Path.home() / ".oh-my-zsh", self.omz_path)`.
  - `src/sandbox/manager.py:46-54` then runs `(self.omz_path / "custom/themes").mkdir(parents=True, exist_ok=True)` and `shutil.copy(theme_path, dest)` directly through that symlink.
  - `src/sandbox/manager.py:12, 20-21` hardcodes `/tmp/omz-preview`, colliding across concurrent runs and failing on multi-user systems.
  - `src/sandbox/manager.py:59-60, 66` interpolates `export ZSH_THEME="{theme_name}"` inside double quotes and leaves `source $ZSH/oh-my-zsh.sh` unquoted.
- **Reproduction Steps:**
  1. Run `SandboxManager().setup()` and `create_zshrc("bureau", Path("<omz>/themes/bureau.zsh-theme"))` in an isolated `$HOME` copy containing `.oh-my-zsh`.
  2. Observe `bureau.zsh-theme` is newly created inside `$HOME/.oh-my-zsh/custom/themes/` (verified empirically on `6f732f8` across 3 runs).
  3. Pass a theme name containing `$(touch /tmp/pwned)` or `"` to `create_zshrc()`; Zsh evaluates it inside double quotes.
- **Expected Outcome:**
  Previewing any number of themes must never create, modify, or delete any file in `~/.oh-my-zsh` or `~/.zshrc`, must isolate `ZSH_CUSTOM` and `ZSH_CACHE_DIR` inside a unique per-instance `tempfile.TemporaryDirectory`, and must safely quote/escape `ZSH_THEME` and all shell paths.
- **Acceptance Criteria:**
  - [ ] `SandboxManager` uses `tempfile.TemporaryDirectory(prefix="omz-preview-")` when `base_path` is omitted and cleans up reliably.
  - [ ] Read-only OMZ assets (`lib`, `themes`, `oh-my-zsh.sh`) are linked individually without writing into `$ZSH` or `~/.oh-my-zsh`; `custom/` and `cache/` live strictly inside the sandbox directory.
  - [ ] `ZSH` env var is respected when locating Oh My Zsh, with graceful handling when OMZ is absent.
  - [ ] `ZSH_THEME` and paths with spaces/metacharacters are safely escaped/passed (no command injection).
  - [ ] Ephemeral sample git repository is created inside the sandbox for deterministic prompt rendering.

---

### Issue Draft 2: Fix `ApplyEngine` `.zshrc` Corruption, `$ZDOTDIR`, Symlinks, and Validation
- **Title:** `[P0][Bug] ApplyEngine ignores $ZDOTDIR, breaks symlinked .zshrc, appends ZSH_THEME after oh-my-zsh.sh, and lacks zsh -n rollback`
- **Labels:** `bug`, `priority: P0`
- **Priority:** P0 (Critical Safety / Correctness)
- **Context:**
  - `src/apply/engine.py:15` hardcodes `Path.home() / ".zshrc"` instead of `${ZDOTDIR:-$HOME}/.zshrc`.
  - `src/apply/engine.py:16` and `src/themes/discovery.py:23` evaluate `Path("")` if `ZSH_CUSTOM=""` or `ZSH=""` is exported empty.
  - `src/apply/engine.py:39` checks `if ".cache" in str(theme_path):`, which silently ignores `theme_path is None` and false-positives if `$HOME` contains `.cache`.
  - `src/apply/engine.py:65-73` uses `re.compile(r'^ZSH_THEME=.*$', re.MULTILINE)`, failing on commented `# ZSH_THEME=`, indented/`export ZSH_THEME=`, replacing all conditional branches, interpreting backslashes in `re.sub`, appending at EOF (after `source $ZSH/oh-my-zsh.sh`), and writing non-atomically without `zsh -n` validation.
  - `src/themes/discovery.py:43-47, 92-94` and `src/apply/engine.py:47-53` break nested custom themes (`subdir/theme` such as `powerlevel10k/powerlevel10k`).
- **Reproduction Steps:**
  1. Set `ZDOTDIR=/tmp/zdot` with a symlinked `$ZDOTDIR/.zshrc -> dotfiles/.zshrc` containing `# ZSH_THEME="robbyrussell"\nsource $ZSH/oh-my-zsh.sh`.
  2. Call `ApplyEngine(discovery).apply_theme("agnoster")`.
  3. Observe `FileNotFoundError` (ignores `ZDOTDIR`), or if using `~/.zshrc`, `ZSH_THEME="agnoster"` is appended at EOF after `source $ZSH/oh-my-zsh.sh` (never loaded) and any symlink is replaced if atomic rename targets the symlink directly.
  4. Call `apply_theme("nonexistent-theme")`; `ApplyEngine` writes `ZSH_THEME="nonexistent-theme"` and returns success.
- **Expected Outcome:**
  `ApplyEngine` resolves `${ZDOTDIR:-$HOME}/.zshrc` and symlinks (`Path.resolve()`), validates the theme exists before editing, updates only the first active uncommented `ZSH_THEME=` (or inserts before `source $ZSH/oh-my-zsh.sh`), writes atomically (`encoding="utf-8"`), validates syntax via `zsh -n` with automatic rollback on failure, and supports `--dry-run` diff and backup restoration.
- **Acceptance Criteria:**
  - [ ] Respects `$ZDOTDIR`, `$ZSH`, and `$ZSH_CUSTOM` (handling empty-string env vars safely).
  - [ ] Preserves symlinked `.zshrc` targets (dotfile managers) and creates timestamped backups.
  - [ ] Updates first uncommented `ZSH_THEME=` (handling quotes, `export`, indentation, inline comments) or inserts before `source $ZSH/oh-my-zsh.sh`.
  - [ ] Validates non-missing theme and handles `subdir/theme` custom themes cleanly.
  - [ ] Runs `zsh -n` after atomic write and automatically restores backup on syntax failure; supports `preview_diff()`, `dry_run=True`, and `restore_latest_backup()`.

---

### Issue Draft 3: Optimize Preview Engine Latency, Caching, Debouncing, and Subprocess Cleanup
- **Title:** `[P1][Perf] Replace slow full-OMZ zsh -i spawns with minimal-OMZ zsh -fc renderer, LRU cache, debouncing, and explicit cleanup`
- **Labels:** `performance`, `bug`, `priority: P1`
- **Priority:** P1 (Performance / Resource Consumption)
- **Context:**
  - Baseline benchmarks on `6f732f8` show cold single-theme previews take **292.6–547.7 ms** (median **293.09 ms**, first run **544.70 ms** due to `compinit`), consuming ~490 ms child CPU per 5 themes with 0% cache hit rate.
  - `src/preview/engine.py:56-143` spawns `zsh -i` with full `oh-my-zsh.sh`, waits a hardcoded `time.sleep(0.1)` (`line 121`), and never calls `child.close(force=True)`.
  - `src/main.py:165` runs `scan_themes()` synchronously on `on_mount()` (blocking up to 5s on GitHub API), and `on_list_view_highlighted` (`line 180`) has zero debounce.
- **Reproduction Steps / Rationale:**
  1. Benchmark `PreviewEngine.generate_preview()` across `robbyrussell`, `agnoster`, `bira`, `ys`, `bureau` (`mean = 343.79 ms/theme`).
  2. Rapidly press `j`/`k` in the TUI; every keystroke queues an `asyncio.to_thread` `pexpect.spawn("zsh -i")` call.
- **Expected Outcome:**
  Preview rendering uses a fast isolated `zsh -fc` minimal-OMZ-lib runner (`precmd` + `print -P` with `zstyle ':omz:alpha:lib:git' async-prompt no` and `DISABLE_AUTO_TITLE=true`), bounded LRU caching (`cache_size=256`), ~80 ms UI debouncing, async remote theme fetching, explicit `zsh` preflight, and guaranteed subprocess/FD cleanup (`try/finally`).
- **Acceptance Criteria:**
  - [ ] Measurable preview latency reduction vs. baseline (`~293–545 ms`) with bounded memory/LRU cache (`clear_cache()`, `cache_info()`).
  - [ ] Explicit `zsh` preflight check; zero leaked child processes or FDs across sequential, error, and timeout runs.
  - [ ] TUI startup is non-blocking (local themes load immediately; remote list refreshes asynchronously with TTL caching).
  - [ ] Rapid cursor movement is debounced (~80 ms) and superseded workers cancel cleanly.

---

### Issue Draft 4: Fix Preview Fidelity (`RPROMPT`, OSC/ZLE Leaks, Whitespace, Git & Exit-Code Context)
- **Title:** `[P1][Bug/Enhancement] Fix RPROMPT rendering, strip OSC/ZLE leaks, preserve prompt whitespace, and add git/exit-code preview context`
- **Labels:** `bug`, `enhancement`, `priority: P1`
- **Priority:** P1 (Preview Accuracy)
- **Context:**
  - Verified raw output on `6f732f8` leaks OSC 1/2/7 escapes (`\x1b]2;...\x07`, `\x1b]7;file://...\x1b\\`) and ZLE artifacts (`\x1b[?1h\x1b=\x1b[?2004he\x08`) on every preview.
  - `bira` and `bureau` emit cursor-movement sequences (`\x1b[75C...\x1b[75D`) for `RPROMPT`, which Rich `Text.from_ansi()` drops.
  - `src/preview/engine.py:136-139` slices on `rsplit("echo ", 1)[0]` (breaks prompts containing `"echo "`) and calls `.strip()` (strips intentional leading newlines and trailing prompt space).
  - Previews run in caller's CWD instead of a deterministic git repository, and only show exit status `0`.
- **Reproduction Steps:**
  1. Run `PreviewEngine.generate_preview("bira")` or `generate_preview("bureau")` outside a git repo.
  2. Inspect `repr(output)`: OSC 1/2/7 escapes appear at the start, `\x1b[?2004he\x08` at the end, `RPROMPT` cursor movement is broken for `Text.from_ansi()`, and git branch/dirty status is absent.
- **Expected Outcome:**
  `PreviewEngine` captures `PROMPT` and `RPROMPT` separately without `echo` scraping, aligns `RPROMPT` to the requested terminal `width` (with narrow-width fallback), strips OSC/ZLE noise while preserving intentional whitespace, and renders inside the sandbox's ephemeral git repo with toggleable `exit_code` (`0`/`1`), `dirty_git` (`True`/`False`), and `color_mode`.
- **Acceptance Criteria:**
  - [ ] Zero OSC (`\x1b]...`) or ZLE (`\x1b[?2004h`, `e\x08`) escape artifacts in `PreviewResult.output`.
  - [ ] `RPROMPT` renders right-aligned at target `width` (or cleanly falls back when narrow).
  - [ ] `exit_code=0` vs `1` and `dirty_git=True` vs `False` produce accurate conditional prompt changes.
  - [ ] Leading/trailing prompt formatting is preserved accurately.

---

### Issue Draft 5: Implement Nerd Font & PUA Glyph Detection and UI Warning (Related to Issue #1)
- **Title:** `[P1][Enhancement] Detect Nerd Font / Powerline glyphs in themes & previews and warn when fonts may be missing (#1)`
- **Labels:** `enhancement`, `priority: P1`
- **Priority:** P1 (Usability / Resolves Issue #1)
- **Context:**
  - Open Issue #1 (`nerd fonts or fonts check`) reports weird characters when previewing themes that rely on Nerd Fonts.
  - `agnoster` (`\ue0b0`) and dozens of OMZ themes embed Powerline (`U+E0B0–U+E0D7`) and Nerd Font PUA glyphs (`U+E000–U+F8FF`, `U+F0000–U+10FFFF`) with zero detection, warning, or filtering in the codebase.
- **Rationale:**
  Static inspection of `.zsh-theme` files plus runtime output scanning lets users identify Nerd-Font-dependent themes immediately, see whether `fc-list` detects a Nerd Font on the host, and filter to Nerd-Font-free themes when needed.
- **Expected Outcome:**
  `src/preview/fonts.py` provides `contains_nerd_font_glyphs()`, `theme_uses_nerd_fonts()`, and `detect_nerd_font_installed()`. `ThemeDiscovery.get_theme_metadata()` and `PreviewResult.uses_nerd_font` expose this metadata, and the TUI displays a `[NF]` badge, a clear warning banner when a theme requires Nerd Fonts (especially if none are detected), and a `No-NF` filter.
- **Acceptance Criteria:**
  - [ ] `contains_nerd_font_glyphs(text)` accurately detects Powerline (`U+E0B0–U+E0D7`) and PUA ranges (`U+E000–U+F8FF`, `U+F0000–U+10FFFF`), while returning `False` for standard ASCII/Unicode (`➜`, `⚡`, `╭─`).
  - [ ] `detect_nerd_font_installed()` checks `fc-list` safely without crashing when `fontconfig` is unavailable (returns `None`).
  - [ ] TUI shows Nerd Font indicator/warning banner and supports filtering out Nerd-Font-dependent themes.

---

### Issue Draft 6: Eliminate CWD Pollution, Harden Discovery Validation, and Add PEP 621 Packaging + CLI Flags
- **Title:** `[P1][Maintenance] Move cache/logs to XDG dirs, remove dead code, add pyproject.toml, and support CLI flags (--check, --list, --theme, --dry-run, --restore)`
- **Labels:** `enhancement`, `maintenance`, `priority: P1`
- **Priority:** P1 (Reproducibility & Packaging)
- **Context:**
  - `src/main.py:16` opens `tui_errors.log` in CWD at import time; `src/themes/discovery.py:22` creates `.cache/themes` in CWD on `__init__()`.
  - `src/themes/discovery.py:4-9` is a dead shadowed `ThemeDiscovery` class (`ruff` `F811`).
  - No `pyproject.toml`, no `__init__.py` package structure, `cli.py` accepts zero CLI flags, and `README.md` documents `Python 3.8+` (code uses Python 3.9+ `asyncio.to_thread`) and wrong repo URL `omyzsh-theme-picker.git`.
- **Reproduction Steps:**
  1. Import `src.main` from a read-only working directory -> `PermissionError` on `tui_errors.log`.
  2. Run `python3 cli.py --help` -> ignores `--help` and attempts to launch interactive Textual TUI even in non-TTY pipes.
- **Expected Outcome:**
  Clean PEP 621 `pyproject.toml` exposing `omz-preview` console script, XDG-compliant cache/state/log directories, path-traversal validation in `ThemeDiscovery`, dead code removed, updated `README.md`, and headless-friendly CLI flags (`--help`, `--version`, `--list`, `--theme`, `--dry-run`, `--no-apply`, `--restore`, `--check`, `--color-mode`).
- **Acceptance Criteria:**
  - [ ] Importing `src.*` creates zero files in CWD.
  - [ ] `ThemeDiscovery.get_theme_path()` rejects `../`, absolute paths, and NUL bytes while supporting `subdir/theme`.
  - [ ] `pip install -e .` installs `omz-preview`; `omz-preview --help`, `--version`, `--list`, `--check`, `--theme <name> --dry-run`, and `--restore` work cleanly without a TTY.
  - [ ] `requirements.txt` and `pyproject.toml` specify clean dependency bounds and dev extras.

---

### Issue Draft 7: Improve TUI Usability, Search/Filtering, Navigation Keybindings, and Apply Confirmation
- **Title:** `[P2][Enhancement] Add live / search, filters, vim navigation, active theme badge, preview context toggles, help modal, and apply confirmation`
- **Labels:** `enhancement`, `ux`, `priority: P2`
- **Priority:** P2 (Usability & Navigation)
- **Context:**
  - `src/main.py` only binds `q`, `j`, `k`, and `Enter` across 143+ themes with no `/` search, no filters, no `g`/`G`/`PgUp`/`PgDn`, no `?` help overlay, no active theme indicator, and no confirmation before overwriting `~/.zshrc`.
  - `Enter` is bound twice (`Binding("enter", "select_theme")` + `on_list_view_selected`), risking duplicate apply invocations.
- **Rationale:**
  Comparative review of `fzf`, `omz theme list`, `theme_chooser.sh`, and `powerlevel10k` highlights that incremental filtering, active-theme focus, contextual toggles (exit status `0`/`1`, git clean/dirty), favorites, and confirmation before config mutation dramatically reduce user friction and accidental `.zshrc` edits.
- **Expected Outcome:**
  Split-pane Textual UI supports `/` live search, category/feature filters (`All`, `Installed`, `Favorites`, `No-NF`), rich keyboard navigation (`j`/`k`/`g`/`G`/`PgUp`/`PgDn`/`r`/`c`/`f`/`s`/`d`/`?`/`u`), `(active)` theme badge, Nerd Font banner, and a confirmation modal showing diff/backup intent before applying.
- **Acceptance Criteria:**
  - [ ] `/` focuses search input and dynamically filters themes with match counter; `Esc` clears/returns focus.
  - [ ] Active `ZSH_THEME` from user's `.zshrc` is badged and selectable via `c`.
  - [ ] Pressing `Enter` opens a confirmation modal (never double-applies or mutates `.zshrc` on `Esc`/Cancel).
  - [ ] `s` toggles exit code (`0`/`1`), `d` toggles git repo state (`dirty`/`clean`), `f` toggles favorite, `r` jumps to random theme, `u` restores latest backup, `?` opens help modal.

---

### Issue Draft 8: Build Automated `pytest` + Textual Pilot Test Suite, Enforce `black`/`ruff`, and Add Multi-Env CI
- **Title:** `[P2][Testing/CI] Replace print-based scripts with pytest + Textual Pilot suite, configure black/ruff, and add multi-OS/Zsh CI matrix`
- **Labels:** `testing`, `ci`, `maintenance`, `priority: P2`
- **Priority:** P2 (Testing, Formatting & CI)
- **Context:**
  - `tests/test_engine.py` and `tests/test_fix.py` contain zero `assert` statements and touch live `/tmp/omz-preview`, `~/.oh-my-zsh`, CWD, and GitHub API.
  - All 8 Python files fail `black --check .`, and `ruff check --no-cache .` reports 23 issues.
  - `.github/workflows/release.yml` only triggers on `v*` tags, omits `--collect-all textual`, and has no PR/push test or lint CI.
- **Expected Outcome:**
  Comprehensive, isolated `pytest` suite (unit, real-Zsh integration, Textual `App.run_test()` Pilot tests, CLI/reproducibility tests, and E2E tests), `black` and `ruff` configured in `pyproject.toml` passing with zero diffs/errors, a repeatable `scripts/benchmark.py` script, and `.github/workflows/ci.yml` verifying Ubuntu + macOS across Python 3.10–3.14 and multiple Zsh/terminal configurations.
- **Acceptance Criteria:**
  - [ ] `pytest` runs cleanly from a fresh checkout in an isolated environment and passes 100% without touching host `~/.zshrc` or `~/.oh-my-zsh`.
  - [ ] `black --check .` and `ruff check --no-cache .` exit `0` across all source and test files.
  - [ ] `.github/workflows/ci.yml` runs lint, format, unit, integration, and TUI Pilot tests on `ubuntu-latest` and `macos-latest` across Python versions and varied `TERM`/Zsh configs.
  - [ ] `.github/workflows/release.yml` includes `--collect-all textual --collect-all rich` and post-build `--help`/`--version` smoke verification.
