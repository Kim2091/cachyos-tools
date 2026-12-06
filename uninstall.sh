#!/bin/sh
# Removes tools installed with ./install.sh. Your settings and data are kept
# (listed in each tool's README), and so are Boxkeeper's boxes.
#   ./uninstall.sh                     the three apps
#   ./uninstall.sh taskmon kwin        just these
set -e
cd "$(dirname "$0")"
[ $# -gt 0 ] || set -- taskmon gpu-launcher boxkeeper
bin="${XDG_BIN_HOME:-${HOME:?}/.local/bin}"
data="${XDG_DATA_HOME:-${HOME:?}/.local/share}"

for tool in "$@"; do
    case $tool in
        taskmon) make -C taskmon uninstall PREFIX="${HOME:?}/.local" >/dev/null ;;
        gpu-launcher)
            rm -f "$bin/gpu-launcher" "$data/applications/local.GpuLauncher.desktop" ;;
        boxkeeper)
            rm -f "$bin/boxkeeper" "$data/boxkeeper/boxkeeper.py" "$data/boxkeeper/boxvpn" \
                  "$data/applications/io.boxkeeper.Boxkeeper.desktop" \
                  "$data/icons/hicolor/scalable/apps/io.boxkeeper.Boxkeeper.svg"
            rmdir "$data/boxkeeper" 2>/dev/null || true ;;
        kwin)
            kpackagetool6 -t KWin/Script -r taskbarpreviewcycle || true
            kpackagetool6 -t KWin/WindowSwitcher -r w11_style || true ;;
        autoscroll) sudo ./kwin/autoscroll/uninstall.sh ;;
        *) echo "unknown tool: $tool (choose from taskmon, gpu-launcher, boxkeeper, kwin, autoscroll)" >&2
           exit 1 ;;
    esac
    echo "Removed $tool"
done
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
