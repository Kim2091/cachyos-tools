# Implementation notes (deviations and decisions beyond PLAN.md)

Each entry: what, why, evidence. Reviewer: please check these at the M6 gate.

1. **Mounts are matched by `statx` `stx_mnt_id`, never by `st_dev`.** On btrfs the per-subvolume
   anonymous device of a file differs from the `maj:min` in `/proc/self/mountinfo`.
   Evidence: docs/spikes.md (a).
2. **Directory listing always rewinds the descriptor first.** `os.listdir(fd)`/`scandir(fd)`
   continue from the fd offset; a second listing returned nothing on btrfs. Evidence: spikes (a).
3. **On WINDOWS-rules filesystems (ntfs3, vfat, exfat) the collision key is always the broad
   insensitive key**, even when the per-directory probe finds case-sensitive lookup (ntfs3 under
   Linux does). Windows cannot handle two names that differ only by case, and fail-closed is the
   plan's rule. Case-only renames there still go through a temp name. Evidence: Tier D ntfs3.json.
4. **WINDOWS name length is 255 UTF-16 code units**, checked in addition to `NAME_MAX` bytes;
   `pathconf` reports 1530 on vfat/exfat. Evidence: Tier D vfat-A.json (255 two-byte chars accepted).
5. **btrfs, ext4, xfs, f2fs, ntfs3 are STRONG; vfat and exfat WEAK** — measured, not assumed.
   `f_fsid` is device-derived on xfs/f2fs/vfat/exfat, so cross-restart volume identity uses the
   UUID/serial; `f_fsid` is only a secondary check. Evidence: Tier D summary.

6. **`fs-check` exits 0 when it reports "not supported".** The report itself succeeded; exit 1
   is kept for usage errors (missing path, unreadable folder). Scripts should read `--json`
   `supported`. For a symlink or a file, `fs-check` reports the folder it lives in (where a
   rename would happen), never the link's target. The swapped-case probe used to detect the
   case rule is a `statx` only; `fs-check` never creates anything.

M1 measured (2026-12-08, this machine): 100 000-entry folder scan 1.01 s on tmpfs, 1.40 s on
the home btrfs (budget 2 s, `make perf`).

## M2 interpretations (where PLAN §4 left a choice)

7. **Each step kind appears at most once** in a recipe (one card per step); the pipeline always
   applies them in the fixed §4.2 order whatever the list order. A second copy is an ERROR.
8. **Tags:** `<origname>` is the original *stem*; `<ext>` is the current extension without the dot.
   `<rand:N>` uses `[a-z0-9]`, `<randnum:N>` digits, `<randchar:N>` letters. Random values are
   HMAC-SHA256(seed, path, field id, tag index); the field id is `<step kind>.<field>`, so editing
   another step never rerolls them.
9. **Replacement templates:** a lone `$` (not followed by a digit, `{` or `$`) is literal text;
   any backslash escape other than `\1-\9 \U \L \E \u \l \\ \$` is an ERROR, never passed through.
10. **Replace wildcards:** `?` matches one grapheme. A wildcard row whose `with` uses more
    `*`/`?` than `find` has is an ERROR. `<` in `with` starts a tag (`<<` for a literal).
11. **Remove, listed characters** acts on code points (so a listed combining mark can be removed);
    position-based sub-steps act on graphemes. "Trim" is an option like the others (default off).
12. **Case exceptions** are single words. Exceptions apply in every mode (also "same").
13. **Extension step** leaves folder rows alone unless the folder-extension option is on.
14. **Numbering:** `both` puts the same number before and after; `insert` uses no separator.
    `case: auto` = upper for Roman numerals, lower otherwise.
15. **Name / reformat date** with an explicit `from` format supports `%Y %y %m %d %H %M %S %b %B %j %%`.
    Month names are matched in the C locale.
16. **Duplicate suffix also applies to rows with an imported pair** (the plan exempts them from
    steps 1-14 only).
