"""The step cards (PLAN §7.1, M8): one settings page per pipeline step, in pipeline order.

The pages are generated from ``CARDS``, a table of fields per step kind; the engine's own
``DEFAULTS`` give the starting values and its parameter checks decide what is valid. A step is
part of the recipe only when its settings differ from the defaults (or, for the duplicate
suffix, when it is switched on), so an untouched card can never change a name.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QScrollArea, QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..engine.model import Recipe, Step
from ..engine.pipeline import DupSuffix
from ..engine.transforms import DUPSUFFIX_KIND, KINDS, Env, ParamError
from ..engine.transforms.date import PRESETS as DATE_PRESETS

TAGS_TIP = "Tags such as <name>, <counter>, <folder>, <mtime:%Y> are allowed; a literal < is written <<"


@dataclass(frozen=True)
class F:
    """One field of a card. ``when``: shown only while another field has one of these values."""
    key: str
    label: str
    type: str                       # text | int | float | bool | choice | table | words
    choices: tuple = ()             # choice: ((value, label), ...); table: ((column key, header), ...)
    lo: float = -999
    hi: float = 999
    tip: str = ""
    when: dict = field(default_factory=dict)


ON = ("prefix", "suffix")
CARDS: list[tuple[str, str, list[F]]] = [
    ("regex", "Regex", [
        F("pattern", "Pattern", "text", tip="A regular expression; in Simple mode %1-%9 match any text"),
        F("replacement", "Replace with", "text", tip="\\1 or $1 or ${name} for groups; \\U \\L \\E \\u \\l change case"),
        F("mode", "Mode", "choice", (("all", "Replace every match"), ("first", "Replace the first match"),
                                      ("whole", "Whole name, when it matches"), ("simple", "Simple (%1 wildcards)"))),
        F("ignore_case", "Ignore case", "bool"),
        F("include_ext", "Include the extension", "bool"),
    ]),
    ("name", "Name", [
        F("mode", "Name", "choice", (("keep", "Keep"), ("remove", "Remove (empty)"), ("fixed", "Fixed text"),
                                      ("reverse", "Reverse"), ("pad", "Pad the first number"),
                                      ("redate", "Reformat a date"))),
        F("text", "Text", "text", tip=TAGS_TIP, when={"mode": ("fixed",)}),
        F("width", "Width", "int", lo=0, hi=64, when={"mode": ("pad",)}),
        F("pad_char", "Pad with", "text", when={"mode": ("pad",)}),
        F("from_format", "Read as", "text", tip="strftime format; empty: only YYYY-MM-DD and YYYYMMDD are recognised",
          when={"mode": ("redate",)}),
        F("to_format", "Write as", "text", tip="strftime format, e.g. %d.%m.%Y", when={"mode": ("redate",)}),
    ]),
    ("replace", "Replace", [
        F("rows", "Replace", "table", (("find", "Find"), ("with", "With")), tip=TAGS_TIP),
        F("match_case", "Match case", "bool"),
        F("occurrence", "Occurrence", "choice", (("all", "All"), ("first", "First"), ("last", "Last"),
                                                  ("nth", "Number…"))),
        F("n", "Number", "int", lo=1, hi=999, when={"occurrence": ("nth",)}),
        F("anchor", "Where", "choice", (("anywhere", "Anywhere"), ("start", "At the start"), ("end", "At the end"),
                                         ("whole", "Whole name"))),
        F("wildcards", "Wildcards * and ?", "bool"),
    ]),
    ("translate", "Characters", [
        F("table", "Translate", "table", (("from", "Character (or U+XXXX)"), ("to", "Becomes"))),
    ]),
    ("case", "Case", [
        F("mode", "Case", "choice", (("same", "Keep"), ("lower", "lower case"), ("upper", "UPPER CASE"),
                                      ("title", "Title Case"), ("sentence", "Sentence case"),
                                      ("smart", "Smart title (small words lower)"))),
        F("exceptions", "Always written as", "words", tip="Spellings kept exactly, e.g. iPhone NASA McDonald"),
        F("small_words", "Small words", "words", when={"mode": ("smart",)}),
        F("roman", "Roman numerals in capitals", "bool"),
    ]),
    ("remove", "Remove", [
        F("first_n", "First characters", "int", lo=0, hi=999),
        F("last_n", "Last characters", "int", lo=0, hi=999),
        F("range_from", "From character", "int", tip="Remove a range: from-to, 1-based; negative counts from the end"),
        F("range_to", "To character", "int"),
        F("chars", "Characters", "text", tip="Each listed character; ranges like a-z allowed"),
        F("words", "Words", "text", tip="Whole words, separated by spaces, any case"),
        F("crop", "Crop", "choice", (("none", "No"), ("before", "Before a text"), ("after", "After a text"),
                                      ("between", "Between two texts"))),
        F("crop_text", "Text", "text", when={"crop": ("before", "after", "between")}),
        F("crop_text2", "And", "text", when={"crop": ("between",)}),
        F("crop_last", "Use the last occurrence", "bool", when={"crop": ("before", "after")}),
        F("crop_remove_delim", "Remove that text too", "bool", when={"crop": ("before", "after")}),
        F("digits", "Digits", "bool"),
        F("letters", "Letters", "bool"),
        F("symbols", "Symbols and punctuation", "bool"),
        F("non_ascii", "Non-ASCII characters", "bool"),
        F("accents", "Accents", "bool"),
        F("leading_dots", "Leading dots", "bool"),
        F("collapse_spaces", "Repeated spaces", "bool"),
        F("trim", "Spaces at the ends", "bool"),
    ]),
    ("move", "Move", [
        F("source", "Take", "choice", (("first", "The first characters"), ("last", "The last characters"),
                                        ("range", "A range"))),
        F("n", "Count", "int", lo=0, hi=999, when={"source": ("first", "last")}),
        F("range_from", "From character", "int", when={"source": ("range",)}),
        F("range_to", "To character", "int", when={"source": ("range",)}),
        F("action", "And", "choice", (("move", "Move it"), ("copy", "Copy it"))),
        F("dest", "To", "choice", (("start", "The start"), ("end", "The end"), ("pos", "Position…"))),
        F("pos", "Position", "int", when={"dest": ("pos",)}),
        F("separator", "Separator", "text"),
    ]),
    ("add", "Add", [
        F("prefix", "Prefix", "text", tip=TAGS_TIP),
        F("insert", "Insert", "text", tip=TAGS_TIP),
        F("pos", "At position", "int", tip="Characters before the insertion; negative counts from the end"),
        F("suffix", "Suffix", "text", tip="Added before the extension. " + TAGS_TIP),
        F("word_space", "Space between words (fileName -> file Name)", "bool"),
    ]),
    ("date", "Date", [
        F("mode", "Add a date", "choice", (("none", "No"), ("prefix", "Before the name"), ("suffix", "After the name"))),
        F("source", "Date", "choice", (("modified", "Modified"), ("accessed", "Accessed"), ("created", "Created"),
                                        ("now", "Now (frozen)")), when={"mode": ON}),
        F("format", "Format", "choice", tuple((k, v.replace("%", "")) for k, v in DATE_PRESETS.items())
          + (("custom", "Custom…"),), when={"mode": ON}),
        F("custom_format", "Custom format", "text", tip="strftime, e.g. %Y.%m.%d",
          when={"mode": ON, "format": ("custom",)}),
        F("separator", "Separator", "text", when={"mode": ON}),
        F("offset_hours", "Shift (hours)", "float", lo=-168, hi=168, when={"mode": ON}),
        F("zone", "Time zone", "choice", (("local", "Local"), ("utc", "UTC")), when={"mode": ON}),
    ]),
    ("folder", "Folder", [
        F("mode", "Add the folder name", "choice", (("none", "No"), ("prefix", "Before the name"),
                                                    ("suffix", "After the name"))),
        F("levels", "Levels", "int", lo=-64, hi=64, tip="N: the N nearest folders; -N: only the Nth folder up",
          when={"mode": ON}),
        F("separator", "Separator", "text", when={"mode": ON}),
    ]),
    ("numbering", "Number", [
        F("mode", "Add a number", "choice", (("none", "No"), ("prefix", "Before the name"),
                                              ("suffix", "After the name"), ("both", "Before and after"),
                                              ("insert", "At position…"))),
        F("pos", "Position", "int", when={"mode": ("insert",)}),
        F("start", "Start at", "int", lo=-999_999_999, hi=999_999_999, when={"mode": ON + ("both", "insert")}),
        F("step", "Step", "int", lo=-999_999, hi=999_999, when={"mode": ON + ("both", "insert")}),
        F("pad", "Digits (pad with 0)", "int", lo=0, hi=64, when={"mode": ON + ("both", "insert")}),
        F("separator", "Separator", "text", when={"mode": ON + ("both", "insert")}),
        F("type", "Style", "choice", (("decimal", "1 2 3"), ("base", "Other base…"), ("letters", "a b … z aa"),
                                       ("roman", "Roman (I II III)")), when={"mode": ON + ("both", "insert")}),
        F("base", "Base", "int", lo=2, hi=36, when={"mode": ON + ("both", "insert"), "type": ("base",)}),
        F("case", "Letter case", "choice", (("auto", "Automatic"), ("lower", "lower"), ("upper", "UPPER")),
          when={"mode": ON + ("both", "insert"), "type": ("base", "letters", "roman")}),
        F("restart_per_folder", "Restart in each folder", "bool", when={"mode": ON + ("both", "insert")}),
        F("restart_on_prefix", "Restart when the first N characters change", "int", lo=0, hi=255,
          when={"mode": ON + ("both", "insert")}),
    ]),
    ("extension", "Extension", [
        F("mode", "Extension", "choice", (("same", "Keep"), ("lower", "lower case"), ("upper", "UPPER CASE"),
                                           ("title", "Title case"), ("fixed", "Replace with…"),
                                           ("add", "Add another…"), ("remove", "Remove"))),
        F("text", "Text", "text", when={"mode": ("fixed", "add")}),
    ]),
]
EXTRAS = [
    ("unicode", "Unicode form", [
        F("form", "Unicode form", "choice", (("keep", "Keep as is"), ("NFC", "Composed (NFC)"),
                                             ("NFD", "Decomposed (NFD)"))),
    ]),
    (DUPSUFFIX_KIND, "Number duplicates", [
        F("format", "Format", "text", tip="{name} and {n} once each, e.g. {name} ({n})"),
        F("number_all", "Number every member of a group", "bool"),
    ]),
]
OPTIONS = [("tar_extension", "Treat .tar.gz and similar as one extension", True),
           ("folder_extension", "Folder names have extensions", False)]


def recipe_from_text(text: str) -> Recipe:
    """Steps in the CLI's ``--step`` syntax, one per line (tests, scripts)."""
    from ..engine.api import parse_step
    return Recipe(tuple(parse_step(line.strip()) for line in text.splitlines() if line.strip()))


