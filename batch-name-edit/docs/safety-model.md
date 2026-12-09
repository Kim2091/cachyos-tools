# Safety model

What Batch Name Edit promises about your files, and how it keeps those promises. For the full
list of risks and the automated tests behind each one, see [safety.md](safety.md).

## The promises

1. **Only names change.** The program never writes, copies, deletes or truncates your files or
   folders. The only change it makes to them is a rename inside the folder they are in.
2. **Nothing is overwritten.** Every rename asks the kernel to refuse if the new name is taken
   (`renameat2` with `RENAME_NOREPLACE`). If something took the name in the meantime, the
   rename fails and nothing is replaced.
3. **Only what you selected.** Opening a folder selects nothing, and the command line never
   defaults to "everything here". Items that are listed but not selected are never renamed.
4. **Nothing happens without a review.** You see every old and new name before the batch runs.
   Errors block the batch; warnings need your agreement one by one.
5. **Every batch can be undone**, as long as its items are still where it left them.
6. **An interrupted batch can always be explained**, and finished or put back, from its journal.
7. **A stranger is never touched.** An item is renamed only when it is positively identified as
   the item that was previewed. Anything else is left where it is and reported.

## How

### Before the batch

- **Supported filesystems only.** The program renames only on filesystems that were measured to
  refuse a rename onto an existing name, and to report file identity in a usable way. Others
  are refused with the reason. See [fs-support.md](fs-support.md).
- **Checks on the new names.** Two items ending with the same name (also when the folder ignores
  case, or when two spellings of a character are the same), names the filesystem cannot store,
  names that are too long, empty names, and names that clash with items that stay are all
  errors.
- **Protected places.** System folders, the top of `/home` and mount folders, hidden folders in
  your home folder and what is inside them, `.git` folders, and the program's own folders are
  refused. Hidden settings files in your home folder need your agreement.
- **The plan.** Renames are ordered so that no rename ever needs a name still in use. Swaps and
  cycles go through one temporary name at a time. Folders are renamed after their contents.
- **A last look.** Just before the first rename, every item is checked on disk again: same
  file, same name, same place, and every target name free. If anything changed, nothing is
  renamed.

### During the batch

- **Journal first.** The whole plan is written to a journal and synced to disk before the
  first rename. Each rename is recorded before it happens and confirmed after.
- **Checked renames.** Before each rename, the item at the old name must be the expected one;
  after it, the item at the new name must be the one that was moved. If a different file
  turns up at either name, it is left in place and reported.
- **Run in its own process.** The renaming runs in a separate process from the window, so a
  crash of the window does not stop it half-way. The window shows its progress.
- **Failures.** If a rename fails, the batch stops and asks: put everything back (the default),
  or leave it as it is. **Cancel** works the same way.

### After the batch

- **Undo** runs the same checks: every item must still be where the batch left it. If some
  have changed, undo names them and refuses, or, if you ask, undoes only the ones that match.
  Half of a swap is never undone.
- **Recovery** reads the journal and the disk together after a crash or power cut. See
  [recovery.md](recovery.md).
- **Interrupted batches come first.** While one is unresolved, no new batch or undo starts.

## Limits

- **Power cuts on FAT and exFAT drives.** These filesystems do not keep a journal of their own,
  and they identify files only by name, size and date. The program syncs more often on them,
  but a power cut can still leave the drive itself damaged. Check it with `fsck` before
  recovering a batch on it.
- **Network and FUSE filesystems** (NFS, SMB, sshfs, MTP and others) are not supported.
- **Another program renaming the same files at the same moment** is detected and reported, and
  nothing of theirs is overwritten, but the program cannot stop it from happening.
- **Hard links.** Some filesystems store a name slightly differently from the one asked for
  (FAT drops a trailing dot). The program then finds the item by its identity, except for a
  file with several names (hard links): there it does not guess, and reports the rename for you
  to look at.
- **tmpfs** has no lasting identity: undo and recovery do not survive unmounting it (its
  contents are gone anyway).
