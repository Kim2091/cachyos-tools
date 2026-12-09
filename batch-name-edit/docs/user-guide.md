# Batch Name Edit: user guide

Batch Name Edit renames many files and folders in one go. You pick the items, set up steps that
change their names, look at the new names, and rename. Every batch can be undone later, and a
batch cut short by a crash or power cut can be finished or put back.

## Starting

- From the application menu: **Batch Name Edit**.
- From Dolphin: right-click the selected items and choose **Rename with Batch Name Edit**, or
  right-click one folder and choose **Rename contents with Batch Name Edit**.
- From a terminal: `batch-name-edit [FOLDER]`, or `batch-name-edit --items PATH...` to open
  with exactly those items selected. See `man batch-name-edit`.

Only one window runs at a time. Opening more items from Dolphin sends them to the window that
is already open. While a batch is running, that window says it is busy and opens nothing new.

The program refuses to run as root.

## The window

- **Path bar** (Ctrl+L) and **Filter** (Ctrl+F): the folder shown and a name mask such as
  `*.jpg`. With **Settings > Remember recent folders and masks** on, both offer what you used
  before; **Settings > Clear recent entries** forgets them.
- **Folders** panel: the folder tree (View menu to show or hide it).
- **Item list**: one row per entry, with the current name, the new name and a status.
  Rows whose name changes, and rows with a problem, are marked by colour and by a word in the
  Status column, so the meaning never depends on colour alone.
- **Steps** tab: the rename steps (below), and the preset bar.
- **Problems** tab: every problem in the preview. Activating one selects its row.

Opening a folder selects nothing. Only selected items are ever renamed; the rest are listed so
you can see what the new names will sit next to.

### Selecting

The Select menu has All visible (Ctrl+A), All files (Ctrl+Shift+A), All folders, Invert (Ctrl+I),
Deselect all (Ctrl+Shift+D), Restore previous selection (Alt+Backspace), and Pin selection
(Ctrl+K), which keeps the selection fixed while you change the filter or the folder.

You can also drop files from a file manager onto the list to add them.

### Seeing only some rows

View > Show all rows / Show changes only / Show problems only. Refresh (F5) reads the folder again.

## Steps

The steps run in a fixed order, top to bottom, whatever order you set them up in:

1 Regex, 2 Name, 3 Replace, 4 Characters, 5 Case, 6 Remove, 7 Move, 8 Add, 9 Date, 10 Folder,
11 Number, 12 Extension, then Unicode form and Number duplicates.

**View > All steps at once** shows every step in one pane, in as many columns as fit;
**View > Steps one at a time** shows a list of steps and the settings of the chosen one. Both
show the same settings, and the window remembers your choice.

Alt+1 ... Alt+0 jump to the first ten steps. A step that changes anything is marked as in use.
**Rename > Reset steps** turns all of them off.

Text fields accept tags such as `<name>`, `<ext>`, `<counter>`, `<folder>`, `<mtime:%Y-%m-%d>`,
`<now>` and `<clip>` (the text that was on the clipboard when the preview was taken; File >
Capture the clipboard again refreshes it). Filters follow a bar: `<name|upper>`,
`<name|sub:0:8>`. Write `<<` for a literal `<`. A mistake in a tag makes the step invalid; it
is never used as plain text.

**Why this name?** (Ctrl+D) shows the name after each step for the current row.

### Names from a list

- **File > Import names from a file** (Ctrl+Shift+I): a list of old and new names, as CSV,
  `old|new` lines or tab-separated lines. A file with any problem is refused as a whole.
- **File > Names from clipboard lines** (Ctrl+Shift+V): one new name per line, given to the
  selected rows in the order they are shown.

An imported name replaces the steps for its row. **Select > Rows that have an imported name**
selects them; **File > Clear imported names** drops the list.

### Presets

The preset bar in the Steps tab loads (Ctrl+P), saves (Ctrl+S) and saves as (Ctrl+Shift+S) the
steps. A preset holds only steps; it never holds a folder or a selection. Presets are stored in
`~/.local/share/batch-name-edit/presets/`.

## Renaming

**Rename > Review and rename** (Ctrl+Return) opens the review:

- what will happen, how many items, in which folders and on which drive;
- every warning that needs your agreement, each with its own checkbox. While any is unticked,
  Rename stays off, and Cancel is the default button;
- the full list of old and new names, with a search field.

Errors (two items ending with the same name, a name the filesystem cannot store, an item in a
protected place, and so on) block the batch. Fix them first; the Problems tab lists them.

Just before the first rename, every item and every target name is checked on disk again. If
anything changed since the preview, nothing is renamed and you are told what changed.

While the batch runs, a progress window shows how far it is. **Cancel** stops after the current
rename and asks whether to put back what was done or leave it as it is. If a rename fails, you
are asked the same. The default is to put everything back.

When it is done, the result window lists each item and its outcome, and offers **Undo**.

**Rename this item by hand** (F2) renames one item, with the same checks and the same journal.

## Undo and history

- **History > Undo the last batch** (Ctrl+Z, outside text fields).
- **History > History** (Ctrl+H): every batch, newest first, with its details. Undo works on
  any batch whose items are still where it left them. Undoing an undo is a redo.

Undo checks every item first. If something was renamed, moved or replaced since, undo refuses
and names the items; you can then undo only the items that still match. Half of a swap is
never undone.

History keeps batches for 90 days or the newest 500 batches, whichever keeps more.
Interrupted batches are kept until they are resolved.

## After a crash or power cut

If a batch was interrupted, the next start shows it before anything else, with where each item
is now, and four choices:

- **Put back**: undo the part that was done.
- **Finish**: do the rest of the rename.
- **Put back what is safe**: put back only the items that can be put back without touching
  anything else; the rest stays as it is.
- **Set aside**: decide later (History > Interrupted batches). Nothing else can be renamed
  until it is decided or set aside.

[recovery.md](recovery.md) explains the same without the program.

## What is refused

- Filesystems not measured to be safe (see [fs-support.md](fs-support.md)); `batch-name-edit-cli
  fs-check PATH` tells you why.
- System folders, hidden folders in your home folder and what is inside them, `.git` folders,
  and the program's own folders. Hidden settings files in your home folder need your agreement.

## Files the program keeps

| What | Where |
|---|---|
| Journals (history, undo, recovery) | `~/.local/state/batch-name-edit/journal/` |
| Presets | `~/.local/share/batch-name-edit/presets/` |
| Window layout and recent entries | `~/.config/batch-name-edit/settings.json` |

Removing the package leaves all of these in place. Delete them yourself if you want them gone;
without the journals, past batches can no longer be undone.
