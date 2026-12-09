# Recovery: putting things right after an interrupted batch

A batch can be cut short by a crash, a power cut, a killed process or a full disk. Nothing is
lost when that happens: every item still exists under its old name, its new name, or a
temporary name `batch-name-edit-tmp-<8 hex>-<n>`. The journal written before the first rename
says which is which.

## With the program

Start `batch-name-edit`. An interrupted batch is shown first, before anything else, with where
each item is now. Choose:

| Choice | What it does |
|---|---|
| Put back | undoes the renames that were done; every item gets its old name back |
| Finish | does the remaining renames, so every item gets its new name |
| Put back what is safe | puts back only the items that can be put back without touching anything else; the rest stay where they are, listed |
| Set aside | leaves everything as it is and decides later (History > Interrupted batches) |

On the command line the same is:

    batch-name-edit-cli recover --list          # where each item is now
    batch-name-edit-cli recover --rollback      # put back
    batch-name-edit-cli recover --finish        # finish
    batch-name-edit-cli recover --restore-safe  # put back what is safe
    batch-name-edit-cli recover --set-aside     # decide later

Each of these checks every item on disk first. If something that is not part of the batch now
holds one of the names, that name is left alone and the item is reported; nothing is ever
overwritten.

To see the renames as plain shell commands, for checking or for doing them by hand:

    batch-name-edit-cli history                       # find the batch id
    batch-name-edit-cli journal export-sh BATCH         # the batch as mv -nT commands
    batch-name-edit-cli journal export-sh BATCH --undo  # the commands that undo it

The script stops at the first step that does not happen. Read it before you run it: it assumes
nothing else changed since the batch.

For an interrupted batch, these scripts list every step of the whole batch, including the steps
that never ran. The `--undo` script lists them newest first, so its first lines undo steps that
were not done and would stop the script at once. Use only the lines for steps that were done
(step 3 below says how to tell), or let `recover` do it.

## Without the program

You only need a text viewer and `mv`.

### 1. Find the journal

Journals are in `~/.local/state/batch-name-edit/journal/` (or `$XDG_STATE_HOME/batch-name-edit/journal/`),
one file per batch, named `<batch id>.jsonl`. The interrupted one is usually the newest:

    ls -lt ~/.local/state/batch-name-edit/journal/ | head

Copy it somewhere safe before you start. Do not edit the original.

### 2. Read it

Each line is one JSON record; the `t` field says what it is. The ones you need:

- `dir`: a folder of the batch. `d` is its number, `path` its full path.
- `step`: one planned rename inside folder `d`, from name `from` to name `to`. `s` is its number.
  Swaps and cycles use a temporary name `batch-name-edit-tmp-...` in between.
- `op` with `n` and `s`: the program was about to do step `s`.
- `ok` with the same `n`: that rename happened and was checked.
- `fail` with the same `n`: that rename did not happen (or happened and was then found wrong; a
  `note` line follows and says what is where).
- `state`: how the batch ended. If the last `state` is `complete` or `rolled_back`, there is
  nothing to do.

A name that is not valid UTF-8 is stored in base64 under a key ending in `_b64`
(`from_b64`, `path_b64`). Decode it with `echo 'BASE64' | base64 -d`.

If `jq` is installed, these print the parts you need:

    J=~/.local/state/batch-name-edit/journal/BATCH.jsonl
    jq -r 'select(.t=="op") | "op \(.n) step \(.s)"' "$J"
    jq -r 'select(.t=="ok") | "ok \(.n)"' "$J"
    jq -c 'select(.t=="step")' "$J"                   # the steps
    jq -c 'select(.t=="dir") | {d, path}' "$J"        # the folders

### 3. Decide what each item should be called

For every `step`, look at its folder: does `path/from` exist, or `path/to`?

- A step with `op` and `ok` was done: the item is at `to`.
- A step with no `op` was not started: the item is still at `from`.
- A step with an `op` but neither `ok` nor `fail` was in progress when the batch stopped: look
  on disk. Exactly one of `from` and `to` holds the item.

To **put back** by hand, undo the steps that were done, newest first:

    mv -nT -- "PATH/TO" "PATH/FROM"

To **finish** by hand, do the remaining steps, in step order:

    mv -nT -- "PATH/FROM" "PATH/TO"

`-n` never overwrites and `-T` never moves into an existing folder. GNU `mv -n` does not fail
when the target exists, it only skips; check after each command that the source name is gone.
If a name is held by something you do not recognise, stop and look before going on.

Folders are renamed after the items inside them. When you put back by hand, go newest step
first, and the folder paths in the journal are right again by the time you need them.

### 4. Tell the program

When you start the program afterwards, it checks every item against the journal. If you
finished or put back everything by hand, choose the matching option: it finds the items
already in place and records the batch as resolved. If you would rather keep the journal as a
record and not decide, choose Set aside.

## What is never at risk

- No file is overwritten, deleted, copied or changed. Only names change.
- Items that were not in the batch are never renamed, even if they took one of the names.
- The journal is written and synced before the first rename. A batch with no complete journal
  never renamed anything.

See [safety-model.md](safety-model.md) for how this is ensured.
