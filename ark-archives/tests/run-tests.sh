#!/usr/bin/env bash
# run-tests.sh WORKDIR [PLUGINDIR]: runs every archive through Ark (invisible, own home and message bus).
# With PLUGINDIR, plugins found there are used before the system ones.
W=$1; PLUG=${2:-}; HERE=$(dirname "$(readlink -f "$0")"); PROBE=$HERE/../build/probe/arkprobe
DATA=$HERE/../src/ark/autotests # rar files from Ark's own tests
SRC=$W/src; H=$(mktemp -d -p "$W"); mkdir -m700 "$H/run"; trap 'rm -rf -- "$H"' EXIT
probe() { env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS HOME="$H" XDG_CONFIG_HOME="$H/c" XDG_CACHE_HOME="$H/k" XDG_DATA_HOME="$H/d" XDG_RUNTIME_DIR="$H/run" QT_QPA_PLATFORM=offscreen ${PLUG:+QT_PLUGIN_PATH="$PLUG"} \
  timeout -k 2 30 dbus-run-session -- "$PROBE" "$@" 2>/dev/null; }
# fails LABEL MODE ARCHIVE PASSWORDS...: good if Ark reports an error (or was cancelled) and does not claim success
fails() { local label=$1 mode=$2 a=$3; shift 3; local o=$H/out; rm -rf "$o"; mkdir "$o"; local r got=WRONG; r=$(probe "$mode" "$a" "$o" "$@")
  case $r in *ERROR*) got=ok;; esac; # Ark's own window treats a cancel as "no error"; what counts is that nothing was written.
  if [ "$label" = cancelled ]; then [ "$mode" = open ] && got=ok; [ "$(find "$o" -type f | wc -l)" = 0 ] || got=WRONG; fi
  printf '%-5s %-14s %-6s %-46s %s\n' "$got" "$label" "$mode" "$(basename "$a")" "$r"; }
row() { # label mode archive expected-dir passwords...
  local label=$1 mode=$2 a=$3 exp=$4; shift 4; local o=$H/out; rm -rf "$o"; mkdir "$o"; local r; r=$(probe "$mode" "$a" "$o" "$@")
  local got=WRONG; if [ -n "$exp" ]; then diff -r "$exp" "$o/$(basename "$exp")" >/dev/null 2>&1 && got=ok; else [ "$(find "$o" -type f -size +0 | wc -l)" -ge "${N:-1}" ] && got=ok; fi
  [ -z "$r" ] && r="CRASHED or no output"; printf '%-5s %-14s %-6s %-46s %s\n' "$got" "$label" "$mode" "$(basename "$a")" "$r"; }
for mode in ${MODES:-open batch}; do
  for a in "$W"/arc/*; do case $a in *.00[2-9]|*.0[1-9]?) continue;; esac
    case $(basename "$a") in damaged*) ;; odd*) row right $mode "$a" "$W/odd/src" secret;; plain*) row plain $mode "$a" "$SRC";; *) row right $mode "$a" "$SRC" secret; row wrong-1st $mode "$a" "$SRC" nope secret;; esac; done
  fails damaged $mode "$W/arc/damaged-plain.7z"; fails damaged $mode "$W/arc/damaged-pw-lzma2.7z" secret
  for a in pw-zstd.7z pw-hidden-names.7z pw-aes.zip pw-aes-ppmd.zip; do fails cancelled $mode "$W/arc/$a" nope; done
  for f in "$DATA"/kerfuffle/data/{archive-multivolume.part1,test,testdirwithemptysubdir_1,test_permissions}.rar "$DATA"/plugins/clirarplugin/data/{locked_archive,one_toplevel_folder}.rar "$DATA"/plugins/cliunarchiverplugin/data/{hidden_files,empty_folders}.rar; do 
    rm -rf "$H/exp"; mkdir "$H/exp"; unrar x -y "$f" "$H/exp/" >/dev/null 2>&1; o=$H/out; rm -rf "$o"; mkdir "$o"; r=$(probe $mode "$f" "$o"); got=WRONG; diff -r "$H/exp" "$o" >/dev/null 2>&1 && got=ok
    printf '%-5s %-14s %-6s %-46s %s\n' "$got" plain $mode "$(basename "$f")" "$r"; done
  for f in "$HERE"/rar-samples/*.rar; do case $f in *rar4_encrypted.rar|*rar5_encrypted.rar) continue;; *encryption*) p=12345678;; *) p=password;; esac
    N=$(unrar t -p$p -y "$f" 2>/dev/null | grep -c '^Testing.*OK'); row right $mode "$f" "" $p; row wrong-1st $mode "$f" "" nope $p; done
done
