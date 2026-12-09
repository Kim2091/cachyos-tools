"""The GUI's state and rules in one place (PLAN §7.2, §7.4). The window only shows what this says.

Heavy work never runs on the GUI thread (M7: no block over 50 ms at 100 000 rows):
- the scan worker lists the folder and builds the selection index and the first listing;
- the listing worker filters and sorts;
- the preview worker evaluates and validates, and also classifies every row and counts.
The GUI thread only applies results. A preview is computed for one value of (scan, selection in
display order, recipe, context); ``gen`` counts changes to any of them and a preview is current
only while its generation is the newest (S11, S12). Results of overtaken requests are dropped.
"""
from __future__ import annotations

import dataclasses
import os
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from ..engine import api
from ..engine.model import Kind, Snapshot
from .listing import FILE_KINDS, Filter, sort_ids, visible_ids
from .selection import Change, SelectionSet, make_index
from .states import RANK, RowState, State, classify
from .workers import LatestWorker

DEBOUNCE_MS = 120
LENSES = ("all", "changes", "problems")
_NONE = RowState(State.NONE, "")
_PROBLEM_STATES = (State.WARNING, State.CONFLICT, State.INVALID)


@dataclass(frozen=True)
class ButtonState:
    enabled: bool
    text: str
    tooltip: str = ""


@dataclass(frozen=True)
class Notice:
    kind: str          # rescan | filter | replaced | folders_hidden | error | scan
    text: str
    action: str = ""   # label of the notice's button, "" for none


@dataclass
class Summary:
    """Everything the window needs from one preview, computed on the preview worker."""
    rows: dict = field(default_factory=dict)          # entry id -> PreviewRow
    states: dict = field(default_factory=dict)        # entry id -> RowState
    change: int = 0
    conflicts: int = 0
    warnings: int = 0
    problems: list = field(default_factory=list)      # (key, message, ids in display order)


def summarize(res: api.PreviewResult, pos: dict[int, int]) -> Summary:
    snap = res.snapshot
    E = snap.entries

    def label(i: int) -> str:
        k = pos.get(i)
        return f"{E[i].text} (not shown)" if k is None else f"row {k + 1} ({E[i].text})"
    s = Summary()
    groups: dict[str, tuple[str, list[int]]] = {}
    shared: dict[RowState, RowState] = {}       # one object per distinct state (100k rows: ~10 MB)
    for r in res.preview.rows:
        i = r.entry_id
        s.rows[i] = r
        st = classify(r, label)
        st = shared.setdefault(st, st)
        s.states[i] = st
        errs = False
        for d in r.diagnostics:
            if d.severity == "ERROR":
                errs = True
            if d.severity in ("ERROR", "ACK"):
                groups.setdefault(f"{d.severity}:{d.code}", (d.message, []))[1].append(i)
        s.change += r.changed and not errs
        s.conflicts += errs
        s.warnings += any(d.severity == "ACK" for d in r.diagnostics)
    far = 1 << 60
    for key, (msg, ids) in sorted(groups.items(), key=lambda kv: (not kv[0].startswith("ERROR"), kv[0])):
        s.problems.append((key, msg, sorted(set(ids), key=lambda i: pos.get(i, far))))
    for d in res.preview.diagnostics:
        s.conflicts += d.severity == "ERROR"
        s.problems.append((f"{d.severity}:{d.code}", d.message, []))
    return s


class _Scan:
    def __init__(self, snap, ctx, mode, fresh, index, visible):
        self.snap, self.ctx, self.mode, self.fresh, self.index, self.visible = snap, ctx, mode, fresh, index, visible


