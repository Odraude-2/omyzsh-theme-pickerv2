#!/usr/bin/env bash
set -euo pipefail

REPO="Odraude-2/omyzsh-theme-pickerv2"
BIN_NAME="omz-preview"
MAN_NAME="omz-preview.1"

VERSION="${OMZ_PREVIEW_VERSION:-latest}"
if [[ "$(id -u)" -eq 0 ]]; then
  DEFAULT_PREFIX="/usr/local"
else
  DEFAULT_PREFIX="${HOME}/.local"
fi
PREFIX="${OMZ_PREVIEW_PREFIX:-${DEFAULT_PREFIX}}"
LOCAL_MODE=0
UNINSTALL_MODE=0
MODIFY_SHELL=1

usage() {
  cat <<'EOF'
Install or uninstall omz-preview and its man page.

Usage:
  curl -fsSL https://raw.githubusercontent.com/Odraude-2/omyzsh-theme-pickerv2/main/install.sh | bash
  ./install.sh [OPTIONS]

Options:
  --prefix DIR       Install prefix (default: ~/.local, or /usr/local as root)
  --version TAG      Release tag to install (default: latest)
  --local            Install from local repo (dist/omz-preview or Python venv/pip)
  --no-modify-path   Do not modify .zshrc/.bashrc for PATH and MANPATH
  --uninstall        Remove installed omz-preview binary and man page
  -h, --help         Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      [[ $# -ge 2 ]] || { echo "Error: --prefix requires a directory" >&2; exit 1; }
      PREFIX="$2"
      shift 2
      ;;
    --version)
      [[ $# -ge 2 ]] || { echo "Error: --version requires a tag" >&2; exit 1; }
      VERSION="$2"
      shift 2
      ;;
    --local)
      LOCAL_MODE=1
      shift
      ;;
    --no-modify-path)
      MODIFY_SHELL=0
      shift
      ;;
    --uninstall)
      UNINSTALL_MODE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

BIN_DIR="${OMZ_PREVIEW_BIN_DIR:-${PREFIX}/bin}"
MAN_DIR="${OMZ_PREVIEW_MAN_DIR:-${PREFIX}/share/man/man1}"
TARGET_BIN="${BIN_DIR}/${BIN_NAME}"
TARGET_MAN="${MAN_DIR}/${MAN_NAME}"

if [[ "${UNINSTALL_MODE}" -eq 1 ]]; then
  rm -f "${TARGET_BIN}" "${TARGET_MAN}"
  echo "Removed ${TARGET_BIN} and ${TARGET_MAN}."
  exit 0
fi

detect_asset() {
  local os arch
  os="$(uname -s)"
  arch="$(uname -m)"
  case "${os}" in
    Linux) os="linux" ;;
    Darwin) os="macos" ;;
    *)
      echo "Error: Unsupported OS '${os}'." >&2
      exit 1
      ;;
  esac
  case "${arch}" in
    x86_64|amd64) arch="x86_64" ;;
    arm64|aarch64) arch="arm64" ;;
    *)
      echo "Error: Unsupported architecture '${arch}'." >&2
      exit 1
      ;;
  esac
  if [[ "${os}" == "linux" && "${arch}" != "x86_64" ]]; then
    echo "Error: Prebuilt Linux binary is x86_64 only; use 'pip install git+https://github.com/${REPO}.git' on ${arch}." >&2
    exit 1
  fi
  if [[ "${os}" == "macos" && "${arch}" != "arm64" ]]; then
    echo "Error: Prebuilt macOS binary is arm64 only; use 'pip install git+https://github.com/${REPO}.git' on ${arch}." >&2
    exit 1
  fi
  echo "${BIN_NAME}-${os}-${arch}"
}

verify_sha256() {
  local file="$1"
  local sums_file="$2"
  local asset_name="$3"
  local expected actual
  expected="$(awk -v name="${asset_name}" '$2 == name || $2 == ("*" name) { print $1; exit }' "${sums_file}")"
  if [[ -z "${expected}" ]]; then
    echo "Warning: No checksum entry found for ${asset_name}; skipping verification." >&2
    return 0
  fi
  if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "${file}" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    actual="$(shasum -a 256 "${file}" | awk '{print $1}')"
  else
    echo "Warning: sha256sum/shasum not found; skipping checksum verification." >&2
    return 0
  fi
  if [[ "${actual}" != "${expected}" ]]; then
    echo "Error: SHA256 mismatch for ${asset_name} (expected ${expected}, got ${actual})." >&2
    exit 1
  fi
  echo "Verified SHA256 checksum for ${asset_name}."
}

