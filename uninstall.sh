#!/bin/sh
# Removes tools installed with ./install.sh. Your settings and data are kept
# (listed in each tool's README), and so are Boxkeeper's boxes.
#   ./uninstall.sh                     the four apps
#   ./uninstall.sh taskmon kwin        just these
set -e
cd "$(dirname "$0")"
[ $# -gt 0 ] || set -- taskmon gpu-launcher boxkeeper batch-name-edit
bin="${XDG_BIN_HOME:-${HOME:?}/.local/bin}"
data="${XDG_DATA_HOME:-${HOME:?}/.local/share}"

for tool in "$@"; do
    case $tool in
        taskmon) make -C taskmon uninstall PREFIX="${HOME:?}/.local" >/dev/null ;;
        gpu-launcher)
            rm -f "$bin/gpu-launcher" "$data/applications/local.GpuLauncher.desktop" \
                  "$data/icons/hicolor/scalable/apps/local.GpuLauncher.svg" ;;
        boxkeeper)
            rm -f "$bin/boxkeeper" "$data/boxkeeper/boxkeeper.py" "$data/boxkeeper/boxvpn" \
                  "$data/applications/io.boxkeeper.Boxkeeper.desktop" \
                  "$data/icons/hicolor/scalable/apps/io.boxkeeper.Boxkeeper.svg"
            rmdir "$data/boxkeeper" 2>/dev/null || true ;;
        batch-name-edit)
            # The program only; presets, history and settings stay (batch-name-edit/README.md).
            rm -rf "${HOME:?}/.local/lib/batch-name-edit"
            rm -f "$bin/batch-name-edit" "$bin/batch-name-edit-cli" \
                  "$data/applications/batch-name-edit.desktop" \
                  "$data/kio/servicemenus/batch-name-edit-servicemenu.desktop" \
                  "$data/kio/servicemenus/batch-name-edit-servicemenu-folder.desktop" \
                  "$data/icons/hicolor/scalable/apps/batch-name-edit.svg" \
                  "$data/man/man1/batch-name-edit.1" "$data/man/man1/batch-name-edit-cli.1" ;;
        kwin)
            kpackagetool6 -t KWin/Script -r taskbarpreviewcycle || true
            kpackagetool6 -t KWin/WindowSwitcher -r w11_style || true
            rm -f "$data/icons/hicolor/scalable/apps/kwin-taskbarpreviewcycle.svg" \
                  "$data/icons/hicolor/scalable/apps/kwin-w11-style.svg" \
                  "$data/dbus-1/services/io.github.Kim2091.TaskbarPreview.service" ;;
        ark-archives) ./ark-archives/build.sh uninstall ;;
        autoscroll) sudo ./kwin/autoscroll/uninstall.sh ;;
        *) echo "unknown tool: $tool (choose from taskmon, gpu-launcher, boxkeeper, batch-name-edit, kwin, autoscroll, ark-archives)" >&2
           exit 1 ;;
    esac
    echo "Removed $tool"
done
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
