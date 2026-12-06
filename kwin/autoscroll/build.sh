#!/bin/bash
# Build the plugin (as your user). Output: build/bin/kwin/plugins/kwin_autoscroll.so
set -e
cd "$(dirname "$(readlink -f "$0")")"
rm -rf build
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr -Wno-dev > build.log 2>&1 || { cat build.log; exit 1; }
cmake --build build -j"$(nproc)" >> build.log 2>&1 || { tail -40 build.log; exit 1; }
echo "Built for KWin $(pacman -Q kwin | cut -d' ' -f2)"
