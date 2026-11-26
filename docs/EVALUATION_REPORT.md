# Evaluation Report — `omyzsh-theme-pickerv2`

**Repository:** `https://github.com/Odraude-2/omyzsh-theme-pickerv2.git`  
**Evaluated Commit:** `6f732f8` (`Update README with new screenshot`, `HEAD -> main`, tag `v1.0.0` at `516a713`)  
**Host Baseline Environment:** Linux `x86_64`, Python `3.14.10`, Zsh `5.9.2`, Oh My Zsh installed locally  
**Date:** 2026-11-26  

---

## 1. Executive Summary: Production & Maintenance Readiness

`omyzsh-theme-pickerv2` is a ~620-LOC Textual TUI prototype with a clean conceptual split across four modules (`themes`, `sandbox`, `preview`, `apply`), **but it is not ready for production use or sustainable maintenance** in its baseline state (`6f732f8`).

### Key Findings at a Glance
1. **Critical Sandbox Isolation Breach (Data Mutation):** `SandboxManager.setup()` (`src/sandbox/manager.py:36`) symlinks the user's real `~/.oh-my-zsh` into the sandbox and `create_zshrc()` (`lines 46-54`) writes previewed theme files into `self.omz_path / "custom/themes"`. Empirically verified in an isolated `HOME` copy: previewing `robbyrussell`, `agnoster`, `bira`, `ys`, and `bureau` wrote `bureau.zsh-theme`, `robbyrussell.zsh-theme`, and `ys.zsh-theme` directly into `$HOME/.oh-my-zsh/custom/themes/`.
2. **Configuration Corruption & Edge-Case Failures on Apply:** `ApplyEngine` (`src/apply/engine.py`) ignores `$ZDOTDIR`, breaks symlinked dotfiles, silently writes unresolvable (`None`) themes, appends `ZSH_THEME` at EOF (after `source $ZSH/oh-my-zsh.sh`) when commented or absent, does not validate resulting syntax with `zsh -n`, and fails on nested custom themes like `powerlevel10k/powerlevel10k`.
3. **High Latency, Subprocess Overhead & Concurrency Races:** Baseline preview spawns an interactive `zsh -i` PTY via `pexpect` running full `oh-my-zsh.sh` (including `compinit` and `termsupport.zsh`) plus a hardcoded `time.sleep(0.1)` (`src/preview/engine.py:121`). Cold single-theme preview latency measures **292.63 ms – 547.69 ms** (median **293.09 ms** overall; **544.70 ms** on first `compinit` pass) with zero preview caching, zero keystroke debouncing, shared-path `.zshrc` write races, and no explicit `child.close(force=True)`.
4. **Preview Fidelity & Nerd Font Gap (GitHub Issue #1):** Captured PTY output leaks OSC 1/2/7 terminal title/CWD sequences (`\x1b]2;...\x07`, `\x1b]7;file://...\x1b\\`) and ZLE bracketed-paste/echo artifacts (`\x1b[?2004he\x08`), drops `RPROMPT` cursor-movement placement under `Text.from_ansi()`, depends on caller CWD instead of a controlled git fixture, and provides no Nerd Font / Powerline glyph detection or warning (open Issue #1).
5. **Reproducibility, Packaging & Testing Deficits:** No `pyproject.toml`, no console script entrypoint, no `black` formatting (8/8 Python files fail `black --check .`), 23 `ruff check --no-cache .` violations (including a dead duplicate `ThemeDiscovery` class), CWD pollution (`tui_errors.log` on import, `.cache/themes` on init), zero `assert`-based tests (`tests/test_engine.py`, `tests/test_fix.py`), and no PR/push CI workflow.

**Overall Assessment:** Ready for targeted remediation across parallel workstreams before any release or production recommendation.

---

## 2. Codebase Architecture & Line-Referenced Findings

### 2.1 Repository Layout & Module Responsibilities (`6f732f8`)
| Component | Lines | Responsibility | Key Architectural Observation |
|---|---:|---|---|
| `cli.py` | 11 | Entrypoint wrapper | Inserts `src/` onto `sys.path` (`cli.py:5`), imports `src.main.ThemePreviewApp`, exposes zero CLI flags (`--help`, `--version`, `--check`, etc.). |
| `src/main.py` | 213 | Textual TUI & orchestration | Owns UI layout, `tui_errors.log` global logging at import (`line 16`), worker orchestration, and instantiation of all four engines (`lines 138-145`). |
| `src/themes/discovery.py` | 114 | Local & GitHub theme discovery | Contains a dead shadowed `ThemeDiscovery` class (`lines 4-9`), scans local OMZ dirs, synchronously queries GitHub API, downloads raw themes to CWD `.cache/themes`. |
| `src/sandbox/manager.py` | 79 | Preview sandbox lifecycle | Uses fixed `/tmp/omz-preview`, symlinks `~/.oh-my-zsh`, writes themes into symlinked `custom/themes/`, generates `.zshrc`. |
| `src/preview/engine.py` | 143 | PTY Zsh prompt capture | Spawns `zsh -i` via `pexpect`, waits for `DEBUG_OMZ_LOADED`, sleeps `0.1s`, sends `echo __MARKER__`, slices output before `echo `. |
| `src/apply/engine.py` | 73 | `.zshrc` backup & theme application | Backs up `~/.zshrc`, copies cached `.zsh-theme` to `$ZSH_CUSTOM/themes`, rewrites `^ZSH_THEME=.*$`. |
| `tests/test_engine.py`, `tests/test_fix.py` | 68 | Ad-hoc verification scripts | Imperative scripts with `print()` statements, **zero `assert` statements**, mutating host/CWD state and calling GitHub API. |
| `.github/workflows/release.yml` | 36 | Tag-triggered PyInstaller build | Runs only on `v*` tags on `ubuntu-latest` (Python 3.12), `--collect-all rich` only (omits `textual`). |

*(Note: Neither `src/` nor any subpackage contains `__init__.py`.)*

### 2.2 Critical Safety & Security Findings (P0)
1. **Sandbox writes into real `~/.oh-my-zsh/custom/themes/`** (`src/sandbox/manager.py:31-36, 46-54`):
   - `setup()` links `Path.home() / ".oh-my-zsh"` to `self.omz_path` via `os.symlink(user_omz, self.omz_path)`.
   - `create_zshrc()` then calls `(self.omz_path / "custom/themes").mkdir(parents=True, exist_ok=True)` and copies `theme_path` into it. Because `self.omz_path` is a symlink, every previewed theme without an identical filename in `custom/themes/` is permanently copied into the user's real `~/.oh-my-zsh/custom/themes/`. On read-only OMZ installations (e.g., `/usr/share/oh-my-zsh`), this raises `PermissionError`.
   - Furthermore, `ZSH_CUSTOM` is not isolated in the generated sandbox `.zshrc`, so the user's real `~/.oh-my-zsh/custom/*.zsh` scripts execute during preview.
2. **Predictable shared `/tmp/omz-preview` & concurrent write race** (`src/sandbox/manager.py:12, 20-21, 76-79`; `src/main.py:185-196`):
   - Hardcoded `/tmp/omz-preview` causes multi-user symlink/permission conflicts and clobbers concurrent sessions via `shutil.rmtree(self.base_path)`.
   - Un-debounced `on_list_view_highlighted` fires `asyncio.to_thread(self.preview_engine.generate_preview, theme_name)`; cancelling an `exclusive=True` Textual worker cancels the coroutine, not the running thread, allowing concurrent threads to overwrite the same `.zshrc` before `zsh -i` reads it.
3. **Shell injection in sandbox `.zshrc` generation** (`src/sandbox/manager.py:59-60, 66`):
   - `export ZSH_THEME="{theme_name}"` embeds `theme_name` inside double quotes; characters such as `"`, `$`, `` ` ``, or `\` execute arbitrary shell code when `zsh` sources `.zshrc`.
   - `source $ZSH/oh-my-zsh.sh` (`line 66`) is unquoted and breaks if `base_path` contains spaces.
4. **Path traversal in theme discovery/download** (`src/themes/discovery.py:72, 88-110`):
   - `_fetch_remote_list()` uses `item['name'].replace(".zsh-theme", "")` instead of `removesuffix(".zsh-theme")`, and neither `get_theme_path()` nor `_download_theme()` validates against `/` traversal, `..`, or NUL bytes (except legitimate `subdir/theme` custom paths).
5. **`.zshrc` corruption & silent apply failures** (`src/apply/engine.py:15-16, 27-73`):
   - Ignores `$ZDOTDIR` (`line 15` hardcodes `Path.home() / ".zshrc"`).
   - `os.environ.get("ZSH_CUSTOM", ...)` (`line 16`) and `os.environ.get("ZSH", ...)` (`discovery.py:23`) resolve to `Path("")` (`CWD`) if the variable is exported as `""`.
   - `Path.resolve()` is not used before backup/editing, breaking symlinked dotfiles (e.g., GNU Stow / chezmoi). Broken symlinks fail `exists()`.
   - `if ".cache" in str(theme_path):` (`line 39`) triggers false positives if `$HOME` contains `.cache`, misses custom XDG cache locations, and evaluates `".cache" in "None"` -> `False` when `theme_path` is `None`, silently writing an unresolvable `ZSH_THEME` into `.zshrc`.
   - `re.compile(r'^ZSH_THEME=.*$', re.MULTILINE)` (`line 65`) skips commented `# ZSH_THEME=...`, skips indented or `export ZSH_THEME=...` lines, replaces *all* occurrences (including conditional `if/else` branches), interprets backslashes in `re.sub`, and appends at EOF (after `source $ZSH/oh-my-zsh.sh`) when absent — making the theme a silent no-op.
   - `write_text()` (`line 73`) is non-atomic, omits `encoding="utf-8"`, and performs no `zsh -n` syntax validation or rollback.
   - `Enter` double-apply hazard (`src/main.py:101, 110-117`): both `Binding("enter", "select_theme")` and `on_list_view_selected` invoke `apply_theme()`.

### 2.3 Preview Fidelity, Performance & Resource Findings (P1)
1. **Heavy startup & per-preview latency:**
   - `on_mount()` (`src/main.py:165`) synchronously calls `discovery.scan_themes()`, blocking UI rendering for up to 5s on `requests.get(OHMYZSH_REPO_API, timeout=5)` (`discovery.py:69`) if `remote_list.txt` is absent. `remote_list.txt` has no TTL (`lines 65-66`).
   - `PreviewEngine` runs full `oh-my-zsh.sh` (`compaudit`/`compinit`, `termsupport.zsh`, `update` checks) inside `zsh -i` plus `time.sleep(0.1)` (`engine.py:121`), with no caching and no debounce.
2. **Subprocess & FD lifecycle fragility** (`src/preview/engine.py:56-143`):
   - `child = pexpect.spawn(...)` is never closed explicitly (`child.close(force=True)` missing; no `try/finally`). Sequential execution relies on CPython refcounting (`__del__`), whereas exception tracebacks, cycles, or cancelled `asyncio.to_thread` threads leak PTY descriptors and orphaned `zsh -i` processes.
   - Calling `os.fork()` via `pexpect` inside `asyncio.to_thread` triggers multi-threaded fork hazards in Python 3.12+/3.14.
3. **Prompt rendering defects** (`src/preview/engine.py:41-140`, `src/main.py:199`):
   - **OSC & ZLE leakage:** Verified directly on all 5 benchmarked themes (`robbyrussell`, `agnoster`, `bira`, `ys`, `bureau`): raw captured output begins with `\x1b]2;...\x07\x1b]1;...\x07\x1b]7;file://...\x1b\\` and ends with `\x1b[?1h\x1b=\x1b[?2004he\x08`.
   - **`RPROMPT` lost:** `bira` and `bureau` emit cursor-positioning CSI sequences (`\x1b[75C...\x1b[75D`), which Rich `Text.from_ansi()` ignores.
   - **Fragile `echo ` slicing & `.strip()`:** `raw.rsplit("echo ", 1)[0]` breaks if a prompt contains `"echo "`, and `.strip()` removes intentional leading blank lines (`bira`, `ys`, `bureau`) and trailing prompt space.
   - **Uncontrolled CWD & missing `RPROMPT`/exit-code context:** Running in caller CWD shows no git indicators outside a repo and runs expensive `git status` inside large repos; exit code `1` error states are never shown.
4. **Nerd Font / Glyph Compatibility (GitHub Issue #1):**
   - No detection of Powerline (`U+E0B0–U+E0D7`) or Nerd Font PUA glyphs (`U+E000–U+F8FF`, `U+F0000–U+10FFFF`) in theme files or rendered output, no `fc-list` font check, and no warning/filter in the TUI.

### 2.4 Usability, Reproducibility & Maintenance Findings (P1–P2)
1. **Navigation & TUI UX gaps** (`src/main.py`):
   - No `/` live search or filters (installed / favorites / no-Nerd-Font).
   - No `g`/`G`, `PgUp`/`PgDn`, `r` (random), `c` (current), `f` (favorite), `s` (exit status 0/1), `d` (git dirty/clean), `u` (undo/restore), or `?` help overlay.
   - No active theme detection/badge (`.selected` CSS at `lines 66-70` is unused), no apply confirmation modal, dead `self.decoder = AnsiDecoder()` (`line 145`), and no initial preview trigger guarantee.
2. **Directory & nested custom theme bugs** (`src/themes/discovery.py:43-47, 92-94`):
   - `custom/themes/<dir>/<dir>.zsh-theme` is indexed as `<dir>` instead of `<dir>/<dir>`, causing `get_theme_path()` to miss locally and fail remote download.
3. **CWD pollution & packaging gaps:**
   - `logging.basicConfig(..., filename="tui_errors.log")` (`src/main.py:16`) runs at import time in CWD; `.cache/themes` (`discovery.py:22`) is created in CWD on `__init__()`. Both fail in read-only directories.
   - Missing `pyproject.toml`, missing `__init__.py` files, unpinned `requirements.txt`, `README.md` lists wrong repo URL (`omyzsh-theme-picker.git`) and outdated `Python 3.8+` (`asyncio.to_thread` requires 3.9+).
   - `black --check .` fails on 8/8 Python files; `ruff check --no-cache .` reports 23 errors (`I001` x7, `BLE001` x5, `F401` x2, `F811` x1, `C414` x1, `PIE790` x1, `RUF012` x1, `RUF013` x1).

---

## 3. Comparative Research Synthesis

Nine reference implementations and tools were analyzed to extract battle-tested patterns:

| Reference | Key Technique / Pattern | Direct Application to `omyzsh-theme-pickerv2` |
|---|---|---|
| **Oh My Zsh `lib/cli.zsh`** (`omz theme list/use/set`) | Resolves `$ZDOTDIR`, canonicalizes symlinks (`:A`) before editing, updates only first uncommented `ZSH_THEME=[^#]+` via `awk`, validates with `zsh -n`, and rolls back on syntax failure; supports `subdir/theme` in `$ZSH_CUSTOM`. | Adopt exact `$ZDOTDIR` + symlink resolution + single-active-assignment edit + `zsh -n` rollback in `ApplyEngine`, and recursive `subdir/theme` discovery. |
| **Oh My Zsh `tools/theme_chooser.sh`** | Forces `(exit 1)` before `print -P "$PROMPT ... $RPROMPT"` and manages `~/.zsh_favlist`. | Render both exit `0` and exit `1` prompt states and support user favorites (`f`) stored in XDG state dir. |
| **Zsh `promptinit` (`prompt -p`)** | Isolates previews inside subshells `( ... )`, resets prompt hooks/styles, prints command-line context. | Isolate theme evaluations per run and keep caller environment completely untouched. |
| **`nhtgl/ohmyzsh-themes-explorer`** | Static regex/token inspection of `.zsh-theme` files (`git`, `RPROMPT`, `multiline`, Powerline/PUA glyphs). | Extract static metadata (`uses_git`, `uses_rprompt`, `is_multiline`, `uses_nerd_font`, `has_precmd`) in `ThemeDiscovery` for instant tags and Nerd-Font filtering without spawning Zsh. |
| **`zshzoo/omz-themes-standalone`** | Loads only core prompt libs (`theme-and-appearance.zsh`, `git.zsh`, `spectrum.zsh`, `prompt_info_functions.zsh`, `nvm.zsh`, `bzr.zsh`) + lightweight stubs instead of full `oh-my-zsh.sh` (`compinit`, plugins, auto-update). | Replace interactive `zsh -i` + full `oh-my-zsh.sh` with minimal-OMZ `zsh -fc` + `precmd` + `print -P` for `PROMPT` and `RPROMPT` (~10x speedup, eliminates ZLE/OSC/echo scraping fragility). |
| **`mattmc3/omz-plus`** | XDG cache/state paths and `$ZDOTDIR`/`$ZSH` fallback precedence. | Eliminate CWD `.cache/themes` and `tui_errors.log`; move cache/logs/favorites to `$XDG_CACHE_HOME` / `$XDG_STATE_HOME`. |
| **`romkatv/powerlevel10k` (`wizard.zsh`)** | Exact visible column width measurement (ignoring ANSI SGR), `PROMPT` + `RPROMPT` alignment with narrow-width fallback, sample git/path context. | Align `RPROMPT` against preview pane width using Rich cell width (`Text.from_ansi(...).cell_len`) with graceful wrap/fallback on narrow terminals. |
| **`oh-my-posh` & `starship`** | Pure side-effect-free prompt previewer with forced/mocked context (`--status`, `--pwd`, terminal width) decoupled from config apply. | Provide an ephemeral sample git repo (clean/dirty toggleable) inside the sandbox, deterministic width/exit-code params, and CLI `--theme` / `--dry-run` / `--no-apply` flags. |
| **`fzf` theme pickers** | Incremental fuzzy search, count indicator, debounced/cancellable preview subprocesses. | Add `/` live search + match count, ~80ms debounce timer + `exclusive=True` worker, and LRU preview cache. |

---

## 4. Baseline Metrics & Resource Audit (`6f732f8`)

### 4.1 Measurement Methodology
All baseline measurements were collected on untouched commit `6f732f8` inside an isolated virtual environment (`venv/`, Python `3.14.10`, Zsh `5.9.2`) with:
- Isolated temporary `HOME` containing an independent copy of `~/.oh-my-zsh` (preventing baseline `SandboxManager` from mutating `/home/eduardo/.oh-my-zsh/custom/themes/`),
- Isolated temporary `CWD` and `SandboxManager(base_path=...)` inside the scratch directory,
- 3 independent cold subprocess runs (`run_1`, `run_2`, `run_3`), each measuring:
  1. **Cold import latency** (`src.themes.discovery`, `src.sandbox.manager`, `src.preview.engine`, `src.apply.engine`, `src.main`),
  2. **`ThemeDiscovery.scan_themes()` latency** under offline (`requests.get` raising `ConnectionError`), mocked HTTP 200 API response, and cached `remote_list.txt` modes,
  3. **Cold single-theme preview latency** via `PreviewEngine.generate_preview` for 5 themes (`robbyrussell`, `agnoster`, `bira`, `ys`, `bureau`),
  4. **Memory footprint** (`tracemalloc` peak, `/proc/self/status` `VmRSS`/`VmHWM`, `resource.getrusage` `ru_maxrss` for self and children),
  5. **Subprocess spawns & FD/child leaks** (`pexpect.spawn` count, `RUSAGE_CHILDREN` user+sys CPU time, `/proc/self/fd` count and `/proc/self/task/*/children` before vs. after 5 previews),
  6. **Formatting & lint baselines** (`black --check .`, `ruff check --no-cache .`).

Reproducible benchmark command pattern (executed in isolated temp `HOME`/`CWD`):
```bash
PYTHONPATH=/home/eduardo/teamwork_projects/omyzsh_theme_pickerv2 \
  /home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv/bin/python <isolated_bench_script.py>
```

### 4.2 Baseline Runtime & Resource Audit Table (3 Runs on `6f732f8`)
| Metric | Min | Median | Mean | Max | Notes / Observed Side Effects |
|---|---:|---:|---:|---:|---|
| **Cold module import** (`src.*` + `src.main`) | 485.05 ms | **489.94 ms** | 492.96 ms | 503.89 ms | Creates `tui_errors.log` in CWD at import time (`src/main.py:16`) |
| **`scan_themes()` — Offline fallback** (144 themes) | 6.34 ms | **6.49 ms** | 6.49 ms | 6.63 ms | Network mocked `ConnectionError`; real offline DNS/TLS timeout can stall up to 5000 ms |
| **`scan_themes()` — Mocked HTTP 200** (144 themes) | 5.91 ms | **6.03 ms** | 6.05 ms | 6.20 ms | Writes `.cache/themes/remote_list.txt` with no TTL |
| **`scan_themes()` — Cached `remote_list.txt`** (144 themes) | 5.34 ms | **5.37 ms** | 5.40 ms | 5.48 ms | Reads local files + `remote_list.txt` |
| **Preview: `robbyrussell`** (1st spawn in sandbox) | 542.89 ms | **544.70 ms** | 545.09 ms | 547.69 ms | Slower due to first-time `compinit`/`.zcompdump` + `sleep(0.1)` + OSC leak |
| **Preview: `agnoster`** | 293.09 ms | **293.45 ms** | 294.97 ms | 298.38 ms | Leaked OSC 1/2/7 + ZLE escapes; PUA `\ue0b0` undetected |
| **Preview: `bira`** | 292.63 ms | **292.67 ms** | 292.68 ms | 292.74 ms | `RPROMPT` cursor movement `\x1b[75C...\x1b[75D` dropped by `Text.from_ansi()` |
| **Preview: `ys`** | 292.64 ms | **293.00 ms** | 293.11 ms | 293.70 ms | Leaked OSC 1/2/7 + ZLE escapes |
| **Preview: `bureau`** | 292.89 ms | **293.00 ms** | 293.10 ms | 293.41 ms | `RPROMPT` cursor movement `\x1b[74C...\x1b[75D` dropped |
| **All 5 previews combined (flat distribution)** | 292.63 ms | **293.09 ms** | 343.79 ms | 547.69 ms | Total ~1.72s for 5 sequential cold previews; 0% cache hit rate |
| **Python `tracemalloc` peak** | 11,746.16 KiB | **11,746.61 KiB** | 11,746.72 KiB | 11,747.39 KiB | ~11.47 MiB Python heap peak |
| **Process `VmRSS` / `VmHWM`** | 63,580 kB | **63,644 kB** | 63,626.67 kB | 63,656 kB | From `/proc/self/status` |
| **`ru_maxrss` (self / child)** | 63,288 / 50,456 KiB | **63,368 / 50,460 KiB** | 63,413.33 / 50,458.67 KiB | 63,584 / 50,460 KiB | Peak child RSS ~49.3 MiB (`zsh` + `compinit` subshells) |
| **Child CPU time (`ru_utime + ru_stime`, 5 previews)** | 489.40 ms | **489.80 ms** | 490.27 ms | 491.60 ms | 5 `pexpect.spawn("zsh -i")` calls + OMZ child processes |
| **Open FDs & direct children (before vs. after 5 seq.)** | 5 -> 5 FDs | 5 -> 5 FDs | — | 0 live children | Sequential CPython refcounting collects `child`, but `close()` is **never called**; exceptions/threads/cycles leak PTY FDs & `zsh` |
| **Isolated `$HOME/.oh-my-zsh/custom/themes/` mutation** | +3 files | **+3 files** | +3 files | +3 files | `bureau.zsh-theme`, `robbyrussell.zsh-theme`, `ys.zsh-theme` written into `$HOME/.oh-my-zsh/custom/themes/` |

### 4.3 Baseline Formatting, Lint & Environment Inventory
- **`venv/bin/black --check .`**: Exit `1` — **8 files would reformat** (`cli.py`, `src/apply/engine.py`, `src/main.py`, `src/preview/engine.py`, `src/sandbox/manager.py`, `src/themes/discovery.py`, `tests/test_engine.py`, `tests/test_fix.py`).
- **`venv/bin/ruff check --no-cache .`** (`ruff 0.17.6`): Exit `1` — **23 errors** (`I001` x7, `BLE001` x5, `F401` x2, `F811` x1, `C414` x1, `PIE790` x1, `RUF012` x1, `RUF013` x1).
- **Host Nerd Font availability (`fc-list`)**: `Hack Nerd Font` and `JetBrainsMono Nerd Font` detected locally.
- **Installed `venv/` packages (`pip freeze`)**: `black==26.10.1`, `certifi==2026.11.20`, `charset-normalizer==3.5.3`, `click==8.5.1`, `idna==3.20`, `iniconfig==2.3.1`, `linkify-it-py==2.2.0`, `markdown-it-py==4.3.0`, `mdit-py-plugins==0.7.0`, `mdurl==0.1.2`, `mypy_extensions==1.2.0`, `packaging==26.4`, `pathspec==1.1.1`, `pexpect==4.9.0`, `platformdirs==4.14.8`, `pluggy==1.7.0`, `ptyprocess==0.7.0`, `Pygments==2.21.0`, `pytest==9.2.0`, `pytest-asyncio==1.5.0`, `pytokens==0.4.1`, `requests==2.34.2`, `rich==15.0.0`, `ruff==0.17.6`, `textual==8.2.8`, `typing_extensions==4.16.0`, `urllib3==2.8.0`.

---

## 5. Prioritization Rationale & Parallel Workstream Plan

### 5.1 Prioritization Rationale
- **P0 — Critical Safety & Correctness:** Any tool that silently writes files into `~/.oh-my-zsh/custom/themes/`, allows shell injection via `.zshrc` template interpolation, or corrupts/no-ops `$ZDOTDIR` / symlinked / commented `.zshrc` files must be fixed before usability or packaging features.
- **P1 — Performance, Preview Fidelity & Reproducibility:** Replacing full `zsh -i` + `oh-my-zsh.sh` PTY scraping with minimal-OMZ `zsh -fc` + `print -P` (`PROMPT` + `RPROMPT`), bounded LRU caching, debouncing, Nerd Font detection (resolving existing Issue #1), and XDG paths directly eliminates the ~300–550 ms per-preview stall, OSC/ZLE leaks, broken `RPROMPT`, and CWD pollution.
- **P2 — Usability, Automated Testing & CI:** Rich TUI navigation (`/` search, filters, active badge, confirmation modal, CLI flags), PEP 621 packaging (`pyproject.toml`, `black` enforcement), comprehensive `pytest` + Textual Pilot tests, and multi-platform CI lock in reliability across Zsh versions, OSes, and terminal capabilities.

### 5.2 Parallel Workstream Plan (Branch Architecture)
| Milestone | Branch | Scope & Ownership | Dependencies |
|---|---|---|---|
| **M0** | `docs/eval-and-issues` | Baseline branch/venv, isolated benchmarks on `6f732f8`, `docs/EVALUATION_REPORT.md`, GitHub API probe & `docs/GITHUB_ISSUES.md` | None |
| **M1** | `feat/sandbox-apply-safety` | `ThemeDiscovery` (`$ZSH`/`$ZSH_CUSTOM`, nested `subdir/theme`, XDG TTL cache, path-traversal guard, static metadata), `SandboxManager` (`TemporaryDirectory`, read-only OMZ asset links, sample git repo, safe `ZSH_THEME` escaping), `ApplyEngine` (`$ZDOTDIR`, symlink preservation, atomic single-assignment edit, `zsh -n` rollback, `--dry-run`, `--restore`) | M0 |
| **M2** | `feat/preview-perf-fonts` | `PreviewEngine` (minimal-OMZ `zsh -fc` + `print -P`, `PROMPT` + `RPROMPT` width alignment, exit `0`/`1`, clean/dirty git, OSC strip, LRU cache, zero FD/process leaks) + `src/preview/fonts.py` (Nerd Font / PUA detection & `fc-list` check for Issue #1) | M0 |
| **M3** | `feat/tui-ux-cli` | `cli.py` + `src/main.py` (CLI flags `--help`/`--version`/`--list`/`--theme`/`--dry-run`/`--no-apply`/`--restore`/`--check`/`--color-mode`, XDG logging, `/` search & filters, `g`/`G`/`PgUp`/`PgDn`/`r`/`c`/`f`/`s`/`d`/`?`/`u`, active badge, NF banner, confirmation modal, debounced preview + async remote load) | M0 |
| **M4** | `feat/packaging-tests-ci-black` | `pyproject.toml`, `requirements.txt`, `README.md`, `.gitignore`, `.github/workflows/ci.yml` + updated `release.yml`, `tests/test_*.py` unit/integration/Pilot suite, `scripts/benchmark.py`, `black` + `ruff` clean | M0 |
| **E2E** | `feat/e2e-suite` | Opaque-box E2E suite (Tiers 1–4) in `tests/e2e/` + `docs/MULTI_ENV_VERIFICATION.md` across varied Zsh/TERM/clean-HOME/PTY configs | M0 |
| **Final** | `main` | Clean integration of M1–M4 + E2E onto `main`, before-vs-after benchmark verification, 100% E2E pass, Tier 5 adversarial hardening, `black --check .`, `ruff check --no-cache .`, independent review | M1, M2, M3, M4, E2E |
