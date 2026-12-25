#!/usr/bin/env bash
# Builds the improved 7-Zip plugins for the installed Ark, tests them, installs them.
#   build.sh            build and test
#   build.sh install    build, test, and install for this user (only if the tests pass)
#   build.sh uninstall  remove them again; Ark then uses its own plugins
# Run "build.sh install" again after Ark moves to a new release (26.12 -> 27.04).
# Until then Ark notices the difference and uses its own plugins.
set -euo pipefail
HERE=$(dirname "$(readlink -f "$0")")
PLUGINS=$HOME/.local/lib/qt6/plugins
ENVFILE=$HOME/.config/plasma-workspace/env/ark-archives.sh
NAMES=(kerfuffle_7zip_main.so kerfuffle_7zip_extra.so)
action=${1:-build}

if [ "$action" = uninstall ]; then
	for n in "${NAMES[@]}"; do rm -f -- "$PLUGINS/kerfuffle/$n"; done
	rm -f -- "$ENVFILE"
	echo "Removed. Log out and in once to finish."
	exit 0
fi

fail() { echo "$*" >&2; exit 1; }
for t in cmake git c++ 7z unrar dbus-run-session; do
	command -v "$t" >/dev/null || fail "Missing: $t. See Requirements in $HERE/README.md"
done
# Not "grep -q": it would stop reading early and make 7z look like it failed.
7z i | grep ZSTD >/dev/null || fail "This 7z has no zstd support. Install 7zip-zstd from the AUR instead of 7zip."
lib=$(ldconfig -p | awk '/libkerfuffle\.so/ {print $NF; exit}')
[ -n "$lib" ] || fail "Ark is not installed."
lib=$(readlink -f "$lib")       # /usr/lib/libkerfuffle.so.26.12.0
version=${lib##*.so.}
release=${version%.*}
echo "Installed Ark: $version"
if [ "$(cat "$HERE/src/ark.version" 2>/dev/null)" != "$version" ]; then
	rm -rf -- "$HERE/src/ark" "$HERE/build"
	git clone -q -c advice.detachedHead=false --depth 1 --branch "v$version" https://invent.kde.org/utilities/ark.git "$HERE/src/ark"
	echo "$version" >"$HERE/src/ark.version"
fi
mkdir -p "$HERE/build"
log=$HERE/build/log.txt
run() { "$@" >>"$log" 2>&1 || { tail -30 "$log"; echo "Failed: $*"; exit 1; }; }
: >"$log"
# Ark itself is only configured, not built: that creates the headers the plugins need.
run cmake -S "$HERE/src/ark" -B "$HERE/build/ark" -DBUILD_TESTING=OFF -DBUILD_DOC=OFF -DCMAKE_INSTALL_PREFIX=/usr
run cmake -S "$HERE/plugin" -B "$HERE/build/plugin" -DCMAKE_BUILD_TYPE=Release -DARK_SRC="$HERE/src/ark" -DARK_BUILD="$HERE/build/ark" -DARK_RELEASE="$release" -DKERFUFFLE="$lib"
run cmake --build "$HERE/build/plugin" -j 4
run cmake -S "$HERE/tests/probe" -B "$HERE/build/probe" -DARK_SRC="$HERE/src/ark" -DARK_BUILD="$HERE/build/ark" -DKERFUFFLE="$lib"
run cmake --build "$HERE/build/probe" -j 4
echo "Built. Testing…"

work=$HERE/build/work; rm -rf -- "$work"; mkdir -p "$work"
bash "$HERE/tests/make-archives.sh" "$work"
P=$HERE/build/plugin/plugins
MODES=open bash "$HERE/tests/run-tests.sh" "$work" "$P" >"$work/open.txt" 2>&1 &
MODES=batch bash "$HERE/tests/run-tests.sh" "$work" "$P" >"$work/batch.txt" 2>&1 &
bash "$HERE/tests/run-extra.sh" "$work" "$P" >"$work/extra.txt" 2>&1 &
wait
cat "$work/open.txt" "$work/batch.txt" "$work/extra.txt" >"$HERE/build/results.txt"
rm -rf -- "$work"
[ "$(wc -l <"$HERE/build/results.txt")" -ge 140 ] || { echo "Too few test results, something stopped early: $HERE/build/results.txt"; exit 1; }
bad=$(grep -vc '^ok ' "$HERE/build/results.txt" || true)
echo "Tests: $(grep -c '^ok ' "$HERE/build/results.txt") passed, $bad failed (details: $HERE/build/results.txt)"
[ "$bad" = 0 ] || { grep -v '^ok ' "$HERE/build/results.txt"; exit 1; }

if [ "$action" = install ]; then
	mkdir -p "$PLUGINS/kerfuffle" "$(dirname "$ENVFILE")"
	for n in "${NAMES[@]}"; do
		# New file, then rename: a running Dolphin may still have the old one open.
		install -m 755 "$HERE/build/plugin/plugins/kerfuffle/$n" "$PLUGINS/kerfuffle/.$n.new"
		mv -f -- "$PLUGINS/kerfuffle/.$n.new" "$PLUGINS/kerfuffle/$n"
	done
	# Tells KDE programs to look for plugins there too.
	printf '%s\n' '# Written by ark-archives/build.sh' "export QT_PLUGIN_PATH=\"$PLUGINS\${QT_PLUGIN_PATH:+:\$QT_PLUGIN_PATH}\"" >"$ENVFILE"
	echo "Installed. Log out and in once so Ark and Dolphin find them."
fi
