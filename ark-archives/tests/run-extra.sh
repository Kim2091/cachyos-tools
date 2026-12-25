#!/usr/bin/env bash
# run-extra.sh WORKDIR PLUGINDIR: creating, adding, single files, overwriting, version check. Parts run side by side.
W=$1; PLUG=$2; HERE=$(dirname "$(readlink -f "$0")"); PROBE=${PROBE:-$HERE/../build/probe/arkprobe}; Z=$(command -v 7z)
T=$(mktemp -d -p "$W"); trap 'rm -rf -- "$T"' EXIT
probe() { local h=$T/h$BASHPID; mkdir -p "$h"; mkdir -pm700 "$h/run"; env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS HOME="$h" XDG_CONFIG_HOME="$h/c" XDG_CACHE_HOME="$h/k" XDG_DATA_HOME="$h/d" XDG_RUNTIME_DIR="$h/run" QT_QPA_PLATFORM=offscreen QT_PLUGIN_PATH="$PLUG" timeout -k 2 30 dbus-run-session -- "$PROBE" "$@" 2>/dev/null; }
say() { printf '%-5s %-42s %s\n' "$1" "$2" "$3"; }
create() { local m=$1 l=$2 p=$3 want=$4 f="$T/c-$1-$2-$3.7z" r got; r=$(probe "create:$m:$l" "$f" "$W" src $p); got=$($Z l -slt ${p:+-p$p} "$f" 2>/dev/null </dev/null | grep -m1 '^Method')
  local s=WRONG x="$T/x-$1-$2-$3"; $Z x -y ${p:+-p$p} -o"$x" "$f" >/dev/null 2>&1 </dev/null; diff -r "$W/src" "$x/src" >/dev/null 2>&1 && [[ $got == *$want* ]] && s=ok
  [ -n "$p" ] && $Z l -pnope "$f" >/dev/null 2>&1 && s=WRONG; say $s "create $m level $l ${p:+with password}" "$got, $(stat -c %s "$f" 2>/dev/null) bytes; $r"; }
add() { cp "$W/arc/pw-zstd.7z" "$T/dummy"; $Z a -t7z -m0=zstd "$T/add.7z" "$W/src/a.txt" >/dev/null; mkdir "$T/more"; echo hello >"$T/more/new.txt"; local r s=WRONG; r=$(probe add:ZSTD:5 "$T/add.7z" "$T/more" new.txt); [ "$($Z x -so "$T/add.7z" new.txt 2>/dev/null)" = hello ] && $Z t "$T/add.7z" >/dev/null && s=ok; say $s "add a file to an existing zstd 7z" "$r"; }
one() { local a=$1 o="$T/one-$1" r s=WRONG; mkdir "$o"; r=$(probe "one:src/sub dir/b.bin" "$W/arc/$a" "$o" nope secret); cmp -s "$W/src/sub dir/b.bin" "$o/src/sub dir/b.bin" && [ "$(find "$o" -type f | wc -l)" = 1 ] && s=ok; say $s "one file from $a" "$r"; }
over() { local a=$1 o="$T/over-$1" r s=WRONG; mkdir -p "$o/src/sub dir"; echo old >"$o/src/a.txt"; echo old >"$o/src/sub dir/b.bin"; r=$(probe open "$W/arc/$a" "$o" secret); diff -r "$W/src" "$o/src" >/dev/null && [[ $r == *overwrite* ]] && s=ok; say $s "overwrite existing files, $a" "$r"; }
old() { local o="$T/old" r s=WRONG; mkdir "$o"; r=$(PLUG=$W/mismatch probe open "$W/arc/pw-lzma2.7z" "$o" secret); diff -r "$W/src" "$o/src" >/dev/null 2>&1 && s=ok; say $s "wrong Ark version: falls back" "$r"; }
create ZSTD 0 "" ZSTD & create ZSTD 5 "" ZSTD & create ZSTD 9 "" ZSTD & create ZSTD 5 geheim ZSTD & create BROTLI 9 "" BROTLI & create LZ4 5 "" LZ4 & create LZMA2 5 "" LZMA2 & create LZMA2 9 geheim LZMA2 &
add & one pw-zstd.7z & one pw-aes-ppmd.zip & one pw-hidden-names.7z & over pw-lzma2.7z & over pw-aes-ppmd.zip & over plain.7z & [ -d "$W/mismatch" ] && old &
wait