17. **Presets are written in place** (`O_TRUNC|O_NOFOLLOW`, then fsync), not by rename, because
    only the executor may rename. A crash mid-save can damage only that preset file, and the
    strict loader then refuses it. Saving without "overwrite" uses `O_EXCL`.

M2 measured: 100k-row preview with three steps 0.94 s (budget 1.5 s); 2 selected rows in a
100k folder with duplicate suffix 11 ms (case-sensitive) / ~40 ms (case-insensitive) (budget 100 ms).

## M3 additions

18. **New ERROR `AMBIGUOUS_OLD_NAMES`** (not in the §5.2 table). Found by the P1 property test:
    on a folder whose comparison key is broader than the filesystem's own folding (always the
    case for WINDOWS-rules filesystems, e.g. NTFS under Linux keeps `a` and `A` apart), two
    *current* names can share one key. Renaming both in one batch made the planner refuse with
    an internal error; nothing was touched, but the user got no explanation. Now validation
    marks both rows ("rename them in separate batches"). Renaming one of them is still fine.
19. **Temporary-name clash suffix** is `-b`, `-c`, ... `-z`, `-bb`, ... (never `-a`, so the first
    clash reads clearly as a suffix).
20. **Validation reads no disk** (tested by patching `os` to fail): protected-path checks get the
    item kind from the snapshot. Per-directory key maps are cached per `DirRef` (the listing
    is immutable), so re-validating after an edit in a 100k folder stays fast.
21. **FakeFS** test-setup methods are `make_dir`, `make_file`, ... (a method called `mkdir` would
    trip the structural checker, which stays strict on purpose).
22. `OperationPlan` refuses direct construction (a private token only `planner.make_plan` passes),
    and `build_plan` also refuses an unvalidated preview and a preview from a different scan.

## M4 decisions

23. **Rollback reverses history** rather than re-planning: the completed steps, each reversed,
    in reverse order, as a new journaled batch (`kind: rollback`). This is always a valid order
    (it retraces what happened), keeps at most one temp name alive, and keeps plan-time folder
    paths valid (deepest-first forward means shallow folders are restored first). The generic
    planner + `paths.locate()` is used where history is not available (undo, recovery: M5).
24. **Fast-step records are written unbuffered** (one `write()` per record, synced every 256 ops /
    1 s). The plan allowed buffering; unbuffered writes make "no record, no rename" hold for fast
    steps too, at a measured cost of nothing noticeable (100k renames: 4.3 s on the home btrfs).
25. **A failure after a rename took effect** (post-rename check, fsync, `ok` record) still counts
    the rename as done, so rollback reverses it. Found by the exhaustive errno loop.
26. **If the final `state` record cannot be written**, the run's result stands and the report
    says `journal_unfinished`; recovery classifies that journal at next start. Found by the
    ENOSPC-at-every-write test.
27. **After a failed unwind the policy still applies** (PLAN §5.9 step 2): rollback reverses
    the remaining history, which normally finishes what unwinding could not. If it cannot,
    the state is `rollback_incomplete` and every item's position is in the report.
28. **Exit code for a pre-flight refusal is 2** (nothing touched), like a validation error.

M4 measured: 100 000 fast renames on the home btrfs: execute 4.3 s (target <= 60 s); scan,
preview, validation and planning together 2.9 s.

## M5 decisions

