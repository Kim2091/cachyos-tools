# Batch Name Edit

Renames many files and folders at once, safely. Set up rename steps, see every new
name before anything happens, rename, and undo it later if you change your mind. A
batch cut short by a crash or power cut can be finished or put back.

![Batch Name Edit with every step shown at once](../screenshots/batch-name-edit.png)

## Features

**Renaming**
- Twelve numbered steps that you switch on as needed: Regex, Name, Replace,
  Characters, Case, Remove, Move, Add, Date, Folder, Number, Extension, plus
  Unicode form and numbering of duplicates. They always run in that order.
- Tags in text fields: `<name>`, `<ext>`, `<counter>`, `<folder>`, `<mtime:%Y-%m-%d>`,
  `<clip>` and more, with filters such as `<name|upper>`
- New names from a list: a CSV / `old|new` / tab-separated file, or clipboard lines
- **Why this name?** (Ctrl+D) shows the name after each step for one row
- Presets, single-item rename (F2), filters, "changes only" and "problems only" views
- Two layouts for the steps: one at a time, or all at once (View menu)
- A command-line tool, `batch-name-edit-cli`, on the same engine
- Dolphin right-click entries: **Rename with Batch Name Edit** and
  **Rename contents with Batch Name Edit**

**Safety**
- Nothing is overwritten, deleted or copied: every rename uses the kernel's no-replace
  rename, so a name that is taken is never replaced
- Only the rows you select are renamed; opening a folder selects nothing
- Every clash (also by case or Unicode spelling), invalid name and protected place is
  shown before anything runs, and blocks the batch
- Swaps and cycles (a→b, b→a) just work, through one temporary name at a time
- Every batch is written to a journal before the first rename: undo any batch later
  (Ctrl+Z, History), and finish or put back one that was interrupted
- Renames only on filesystems measured to be safe (ext4, btrfs, xfs, f2fs, ntfs3,
  exFAT, FAT, tmpfs) and refuses the rest with the reason

[docs/safety-model.md](docs/safety-model.md) explains how, and
[docs/recovery.md](docs/recovery.md) how to recover a batch, also without the program.

## Requirements

Python 3.12+, PySide6 and python-regex:

```sh
sudo pacman -S --needed pyside6 python-regex
```

## Install

From the top folder of this repo:

```sh
./install.sh batch-name-edit      # installs for your user, into ~/.local
./uninstall.sh batch-name-edit    # removes it again
```

Uninstalling keeps your presets, history and settings (below).

To run the tests (needs `python-pytest`, `python-hypothesis` and `python-pytest-qt`):
`make -C batch-name-edit check`.

## Documentation

- [User guide](docs/user-guide.md)
- [Safety model](docs/safety-model.md)
- [Recovery after a crash](docs/recovery.md)
- [Supported filesystems](docs/fs-support.md)
- Man pages: `man batch-name-edit`, `man batch-name-edit-cli`

## Files

- History and undo journals: `~/.local/state/batch-name-edit/journal/`
- Presets: `~/.local/share/batch-name-edit/presets/`
- Window layout and recent folders: `~/.config/batch-name-edit/settings.json`
