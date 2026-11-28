# Multi-Environment Verification Matrix (`omyzsh-theme-pickerv2`)

## 1. Overview & Scope
This document defines the reproducible multi-environment verification matrix and execution log for `omyzsh-theme-pickerv2` (Requirement **R2**). All local and CI checks execute inside isolated temporary directories (`HOME`, `ZDOTDIR`, `ZSH`, `ZSH_CUSTOM`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`, `TMPDIR`, and `cwd`) guarded by `host_safety_canary`, guaranteeing zero mutation of host `~/.zshrc`, `~/.oh-my-zsh`, or `/tmp/omz-preview`.

## 2. Verified Host Baseline
- **OS / Arch**: Linux `x86_64`
- **Zsh**: `zsh 5.9.2 (x86_64-pc-linux-gnu)` (`/usr/bin/zsh`)
- **Python**: `3.14.10` (`/home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv/bin/python`)
- **Terminal Multiplexer**: `tmux 3.8` (`/usr/bin/tmux`)
- **Font Inventory Tool**: `fc-list` (`fontconfig 2.18.4`)
- **Host Oh My Zsh Snapshot**: `~/.oh-my-zsh` (read-only verification target; never mutated)

## 3. Environment Compatibility Matrix

| ID | Category | Configuration / Profile | Automated Coverage | Execution Mode |
|---|---|---|---|---|
| ENV-01 | Clean Env | `env -i` minimal environment (`PATH`, `HOME`, `ZDOTDIR`, `ZSH`, `ZSH_CUSTOM`, `XDG_*`, `LANG=C.UTF-8`, `TERM=xterm-256color`) | `test_me_env_i_minimal_environment` | Local + CI |
| ENV-02 | Shell Config | Default `HOME/.zshrc` (`ZDOTDIR` unset) | `test_me_zdotdir_profiles[home_default]` | Local + CI |
| ENV-03 | Shell Config | Custom `ZDOTDIR/.zshrc` with `HOME/.zshrc` sentinel untouched | `test_me_zdotdir_profiles[custom_zdotdir]` | Local + CI |
| ENV-04 | Shell Config | Symlinked `ZDOTDIR/.zshrc -> target.zshrc` | `test_me_zdotdir_profiles[symlinked_zdotdir]` | Local + CI |
| ENV-05 | OMZ Install | Missing `$ZSH` directory (`ZSH=/nonexistent`) | `test_me_omz_install_profiles[missing_omz]` | Local + CI |
| ENV-06 | OMZ Install | Minimal deterministic synthetic OMZ tree | `test_me_omz_install_profiles[minimal_synthetic_omz]` | Local + CI |
| ENV-07 | OMZ Install | Read-only host `~/.oh-my-zsh` (or `chmod 0555` fallback) | `test_me_omz_install_profiles[readonly_real_omz]` | Local + CI |
| ENV-08 | Terminal `TERM` | `dumb`, `vt100`, `linux`, `xterm` | `test_me_term_profiles[dumb..xterm]` | Local + CI |
| ENV-09 | Terminal `TERM` | `xterm-256color`, `screen-256color`, `tmux-256color`, `alacritty` | `test_me_term_profiles[xterm-256color..alacritty]` | Local + CI |
| ENV-10 | Color Capability | `COLORTERM=truecolor` vs `COLORTERM` unset (`--color-mode auto`) | `test_me_colorterm_truecolor_vs_unset` | Local + CI |
| ENV-11 | Color Suppression | `NO_COLOR=1` (`--color-mode auto`) | `test_me_no_color_env` | Local + CI |
| ENV-12 | Geometry | Terminal dimensions `40x12`, `80x24`, `120x36`, `160x40` | `test_me_terminal_dimensions` | Local + CI |
| ENV-13 | PTY / Multiplexer | Raw `pty.openpty()` UTF-8 locale + `tmux` detached session | `test_me_pty_and_tmux_unicode_locale`, `test_t4_workflow_tmux_real_session_browse_and_quit` | Local (`tmux` optional in CI) |
| ENV-14 | Font Detection | `fc-list` Nerd Font present vs non-NF vs missing `fc-list` binary | `test_t1_nf_missing_fc_list_warning`, `test_t1_nf_installed_fc_list_check`, `test_t2_nf_missing_fc_list_binary` | Local + CI |
| ENV-15 | CI Matrix (Linux) | `ubuntu-latest` x Python `3.10`–`3.14` + `zsh` | `.github/workflows/ci.yml` | GitHub Actions |
| ENV-16 | CI Matrix (macOS) | `macos-latest` x Python `3.10`–`3.14` + system `zsh` | `.github/workflows/ci.yml` | GitHub Actions |
| ENV-17 | Container Zsh 5.8 | `ubuntu:22.04` container with Zsh `5.8` | `.github/workflows/ci.yml` | GitHub Actions |
| ENV-18 | Container Zsh 5.9 | `ubuntu:24.04` container with Zsh `5.9` | `.github/workflows/ci.yml` | GitHub Actions |

## 4. Reproducible Verification Commands

Run the multi-environment suite cleanly using the shared virtualenv:

```bash
PYTHONDONTWRITEBYTECODE=1 /home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv/bin/pytest \
  -p no:cacheprovider tests/e2e/test_multi_env.py -v
```

Run an explicit `env -i` CLI smoke check against an isolated temporary root:

```bash
TMP_E2E="$(mktemp -d)"
mkdir -p "$TMP_E2E/home" "$TMP_E2E/zdotdir" "$TMP_E2E/cache" "$TMP_E2E/state" "$TMP_E2E/tmp" "$TMP_E2E/cwd"
env -i \
  PATH="/usr/local/bin:/usr/bin:/bin" \
  HOME="$TMP_E2E/home" \
  ZDOTDIR="$TMP_E2E/zdotdir" \
  ZSH="$TMP_E2E/home/.oh-my-zsh" \
  XDG_CACHE_HOME="$TMP_E2E/cache" \
  XDG_STATE_HOME="$TMP_E2E/state" \
  TMPDIR="$TMP_E2E/tmp" \
  LANG="C.UTF-8" \
  TERM="xterm-256color" \
  /home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv/bin/python cli.py --check
rm -rf "$TMP_E2E"
```

Run the full E2E suite (Tiers 1–4 + Multi-Env, 122 cases):

```bash
PYTHONDONTWRITEBYTECODE=1 /home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv/bin/pytest \
  -p no:cacheprovider tests/e2e -v
```

## 5. Execution Log

| Run UTC | Git Commit | Host OS / Zsh / Python | Environment ID | Command | Exit Code | Canary Check (`~/.zshrc` & `~/.oh-my-zsh` unmodified) | Summary / Notes |
|---|---|---|---|---|---|---|---|
| `2026-11-28T03:51:16Z` | `ef037a8 + Phase 1 fixes` | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `Unit/Integration` | `PYTHONDONTWRITEBYTECODE=1 venv/bin/pytest -p no:cacheprovider --ignore=tests/e2e -v` | `0` | `PASS` | `83 passed in 15.63s` (`test_apply`, `test_cli_and_repro`, `test_discovery`, `test_fonts`, `test_preview`, `test_sandbox`, `test_tui`) |
| `2026-11-28T03:54:25Z` | `ef037a8 + Phase 1 fixes` | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `ENV-01..ENV-14` + Tiers 1–4 | `PYTHONDONTWRITEBYTECODE=1 venv/bin/pytest -p no:cacheprovider tests/e2e -v` | `0` | `PASS` (`host_safety_canary` on all 122 tests) | `122 passed in 177.14s` (`23` multi-env matrix cases + `99` Tier 1–4 opaque-box tests including PTY & `tmux 3.8`) |
| `2026-11-28T03:54:45Z` | `ef037a8 + Phase 1 fixes` | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `ENV-01` (`env -i` CLI smoke) | `env -i PATH="/usr/local/bin:/usr/bin:/bin" HOME=... ZDOTDIR=... ZSH=... XDG_*=... LANG=C.UTF-8 TERM=xterm-256color venv/bin/python cli.py --check` | `0` | `PASS` | Clean `env -i` check exited `0`, detected `zsh 5.9.2`, resolved isolated XDG paths, `0` CWD files created |
| `2026-11-28T03:55:05Z` | `ef037a8 + Phase 1 fixes` | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `Wheel + Isolated Venv` | `pip wheel --no-deps .` -> isolated venv `pip install` -> outside-repo `omz-preview --version/--help/--check` (`env -i`) | `0` | `PASS` | Non-editable wheel `omyzsh_theme_pickerv2-2.0.0-py3-none-any.whl` verified from outside repo (`0` CWD files created) |
| `2026-11-28T05:08:22Z` | `b38cb3b` (Final Tier-5 `main`) | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `Formatting & Lint` | `venv/bin/black --check .` && `venv/bin/ruff check --no-cache .` | `0` | `PASS` | `30 files would be left unchanged` (`black`); `All checks passed!` (`ruff`) |
| `2026-11-28T05:08:47Z` | `b38cb3b` (Final Tier-5 `main`) | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `Unit/Integration + Tier 5` | `PYTHONDONTWRITEBYTECODE=1 venv/bin/pytest -p no:cacheprovider --ignore=tests/e2e -v` | `0` | `PASS` (`~/.zshrc` sha256 unchanged) | `106 passed in 24.37s` (`84` unit/integration/TUI/CLI + `22` Tier 5 adversarial tests in `test_tier5_adversarial.py`) |
| `2026-11-28T05:11:39Z` | `b38cb3b` (Final Tier-5 `main`) | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `ENV-01..ENV-14` + Tiers 1–4 | `PYTHONDONTWRITEBYTECODE=1 venv/bin/pytest -p no:cacheprovider tests/e2e -v` | `0` | `PASS` (`host_safety_canary` on all 122 tests) | `122 passed in 170.92s` (`23` multi-env matrix + `99` Tier 1–4 opaque-box tests = **`228/228`** total tests passing) |
| `2026-11-28T05:12:09Z` | `b38cb3b` (Final Tier-5 `main`) | `Linux x86_64 / zsh 5.9.2 / Python 3.14.10` | `ENV-01` + `Wheel + Isolated Venv` | `git archive HEAD` -> `pip wheel --no-deps --no-build-isolation` -> clean venv `pip install` -> outside-repo `env -i omz-preview --version/--help/--check` | `0` | `PASS` (`0` CWD files; host untouched) | Non-editable wheel `omyzsh_theme_pickerv2-2.0.0-py3-none-any.whl` verified under `env -i`; `omz-preview --help` median `88.306 ms` |
| `CI (configured)` | `main` | `ubuntu-latest, macos-latest, ubuntu:22.04 (zsh 5.8), ubuntu:24.04 (zsh 5.9)` | `ENV-15..ENV-18` | `.github/workflows/ci.yml` | `N/A (local)` | `N/A (ephemeral runner)` | Configured for GitHub Actions matrix (`docker`/`podman` and Python `3.10`–`3.13` not installed locally) |
