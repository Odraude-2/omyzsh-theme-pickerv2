# Before-vs-After Benchmarks (`baseline` vs Integrated `main`)

## 1. Benchmark Environment & Methodology

All measurements were collected using `scripts/benchmark.py` on the same machine in isolated per-trial temporary directories (`HOME`, `ZDOTDIR`, `ZSH`, `ZSH_CUSTOM`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`, `cwd`, `sandbox_dir`), using **3 fresh subprocess runs** per target and 5 representative themes (`robbyrussell`, `agnoster`, `bira`, `ys`, `bureau`).

- **Host OS / Arch**: Linux `x86_64`
- **Python**: `3.14.10` (`venv/bin/python`)
- **Zsh**: `zsh 5.9.2 (x86_64-pc-linux-gnu)`
- **Baseline Target**: `baseline` (`6f732f8`, `Update README with new screenshot`) via detached worktree
- **Integrated Target**: `main` @ `b38cb3b` (post-merge integration of M0–M4 + E2E + Phase 1 fixes + Tier 5 adversarial hardening, measured `2026-11-28T05:07:51Z`)
- **M0 Reference**: See `docs/EVALUATION_REPORT.md` §4.2 for the initial M0 single-theme audit on `6f732f8`.

### Reproducible Commands

```bash
VENV=/home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv
REPO=/home/eduardo/teamwork_projects/omyzsh_theme_pickerv2
TMP_BENCH="$(mktemp -d -- "${TMPDIR:-/tmp}/omz_bench.XXXXXX")"
chmod 700 "$TMP_BENCH"

# 1. Baseline (6f732f8) via detached worktree
git -C "$REPO" worktree add --detach "$TMP_BENCH/baseline_wt" 6f732f8
"$VENV/bin/python" "$REPO/scripts/benchmark.py" \
  --repo-root "$TMP_BENCH/baseline_wt" \
  --runs 3 \
  --format both \
  --json-out "$TMP_BENCH/bench_baseline.json"
git -C "$REPO" worktree remove "$TMP_BENCH/baseline_wt"

# 2. Integrated main
"$VENV/bin/python" "$REPO/scripts/benchmark.py" \
  --repo-root "$REPO" \
  --runs 3 \
  --format both \
  --json-out "$TMP_BENCH/bench_main.json"

rm -rf "$TMP_BENCH"
```

---

## 2. Summary Comparison (Median of 3 Cold Subprocess Runs)

| Metric | Baseline (`6f732f8`) Median | Integrated `main` (`b38cb3b`) Median | Delta / Speedup | Notes |
|---|---:|---:|---:|---|
| **Cold import (`src.*`)** | `996.881 ms` | `993.196 ms` | `-3.685 ms` (`-0.4%`) | Zero import regression despite added `ApplyEngine`, `fonts`, and Textual modals |
| **CLI `--help` startup** | `n/a` (unsupported; launches TUI) | **`106.617 ms`** (`cli.py`) / **`88.306 ms`** (`omz-preview`) | **CLI added (~0.09–0.11s)** | Lazy `src.*` imports in `cli.py` (`cli:main` entrypoint) avoid loading Textual/Rich for `--help`/`--version` |
| **Local discovery scan (142 themes)** | `5.422 ms` | `7.682 ms` | `+2.260 ms` | Scans both `$ZSH/themes` and nested `$ZSH_CUSTOM/themes/**` with traversal validation |
| **Cold 5-theme preview total** | `1737.439 ms` | **`155.196 ms`** | **`-1582.243 ms` (`11.20x` faster)** | Minimal-OMZ `zsh -fc` + `print -P` replaces `zsh -i` + full `oh-my-zsh.sh` + `sleep(0.1)` |
| **Warm 5-theme preview total** | `1482.972 ms` | **`0.191 ms`** | **`-1482.781 ms` (`7,764x` faster)** | Bounded LRU cache (`maxsize=256`, 5/5 hits) vs `0%` caching in baseline |
| **Python `tracemalloc` peak** | `21981.71 KB` | `25122.67 KB` | `+3140.96 KB` (`+14.3%`) | ~3.07 MiB bounded heap delta for discovery metadata, LRU cache, and UX modals |
| **Worker `VmRSS`** | `66912.0 KB` | `71824.0 KB` | `+4912.0 KB` (`+7.3%`) | Bounded RSS growth (~4.80 MiB) across full TUI/engine feature set |
| **Worker `VmHWM` / `ru_maxrss` (self)** | `70648.0 KB` | `75756.0 KB` | `+5108.0 KB` (`+7.2%`) | Bounded peak resident memory |
| **Child `ru_maxrss`** | `59312.0 KB` | `75756.0 KB` | `+16444.0 KB` | Forked child inherits parent address space briefly before `execve("zsh")` |
| **Worker CPU (`ru_utime + ru_stime`)** | `1158.254 ms` | `1161.905 ms` | `+3.651 ms` (`+0.3%`) | Virtually identical parent CPU |
| **Child CPU (`ru_utime + ru_stime`, 5 previews)** | `740.651 ms` | **`247.265 ms`** | **`-493.386 ms` (`3.00x` lower)** | **66.6% reduction** in spawned Zsh CPU time |
| **Open FD delta** | `0` | `0` | `0` | Zero leaked descriptors (`4 -> 4` on `main`) |
| **Child PID delta** | `0` | `0` | `0` | Zero lingering child processes |
| **CWD files added** | **`1`** (`tui_errors.log`) | **`0`** | **Fixed** | Logging moved to `$XDG_STATE_HOME/omz-theme-picker/omz-preview.log` |
| **OMZ custom files added** | **`5`** (`*.zsh-theme`) | **`0`** | **Fixed** | Sandbox never writes to `~/.oh-my-zsh/custom/themes/` |

---

## 3. Detailed Range & Per-Theme Latency Breakdown

### 3.1 Aggregated Min / Median / Mean / Max

| Metric | Baseline (`6f732f8`) Min / Med / Mean / Max | Integrated `main` (`b38cb3b`) Min / Med / Mean / Max |
|---|---|---|
| `cold_import_ms` | `995.774 / 996.881 / 997.885 / 1001.001` | `982.460 / 993.196 / 992.060 / 1000.525` |
| `cli_help_ms` | `n/a` | `105.156 / 106.617 / 107.711 / 111.359` |
| `discovery_scan_ms` | `5.392 / 5.422 / 5.439 / 5.502` | `7.496 / 7.682 / 8.272 / 9.638` |
| `cold_preview_total_ms` | `1736.539 / 1737.439 / 1751.133 / 1779.422` | `149.274 / 155.196 / 155.768 / 162.834` |
| `warm_preview_total_ms` | `1480.623 / 1482.972 / 1483.014 / 1485.448` | `0.188 / 0.191 / 0.192 / 0.197` |
| `rusage_child_cpu_ms` | `739.181 / 740.651 / 742.546 / 747.807` | `241.416 / 247.265 / 247.171 / 252.832` |

### 3.2 Cold vs. Warm Per-Theme Latency (Trial 1 Representative)

| Theme | Baseline Cold (ms) | `main` Cold (ms) | Speedup (Cold) | Baseline Warm (ms) | `main` Warm (ms) | Speedup (Warm) |
|---|---:|---:|---:|---:|---:|---:|
| `robbyrussell` | `591.325` | `22.883` | `25.8x` | `295.100` | `0.055` | `5,365x` |
| `agnoster` | `298.519` | `54.123` | `5.5x` | `295.562` | `0.029` | `10,192x` |
| `bira` | `294.921` | `27.047` | `10.9x` | `298.895` | `0.024` | `12,454x` |
| `ys` | `297.510` | `24.222` | `12.3x` | `295.431` | `0.023` | `12,845x` |
| `bureau` | `297.022` | `26.854` | `11.1x` | `295.500` | `0.021` | `14,071x` |

---

## 4. Key Takeaways

1. **11.2x faster cold previews and 7,764x faster warm previews**: Eliminating `zsh -i` + full `oh-my-zsh.sh` (`compinit` + plugins + `sleep(0.1)`) cut 5-theme cold preview latency from `1.74s` to `155ms`, and LRU caching cut repeat previews from `1.48s` to `0.19ms`.
2. **3.0x lower Zsh child CPU overhead**: `ru_utime + ru_stime` for spawned Zsh processes dropped from `740.7ms` to `247.3ms` (`-66.6%`).
3. **Zero side effects and zero leaks**: Integrated `main` (`b38cb3b`) adds `0` files to CWD (`tui_errors.log` eliminated), adds `0` files to `$ZSH_CUSTOM/themes/`, leaves `fd_delta = 0` and `child_pids_delta = 0`, and provides fast non-interactive CLI help (`~0.09s` via installed `omz-preview --help` `cli:main` entrypoint; `106.6ms` via `cli.py --help`).