def defaults_of(kind: str) -> dict[str, Any]:
    return dict(DupSuffix.DEFAULTS if kind == DUPSUFFIX_KIND else KINDS[kind].DEFAULTS)


def check(kind: str, params: dict) -> str:
    """The engine's verdict on these settings: '' or the error text."""
    try:
        if kind == DUPSUFFIX_KIND:
            DupSuffix(params)
        else:
            KINDS[kind](params, Env(ctx=None, snapshot=None), kind)  # type: ignore[arg-type]
    except ParamError as e:
        return str(e)
    return ""


class _Table(QTableWidget):
    """Rows of texts; there is always one empty row at the end to type into."""
    edited = Signal()

    def __init__(self, columns):
        super().__init__(0, len(columns))
        self.keys = [k for k, _ in columns]
        self.setHorizontalHeaderLabels([h for _, h in columns])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 8)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setTabKeyNavigation(True)
        self.setMinimumHeight(110)
        self._loading = False
        self.itemChanged.connect(self._changed)
        self.set_value([])

    def value(self) -> list[dict]:
        out = []
        for r in range(self.rowCount()):
            vals = {k: (self.item(r, c).text() if self.item(r, c) else "") for c, k in enumerate(self.keys)}
            if any(vals.values()):
                out.append(vals)
        return out

    def set_value(self, rows: list) -> None:
        self._loading = True
        self.setRowCount(0)
        for row in list(rows) + [{}]:
            r = self.rowCount()
            self.insertRow(r)
            for c, k in enumerate(self.keys):
                self.setItem(r, c, QTableWidgetItem(str(row.get(k, "")) if isinstance(row, dict) else ""))
        self._loading = False

    def _changed(self, _item) -> None:
        if self._loading:
            return
        last = self.rowCount() - 1
        if any(self.item(last, c) and self.item(last, c).text() for c in range(len(self.keys))):
            self._loading = True
            self.insertRow(last + 1)
            for c in range(len(self.keys)):
                self.setItem(last + 1, c, QTableWidgetItem(""))
            self._loading = False
        self.edited.emit()


