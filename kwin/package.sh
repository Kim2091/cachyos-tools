#!/bin/sh
# Builds the files to upload to the KDE Store (store.kde.org) into dist/:
#   taskbarpreviewcycle-<ver>.kwinscript   (category: KWin Scripts)
#   w11_style-<ver>.tar.gz                 (category: KWin Switching Layouts)
# Both can also be installed by hand with: kpackagetool6 -t <type> -i <file>
set -e
cd "$(dirname "$0")"
mkdir -p ../dist
ver() { sed -n 's/.*"Version": *"\([^"]*\)".*/\1/p' "$1/metadata.json"; }

v=$(ver taskbarpreviewcycle)
rm -f "../dist/taskbarpreviewcycle-$v.kwinscript"
bsdtar --format zip -cf "../dist/taskbarpreviewcycle-$v.kwinscript" -C taskbarpreviewcycle metadata.json contents

v=$(ver w11_style)
tar -czf "../dist/w11_style-$v.tar.gz" w11_style
ls -l ../dist
