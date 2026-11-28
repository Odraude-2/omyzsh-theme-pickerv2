# Before-vs-After Benchmarks (`baseline` vs Integrated `main`)

## 1. Benchmark Environment & Methodology

All measurements were collected using `scripts/benchmark.py` on the same machine in isolated per-trial temporary directories (`HOME`, `ZDOTDIR`, `ZSH`, `ZSH_CUSTOM`, `XDG_CACHE_HOME`, `XDG_STATE_HOME`, `cwd`, `sandbox_dir`), using **3 fresh subprocess runs** per target and 5 representative themes (`robbyrussell`, `agnoster`, `bira`, `ys`, `bureau`).

- **Host OS / Arch**: Linux `x86_64`
- **Python**: `3.14.10` (`venv/bin/python`)
- **Zsh**: `zsh 5.9.2 (x86_64-pc-linux-gnu)`
- **Baseline Target**: `baseline` (`6f732f8`, `Update README with new screenshot`) via detached worktree
- **Integrated Target**: `main` (post-merge integration of M0–M4 + E2E + Phase 1 fixes)
- **M0 Reference**: See `docs/EVALUATION_REPORT.md` §4.2 for the initial M0 single-theme audit on `6f732f8`.

### Reproducible Commands

```bash
VENV=/home/eduardo/teamwork_projects/omyzsh_theme_pickerv2/venv
REPO=/home/eduardo/teamwork_projects/omyzsh_theme_pickerv2
TMP_BENCH="$(mktemp -d)"

# 1. Baseline (6f732f8) via detached worktree
git -C "$REPO" worktree add --detach "$TMP_BENCH/baseline_wt" baseline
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

| Metric | Baseline (`6f732f8`) Median | Integrated `main` Median | Delta / Speedup | Notes |
|---|---:|---:|---:|---|
| **Cold import (`src.*`)** | `979.282 ms` | `997.668 ms` | `+18.386 ms` (`+1.9%`) | Bounded import overhead despite added `ApplyEngine`/`fonts`/Textual modals |
| **CLI `--help` startup** | `n/a` (unsupported; launches TUI) | **`110.631 ms`** | **CLI added** | Lazy `src.*` imports in `cli.py` avoid loading Textual/Rich for `--help`/`--version` |
| **Local discovery scan (142 themes)** | `4.433 ms` | `6.741 ms` | `+2.308 ms` | Scans both `$ZSH/themes` and nested `$ZSH_CUSTOM/themes/**` with traversal validation |
| **Cold 5-theme preview total** | `1742.496 ms` | **`154.600 ms`** | **`-1587.896 ms` (`11.27x` faster)** | Minimal-OMZ `zsh -fc` + `print -P` replaces `zsh -i` + full `oh-my-zsh.sh` + `sleep(0.1)` |
| **Warm 5-theme preview total** | `1481.686 ms` | **`0.198 ms`** | **`-1481.488 ms` (`7483x` faster)** | Bounded LRU cache (`maxsize=256`, 5/5 hits) vs `0%` caching in baseline |
| **Python `tracemalloc` peak** | `21980.73 KB` | `24927.56 KB` | `+2946.83 KB` (`+13.4%`) | ~2.88 MiB bounded heap delta for discovery metadata, LRU cache, and UX modals |
| **Worker `VmRSS`** | `66716.0 KB` | `71336.0 KB` | `+4620.0 KB` (`+6.9%`) | Bounded RSS growth (~4.5 MiB) across full TUI/engine feature set |
| **Worker `VmHWM` / `ru_maxrss` (self)** | `70616.0 KB` | `75316.0 KB` | `+4700.0 KB` (`+6.7%`) | Bounded peak resident memory |
| **Child `ru_maxrss`** | `59396.0 KB` | `75316.0 KB` | `+15920.0 KB` | Forked child inherits parent address space briefly before `execve("zsh")` |
| **Worker CPU (`ru_utime + ru_stime`)** | `1155.463 ms` | `1160.132 ms` | `+4.669 ms` (`+0.4%`) | Virtually identical parent CPU |
| **Child CPU (`ru_utime + ru_stime`, 5 previews)** | `726.878 ms` | **`242.042 ms`** | **`-484.836 ms` (`3.00x` lower)** | **66.7% reduction** in spawned Zsh CPU time |
| **Open FD delta** | `0` | `0` | `0` | Zero leaked descriptors (`4 -> 4` on `main`) |
| **Child PID delta** | `0` | `0` | `0` | Zero lingering child processes |
| **CWD files added** | **`1`** (`tui_errors.log`) | **`0`** | **Fixed** | Logging moved to `$XDG_STATE_HOME/omz-theme-picker/omz-preview.log` |
| **OMZ custom files added** | **`5`** (`*.zsh-theme`) | **`0`** | **Fixed** | Sandbox never writes to `~/.oh-my-zsh/custom/themes/` |

---

## 3. Detailed Range & Per-Theme Latency Breakdown

### 3.1 Aggregated Min / Median / Mean / Max

| Metric | Baseline Min / Med / Mean / Max | Integrated `main` Min / Med / Mean / Max |
|---|---|---|
| `cold_import_ms` | `960.639 / 979.282 / 976.258 / 988.853` | `973.218 / 997.668 / 990.316 / 1000.062` |
| `cli_help_ms` | `n/a` | `107.192 / 110.631 / 111.273 / 115.995` |
| `discovery_scan_ms` | `4.263 / 4.433 / 4.419 / 4.561` | `6.613 / 6.741 / 7.134 / 8.049` |
| `cold_preview_total_ms` | `1730.493 / 1742.496 / 1739.344 / 1745.044` | `153.490 / 154.600 / 155.025 / 156.986` |
| `warm_preview_total_ms` | `1480.685 / 1481.686 / 1481.986 / 1483.587` | `0.196 / 0.198 / 0.201 / 0.208` |
| `rusage_child_cpu_ms` | `720.277 / 726.878 / 725.120 / 728.206` | `239.980 / 242.042 / 243.167 / 247.479` |

### 3.2 Cold vs. Warm Per-Theme Latency (Trial 1 Representative)

| Theme | Baseline Cold (ms) | `main` Cold (ms) | Speedup (Cold) | Baseline Warm (ms) | `main` Warm (ms) | Speedup (Warm) |
|---|---:|---:|---:|---:|---:|---:|
| `robbyrussell` | `557.651` | `24.197` | `23.0x` | `297.265` | `0.069` | `4,308x` |
| `agnoster` | `298.586` | `53.439` | `5.6x` | `298.261` | `0.031` | `9,621x` |
| `bira` | `294.004` | `27.837` | `10.6x` | `297.489` | `0.024` | `12,395x` |
| `ys` | `296.497` | `24.858` | `11.9x` | `293.878` | `0.023` | `12,777x` |
| `bureau` | `298.185` | `26.590` | `11.2x` | `296.570` | `0.021` | `14,122x` |

---

## 4. Key Takeaways

1. **11.3x faster cold previews and 7,483x faster warm previews**: Eliminating `zsh -i` + full `oh-my-zsh.sh` (`compinit` + plugins + `sleep(0.1)`) cut 5-theme cold preview latency from `1.74s` to `155ms`, and LRU caching cut repeat previews from `1.48s` to `0.20ms`.
2. **3.0x lower Zsh child CPU overhead**: `ru_utime + ru_stime` for spawned Zsh processes dropped from `726.9ms` to `242.0ms` (`-66.7%`).
3. **Zero side effects and zero leaks**: Integrated `main` adds `0` files to CWD (`tui_errors.log` eliminated), adds `0` files to `$ZSH_CUSTOM/themes/`, leaves `fd_delta = 0` and `child_pids_delta = 0`, and provides fast non-interactive CLI help (`110.6ms`).