class Card(QWidget):
    """The settings of one step. ``changed`` fires on every edit."""
    changed = Signal()

    def __init__(self, kind: str, title: str, fields: list[F], switch: bool = False):
        super().__init__()
        self.kind, self.title, self.fields = kind, title, fields
        self.defaults = defaults_of(kind)
        self.switch = switch            # dupsuffix: the step exists only while switched on
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 4, 6, 4)
        head = QHBoxLayout()
        self.cb_text = "Number duplicates" if switch else "Use this step"
        self.enabled_cb = QCheckBox(self.cb_text)
        self.enabled_cb.setChecked(not switch)
        self.enabled_cb.toggled.connect(self._edited)
        head.addWidget(self.enabled_cb)
        head.addStretch(1)
        self.reset_btn = QPushButton("Reset")
        self.reset_btn.setToolTip(f"Back to the defaults of {title}")
        self.reset_btn.clicked.connect(self.reset)
        head.addWidget(self.reset_btn)
        v.addLayout(head)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        v.addLayout(self.form)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("QLabel { color: white; background: #b3261e; padding: 3px; }")
        self.error.hide()
        v.addWidget(self.error)
        v.addStretch(1)
        self.w: dict[str, QWidget] = {}
        self._loading = False
        for f in fields:
            self.w[f.key] = self._make(f)
            if f.tip:
                self.w[f.key].setToolTip(f.tip)
            if f.type == "bool":
                self.form.addRow("", self.w[f.key])
            else:
                self.form.addRow(f.label, self.w[f.key])
        self.set_params({})

    def _make(self, f: F) -> QWidget:
        if f.type == "text":
            w = QLineEdit()
            w.textChanged.connect(self._edited)
        elif f.type == "words":
            w = QLineEdit()
            w.setPlaceholderText("words separated by spaces")
            w.textChanged.connect(self._edited)
        elif f.type == "int":
            w = QSpinBox()
            w.setRange(int(f.lo), int(f.hi))
            w.valueChanged.connect(self._edited)
        elif f.type == "float":
            w = QDoubleSpinBox()
            w.setRange(f.lo, f.hi)
            w.setDecimals(2)
            w.valueChanged.connect(self._edited)
        elif f.type == "bool":
            w = QCheckBox(f.label)
            w.toggled.connect(self._edited)
        elif f.type == "choice":
            w = QComboBox()
            for value, label in f.choices:
                w.addItem(label, value)
            w.currentIndexChanged.connect(self._edited)
        elif f.type == "table":
            w = _Table(f.choices)
            w.edited.connect(self._edited)
        else:
            raise ValueError(f.type)
        return w

    # --- values ------------------------------------------------------------------------------
    def _get(self, f: F):
        w = self.w[f.key]
        if f.type == "text":
            return w.text()
        if f.type == "words":
            return w.text().split()
        if f.type in ("int", "float"):
            return w.value()
        if f.type == "bool":
            return w.isChecked()
        if f.type == "choice":
            return w.currentData()
        return w.value()

    def _set(self, f: F, value) -> None:
        w = self.w[f.key]
        if f.type == "text":
            w.setText(value)
        elif f.type == "words":
            w.setText(" ".join(value))
        elif f.type in ("int", "float"):
            w.setValue(value)
        elif f.type == "bool":
            w.setChecked(value)
        elif f.type == "choice":
            i = w.findData(value)
            w.setCurrentIndex(max(0, i))
        else:
            w.set_value(value)

    def params(self) -> dict[str, Any]:
        """Only the settings that differ from the defaults (presets stay short and readable)."""
        out = {}
        for f in self.fields:
            v = self._get(f)
            if v != self.defaults[f.key]:
                out[f.key] = v
        return out

    def set_params(self, params: dict, enabled: bool | None = None) -> None:
        self._loading = True
        try:
            merged = {**self.defaults, **params}
            for f in self.fields:
                self._set(f, merged[f.key])
            if enabled is not None:
                self.enabled_cb.setChecked(enabled)
        finally:
            self._loading = False
        self._edited()

    def reset(self) -> None:
        self.set_params({}, enabled=not self.switch)

    def step(self) -> Step | None:
        """This card's part of the recipe, or None when it changes nothing."""
        p = self.params()
        if self.switch:
            return Step(self.kind, True, p) if self.enabled_cb.isChecked() else None
        if not p:
            return None
        return Step(self.kind, self.enabled_cb.isChecked(), p)

    @property
    def active(self) -> bool:
        s = self.step()
        return s is not None and s.enabled

    def problem(self) -> str:
        s = self.step()
        return check(self.kind, dict(s.params)) if s is not None and s.enabled else ""

    def _edited(self, *_):
        if self._loading:
            return
        # fields that only apply to another setting's value
        values = {f.key: self._get(f) for f in self.fields}
        for f in self.fields:
            show = all(values.get(k) in allowed for k, allowed in f.when.items())
            self.w[f.key].setVisible(show)
            label = self.form.labelForField(self.w[f.key])
            if label is not None:
                label.setVisible(show)
        msg = self.problem()
        self.error.setText(msg)
        self.error.setVisible(bool(msg))
        self.changed.emit()

    def set_compact(self, on: bool) -> None:
        """Tighter spacing and short tables, for the layout that shows every step at once."""
        self.layout().setContentsMargins(*((4, 0, 4, 0) if on else (6, 4, 6, 4)))
        self.layout().setSpacing(2 if on else -1)
        self.form.setVerticalSpacing(2 if on else -1)
        self.reset_btn.setFlat(on)
        for w in self.w.values():
            if isinstance(w, _Table):
                w.setMaximumHeight(w.minimumHeight() if on else 16777215)
        f = self.enabled_cb.font()
        f.setBold(on)
        self.enabled_cb.setFont(f)
        if not on:
            self.set_heading(None)

    def set_heading(self, text: str | None, state: str = "") -> None:
        """In the compact layout the switch doubles as the step's heading ("● 3  Replace");
        ``None`` puts back the plain "Use this step"."""
        if text is None:
            self.enabled_cb.setText(self.cb_text)
            self.enabled_cb.setAccessibleName("")
            self.enabled_cb.setToolTip("")
            return
        self.enabled_cb.setText(text)
        name = text.lstrip("●⚠ ").strip()
        self.enabled_cb.setAccessibleName(f"Use step {name}" + (f", {state}" if state else ""))
        self.enabled_cb.setToolTip(f"Use this step ({state})" if state else "Use this step")

    def first_input(self) -> QWidget:
        for f in self.fields:
            if not self.w[f.key].isHidden():
                return self.w[f.key]
        return self.enabled_cb


