#!/bin/sh
# Installs the tools for the current user (no root needed).
#   ./install.sh                  all of them
#   ./install.sh taskmon boxkeeper   just these
set -e
cd "$(dirname "$0")"
[ $# -gt 0 ] || set -- taskmon gpu-launcher boxkeeper

for tool in "$@"; do
    case $tool in
        taskmon)
            make -C taskmon install PREFIX="$HOME/.local" >/dev/null
            # Point the menu entry at the full path, in case ~/.local/bin isn't on PATH.
            sed -i "s|^Exec=.*|Exec=$HOME/.local/bin/taskmon|" \
                "$HOME/.local/share/applications/io.github.Kim2091.taskmon.desktop"
            echo "Installed to $HOME/.local/bin/taskmon" ;;
        gpu-launcher) ./gpu-launcher/install.sh ;;
        boxkeeper) ./boxkeeper/install.sh ;;
        *) echo "unknown tool: $tool (choose from taskmon, gpu-launcher, boxkeeper)" >&2; exit 1 ;;
    esac
done
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