append_shell_block() {
  local rc_file="$1"
  local man_root="$2"
  local marker_start="# >>> omz-preview >>>"
  local marker_end="# <<< omz-preview <<<"
  if [[ -f "${rc_file}" ]] && grep -Fq "${marker_start}" "${rc_file}"; then
    return 0
  fi
  mkdir -p "$(dirname "${rc_file}")"
  {
    printf '\n%s\n' "${marker_start}"
    printf 'export PATH="%s:$PATH"\n' "${BIN_DIR}"
    printf 'export MANPATH="%s:${MANPATH:-}"\n' "${man_root}"
    printf '%s\n' "${marker_end}"
  } >> "${rc_file}"
  echo "Added PATH and MANPATH block to ${rc_file}."
}

configure_shell_env() {
  [[ "${MODIFY_SHELL}" -eq 1 ]] || return 0
  local man_root="${PREFIX}/share/man"
  local needs_path=0
  local needs_man=0
  case ":${PATH:-}:" in
    *":${BIN_DIR}:"*) ;;
    *) needs_path=1 ;;
  esac
  if [[ "${PREFIX}" != "/usr/local" && "${PREFIX}" != "/usr" ]]; then
    needs_man=1
  fi
  if [[ "${needs_path}" -eq 0 && "${needs_man}" -eq 0 ]]; then
    return 0
  fi

  local zsh_rc="${ZDOTDIR:-${HOME}}/.zshrc"
  if [[ -f "${zsh_rc}" ]] || command -v zsh >/dev/null 2>&1; then
    append_shell_block "${zsh_rc}" "${man_root}"
  fi
  if [[ -f "${HOME}/.bashrc" ]]; then
    append_shell_block "${HOME}/.bashrc" "${man_root}"
  fi
}

mkdir -p "${BIN_DIR}" "${MAN_DIR}"

if [[ "${LOCAL_MODE}" -eq 1 ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [[ -x "${SCRIPT_DIR}/dist/${BIN_NAME}" ]]; then
    install -m 755 "${SCRIPT_DIR}/dist/${BIN_NAME}" "${TARGET_BIN}"
  elif [[ -x "${SCRIPT_DIR}/venv/bin/${BIN_NAME}" ]]; then
    cat > "${TARGET_BIN}" <<EOF
#!/usr/bin/env bash
exec "${SCRIPT_DIR}/venv/bin/python" "${SCRIPT_DIR}/cli.py" "\$@"
EOF
    chmod 755 "${TARGET_BIN}"
  else
    echo "Error: Neither dist/${BIN_NAME} nor venv/bin/${BIN_NAME} found in ${SCRIPT_DIR}." >&2
    exit 1
  fi
  if [[ -f "${SCRIPT_DIR}/man/${MAN_NAME}" ]]; then
    install -m 644 "${SCRIPT_DIR}/man/${MAN_NAME}" "${TARGET_MAN}"
  fi
else
  command -v curl >/dev/null 2>&1 || { echo "Error: curl is required." >&2; exit 1; }
  ASSET_NAME="$(detect_asset)"
  BASE_URL="https://github.com/${REPO}/releases/download/${VERSION}"
  RAW_MAN_URL="https://raw.githubusercontent.com/${REPO}/main/man/${MAN_NAME}"

  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "${TMP_DIR}"' EXIT

  echo "Downloading ${ASSET_NAME} (${VERSION})..."
  curl -fsSL "${BASE_URL}/${ASSET_NAME}" -o "${TMP_DIR}/${BIN_NAME}"

  if curl -fsSL "${BASE_URL}/SHA256SUMS.txt" -o "${TMP_DIR}/SHA256SUMS.txt" 2>/dev/null; then
    verify_sha256 "${TMP_DIR}/${BIN_NAME}" "${TMP_DIR}/SHA256SUMS.txt" "${ASSET_NAME}"
  fi

  install -m 755 "${TMP_DIR}/${BIN_NAME}" "${TARGET_BIN}"

  if curl -fsSL "${BASE_URL}/${MAN_NAME}" -o "${TMP_DIR}/${MAN_NAME}" 2>/dev/null \
    || curl -fsSL "${RAW_MAN_URL}" -o "${TMP_DIR}/${MAN_NAME}" 2>/dev/null; then
    install -m 644 "${TMP_DIR}/${MAN_NAME}" "${TARGET_MAN}"
  fi
fi

if command -v mandb >/dev/null 2>&1; then
  mandb -q "${PREFIX}/share/man" >/dev/null 2>&1 || true
fi

configure_shell_env

echo ""
echo "Installed binary : ${TARGET_BIN}"
if [[ -f "${TARGET_MAN}" ]]; then
  echo "Installed manpage: ${TARGET_MAN}"
fi
echo ""
echo "Run 'exec zsh' (or open a new terminal) if PATH was just updated, then try:"
echo "  omz-preview --check"
echo "  man omz-preview"
echo "  omz-preview"
