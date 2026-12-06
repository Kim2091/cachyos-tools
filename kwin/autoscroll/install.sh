#!/bin/bash
# Builds and installs the plugin, and adds a pacman hook that rebuilds it after
# every KWin update (KWin plugins only work with the KWin version they were
# built for). Run with sudo from your normal account, then log out and back in.
set -e
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo."; exit 1; }
HERE="$(dirname "$(readlink -f "$0")")"
U="${SUDO_USER:?run this with sudo from your normal account}"

runuser -u "$U" -- "$HERE/build.sh"
cmake --install "$HERE/build" > /dev/null
echo "Installed: $(ls /usr/lib/qt6/plugins/kwin/plugins/kwin_autoscroll.so)"

# After every kwin upgrade: rebuild. If that fails, remove the plugin so KWin
# simply runs without it (autoscroll is just missing until it's fixed).
cat > /usr/local/bin/kwin-autoscroll-rebuild <<HOOK
#!/bin/bash
if runuser -u "$U" -- "$HERE/build.sh" && cmake --install "$HERE/build" > /dev/null; then
  echo "kwin-autoscroll: rebuilt for the new KWin. It takes effect at your next login."
else
  rm -f /usr/lib/qt6/plugins/kwin/plugins/kwin_autoscroll.so
  echo "kwin-autoscroll: rebuild FAILED - plugin removed, autoscroll is off until fixed (see $HERE/build.log)."
fi
HOOK
chmod 755 /usr/local/bin/kwin-autoscroll-rebuild
mkdir -p /etc/pacman.d/hooks
cat > /etc/pacman.d/hooks/kwin-autoscroll.hook <<'HOOK'
[Trigger]
Operation = Install
Operation = Upgrade
Type = Package
Target = kwin

[Action]
Description = Rebuilding kwin-autoscroll plugin for the new KWin...
When = PostTransaction
Exec = /usr/local/bin/kwin-autoscroll-rebuild
HOOK
echo "Rebuild hook installed. Log out and back in to start using autoscroll."
