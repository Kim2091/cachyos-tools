# Journal format (version 1)

One journal per batch, written before anything is renamed. It is how an interrupted batch is
finished or undone, and how History knows what to undo.

## Where

`$XDG_STATE_HOME/batch-name-edit/journal/<batch_id>.jsonl` (default `~/.local/state/...`).
The directory is mode 0700 and the file 0600. The file is created with
`O_CREAT | O_EXCL | O_APPEND | O_NOFOLLOW`, so one batch id can never run twice. The executor
holds an exclusive `flock` on it for as long as the batch runs. A journal whose lock can be
taken and that has no final `state` belongs to a process that died.

## Lines

Each line is a JSON object with sorted keys. The last key is `crc`: the CRC-32 (zlib) of the
UTF-8 text of the same object **without** `crc`, serialised with sorted keys and the separators
`,` and `:`. A reader recomputes it and treats a mismatch as damage.

Names and paths that are valid UTF-8 are stored as JSON strings. Anything else is stored as
base64 under the same key with `_b64` appended (`old_b64`, `path_b64`, ...). Exactly one of
the two is present.

### Plan section (written in one go, then the file and its directory are fsynced)

| `t` | Fields |
|---|---|
| `header` | `format` (1), `app_version`, `batch_id`, `kind` (`rename`, `rollback`, `undo`, `finish`), `parent_batch` (the batch this one reverses or finishes, or null), `preview_id`, `created_utc` (seconds), `host`, `uid`, `plan_hash`, `uses_dir_count` |
| `volume` | `v` (mount id at plan time), `fstype`, `uuid` (filesystem UUID or volume serial, or null), `fsid`, `identity` (`STRONG` or `WEAK`), `journaled_fs`, `name_rules`, `mountpoint` |
| `dir` | `d`, `v`, `path`, `dev`, `ino`, `case_rule`, `key_rule`, `name_rules`, `entry_count` |
| `item` | `i`, `d`, `old`, `new`, `kind` (`file`, `dir`, `symlink`), `dev`, `ino`, `size`, `mtime_ns`, `nlink`, `link_target`; optional `old_peers_b64` / `new_peers_b64` (below) |
| `step` | `s`, `i`, `d`, `from`, `to`, `kind` (`direct`, `to_temp`, `from_temp`), `strict` |
| `plan_end` | counts of `volumes`, `dirs`, `items`, `steps`; `sha256`: hex SHA-256 of every byte of the lines above it, newlines included |

A journal without a valid `plan_end` never had a step run: it is `abandoned`.

**Every journal is self-contained.** An item's `old` is where it was when *this* run started,
and the op log says what happened after that. A forward batch's `old` names are the scanned
names; a rollback's are where each item was when the rollback began; an undo / recovery run
lists every item it found (items that stay put have `old` = `new` and no step), which settles
any op whose outcome an earlier journal left open.

**Peers.** `old_peers_b64` lists names that shared the item's collision key with its `old`
name when it was planned (they coexisted, e.g. the NFC and NFD spellings of one name on a
filesystem that keeps both). `new_peers_b64` lists names allowed to share a key with `new`;
it is set only when `new` is an earlier `old` (rollback, undo). Pre-flight and the undo check
do not treat those names as "in the way"; any other holder of the key still is.

### Operation log (appended while running)

| `t` | Fields | Meaning |
|---|---|---|
| `op` | `n`, `s`, `rev` | about to perform step `s`, forwards (`rev` false) or reversed while undoing an unfinished swap (`rev` true). `n` counts 1, 2, 3... |
| `ok` | `n` | op `n` was performed and verified |
| `fail` | `n`, `errno`, `text` | op `n` failed; the rename did not happen, or happened and failed verification (then a `note` follows) |
| `note` | `what`, ... | an extra durable fact, e.g. `what: "unrecognised"` with `n` and `name`: after op `n`, `name` holds something that is not the batch item |
| `state` | `state`, `counts` | final state: `complete`, `rolled_back`, `stopped`, `interrupted`, `rollback_incomplete`, `abandoned`, `set_aside`, `superseded` |

**Durability.** A *strict* step (WEAK filesystem, part of a swap/cycle, or a hard-linked item)
has its `op` record fdatasync'ed before the rename and its directory fsynced before `ok`.
A *fast* step's records are written (not buffered) before and after the rename and synced every
256 ops or every second. Space for the log is reserved after `plan_end` with
`fallocate(FALLOC_FL_KEEP_SIZE)`. If any `op` record cannot be written or synced, that step's
rename is not attempted.

**Families.** A batch and every journal whose `parent_batch` chain leads to it (its rollback,
recovery runs, undos) form a family. Recovery folds their logs in creation order to get each
item's expected name. A finished batch's undo has the batch as parent; undoing an undo is redo.

**A rollback** is a separate journal (`kind: rollback`, `parent_batch` = the failed batch). Its
steps are the completed steps of the failed batch, each reversed, in reverse order. The failed
batch's journal then ends with `state: rolled_back` or `rollback_incomplete`.

**Damage.** A CRC failure on the last line is a torn write and is ignored. Anywhere else it is
corruption: in the plan section the tool cannot recover the batch by itself; in the operation
log, recovery ignores the log and relies on inspection where that is unambiguous (items with
a strong, unshared identity), otherwise the batch is *inconsistent*. Intact `state` records
after the damaged line still count (recovery appends `set_aside` or `abandoned` to such files).

**Marking.** When recovery resolves a family it appends a `state` record to the root journal
(`rolled_back`, `complete`, `abandoned` or `set_aside`) and `superseded` to members that had
none. A root whose last state is missing, `interrupted` (stopped by a signal), `rollback_incomplete`
or `set_aside` is unresolved; all but `set_aside` block new batches. The last state counts.

## Example (names shortened)

```
{"app_version":"0.1.0","batch_id":"3f2a...","created_utc":1765236000.1,"format":1,"header":...,"kind":"rename",...,"crc":123}
{"d":0,"dev":38,"entry_count":4,"ino":256,"key_rule":"SENSITIVE","path":"/home/me/Pictures/trip","t":"dir",...,"crc":456}
{"d":0,"i":0,"kind":"file","new":"b.jpg","old":"a.jpg","t":"item",...,"crc":789}
{"d":0,"from":"a.jpg","i":0,"kind":"to_temp","s":1,"strict":true,"t":"step","to":"batch-name-edit-tmp-3f2a1b2c-1","crc":...}
{"dirs":1,"items":2,"sha256":"9c1e...","steps":3,"t":"plan_end","volumes":1,"crc":...}
{"n":1,"rev":false,"s":1,"t":"op","crc":...}
{"n":1,"t":"ok","crc":...}
...
{"counts":{"RENAMED":2},"state":"complete","t":"state","crc":...}
```
