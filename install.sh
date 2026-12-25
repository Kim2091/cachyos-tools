#!/bin/sh
# Installs the tools. Everything except autoscroll is for your user only
# (into ~/.local); autoscroll is system-wide and asks for sudo.
#   ./install.sh                     the four apps
#   ./install.sh taskmon boxkeeper   just these
#   ./install.sh kwin                Taskbar Preview Cycle + Windows 11 Style
#   ./install.sh autoscroll          the Autoscroll KWin plugin
#   ./install.sh ark-archives        better archive handling for Ark and Dolphin
# Remove them again with ./uninstall.sh and the same names.
set -e
cd "$(dirname "$0")"
[ $# -gt 0 ] || set -- taskmon gpu-launcher boxkeeper batch-name-edit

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
        batch-name-edit) ./batch-name-edit/install.sh ;;
        kwin)
            # -u upgrades an existing copy, -i installs a new one.
            kpackagetool6 -t KWin/Script -u kwin/taskbarpreviewcycle >/dev/null 2>&1 ||
                kpackagetool6 -t KWin/Script -i kwin/taskbarpreviewcycle
            kpackagetool6 -t KWin/WindowSwitcher -u kwin/w11_style >/dev/null 2>&1 ||
                kpackagetool6 -t KWin/WindowSwitcher -i kwin/w11_style
            # Lets D-Bus start the preview strip's volume helper when it's needed.
            data="${XDG_DATA_HOME:-$HOME/.local/share}"
            mkdir -p "$data/dbus-1/services"
            printf '[D-BUS Service]\nName=io.github.Kim2091.TaskbarPreview\nExec=/usr/bin/python3 %s\n' \
                "$data/kwin/scripts/taskbarpreviewcycle/contents/code/taskbar-preview-helper.py" \
                > "$data/dbus-1/services/io.github.Kim2091.TaskbarPreview.service"
            # Stop a running older helper; the new one starts when it's needed.
            busctl --user --auto-start=no call io.github.Kim2091.TaskbarPreview /io/github/Kim2091/TaskbarPreview \
                io.github.Kim2091.TaskbarPreview Quit >/dev/null 2>&1 || true
            install -Dm644 kwin/icons/kwin-taskbarpreviewcycle.svg kwin/icons/kwin-w11-style.svg \
                -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps/"
            echo "Installed the KWin plugins; see kwin/README.md to turn them on" ;;
        ark-archives) ./ark-archives/build.sh install ;;
        autoscroll) sudo ./kwin/autoscroll/install.sh ;;
        *) echo "unknown tool: $tool (choose from taskmon, gpu-launcher, boxkeeper, batch-name-edit, kwin, autoscroll, ark-archives)" >&2
           exit 1 ;;
    esac
done
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
