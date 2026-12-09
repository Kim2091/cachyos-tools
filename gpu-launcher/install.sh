#!/bin/sh
# Installs GPU Launcher for the current user.
set -e
cd "$(dirname "$0")"
bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
apps="$data/applications"
install -Dm755 gpu-launcher "$bin/gpu-launcher"
install -Dm644 local.GpuLauncher.svg "$data/icons/hicolor/scalable/apps/local.GpuLauncher.svg"
mkdir -p "$apps"
sed "s|^Exec=.*|Exec=$bin/gpu-launcher|" local.GpuLauncher.desktop > "$apps/local.GpuLauncher.desktop"
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
echo "Installed to $bin/gpu-launcher"
