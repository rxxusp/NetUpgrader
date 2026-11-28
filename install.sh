#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${NETUPGRADER_REPO_URL:-https://github.com/rxxusp/NetUpgrader.git}"
ARCHIVE_URL="${NETUPGRADER_ARCHIVE_URL:-https://github.com/rxxusp/NetUpgrader/archive/refs/heads/main.tar.gz}"
INSTALL_DIR="${NETUPGRADER_INSTALL_DIR:-$HOME/.netupgrader}"
VENV_DIR="$INSTALL_DIR/venv"
BIN_DIR="${NETUPGRADER_BIN_DIR:-$HOME/.local/bin}"

info() {
  printf "\033[1;34m==>\033[0m %s\n" "$1"
}

warn() {
  printf "\033[1;33mWarning:\033[0m %s\n" "$1" >&2
}

fail() {
  printf "\033[1;31mError:\033[0m %s\n" "$1" >&2
  exit 1
}

find_python() {
  local candidate
  for candidate in python3 python3.13 python3.12 python3.11 python3.10 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        command -v "$candidate"
        return 0
      fi
    fi
  done
  return 1
}

info "Installing NetUpgrader (Internet Speed Watchdog)..."

PYTHON_BIN="$(find_python || true)"
if [ -z "$PYTHON_BIN" ]; then
  fail "Python 3.10 or newer is required.
Install it first:
  macOS:  brew install python   (or download from https://www.python.org/downloads/)
  Ubuntu: sudo apt update && sudo apt install -y python3 python3-venv
  Fedora: sudo dnf install -y python3"
fi

PYTHON_VERSION="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')"
info "Using Python $PYTHON_VERSION ($PYTHON_BIN)"

mkdir -p "$INSTALL_DIR" "$BIN_DIR"

if [ ! -d "$VENV_DIR" ]; then
  info "Creating isolated environment in $VENV_DIR"
  if ! "$PYTHON_BIN" -m venv "$VENV_DIR"; then
    fail "Could not create a Python virtual environment.
On Debian/Ubuntu, install venv support with: sudo apt install -y python3-venv"
  fi
fi

VENV_PYTHON="$VENV_DIR/bin/python"
VENV_PIP="$VENV_DIR/bin/pip"

"$VENV_PYTHON" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true

# Use local repository directory when run directly from a cloned checkout.
LOCAL_SOURCE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [ -f "$SCRIPT_DIR/pyproject.toml" ] && [ -f "$SCRIPT_DIR/netupgrader/__init__.py" ]; then
    LOCAL_SOURCE="$SCRIPT_DIR"
  fi
fi

if [ -n "$LOCAL_SOURCE" ]; then
  info "Installing NetUpgrader from local directory: $LOCAL_SOURCE"
  "$VENV_PIP" install --upgrade "$LOCAL_SOURCE"
elif command -v git >/dev/null 2>&1; then
  info "Downloading and installing NetUpgrader from GitHub..."
  "$VENV_PIP" install --upgrade "git+$REPO_URL"
else
  info "Downloading and installing NetUpgrader archive from GitHub..."
  "$VENV_PIP" install --upgrade "$ARCHIVE_URL"
fi

ln -sf "$VENV_DIR/bin/netupgrader" "$BIN_DIR/netupgrader"

printf "\n"
info "NetUpgrader installed successfully!"

case ":${PATH:-}:" in
  *":$BIN_DIR:"*)
    ;;
  *)
    warn "$BIN_DIR is not currently in your PATH."
    SHELL_NAME="$(basename "${SHELL:-sh}")"
    if [ "$SHELL_NAME" = "zsh" ]; then
      RC_FILE="$HOME/.zshrc"
    elif [ "$SHELL_NAME" = "bash" ]; then
      RC_FILE="$HOME/.bashrc"
    else
      RC_FILE="$HOME/.profile"
    fi
    printf "Run this once so you can type 'netupgrader' from anywhere:\n"
    printf "  echo 'export PATH=\"%s:\$PATH\"' >> %s && export PATH=\"%s:\$PATH\"\n\n" "$BIN_DIR" "$RC_FILE" "$BIN_DIR"
    printf "Or run it directly right now:\n"
    printf "  %s/netupgrader\n\n" "$BIN_DIR"
    ;;
esac

printf "Next steps:\n"
printf "  netupgrader                  # Open the simple Web UI in your browser\n"
printf "  netupgrader setup            # Run the guided terminal setup wizard\n"
printf "  netupgrader schedule install # Enable automatic hourly speed checks\n"
