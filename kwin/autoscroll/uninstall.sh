#!/bin/bash
# Removes the plugin, its settings app and the rebuild hook. Run with sudo,
# then log out and back in.
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo."; exit 1; }
rm -f /usr/lib/qt6/plugins/kwin/plugins/kwin_autoscroll.so \
      /usr/bin/kwin-autoscroll-settings \
      /usr/share/applications/kwin-autoscroll-settings.desktop \
      /usr/share/icons/hicolor/scalable/apps/kwin-autoscroll-settings.svg \
      /usr/local/bin/kwin-autoscroll-rebuild \
      /etc/pacman.d/hooks/kwin-autoscroll.hook
echo "Removed. Log out and back in."
