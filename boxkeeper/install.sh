#!/bin/sh
# Installs Boxkeeper for the current user.
set -e
cd "$(dirname "$0")"
bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
lib="$data/boxkeeper"
install -Dm644 boxkeeper.py "$lib/boxkeeper.py"
install -Dm644 boxvpn "$lib/boxvpn"
mkdir -p "$bin"
printf '#!/bin/sh\nexec python3 %s/boxkeeper.py "$@"\n' "$lib" > "$bin/boxkeeper"
chmod 755 "$bin/boxkeeper"
install -Dm644 io.boxkeeper.Boxkeeper.svg "$data/icons/hicolor/scalable/apps/io.boxkeeper.Boxkeeper.svg"
mkdir -p "$data/applications"
sed "s|^Exec=.*|Exec=$bin/boxkeeper|" io.boxkeeper.Boxkeeper.desktop > "$data/applications/io.boxkeeper.Boxkeeper.desktop"
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
echo "Installed to $bin/boxkeeper"
