# Ark Archives

Two plugins that make KDE's Ark, and Dolphin's Extract menu, handle password
archives and unusual formats properly. They do their work with 7-Zip.

| | Ark 26.12 alone | with these plugins |
|---|---|---|
| Wrong password (7z, most rar) | error, start over | asks again until it is right |
| Wrong password on a zstd 7z | says it worked, leaves broken files | asks again, writes nothing before the password is right |
| Damaged 7z without a password | says it worked | reports an error |
| zip packed with Deflate64 or PPMd | cannot be unpacked | works |
| 7z with "Wrong password" in a file name | cannot be opened | works |
| Creating 7z with zstd, Brotli or LZ4 | not offered | offered; the 0 to 9 slider covers zstd levels 1 to 22 |

## Requirements

KDE Plasma 6 with Ark, build tools, `unrar` (for the tests), and 7-Zip with zstd
([7-Zip-zstd](https://github.com/mcmilk/7-Zip-zstd), `7zip-zstd` or
`7zip-zstd-bin` in the AUR) instead of the normal `7zip`:

```sh
sudo pacman -S --needed ark base-devel cmake extra-cmake-modules git unrar
```

## Install

```sh
./install.sh ark-archives      # from the main folder of this repository
```

This downloads the source of your Ark version, builds the plugins, runs about
150 checks without opening any windows, and installs only if they all pass. Log
out and back in once afterwards. Remove them with `./uninstall.sh ark-archives`.

Everything goes into your home folder:

- `~/.local/lib/qt6/plugins/kerfuffle/kerfuffle_7zip_main.so` (7z) and
  `kerfuffle_7zip_extra.so` (rar and unusual zips)
- `~/.config/plasma-workspace/env/ark-archives.sh`, which tells KDE programs to
  look there

**After Ark moves to a new release** (for example 26.12 to 27.04), install again.
Until then the plugins step aside and Ark uses its own.

## Good to know

- Dolphin's "open archives as folders" is a separate KDE component without any
  password support. With it switched off, archives open in Ark.
- `.7z` files stored without compression can only be checked fully at the end, so
  a wrong password on a large one is noticed late.
- Zips that Ark's own zip plugin can read stay with that plugin.

## How it works

- `plugin/cliplugin.cpp` is a changed copy of Ark's 7z plugin.
- `plugin/factory.cpp` decides when each plugin is used.
- `tests/` holds a program that types passwords into Ark's real dialogs, and
  scripts that make the test archives.

## License

[GPL-2.0-or-later](LICENSE), like Ark. The files in `tests/rar-samples` come from
[libarchive](https://github.com/libarchive/libarchive) and keep
[its license](tests/rar-samples/COPYING).