class _AllSteps(QScrollArea):
    """Every step at once, in pipeline order, in as many columns as the width allows."""
    COLUMN_WIDTH = 320

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        inner = QWidget()
        self.grid = QGridLayout(inner)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setSpacing(4)
        self.setWidget(inner)
        self.groups: list[QGroupBox] = []
        self.cols = 0

    def add(self, title: str) -> QGroupBox:
        g = QGroupBox(title)
        QVBoxLayout(g).setContentsMargins(0, 0, 0, 0)
        self.groups.append(g)
        return g

    def relayout(self, force: bool = False) -> None:
        cols = max(1, min(len(self.groups), self.viewport().width() // self.COLUMN_WIDTH))
        if cols == self.cols and not force:
            return
        old_rows = -(-len(self.groups) // max(1, self.cols)) + 1
        self.cols = cols
        for g in self.groups:
            self.grid.removeWidget(g)
        for c in range(len(self.groups)):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        for r in range(max(old_rows, len(self.groups) + 1)):
            self.grid.setRowStretch(r, 0)
        for i, g in enumerate(self.groups):
            self.grid.addWidget(g, i // cols, i % cols)
        self.grid.setRowStretch(-(-len(self.groups) // cols), 1)     # spare height below the last row

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.relayout()


LAYOUTS = ("pages", "all")      # one step at a time (list + page) / every step at once


class StepPanel(QWidget):
    """The step cards in one of two layouts: a list (pipeline order, a mark on each step in use)
    with the selected step's page, or every step at once in a grid. The same card widgets move
    between the two, so switching never changes a setting."""
    recipe_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.outer = QStackedWidget()
        h.addWidget(self.outer)
        self.mode = "pages"
        self._slots: list[tuple[QWidget, QScrollArea, QGroupBox]] = []
        self.all_view = _AllSteps()
        split = QSplitter(Qt.Horizontal)
        self.outer.addWidget(split)
        self.outer.addWidget(self.all_view)
        self.list = QListWidget()
        split.addWidget(self.list)
        self.pages = QStackedWidget()
        split.addWidget(self.pages)
        split.setStretchFactor(1, 1)
        split.setSizes([170, 800])
        split.setChildrenCollapsible(False)
        self.cards: dict[str, Card] = {}
        for n, (kind, title, fields) in enumerate(CARDS, 1):
            self._add_page(f"{n}  {title}", [self._card(kind, title, fields)])
        extras = [self._card(k, t, f, switch=(k == DUPSUFFIX_KIND)) for k, t, f in EXTRAS]
        self.options: dict[str, QCheckBox] = {}
        opt = QWidget()
        ov = QVBoxLayout(opt)
        ov.setContentsMargins(6, 4, 6, 4)
        ov.addWidget(QLabel("Extensions"))
        for key, label, default in OPTIONS:
            cb = QCheckBox(label)
            cb.setChecked(default)
            cb.toggled.connect(self._emit)
            self.options[key] = cb
            ov.addWidget(cb)
        self._add_page("Extras", extras + [opt])
        self.list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.list.setCurrentRow(0)
        self.all_view.relayout(force=True)
        # Alt+1 ... Alt+9, Alt+0: go to that step's page (PLAN §7.5)
        for n in range(1, 11):
            sc = QShortcut(QKeySequence(f"Alt+{n % 10}"), self)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(lambda n=n: self.focus_step(n - 1))
        self._refresh_marks()

    def _card(self, kind, title, fields, switch=False) -> Card:
        c = Card(kind, title, fields, switch)
        c.changed.connect(self._emit)
        self.cards[kind] = c
        return c

    def _add_page(self, label: str, widgets: list[QWidget]) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        for w in widgets:
            v.addWidget(w)
        v.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.pages.addWidget(scroll)
        item = QListWidgetItem(label)
        item.setData(Qt.UserRole, label)
        self.list.addItem(item)
        self._slots.append((page, scroll, self.all_view.add(label)))

    def set_layout_mode(self, mode: str) -> None:
        """``pages``: one step at a time; ``all``: every step at once."""
        if mode not in LAYOUTS or mode == self.mode:
            return
        for card in self.cards.values():
            card.set_compact(mode == "all")
        for page, scroll, group in self._slots:
            if mode == "all":
                scroll.takeWidget()
                group.layout().addWidget(page)
            else:
                group.layout().removeWidget(page)
                scroll.setWidget(page)
            page.show()
        self.mode = mode
        self._refresh_marks()
        self.outer.setCurrentIndex(LAYOUTS.index(mode))
        if mode == "all":
            self.all_view.relayout(force=True)

    def focus_step(self, index: int) -> None:
        self.list.setCurrentRow(index)
        card = self.cards[(CARDS + EXTRAS)[index][0]]
        target = card.first_input()
        target.setFocus(Qt.ShortcutFocusReason)
        if self.mode == "all":
            group = self._slots[min(index, len(self._slots) - 1)][2]
            self.all_view.ensureWidgetVisible(group, 0, 0)
            self.all_view.ensureWidgetVisible(target)

    # --- recipe ------------------------------------------------------------------------------
    def recipe(self) -> Recipe:
        steps = [s for k, _, _ in CARDS + EXTRAS if (s := self.cards[k].step()) is not None]
        opts = {k: cb.isChecked() for k, cb in self.options.items() if cb.isChecked() != dict(
            (o[0], o[2]) for o in OPTIONS)[k]}
        return Recipe(tuple(steps), opts)

    def problems(self) -> list[tuple[str, str]]:
        """(step title, error) for every step in use whose settings the engine refuses."""
        return [(c.title, msg) for c in self.cards.values() if (msg := c.problem())]

    def set_recipe(self, recipe: Recipe) -> None:
        """Show a recipe (a loaded preset). Steps it does not name go back to their defaults."""
        self.blockSignals(True)
        try:
            given = {s.kind: s for s in recipe.steps}
            for kind, card in self.cards.items():
                s = given.get(kind)
                if s is None:
                    card.reset()
                else:
                    card.set_params(dict(s.params), enabled=s.enabled)
            for key, label, default in OPTIONS:
                self.options[key].setChecked(bool(recipe.options.get(key, default)))
        finally:
            self.blockSignals(False)
        self._emit()

    def reset(self) -> None:
        self.set_recipe(Recipe())

    def _refresh_marks(self) -> None:
        groups = [[k] for k, _, _ in CARDS] + [[k for k, _, _ in EXTRAS]]
        for row, kinds in enumerate(groups):
            item = self.list.item(row)
            cards = [self.cards[k] for k in kinds]
            bad = any(c.problem() for c in cards)
            used = any(c.active for c in cards) or (row == len(groups) - 1 and any(
                cb.isChecked() != d for (k, _, d), cb in zip(OPTIONS, self.options.values())))
            mark = "⚠ " if bad else "● " if used else "    "
            item.setText(mark + item.data(Qt.UserRole))
            f = item.font()
            f.setBold(used or bad)
            item.setFont(f)
            tip = ("settings not valid: " + "; ".join(c.problem() for c in cards if c.problem()) if bad
                   else "in use" if used else "not in use")
            item.setToolTip(tip)
            group = self._slots[row][2]
            heading = (mark.strip() + " " if mark.strip() else "") + item.data(Qt.UserRole)
            if self.mode == "all" and len(cards) == 1:     # the card's switch is the heading
                group.setTitle("")
                cards[0].set_heading(heading, tip)
            else:
                group.setTitle(heading)
            group.setToolTip(tip)
            if self.mode == "all" and len(cards) > 1:      # the extras: each switch names its step
                for c in cards:
                    if not c.switch:
                        c.set_heading(c.title)

    def _emit(self, *_):
        if not hasattr(self, "options") or len(self.options) < len(OPTIONS):
            return                      # still building
        self._refresh_marks()
        if not self.signalsBlocked():
            self.recipe_changed.emit(self.recipe())