29. **Recovery works on families, not single journals.** A batch plus everything that ran on
    its items afterwards (rollback, recovery runs, undos) is folded in creation order. To make
    that possible every journal is self-contained: a rollback journal's `old` names are where
    items were when the rollback started (M4 wrote the batch's new names there), and recovery /
    undo runs list every found item, with `old == new` for those that stay. The latter was
    found by the kill loop: two names of one inode, the last op's outcome open, and nothing
    later in the family saying which name the unmoved item had.
30. **An open op is settled by the next op on the same item** (the executor verified the item
    at that op's source before writing it), or, for the last one, by whether `to` exists.
31. **Damaged op log:** the plan said "allowed only if every item is fast". Implemented: items
    with a strong, unshared identity are found by identity whether their steps were fast or
    strict (identity is unique there, so the log adds nothing); only WEAK-volume and
    shared-inode items need the log, and with a damaged log they make the batch inconsistent.
32. **Device numbers are remapped** through plan folders still at their path with their inode
    number (strong volumes), so recovery and undo work after a remount / reboot changed
    `st_dev`. WEAK volumes rely on the log and on name, size and time (undo needs the ACK).
33. **Peers (found by P4):** on a case-insensitive but normalisation-sensitive filesystem
    (NTFS, exFAT) "é" NFC and "é" NFD can coexist. Renaming one away and undoing it made the
    conservative key call the other "in the way". Journal items now record names that shared
    the key at plan time; rollback, undo and recovery accept exactly those.
34. **An undo is a new batch:** `history.undo` always refuses (exit 5, state `blocked`) while an
    interrupted batch is unresolved and not set aside (found by the stateful machine: an undo
    moved an item of an unresolved batch, which then could not be recovered cleanly).
35. **"Done" is its own class:** every item at its new name (e.g. the final state record could
    not be written). Finish only marks it complete; undo is offered when not blocked.
36. **Retention deletes with `os.unlink` in `history.py` only** (the structural checker allows
    exactly that one call there), and only `<batch id>.jsonl` files in the journal directory
    that are not locked and not part of, or an ancestor of, an unresolved family.
37. **Test seams:** fault action `crash` raises `SimulatedCrash` (a BaseException nothing in the
    engine catches) for in-process kill tests; `journal.DURABLE` tracks synced journal bytes
    so the power-cut simulation can cut journals back to what was durable.

M5 measured: kill loop (11 batches x 9 points x every op x {undo, finish} x {kill, power cut},
plus unwinding / rollback / recovery-run crashes) 56 cases in ~10 s; CI profile (2000 examples
each) for P3-kill, P4 and the stateful machine ~30 s.

## M6 decisions

38. **"interrupted" and "rollback_incomplete" are unresolved.** A batch stopped by SIGINT /
    SIGTERM writes `state: interrupted`; §5.11 says recovery offers it at next start, so those
    roots (and `rollback_incomplete`) count as unresolved and block new batches like a crash
    does. Found by the CLI e2e signal test. Family members closed by recovery get the new state
    `superseded`, so they can never look like unresolved batches of their own.
39. **Pending plan files** live in `pending.py`, a writer module that may also `os.unlink`
    (only `<batch id>.plan` files inside the pending directory, asserted at run time). The
    file has the journal's plan-section format; `exec` rebuilds the plan, recomputes the hash,
    checks owner and mode 0600, and deletes the file once the journal's plan section is
    durable (`ExecOptions.on_started`). The same plan cannot run twice: the journal is
    created `O_EXCL`.
40. **export-sh uses a `step` shell function.** GNU `mv -n` (coreutils 9.12, measured) skips an
    existing target and still exits 0, so each step checks the source is gone and the script
    stops at the first step that did not happen. `-T` keeps a folder at the target from
    swallowing the source.
41. **Inhibitor:** `systemd-inhibit --mode=delay ... cat` with a pipe on stdin; it ends when the
    pipe closes, so even a SIGKILLed run cannot leave it behind. Best effort; `BNE_NO_INHIBIT=1`
    turns it off.
42. **The CLI e2e tests use a stand-in HOME:** the home-filesystem test root is under
    `~/.cache`, which the app rightly protects (hidden folder in home). The Tier D suite does the
    same with `$WORK/home-<label>`.
43. **`fault=` loading:** `faults.load_from_env()` runs at CLI start for every command; it is
    inert unless `BNE_TESTING=1`.
44. **docs/fs-support.md is generated** (`tests/fsmatrix/fs_support.py`) and checked by
    `tests/structural/test_docs.py`, which also checks that every test cited in
    `docs/safety.md` exists.
45. **Recovery's put-back is journaled as kind `rollback`** (parent: the interrupted batch), like
    the executor's automatic rollback; finishing is kind `finish`. Only History undo is kind
    `undo`. Found by the e2e suite: a plain `undo` after `recover --rollback` picked the
    recovery run as "the newest undo" and would have partly redone the interrupted batch.
46. **`undo` without a batch id** picks the newest rename or undo that is `complete` or `stopped`
    and not undone yet: a rolled-back or abandoned batch left nothing to undo.
47. **Retry is offered only when repeating the step is sound** (M6 review). `Failure.retryable`
    is False once the item has moved (the rename took effect and a later check failed) and for
    any failed name check after a folder (a retry would skip it, and on the last folder the
    batch was marked complete). It becomes True again when an open swap was unwound cleanly to
    its start. `exec --plan` leaves "retry" out of `choices` then and treats it as rollback; the
    engine treats a refused retry like exhausted retries: stop.
48. **`_find_actual` never guesses for a hard-linked file** (nlink > 1) and skips names other
    items hold: another name of the same inode may be an untouched entry (I8). The item is then
    reported at an unknown name and the rollback fails safely instead.
49. **Recovery marks every open member superseded** (`interrupted`, `rollback_incomplete`,
    `set_aside`, no state), not only stateless ones; an interrupted recovery attempt otherwise
    became a standalone blocking batch once its root was resolved.
50. **`PROTECTED_APP_STATE_PARENT`**: a folder containing the app's state, settings or history
    (e.g. a non-hidden `XDG_STATE_HOME`) is a non-overridable error.
51. **Undo/assess blockers compare exact names**: on a folder with case-insensitive keys but
    exact lookups (ntfs3), a stranger sharing a key with a batch item's current name is "in the
    way". Pre-flight already refused it; the report now agrees.
52. **Item paths must match the on-disk spelling**: `scan_items` refuses `FOO.TXT` when a
    case-insensitive folder holds `foo.txt`, with a hint.
53. **Pending plans**: every name must be one path component (not empty, `.`, `..`, no `/` or
    NUL), on top of the hash check. Every step on a non-journaled volume is strict (today all
    of those are WEAK anyway). `cli/` and `gui/` are AST-checked: no renaming, deleting or
    writing files, and no imports of the executor, journal or primitive.
54. **Durable before final** (M6 review F1, F2, F5a). Each folder is fsynced when the runner
    leaves it (a folder whose parent is renamed later cannot be reopened at its planned path),
    and no final state is written while any rename is not known to be durable; recovery then
    re-checks the disk. A run that moved a stranger and lost track of an item ends
    `rollback_incomplete`, never `rolled_back`. `Journal.reopen` ends a torn last line with a
    newline before appending, and the reader treats damage followed only by state records as
    a torn tail (the op log ends there), so recovery's marks are never lost.
55. **Smaller review items.** A stopped batch points to `undo <id>`. A plan naming an
    unresolved batch as its parent is blocked like any other (only recovery, which turns the
    check off, runs past it). `recover --list` reports journals without a readable header (no
    rename can have run from them: I3). Directory stat, listing and fsync errors are step
    failures with a final state, not tracebacks. The Ctrl-C message no longer claims nothing
    was renamed.
56. **A vanished journal stops the batch** (§5.14, plan gap). Before each rename in a phase
    that moves names away from the user's (forward, undo, finish) the executor checks that its
    open journal is still the file at its path (`Journal.on_disk`: link count > 0, same dev and
    inode). If it was deleted, moved or replaced, the step fails, not retryable; unwind and
    rollback still run (the rollback has its own new journal), because stopping them would leave
    temp names behind. The report carries `journal_lost`; the CLI says the batch cannot be
    undone or recovered and lists the current names. Not in the plan; follows "no record, no
    rename": a record nobody can find again is no record.
57. **A journal whose creation failed is removed** (§5.14). With the state disk full the plan
    section is cut off and the file would keep the disk full, so every retry and the
    "abandoned" mark would fail too. `history.discard_unstarted` (history.py stays the only
    module allowed to unlink, structural rule unchanged) removes it only if it is ours, in the
    journal folder, unlocked, without `plan_end` and without any run record; never on EEXIST
    (an earlier run of the same plan). The same for a rollback journal that could not be
    created; the forward journal then ends `rollback_incomplete` and recovery undoes the rest
    once space is back (Tier C test with a 1 MB tmpfs).
58. **Bind-mount alias in `scan_items`**: a folder named again through another path is
    de-duplicated by (dev, ino) as before, and its entries are now statted through the first
    fd. Before, they were compared against the other mount's id and flagged as mount points
    (refused, no data risk). Found by the new Tier C bind-mount tests.
59. **Plan gaps closed**: Unicode corpus `tests/corpus/names.txt` (§6.5; every step kind, and
    execute/undo on tmpfs and the home filesystem); writer thread before and during a batch
    (stale, never moved, nothing the writer wrote is lost); bind mounts, mount below a renamed
    folder and mount-point items through the CLI in Tier C (bind mounts are VFS behaviour, the
    same on every filesystem, so they are not repeated per filesystem in Tier D); hard links in
    Tier D (all filesystems with links).
60. **GUI thread budget (M7, 100 000 rows: no block over 50 ms).** What it took:
    - Filtering, sorting and the listing's set and row positions are built on a listing
      worker; the preview worker also builds the row states and the Problems summary. The GUI
      thread only swaps finished objects in.
    - A re-sort whose rows are the same set skips the S7 filter check (nothing can be hidden).
    - Both list headers get an empty selection model of their own. Painting a header asks
      whether its whole column is selected, which Qt answers by asking the model for every
      selected row (a Python call each): 0.47 s per paint with 100 000 rows selected.
      `setHighlightSections(False)` alone does not stop it.
    - The folder tree is our own lazy model filled by a worker (`gui/foldertree.py`).
      QFileSystemModel listed big folders on the GUI thread (1.5 s for a /tmp with 400 000
      entries) and kept watchers alive after the window closed.
    - Full garbage collections (70-110 ms at this size, in whichever thread allocates, so a
      worker blocks the GUI thread too) are off while a window is open; `gui/gcpace.py` runs
      one after the window has been idle for a second. Young collections stay automatic, and
      reference counting frees everything not in a cycle at once.
61. **Sorting by New name or Status does not re-run the preview**: those keys come from the
    preview itself, and numbering in preview order would change the very names being sorted.
    Every other sort re-runs it (S5: numbering follows the display order).
62. **Memory at 100 000 rows** (budget 400 MB, measured 381 MB peak including Qt): rows with
    the same state share one state object; the validation key maps store a single name bare
    rather than in a one-item list; the New-name and Status sort keys are built only when
    sorting by them. The peak is a re-preview, while the old preview is still on screen.
63. **Step cards are generated** from one table of fields per step (`gui/steps.py`), checked
    against the engine's `DEFAULTS` by a test: every field is a real setting, every offered
    choice is a value the engine accepts. A card adds a step to the recipe only when its
    settings differ from the defaults, so an untouched card can never change a name.
64. **The window's Cancel is SIGUSR1, not SIGINT.** In the executor any signal means "stop
    now" and never starts a rollback (§5.11): the batch would end `interrupted` and need
    Recovery. `exec` now maps SIGUSR1 to the executor's `cancel` callback: it stops at the next
    safe point and asks on the control channel (put everything back / stop here; no retry).
    The handler is installed before `started` is reported, and the window sends the signal
    only after that, so the default action of SIGUSR1 (terminate) cannot hit the child. SIGINT,
    SIGTERM and SIGHUP keep their meaning. Fault action `sigusr1` for tests.
65. **Window flow** (`gui/review.py`, `gui/runner.py`): the review dialog builds the plan from
    the preview it holds and checks `preview_id` and the item count (S13) before anything
    runs; the plan is written to `pending/` and `exec` runs in its own session
    (`start_new_session`), so killing the window does not stop the batch. If starting the
    child fails, the pending plan is removed. While a batch runs the window refuses to close,
    and the folder and rename controls are disabled. Afterwards the list is scanned again
    and the renamed entries stay selected under their new names (S4).
66. **Undo, redo and recovery from the window** run `batch-name-edit-cli undo|recover ...
    --yes --json` as a child in its own session, like a batch. What the window shows first
    (History, the undo pre-check, the interrupted-batch details) is read in the window
    process: it only reads journals and stats files. Redo is the undo of an undo. After an
    undo the selection follows the same entries by folder + inode + kind when exactly one
    matches (the undo report does not list names item by item). The interrupted-batch dialog
    appears at start, after each run, and instead of the review while one is unresolved;
    closing it means "decide later" (set aside), never "ignore". Limitation: in a window
    opened with `--items`, an undo leaves the list showing only the items still at their
    listed paths.
67. **"Why this name?"** is `api.explain`: `evaluate` takes an optional trace and records the
    target row's name after each step inside the same loop as the preview, so numbering,
    `<counter>` and the duplicate suffix are exactly what the preview shows (a unit test checks
    the last traced name equals the preview's for every row). It runs on a worker.
68. **F2** renames the cursor row through the normal path: the typed name becomes a one-item
    imported pair, the preview is validated as usual (errors refuse, warnings are ticked in
    the review dialog), and the plan runs in the CLI child. The selection is not used or
    changed.
69. **Imported names and clipboard lines** live in the session and are carried into the
    context of every rescan of the same folder; opening another folder clears them (with a
    notice). They apply to selected rows only; importing never selects anything ("Rows that
    have an imported name" is a separate, deliberate command). `<clip>` captures the
    clipboard the first time a step uses it; after that only "Capture the clipboard again"
    changes it.
70. **Single instance** (`gui/instance.py`): a user-only socket in `$XDG_RUNTIME_DIR` (used
    only if that folder is ours and private; otherwise every invocation opens its own window
    - the GUI creates no folders). The client is a plain AF_UNIX socket (a QLocalSocket in a
    Python thread never delivered its bytes). A stale socket is removed only if that fixed
    name is a socket owned by this user. The socket file is the one file the GUI creates,
    through Qt.
71. **Drops are copies**: the list accepts a drop only as `CopyAction`; a move-only drop is
    refused. Accepting "move" would let the file manager delete the originals.
72. **Settings** (`engine/settings.py`): saved atomically with `os.replace` from a fixed temp
    name. The structural checker allows `os.replace` in this module only (tested both ways).
    Damaged, foreign or symlinked files give the defaults. Settings hold layout and recent
    entries only; never a folder to reopen, a selection or a recipe.
73. **Themes**: state colours start from a light-theme and a dark-theme hue and are darkened or
    lightened until they reach 4.5:1 against both the Base and AlternateBase colours of the
    palette in use (tested on five palettes, the four states stay distinct). On a selected row
    the coloured bar is outlined in the selected-text colour, because a bare state colour can
    sit at 1:1 against the highlight. The status text and icon carry the state in any case.
74. **Accessibility**: a test walks the window and the dialogs and requires every control to
    have a name (its text, an accessible name or a buddy label) and keyboard focus.
    `docs/manual-test.md` lists what only a desktop session can show (Dolphin, real themes,
    Orca), with a log.
75. **All steps at once** (asked for by the user after M10): View > All steps at once shows every
    step card in a grid, as many 320 px columns as fit, in pipeline order; View > Steps one at a
    time is the list-and-page layout. The same card widgets move between the two (no copies,
    so no setting can differ between layouts); in the grid the cards are compact (tighter
    spacing, short tables) and each card's on/off switch is its bold heading ("● 3  Replace",
    accessible name "Use step 3  Replace, in use") instead of a group title plus a separate
    "Use this step" row. The choice is `steps_layout` in settings.json. Switching to the
    grid gives the steps pane 55% of the height if it had less.
