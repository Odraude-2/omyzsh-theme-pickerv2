# Oh-My-Zsh Theme Picker TUI

A fast, safe split-pane terminal interface (TUI) and CLI to discover, preview, and apply **Oh My Zsh** themes in real time.
Themes render inside an isolated temporary sandbox (`TemporaryDirectory`) with minimal Oh My Zsh loading, Nerd Font glyph detection, and atomic `.zshrc` updates with `zsh -n` validation and automatic rollback.

<img width="1123" height="495" alt="Screenshot_20260204_235634" src="https://github.com/user-attachments/assets/e8fc3710-e50e-46bc-9353-58cd700fd6c2" />

## Features

- **Real-Time Split-Pane TUI**: Browse built-in, custom (including nested `subdir/theme` such as `powerlevel10k/powerlevel10k`), and remote Oh My Zsh themes with debounced live previews.
- **Safe Temporary Sandbox**: Previews run inside an isolated `tempfile.TemporaryDirectory` using read-only links to `$ZSH` assets and an ephemeral sample Git repository — never modifying `~/.oh-my-zsh`.
- **Safe `.zshrc` Application & Rollback**: Honors `$ZDOTDIR` and symlinks, creates timestamped backups, performs atomic writes, validates syntax with `zsh -n` (rolling back automatically on error), and supports `--dry-run` diffs and `--restore`.
- **Nerd Font Detection**: Automatically scans themes and rendered output for Nerd Font / Powerline PUA glyphs and checks `fc-list` so missing-font glyphs are flagged before applying.
- **Headless CLI Mode**: Inspect environments, list themes, preview or dry-run themes, and restore backups from scripts or non-TTY shells.
- **XDG-Compliant State & Caching**: Stores remote theme caches, favorites, and error logs under `$XDG_CACHE_HOME/omz-theme-picker` and `$XDG_STATE_HOME/omz-theme-picker` with zero current-working-directory pollution.

## Requirements

- Linux or macOS
- `zsh` (`5.8+`)
- `git`
- Python `3.10+`
- Optional: A [Nerd Font](https://www.nerdfonts.com/) (checked automatically via `fc-list`)

## Installation

### One-Command Install (Recommended — prebuilt binary, PATH & `man omz-preview`)

```bash
curl -fsSL https://raw.githubusercontent.com/Odraude-2/omyzsh-theme-pickerv2/main/install.sh | bash
```

This downloads the latest automated `main` build (`Linux x86_64` or `macOS arm64`), verifies its SHA256 checksum, installs `omz-preview` into `~/.local/bin`, installs the man page (`man omz-preview`) into `~/.local/share/man/man1`, and configures `PATH`/`MANPATH` in `.zshrc` if needed.

Then open a new shell (or `exec zsh`) and run:
```bash
omz-preview --check
man omz-preview
omz-preview
```

### From Source (Python 3.10+)

1. **Clone the repository:**
   ```bash
   git clone https://github.com/Odraude-2/omyzsh-theme-pickerv2.git
   cd omyzsh-theme-pickerv2
   ```

2. **Create a virtual environment and install:**
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -e .
   ```
   For development (testing, formatting, linting, packaging):
   ```bash
   pip install -e ".[dev]"
   ```
   Or runtime dependencies only:
   ```bash
   pip install -r requirements.txt
   ```

3. **Run the application:**
   ```bash
   omz-preview
   # or directly from source:
   python3 cli.py
   python3 -m src.main
   ```

## CLI Usage & Flags

```text
omz-preview [--help] [--version] [--list] [--theme NAME] [--dry-run]
            [--no-apply] [--restore] [--check]
            [--color-mode {auto,truecolor,256,8,mono}] [--log-file PATH]
```

Examples:
```bash
# Check zsh, Oh My Zsh, .zshrc, Nerd Font, and XDG paths
omz-preview --check

# List all available local and cached/remote themes
omz-preview --list

# Preview a theme headlessly without modifying .zshrc
omz-preview --theme robbyrussell --no-apply

# Show unified .zshrc diff without writing files
omz-preview --theme agnoster --dry-run

# Apply a theme directly from the CLI
omz-preview --theme agnoster

# Restore the newest timestamped .zshrc backup
omz-preview --restore
```

## TUI Controls

| Key | Action |
| :--- | :--- |
| `↑` / `k` | Move cursor up |
| `↓` / `j` | Move cursor down |
| `g` / `Home` | Jump to first theme |
| `G` / `End` | Jump to last theme |
| `PgUp` / `PgDn` | Scroll by page |
| `/` | Focus live search input |
| `Esc` | Clear search or close modal |
| `t` | Cycle filter (`All` → `Installed` → `Favorites` → `No-NF`) |
| `f` | Toggle favorite (`♥`, persisted in XDG state) |
| `c` | Jump to currently active theme (`★`) |
| `r` | Jump to a random theme |
| `s` | Toggle simulated exit status (`0` / `1`) |
| `d` | Toggle simulated Git state (`dirty` / `clean`) |
| `Enter` | Open confirmation dialog (with `.zshrc` diff) & apply theme |
| `u` | Restore latest `.zshrc` backup (with confirmation) |
| `?` | Show help overlay |
| `q` | Quit application |

## How It Works

1. **Discovery**: Scans `$ZSH/themes` and `$ZSH_CUSTOM` (including nested `subdir/theme` layouts) immediately without network I/O, while fetching remote Oh My Zsh theme listings in the background with TTL caching in `$XDG_CACHE_HOME/omz-theme-picker`.
2. **Sandbox & Preview**: Creates an isolated `TemporaryDirectory` linking read-only Oh My Zsh assets (`lib`, `themes`, `oh-my-zsh.sh`) plus an ephemeral sample Git repo, evaluates prompts via `zsh -fc` with `print -P` for both `PROMPT` and `RPROMPT`, caches rendered results in a bounded LRU cache, and cleans up all temporary files on exit.
3. **Apply & Rollback**: Resolves `${ZDOTDIR:-$HOME}/.zshrc` (following symlinks to their target), installs downloaded remote themes into `$ZSH_CUSTOM/themes`, creates a timestamped backup, updates the active `ZSH_THEME=` line atomically, and validates the result with `zsh -n` (automatically rolling back if validation fails).

## Development, Testing & Formatting

```bash
# Run the test suite
pytest -v

# Check or apply Black code formatting
black --check .
black .

# Run Ruff lint checks
ruff check .

# Run isolated startup/preview benchmarks
python3 scripts/benchmark.py --runs 3 --format both
```

## License

MIT
