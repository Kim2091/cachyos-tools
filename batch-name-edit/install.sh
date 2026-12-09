#!/bin/sh
# Installs Batch Name Edit for the current user. Your presets, history and settings are
# separate (see README.md, Files) and are never touched by installing or uninstalling.
set -e
cd "$(dirname "$0")"
bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
lib="$HOME/.local/lib/batch-name-edit"
rm -rf "$lib/batch_name_edit"
mkdir -p "$lib" "$bin"
cp -r src/batch_name_edit "$lib/"
find "$lib" -name __pycache__ -prune -exec rm -rf {} +
for cmd in batch-name-edit:gui batch-name-edit-cli:cli; do
    name=${cmd%%:*}
    printf '#!/bin/sh\nPYTHONPATH="%s${PYTHONPATH:+:$PYTHONPATH}" exec python3 -P -m batch_name_edit.%s.main "$@"\n' \
        "$lib" "${cmd##*:}" > "$bin/$name"
    chmod 755 "$bin/$name"
done
install -Dm644 src/batch_name_edit/gui/resources/batch-name-edit.svg \
    "$data/icons/hicolor/scalable/apps/batch-name-edit.svg"
mkdir -p "$data/applications" "$data/kio/servicemenus"
sed "s|^Exec=batch-name-edit|Exec=$bin/batch-name-edit|" packaging/batch-name-edit.desktop \
    > "$data/applications/batch-name-edit.desktop"
for menu in batch-name-edit-servicemenu batch-name-edit-servicemenu-folder; do
    # Dolphin only runs service menus in your home folder if they are executable.
    sed "s|^Exec=batch-name-edit|Exec=$bin/batch-name-edit|" "packaging/$menu.desktop" \
        > "$data/kio/servicemenus/$menu.desktop"
    chmod 755 "$data/kio/servicemenus/$menu.desktop"
done
install -Dm644 docs/batch-name-edit.1 docs/batch-name-edit-cli.1 -t "$data/man/man1/"
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
echo "Installed to $bin/batch-name-edit"
