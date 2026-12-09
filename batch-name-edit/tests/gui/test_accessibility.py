"""M9 accessibility pass: every control a screen reader lands on has a name (its own text, an
accessible name, or a label that is its buddy), and every control can take keyboard focus."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QComboBox, QHeaderView, QLabel,
                               QLineEdit, QPlainTextEdit, QTextEdit)

from gui_fixtures import folder, win  # noqa: F401  (fixtures)

CONTROLS = (QAbstractButton, QLineEdit, QAbstractSpinBox, QComboBox, QAbstractItemView, QPlainTextEdit, QTextEdit)


def test_every_control_has_a_name(win):
    missing = check(win)
    assert not missing, "\n".join(missing)


def part_of_another_control(w) -> bool:
    """Headers belong to their view; a combo or spin box's own popup list / line edit to it."""
    if isinstance(w, QHeaderView):
        return True
    p = w.parent()
    while p is not None:
        if isinstance(p, (QComboBox, QAbstractSpinBox, QLineEdit)) or type(p).__name__ == "QComboBoxPrivateContainer":
            return True
        p = p.parent()
    return False


def check(root):
    from PySide6.QtWidgets import QWidget
    buddies = {lbl.buddy() for lbl in root.findChildren(QLabel) if lbl.buddy() is not None}
    out = []
    for w in root.findChildren(QWidget):
        if not isinstance(w, CONTROLS) or w.objectName().startswith("qt_"):
            continue
        p = w.parent()
        if part_of_another_control(w):
            continue
        text = w.text() if isinstance(w, QAbstractButton) else ""
        if text.replace("&", "").strip() not in ("", "<", ">", "^") or w.accessibleName() or w in buddies:
            continue
        out.append(f"{type(w).__name__} tooltip={w.toolTip()!r} parent={type(p).__name__}")
    return out


def test_controls_take_keyboard_focus(win):
    from PySide6.QtWidgets import QWidget
    for w in win.findChildren(QWidget):
        if isinstance(w, CONTROLS) and not w.objectName().startswith("qt_") and w.isEnabled():
            if part_of_another_control(w):
                continue
            assert w.focusPolicy() & Qt.TabFocus, f"{type(w).__name__} {w.accessibleName()!r} cannot be tabbed to"


def test_dialogs_name_their_controls(win, folder, qtbot):
    from test_flow import open_review, ready
    ready(qtbot, win, folder, {"a.txt", "sub"}, "add:suffix=_x")
    dlg = open_review(qtbot, win)
    assert not check(dlg), check(dlg)
    dlg.reject()
    hist = win.open_history()
    assert not check(hist), check(hist)
    hist.done(0)
