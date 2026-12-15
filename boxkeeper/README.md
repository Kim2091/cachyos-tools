# Boxkeeper

A small GTK4 app for keeping programs in separate, fully deletable containers.
Each box is an Arch Linux container made with [Distrobox](https://distrobox.it)
and its own home folder in `~/boxes/<name>`, so you can install a program
twice, keep two copies apart, or try something out and remove every trace of it.

![Boxkeeper showing a box with its own VPN](../screenshots/boxkeeper.png)

## Features

- Create a box and install programs into it, picking them from the apps already
  on your computer (with icons and search) or by package name.
- Add the box's programs to your app menu.
- Add an AppImage to a box: it's unpacked inside the box (so it needs no FUSE
  and starts quickly), only the libraries it's missing are installed in the box (without updating the rest of the box, unless its package list is too old), and it
  gets an app-menu entry with its own name and icon. Removing it, or deleting
  the box, removes it completely.
- New boxes get your title-bar button layout, so apps that draw their own title
  bar (Firefox, LibreWolf, GNOME apps) show minimize and maximize, not just
  close.
- Duplicate a box, including its home folder, to get an independent copy.
- Delete a box with its app-menu entries, leftover images and (if you choose)
  its home folder.
- Update a box's programs, open a terminal or the home folder, see disk usage.
- On CachyOS: install CachyOS-only packages in a box (adds the `[cachyos]` repo).
- Per-box VPN with a kill switch, using `boxvpn` (below).

## Requirements

Python 3.10+, PyGObject, GTK 4, libadwaita 1.6+, `distrobox` and `podman`:

```sh
sudo pacman -S --needed python-gobject gtk4 libadwaita distrobox podman
```

## Install

From the top folder of this repo:

```sh
./install.sh boxkeeper      # installs for your user, into ~/.local
./uninstall.sh boxkeeper    # removes it again
```

Uninstalling keeps your boxes. Delete those in Boxkeeper first if you want them
gone too.

## How separate are the boxes?

Boxes keep programs and their files apart, but they are not a security sandbox:
Distrobox gives every box access to your real home folder (outside the box's
own one), your desktop session and your devices. Use them for tidiness and easy
removal, not for running software you don't trust.

## boxvpn: a VPN for one box only

`boxvpn` runs WireGuard inside one box, so that box's programs (a browser, a
download manager) go through the VPN while the rest of your computer doesn't.

- **Kill switch:** the box has no route to the internet except the VPN tunnel.
  With the VPN off or down, the box is offline; it never falls back to your
  real connection.
- **No DNS leaks:** lookups only go to the VPN's DNS server. `boxvpn` also
  blocks the route Distrobox otherwise gives every box to your computer's own
  DNS resolver.
- **No IPv6 inside the box**, so nothing can go around the tunnel that way.
- Your computer's own network is never changed.

Boxkeeper shows a VPN section for such a box: on/off, server choice,
connect-on-start, and the folder the server configs live in.

### Setup

The host needs the WireGuard kernel module (included in CachyOS and Arch
kernels). Run `sudo modprobe wireguard` once, or reboot after a kernel update.

1. In Boxkeeper, create a normal box (say `base`) with `wireguard-tools` plus
   the programs you want behind the VPN.
2. Copy `boxvpn` into it, from Boxkeeper's terminal for that box:

   ```sh
   sudo install -m755 /run/host/home/$USER/.local/share/boxkeeper/boxvpn /usr/local/bin/boxvpn
   ```

   (Inside a box, your computer's own files are under `/run/host`.)
3. Stop that box, then make the VPN box from it, with its own network and
   `boxvpn` running at every start:

   ```sh
   distrobox stop base
   distrobox create --clone base --name vpnbox --home ~/boxes/vpnbox \
       --unshare-netns --init-hooks "/usr/local/bin/boxvpn boot"
   ```
4. Put WireGuard `.conf` files (one per server, for example from your VPN
   provider's website) in `~/boxes/vpnbox/.config/boxvpn/`, and
   `chmod 600` them.
5. Start the box. It connects to the first server; pick another in Boxkeeper.

Check it from the box's terminal: `curl https://am.i.mullvad.net/json` shows
the address the internet sees, and a DNS leak test site (such as
dnsleaktest.com) in the box's browser should show only the VPN's servers.

From the box's terminal, `sudo boxvpn up [server]`, `sudo boxvpn down`,
`sudo boxvpn status` and `sudo boxvpn autoconnect on|off` work too.

## Files

- Each box's home folder: `~/boxes/<name>`
- A VPN box's server configs: `~/boxes/<name>/.config/boxvpn/`