class Session(QObject):
    rows_changed = Signal()            # the shown rows (or their order) changed: reset the table
    selection_changed = Signal()       # mirror the view from the SelectionSet
    preview_changed = Signal()         # new preview or staleness change: repaint New name / Status / button
    notice = Signal(object)            # Notice
    notice_cleared = Signal(str)       # kind
    scan_state = Signal(bool, str)     # busy, text
    location_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "none"                         # none | folder | items
        self.root: bytes | None = None
        self.items: list[bytes] = []
        self.snapshot: Snapshot | None = None
        self.ctx: api.FrozenContext | None = None
        self.filter = Filter()
        self.sort_column, self.sort_desc = "name", False
        self.lens = "all"
        self.selection = SelectionSet()
        self.recipe = api.Recipe()
        self.visible: list[int] = []               # filtered and sorted
        self._visible_set: set[int] = set()
        self._after_names: dict | None = None
        # kept across rescans of the same folder (the context is rebuilt at each scan)
        self.pairs: dict[bytes, bytes] = {}        # imported pairs and names from the clipboard
        self.clipboard: str | None = None          # captured for <clip> (§4.5)
        self._vpos: dict[int, int] = {}            # entry id -> row number in visible (shown as the row number)
        self.shown: list[int] = []                 # visible, after the lens
        self._pos: dict[int, int] = {}             # entry id -> row in shown
        self.preview: api.PreviewResult | None = None
        self._sum = Summary()
        self._sel_counts: tuple[int, int] | None = None
        self.gen = 0                               # newest wanted preview
        self.preview_gen = -1                      # generation of self.preview
        self.scanning = False
        self.scan_error: str | None = None
        self._scan_gen = 0
        self._list_gen = 0
        self.listing_pending = False
        self._cancel = threading.Event()
        self._scanner = LatestWorker("bne-scan")
        self._scanner.finished.connect(self._scan_done)
        self._lister = LatestWorker("bne-list")
        self._lister.finished.connect(self._list_done)
        self._previewer = LatestWorker("bne-preview")
        self._previewer.finished.connect(self._preview_done)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self._start_preview)

    def shutdown(self) -> None:
        self._cancel.set()
        for w in (self._scanner, self._lister, self._previewer):
            w.stop()

    # --- listing -------------------------------------------------------------------------------
    def open_folder(self, path: bytes) -> None:
        self.mode, self.root, self.items = "folder", os.path.realpath(path), []
        self.location_changed.emit(os.fsdecode(self.root))
        self._scan(fresh=True)

    def open_items(self, paths: list[bytes]) -> None:
        """Launched with ``--items``: exactly those items, and they are selected (S4)."""
        self.mode, self.root, self.items = "items", None, list(paths)
        self.filter = self.filter.with_(hidden=True, files=True, folders=True, subfolders=False)
        self.location_changed.emit(f"{len(paths)} items")
        self._scan(fresh=True)

    def add_items(self, paths: list[bytes]) -> None:
        """Forwarded or dropped items added to the list. They are NOT selected (S4); the current
        selection stays. A folder listing becomes an item list of what it showed plus these."""
        if self.snapshot is None or self.mode == "none":
            self.open_items(paths)
            return
        if self.mode == "folder":
            snap = self.snapshot
            self.items = [snap.path_of(snap.entries[i]) for i in self.visible]
            self.mode, self.root = "items", None
            self.filter = self.filter.with_(hidden=True, files=True, folders=True, subfolders=False)
        have = set(self.items)
        self.items += [p for p in paths if p not in have]
        self.location_changed.emit(f"{len(self.items)} items")
        self._scan(fresh=False)

    def rescan(self) -> None:
        if self.mode != "none":
            self._scan(fresh=False)

    def after_run(self, new_names: dict, new_paths: dict[bytes, bytes]) -> None:
        """A batch ended: list again; the renamed entries stay selected under their new names (S4).
        For an items list, the listed paths follow the items (old path -> path now)."""
        if self.mode == "items" and new_paths:
            self.items = [new_paths.get(os.path.realpath(os.path.dirname(p)) + b"/" + os.path.basename(p), p)
                          for p in self.items]
        self._after_names = new_names
        self._scan(fresh=False)

    def after_moves(self) -> None:
        """An undo or recovery ran: list again, selected entries followed by identity."""
        self._after_names = "follow"
        self._scan(fresh=False)

    def cancel_scan(self) -> None:
        self._cancel.set()

    def _scan(self, fresh: bool) -> None:
        self._cancel.set()
        self._cancel = cancel = threading.Event()
        self._scan_gen += 1
        self.scanning = True
        self.scan_state.emit(True, "Listing...")
        mode, root, items, flt = self.mode, self.root, list(self.items), self.filter
        col, desc = self.sort_column, self.sort_desc

        def job():
            if mode == "folder":
                snap = api.scan_folder(root, api.ScanOptions(
                    recursive=flt.subfolders, max_depth=flt.depth if flt.subfolders else 0,
                    include_hidden=True, cancel=cancel.is_set))
            else:
                present = [p for p in items if os.path.lexists(p)]
                snap = api.scan_items(present)
            visible = sort_ids(snap, visible_ids(snap, flt), col if col not in ("new", "status") else "name", desc)
            return _Scan(snap, api.make_context(), mode, fresh, make_index(snap), (flt, col, desc, visible))
        self._scanner.submit(self._scan_gen, job)

    def _scan_done(self, gen: int, res, err) -> None:
        if gen != self._scan_gen:
            return
        self.scanning = False
        if err is not None:
            cancelled = "ScanCancelled" in err
            self.scan_error = None if cancelled else err.splitlines()[0]
            self.scan_state.emit(False, "Listing cancelled" if cancelled else self.scan_error)
            if not cancelled:
                self.notice.emit(Notice("error", self.scan_error))
            return
        self.scan_error = None
        if res.fresh and self.pairs:
            self.pairs = {}                             # a different list: pairs do not carry over
            self.notice.emit(Notice("pairs", "Imported names were cleared (another folder)"))
        self.snapshot = res.snap
        self.ctx = dataclasses.replace(res.ctx, pairs=dict(self.pairs), clipboard=self.clipboard)
        self._sum = Summary()
        self.preview, self.preview_gen = None, -1
        if res.fresh:
            self.selection.folder_changed(res.snap, res.index)            # S8, S19
        else:
            before = len(self.selection._keys)
            names, self._after_names = self._after_names, None
            if names == "follow":
                ch = self.selection.after_moves(res.snap, res.index)
            elif names is not None:
                ch = self.selection.after_run(res.snap, names, res.index)   # S4
            else:
                ch = self.selection.rescan(res.snap, res.index)             # S6
            if ch.dropped:
                self.notice.emit(Notice("rescan", f"Rescan: {ch.dropped} of {before} selected items are gone or "
                                                  "changed and were deselected"))
        self._sel_counts = None
        flt, col, desc, visible = res.visible
        if (flt, col, desc) == (self.filter, self.sort_column, self.sort_desc) and col not in ("new", "status"):
            self._apply_listing(visible, invalidate=False)
        else:
            self._relist()
        if res.fresh and res.mode == "items":
            self.selection.user_select(range(len(res.snap.entries)), self._visible_set, "menu")
            self._selection_did_change()
        for n in res.snap.notices:
            self.notice.emit(Notice("scan", n))
        self.scan_state.emit(False, f"{len(res.snap.entries):,} listed".replace(",", " "))
        self._invalidate()

    def unsupported_reason(self) -> str | None:
        if self.snapshot is None:
            return None
        for v in self.snapshot.volumes:
            if not v.allowlisted:
                return f"Renaming is not available here: {v.refusal or v.fstype + ' is not supported'}"
            if v.read_only:
                return "Renaming is not available here: the drive is mounted read-only"
        return None

    # --- filters, sort, lens -------------------------------------------------------------------
    def set_filter(self, flt: Filter) -> None:
        old = self.filter
        if flt.subfolders and not old.subfolders and flt.folders:
            flt = flt.with_(folders=False)                           # S17
            self.notice.emit(Notice("folders_hidden", "Folders are hidden while listing subfolders",
                                    "Show folders"))
        self.filter = flt
        if old.needs_rescan(flt):
            self.rescan()
            return
        self._relist()

    def set_sort(self, column: str, descending: bool) -> None:
        self.sort_column, self.sort_desc = column, descending
        self._relist()

    def set_lens(self, lens: str) -> None:
        assert lens in LENSES
        self.lens = lens
        self._apply_lens()
        self.rows_changed.emit()
        self.preview_changed.emit()

    def _relist(self, invalidate: bool = True) -> None:
        """Filter and sort on the listing worker; ``_list_done`` applies the result."""
        snap = self.snapshot
        if snap is None:
            return
        self._list_gen += 1
        self.listing_pending = True
        flt, col, desc, sm = self.filter, self.sort_column, self.sort_desc, self._sum
        def job():
            # the sort keys of the preview columns, built here and only when sorting by them
            nt = {i: r.new_text for i, r in sm.rows.items()} if col == "new" else None
            rk = {i: RANK[st.state] for i, st in sm.states.items()} if col == "status" else None
            visible = sort_ids(snap, visible_ids(snap, flt), col, desc, nt, rk)
            return visible, set(visible), {i: k for k, i in enumerate(visible)}, invalidate, snap
        self._lister.submit(self._list_gen, job)    # the set and positions too: 100k-item builds
        self.preview_changed.emit()

    def _list_done(self, gen: int, res, err) -> None:
        if gen != self._list_gen:
            return
        self.listing_pending = False
        if err is not None:
            self.notice.emit(Notice("error", "Listing failed: " + err.splitlines()[0]))
            return
        visible, vset, vpos, invalidate, snap = res
        if snap is not self.snapshot:
            return
        self._apply_listing(visible, invalidate, vset, vpos)

    def _apply_listing(self, visible: list[int], invalidate: bool, vset: set[int] | None = None,
                       vpos: dict[int, int] | None = None) -> None:
        same_rows = vset is not None and vset == self._visible_set      # a re-sort: nothing hidden
        # (vset comes from _list_done, which only accepts the current snapshot; a new snapshot always
        # passes through the scan path first, so the two sets name entries of the same snapshot)
        self.visible = visible
        self._visible_set = set(visible) if vset is None else vset
        self._vpos = {i: k for k, i in enumerate(visible)} if vpos is None else vpos
        ch = Change() if same_rows else self.selection.filter_changed(self._visible_set)  # S3, S7
        if ch.hidden:
            self.notice.emit(Notice("filter", f"{ch.hidden} selected items are hidden by the filter and were "
                                              "deselected", "Restore selection"))
            self._sel_counts = None
        self._apply_lens()
        self.rows_changed.emit()
        if ch.hidden:
            self.selection_changed.emit()
        if invalidate:
            self._invalidate()      # S5: the display order is the preview order: numbering follows it
        else:
            if self.preview_gen != self.gen and not self._debounce.isActive():
                self._debounce.start()          # a preview wanted while the listing was pending
            self.preview_changed.emit()

    def _apply_lens(self) -> None:
        st = self._sum.states
        if self.lens == "all":
            self.shown = self.visible
        elif self.lens == "changes":
            rows = self._sum.rows
            self.shown = [i for i in self.visible if i in rows and rows[i].changed]
        else:
            self.shown = [i for i in self.visible if i in st and st[i].state in _PROBLEM_STATES]
        self._pos = self._vpos if self.shown is self.visible else {i: k for k, i in enumerate(self.shown)}

    def row_number(self, shown_row: int) -> int:
        """The row number shown for a row: its place in the full list, also under a lens."""
        return self._vpos.get(self.shown[shown_row], shown_row) + 1

    # --- selection -----------------------------------------------------------------------------
    def _selection_did_change(self) -> None:
        self._sel_counts = None
        self.selection_changed.emit()

    def user_select(self, ids, gesture: str) -> Change:
        """A selection gesture in the list (click / key) or from the Select menu (menu)."""
        ch = self.selection.user_select(ids, self._visible_set, gesture)
        if ch.replaced:
            self.notice.emit(Notice("replaced", f"Selection of {ch.replaced} replaced", "Restore"))
        else:
            self.notice_cleared.emit("replaced")
        self._selection_did_change()
        if not ch.refused:
            self._invalidate()
        return ch

    def select_all(self) -> None:
        self.user_select(self.visible, "menu")

    def select_kind(self, folders: bool) -> None:
        E = self.snapshot.entries if self.snapshot else ()
        self.user_select([i for i in self.visible if (E[i].kind is Kind.DIR) == folders], "menu")

    def invert(self) -> None:
        cur = self.selection.ids()
        self.user_select([i for i in self.visible if i not in cur], "menu")

    def deselect_all(self) -> None:
        self.user_select([], "menu")

    def deselect(self, ids) -> None:
        drop = set(ids)
        self.user_select([i for i in self.selection.ids() if i not in drop], "menu")

    def restore_previous(self) -> None:
        self.selection.restore_previous(self._visible_set)
        self.notice_cleared.emit("replaced")
        self._selection_did_change()
        self._invalidate()

    def restore_hidden(self) -> None:
        if self.selection.restore_hidden(self._visible_set):
            self._selection_did_change()
            self._invalidate()
        self.notice_cleared.emit("filter")

    def set_pinned(self, on: bool) -> None:
        self.selection.pinned = on
        self.preview_changed.emit()

    # --- recipe and preview --------------------------------------------------------------------
    def set_recipe(self, recipe: api.Recipe) -> None:
        self.recipe = recipe
        self._invalidate()

    # --- pairs, clipboard, "why this name" ----------------------------------------------------
    def set_pairs(self, pairs: dict[bytes, bytes], add: bool = False) -> None:
        self.pairs = {**self.pairs, **pairs} if add else dict(pairs)
        if self.ctx is not None:
            self.ctx = dataclasses.replace(self.ctx, pairs=dict(self.pairs))
            self._invalidate()

    def set_clipboard(self, text: str | None) -> None:
        self.clipboard = text
        if self.ctx is not None:
            self.ctx = dataclasses.replace(self.ctx, clipboard=text)
            self._invalidate()

    def ids_with_pairs(self) -> list[int]:
        """Visible entries that have an imported name (the plan: "Select rows that have a pair")."""
        snap = self.snapshot
        if snap is None or not self.pairs:
            return []
        return [i for i in self.visible if snap.path_of(snap.entries[i]) in self.pairs]

    def selected_in_order(self) -> list[int]:
        return self.selection.ordered(self.visible)

    def explain_job(self, entry_id: int):
        """A job for a worker: the name after each step for one selected row, exactly as the
        current preview computed it. None when there is no current preview of that row."""
        if not self.preview_current() or self.preview is None or entry_id not in self.preview.preview.selection:
            return None
        res, recipe = self.preview, self.recipe
        return lambda: api.explain(res.snapshot, recipe, res.preview.selection, res.context, entry_id)

    def preview_current(self) -> bool:
        return self.preview_gen == self.gen and not self.listing_pending

    def _invalidate(self) -> None:
        self.gen += 1
        self._debounce.start()
        self.preview_changed.emit()

    def _start_preview(self) -> None:
        if self.listing_pending:
            return                      # _list_done invalidates again once the order is known
        gen, snap = self.gen, self.snapshot
        if snap is None:
            return
        order = self.selection.ordered(self.visible)
        if not order:                   # S2: nothing to preview; no worker needed
            self._previewer.drop_pending()
            empty = api.Preview("empty", snap.snapshot_id, (), (), validated=True)
            self._preview_done(gen, (api.PreviewResult(snap, empty, self.ctx), Summary()), None)
            return
        recipe, ctx, pos = self.recipe, self.ctx, self._vpos

        def job():
            res = api.preview_selection(snap, recipe, order, ctx)
            return res, summarize(res, pos)
        self._previewer.submit(gen, job)

    def _preview_done(self, gen: int, res, err) -> None:
        if gen != self.gen:
            return                      # overtaken: never shown (S12)
        if err is not None:
            self.notice.emit(Notice("error", "The preview failed: " + err.splitlines()[0]))
            return
        self.preview, self._sum = res
        self.preview_gen = gen
        if self.sort_column in ("new", "status"):
            self._relist(invalidate=False)       # the order depends on this preview: no new preview
        elif self.lens != "all":
            self._apply_lens()
            self.rows_changed.emit()
        self.preview_changed.emit()

    def is_idle(self) -> bool:
        return (not self.scanning and not self.listing_pending and not self._debounce.isActive()
                and self.preview_gen == self.gen)

    # --- what each row shows ---------------------------------------------------------------------
    def row_of(self, entry_id: int):
        """The preview row of a selected entry (None if unselected or not previewed yet)."""
        return self._sum.rows.get(entry_id) if self.selection.contains(entry_id) else None

    def state_of(self, entry_id: int) -> RowState:
        if not self.selection.contains(entry_id):
            return _NONE
        st = self._sum.states.get(entry_id)
        return st if st is not None else _NONE

    # --- counts, button, summary (S2, S12, S14, S15) ---------------------------------------------
    def counts(self) -> dict:
        if self._sel_counts is None:
            E = self.snapshot.entries if self.snapshot else ()
            sel = self.selection.ids()
            files = sum(1 for i in sel if E[i].kind in FILE_KINDS)
            self._sel_counts = (len(sel), files)
        n, files = self._sel_counts
        out = {"selected": n, "files": files, "folders": n - files, "change": 0, "conflicts": 0, "warnings": 0}
        if self.preview_current() and self.preview is not None:
            out.update(change=self._sum.change, conflicts=self._sum.conflicts, warnings=self._sum.warnings)
        return out

    def summary_text(self) -> str:
        c = self.counts()
        if not c["selected"]:
            return "Nothing selected"
        s = f"{c['selected']} selected ({_n(c['files'], 'file')}, {_n(c['folders'], 'folder')})"
        if not self.preview_current():
            return s + " · updating preview..."
        return s + f" · {c['change']} will change · {_n(c['conflicts'], 'conflict')}"

    def button_state(self) -> ButtonState:
        c = self.counts()
        if self.scanning:
            return ButtonState(False, "Listing...")
        if not c["selected"]:
            return ButtonState(False, "Select the items to rename")
        reason = self.unsupported_reason()
        if reason:
            return ButtonState(False, "Renaming is not available here", reason)
        if self.lens != "all":
            return ButtonState(False, "Showing a partial view",
                               "showing a partial view - return to the full list to rename")
        if not self.preview_current():
            return ButtonState(False, "Updating preview...")
        if c["conflicts"]:
            return ButtonState(False, f"Review and rename {c['change']} of {c['selected']} selected...",
                               f"{_n(c['conflicts'], 'problem')} must be fixed first (see the Problems tab)")
        if not c["change"]:
            return ButtonState(False, "Nothing would change", "no selected name changes with these steps")
        return ButtonState(True, f"Review and rename {c['change']} of {c['selected']} selected...")

    def problems(self) -> list[tuple[str, str, list[int]]]:
        """(code, message, entry ids in display order) per kind of problem (§7.4 Problems tab)."""
        return self._sum.problems if self.preview_current() else []

    def frozen_time(self) -> str:
        return time.strftime("%H:%M", time.localtime(self.ctx.now_ns / 1e9)) if self.ctx else ""


def _n(k: int, word: str) -> str:
    return f"{k} {word}" + ("" if k == 1 else "s")
