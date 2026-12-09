#!/bin/sh
# Pushes the PKGBUILDs in this folder to the AUR.
#   ./aur/publish.sh                  all packages
#   ./aur/publish.sh boxkeeper        just one
# Needs an AUR account with your SSH key added.
#
# First publish: the READMEs don't mention the AUR yet. Add the paru lines to
# README.md and kwin/README.md, and in boxkeeper/README.md the boxvpn path for
# AUR installs (/run/host/usr/share/boxkeeper/boxvpn).
#
# To release a new version of a tool:
#   1. tag it:          git tag -a boxkeeper-1.1.0 -m "boxkeeper 1.1.0" && git push origin boxkeeper-1.1.0
#   2. in aur/boxkeeper/PKGBUILD: set pkgver=1.1.0, pkgrel=1, then run `updpkgsums` there
#   3. run this script
set -e
here=$(cd "$(dirname "$0")" && pwd)
[ $# -gt 0 ] || set -- taskmon gpu-launcher boxkeeper batch-name-edit \
    kwin-scripts-taskbar-preview-cycle kwin-switcher-w11-style

for pkg in "$@"; do
    [ -f "$here/$pkg/PKGBUILD" ] || { echo "no PKGBUILD for $pkg" >&2; exit 1; }
    (cd "$here/$pkg" && makepkg --printsrcinfo > .SRCINFO)
    work=$(mktemp -d)
    git clone -q "ssh://aur@aur.archlinux.org/$pkg.git" "$work"
    cp "$here/$pkg/PKGBUILD" "$here/$pkg/.SRCINFO" "$work/"
    cd "$work"
    git add PKGBUILD .SRCINFO
    if git diff --cached --quiet; then
        echo "$pkg: already up to date on the AUR"
    else
        ver=$(awk -F' = ' '$1 ~ /pkgver/ {v=$2} $1 ~ /pkgrel/ {r=$2} END {print v "-" r}' .SRCINFO)
        # Same author as this repo (there may be no global git identity).
        git -c user.name="$(git -C "$here" config user.name)" \
            -c user.email="$(git -C "$here" config user.email)" \
            commit -q -m "Update to $ver"
        git push -q origin HEAD:master
        echo "$pkg: published $ver"
    fi
    cd "$here"
    rm -rf "$work"
done
