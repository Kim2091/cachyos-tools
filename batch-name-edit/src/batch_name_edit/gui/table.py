"""The list: a lazy table model over the session, a view that keeps the selection safe, and a
delegate that draws states and diffs (PLAN §7.1-§7.3)."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QAbstractTableModel, QItemSelection, QItemSelectionModel, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPalette
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView

from ..engine.model import Kind
from .session import Session
from .states import ICON, State, diff, display_name

COLUMNS = [("name", "Name"), ("new", "New name"), ("status", "Status"), ("folder", "Folder"),
           ("size", "Size"), ("modified", "Modified")]
COL = {k: n for n, (k, _) in enumerate(COLUMNS)}

StateRole = Qt.UserRole + 1          # State of the row
DiffRole = Qt.UserRole + 2           # removed (Name) or added (New name) character spans
EntryRole = Qt.UserRole + 3          # entry id

FSI, PDI = "⁨", "⁩"        # isolate each cell's text (bidi, §7.3)


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class ListModel(QAbstractTableModel):
    def __init__(self, session: Session):
        super().__init__()
        self.s = session
        session.rows_changed.connect(self._reset)
        session.preview_changed.connect(self._repaint_preview)
        self._icons: dict[str, QIcon] = {}

    def _reset(self) -> None:
        self.beginResetModel()
        self.endResetModel()

    def _repaint_preview(self) -> None:
        if self.rowCount():
            self.dataChanged.emit(self.index(0, COL["new"]), self.index(self.rowCount() - 1, COL["status"]))

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.s.shown)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section][1]
        if orientation == Qt.Vertical and role == Qt.DisplayRole:
            return str(self.s.row_number(section)) if section < len(self.s.shown) else None
        return None

    def entry_id(self, row: int) -> int:
        return self.s.shown[row]

    def _icon(self, name: str | None):
        if not name:
            return None
        if name not in self._icons:
            self._icons[name] = QIcon.fromTheme(name)
        return self._icons[name]

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        i = self.s.shown[index.row()]
        e = self.s.snapshot.entries[i]
        col = COLUMNS[index.column()][0]
        if role == EntryRole:
            return i
        if role == StateRole:
            return self.s.state_of(i).state
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            if col == "name":
                t = display_name(e.text)
                if e.kind is Kind.SYMLINK and e.link_target is not None and role == Qt.ToolTipRole:
                    return f"{t} -> {display_name(os.fsdecode(e.link_target))}"
                return t + ("/" if e.kind is Kind.DIR else "")
            if col == "new":
                r = self.s.row_of(i)
                return "" if r is None else display_name(r.new_text)       # unselected rows: empty (§7.1)
            if col == "status":
                st = self.s.state_of(i)
                if not self.s.preview_current() and self.s.selection.contains(i):
                    return "updating..."
                return st.text
            if col == "folder":
                return display_name(os.fsdecode(e.rel_dir))
            if col == "size":
                return "" if e.kind is Kind.DIR else human_size(e.size)
            if col == "modified":
                return time.strftime("%Y-%m-%d %H:%M", time.localtime(e.mtime_ns / 1e9))
        if role == Qt.DecorationRole:
            if col == "status":
                return self._icon(ICON[self.s.state_of(i).state])
            if col == "name":
                return self._icon("folder" if e.kind is Kind.DIR else
                                  "emblem-symbolic-link" if e.kind is Kind.SYMLINK else "text-x-generic")
        if role == DiffRole and col in ("name", "new"):
            r = self.s.row_of(i)
            if r is None or not r.changed:
                return None
            removed, added = diff(e.text, r.new_text)
            return removed if col == "name" else added
        if role == Qt.TextAlignmentRole and col == "size":
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None


# colour roles per state; real colours come from the palette (light and dark, §7.3)
_HUES = {State.CHANGE: ("#3fb950", "#1a7f37"), State.ADJUSTED: ("#58a6ff", "#0969da"),
         State.WARNING: ("#d29922", "#9a6700"), State.CONFLICT: ("#f85149", "#cf222e"),
         State.INVALID: ("#f85149", "#cf222e")}


def _lum(c: QColor) -> float:
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c.red()) + 0.7152 * f(c.green()) + 0.0722 * f(c.blue())


def contrast(a: QColor, b: QColor) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable(c: QColor, *backgrounds: QColor, ratio: float = 4.5) -> QColor:
    """``c`` made darker (light theme) or lighter (dark theme) until it reaches ``ratio`` against
    every background (WCAG AA for text). The hue stays, so states stay told apart."""
    dark_bg = sum(_lum(b) for b in backgrounds) / len(backgrounds) < 0.18
    c = QColor(c)
    for _ in range(40):
        if all(contrast(c, b) >= ratio for b in backgrounds):
            break
        c = c.lighter(108) if dark_bg else c.darker(108)
    return c


_cache: dict = {}


def state_color(pal: QPalette, state: State) -> QColor | None:
    if state not in _HUES:
        return None
    base, alt = pal.color(QPalette.Base), pal.color(QPalette.AlternateBase)
    key = (state, base.rgb(), alt.rgb())
    if key not in _cache:
        dark = _lum(base) < 0.18
        _cache[key] = readable(QColor(_HUES[state][0 if dark else 1]), base, alt)
    return _cache[key]


class StateDelegate(QStyledItemDelegate):
    """Draws the state colour as text colour plus a marker bar, also on selected rows, and the
    character diff as underlined spans. The icon and the status text carry the state as well."""

    def paint(self, painter, option, index):
        state = index.data(StateRole)
        col = COLUMNS[index.column()][0]
        spans = index.data(DiffRole)
        if col in ("name", "new", "status") and (state not in (None, State.NONE) or spans):
            self.initStyleOption(option, index)
            text = option.text
            option.text = ""
            style = option.widget.style() if option.widget else None
            style.drawControl(QStyle.CE_ItemViewItem, option, painter, option.widget)
            rect = style.subElementRect(QStyle.SE_ItemViewItemText, option, option.widget)
            pal = option.palette
            selected = bool(option.state & QStyle.State_Selected)
            base = pal.color(QPalette.HighlightedText if selected else QPalette.Text)
            colour = state_color(pal, state) if col in ("new", "status") else None
            painter.save()
            if col == "name" and selected and index.column() == 0:
                painter.fillRect(QRect(option.rect.left(), option.rect.top(), 3, option.rect.height()),
                                 pal.color(QPalette.HighlightedText))       # selection marker bar
            if colour is not None and selected:
                # the state stays visible over the highlight: a coloured bar outlined in the
                # selected-text colour (the bare colour can match the highlight), next to the
                # status text and icon, which carry the state in words
                bar = QRect(rect.left(), rect.bottom() - 3, rect.width(), 4)
                painter.fillRect(bar, pal.color(QPalette.HighlightedText))
                painter.fillRect(bar.adjusted(1, 1, -1, -1), colour)
            fm = option.fontMetrics
            # the Name column leaves room for the selection marker bar (always, so text never jumps)
            x = rect.left() + (5 if index.column() == 0 else 2)
            y = rect.top() + (rect.height() + fm.ascent() - fm.descent()) // 2
            pen = colour if (colour is not None and not selected) else base
            if state is State.UNCHANGED and col == "new":
                pen = pal.color(QPalette.Disabled, QPalette.Text) if not selected else base
            marked = set()
            for a, b in spans or ():
                marked.update(range(a, b))
            painter.setClipRect(rect)
            font = option.font
            # draw runs (not single characters): shaping, combining marks and bidi stay intact
            k, n = 0, len(text)
            while k < n and x <= rect.right():
                m = k in marked
                e = k + 1
                while e < n and (e in marked) == m:
                    e += 1
                f = font
                if m:
                    f = type(font)(font)
                    f.setUnderline(True)
                    f.setBold(True)
                painter.setFont(f)
                painter.setPen(pen)
                run = text[k:e]
                painter.drawText(x, y, run)
                x += painter.fontMetrics().horizontalAdvance(run)
                k = e
            painter.restore()
            return
        super().paint(painter, option, index)


def dropped_paths(mime) -> list[bytes]:
    """Local files and folders in a drop; anything else (web links, text) is ignored."""
    out = []
    for u in mime.urls() if mime.hasUrls() else []:
        if u.isLocalFile():
            p = u.toLocalFile()
            if p and os.path.isabs(p):
                out.append(os.fsencode(p.rstrip("/") or "/"))
    return out


class ListView(QTableView):
    """Mirrors the session's SelectionSet; user gestures go to the session, which decides (S1, S9c, S10).

    Drops of files add them to the list (PLAN §7.7); a drop never touches the disk. It is
    accepted only as a copy: a "move" drop would tell the file manager to delete its originals."""
    paths_dropped = Signal(list)

    def __init__(self, session: Session, model: ListModel):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragEnabled(False)
        self.setDragDropMode(QAbstractItemView.DropOnly)
        self.setDefaultDropAction(Qt.CopyAction)
        self.s = session
        self.setModel(model)
        self.setItemDelegate(StateDelegate(self))
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSortingEnabled(False)          # the session sorts; the header only asks it to
        self.setWordWrap(False)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        # The headers must not see the list's selection: painting a header asks whether its whole
        # column is selected, which checks every row through the model (Python) - 0.5 s per paint
        # at 100 000 selected rows. Each header gets an empty selection model of its own.
        for hdr in (self.verticalHeader(), self.horizontalHeader()):
            hdr.setHighlightSections(False)
            hdr.setSelectionModel(QItemSelectionModel(model, hdr))
        self.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 6)
        self.verticalHeader().setSectionResizeMode(QHeaderView.Fixed)
        h = self.horizontalHeader()
        h.setSectionsClickable(True)
        h.setSortIndicatorShown(True)
        h.setSortIndicator(0, Qt.AscendingOrder)
        h.sectionClicked.connect(self._header_clicked)
        h.setStretchLastSection(False)
        h.resizeSection(COL["name"], 280)
        h.resizeSection(COL["new"], 280)
        h.resizeSection(COL["status"], 220)
        self._mirroring = False
        self._gesture = "click"
        model.modelReset.connect(self.mirror)
        session.selection_changed.connect(self.mirror)
        self.selectionModel().selectionChanged.connect(self._view_selection_changed)
        self._update_folder_column()

    def _update_folder_column(self) -> None:
        self.setColumnHidden(COL["folder"], not self.s.filter.subfolders)

    def _header_clicked(self, section: int) -> None:
        col = COLUMNS[section][0]
        desc = self.s.sort_column == col and not self.s.sort_desc
        self.horizontalHeader().setSortIndicator(section, Qt.DescendingOrder if desc else Qt.AscendingOrder)
        self.s.set_sort(col, desc)

    # S9c: clicking empty list space does not clear the selection
    def mousePressEvent(self, ev):
        self._gesture = "click"
        if not self.indexAt(ev.position().toPoint()).isValid():
            ev.accept()
            return
        super().mousePressEvent(ev)

    def keyPressEvent(self, ev):
        if ev.matches(QKeySequence.SelectAll):     # S16: all visible rows, even under a lens
            self.s.select_all()
            ev.accept()
            return
        self._gesture = "key"
        super().keyPressEvent(ev)
        self._gesture = "click"

    def selectionCommand(self, index, event=None):
        # S10: while pinned, clicks and keys move only the cursor
        if self.s.selection.pinned:
            return QItemSelectionModel.NoUpdate
        return super().selectionCommand(index, event)

    def _view_selection_changed(self, *_):
        if self._mirroring:
            return
        rows = {ix.row() for ix in self.selectionModel().selectedRows()}
        shown = self.s.shown
        ids = [shown[r] for r in rows if r < len(shown)]
        # a lens hides rows without deselecting them (S15): keep selected entries the lens hides
        if self.s.lens != "all":
            in_view = set(shown)
            ids += [i for i in self.s.selection.ids() if i not in in_view]
        self.s.user_select(ids, self._gesture)

    # --- drops: copy only, never move ------------------------------------------------------------
    def _accept_copy(self, ev) -> bool:
        if not dropped_paths(ev.mimeData()) or not (ev.possibleActions() & Qt.CopyAction):
            ev.ignore()
            return False
        ev.setDropAction(Qt.CopyAction)
        ev.accept()
        return True

    def dragEnterEvent(self, ev):
        self._accept_copy(ev)

    def dragMoveEvent(self, ev):
        self._accept_copy(ev)

    def dropEvent(self, ev):
        if self._accept_copy(ev):
            self.paths_dropped.emit(dropped_paths(ev.mimeData()))

    def mirror(self) -> None:
        """Make the view's selection exactly the SelectionSet (as row ranges: fast at 100k)."""
        self._update_folder_column()
        sel = self.s.selection.ids()
        rows = [k for k, i in enumerate(self.s.shown) if i in sel]
        qs = QItemSelection()
        m = self.model()
        last = m.columnCount() - 1
        start = prev = None
        for r in rows:
            if start is None:
                start = prev = r
            elif r == prev + 1:
                prev = r
            else:
                qs.select(m.index(start, 0), m.index(prev, last))
                start = prev = r
        if start is not None:
            qs.select(m.index(start, 0), m.index(prev, last))
        self._mirroring = True
        try:
            self.selectionModel().select(qs, QItemSelectionModel.ClearAndSelect)
        finally:
            self._mirroring = False
        self.viewport().update()
