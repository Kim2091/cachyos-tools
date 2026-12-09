"""M9: state colours readable in light and dark themes (WCAG AA 4.5:1 against both row shades),
and the state cue on selected rows drawn with the selected-text colour around it."""
import pytest
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from batch_name_edit.gui.states import State
from batch_name_edit.gui.table import contrast, state_color

PALETTES = {   # Base, AlternateBase, Window, Highlight, HighlightedText, Text (Breeze-like, Fusion, extremes)
    "light": ("#ffffff", "#f7f7f7", "#eff0f1", "#3daee9", "#ffffff", "#232629"),
    "light-grey": ("#eff0f1", "#e3e5e7", "#dfe1e3", "#308cc6", "#ffffff", "#232629"),
    "dark": ("#1b1e20", "#232629", "#2a2e32", "#3daee9", "#fcfcfc", "#fcfcfc"),
    "dark-grey": ("#2a2e32", "#31363b", "#31363b", "#2a6fb0", "#ffffff", "#eff0f1"),
    "black": ("#000000", "#0d0d0d", "#000000", "#ffff00", "#000000", "#ffffff"),
}


def palette(spec):
    p = QPalette()
    for role, c in zip((QPalette.Base, QPalette.AlternateBase, QPalette.Window, QPalette.Highlight,
                        QPalette.HighlightedText, QPalette.Text), spec):
        p.setColor(role, QColor(c))
    p.setColor(QPalette.WindowText, p.color(QPalette.Text))
    p.setColor(QPalette.ButtonText, p.color(QPalette.Text))
    p.setColor(QPalette.Button, p.color(QPalette.Window))
    return p


@pytest.mark.parametrize("name", PALETTES)
def test_state_colours_are_readable(name):
    pal = palette(PALETTES[name])
    colours = {}
    for st in (State.CHANGE, State.ADJUSTED, State.WARNING, State.CONFLICT):
        c = state_color(pal, st)
        colours[st] = c.name()
        for bg in (pal.color(QPalette.Base), pal.color(QPalette.AlternateBase)):
            assert contrast(c, bg) >= 4.5, (name, st, c.name(), bg.name())
    assert len(set(colours.values())) == 4          # still four different colours


def test_screenshots_light_and_dark(qtbot, tmp_path, monkeypatch, request):
    """Render the window in both themes (saved for a human look when SHOTS is set)."""
    import os
    from batch_name_edit.gui.mainwindow import MainWindow
    from batch_name_edit.gui.steps import recipe_from_text
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "s"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    d = tmp_path / "f"
    d.mkdir()
    for n in ("a.txt", "b.txt", "c.txt", ".x"):
        (d / n).touch()
    app = QApplication.instance()
    old = app.palette()
    try:
        for name in ("light", "dark"):
            app.setPalette(palette(PALETTES[name]))
            w = MainWindow()
            qtbot.addWidget(w)
            w.show()
            w.open_folder(str(d))
            qtbot.waitUntil(w.s.is_idle, timeout=10_000)
            w.steps.set_recipe(recipe_from_text("name:mode=fixed,text=same\nadd:suffix=_1"))
            w.s.user_select([i for i in w.s.shown if w.s.snapshot.entries[i].text != "c.txt"], "menu")
            qtbot.waitUntil(lambda: w.s.is_idle() and w.s.preview is not None, timeout=10_000)
            img = w.view.grab().toImage()
            assert not img.isNull()
            if os.environ.get("SHOTS"):
                img.save(os.path.join(os.environ["SHOTS"], f"theme-{name}.png"))
            w.s.shutdown()
            w.close()
    finally:
        app.setPalette(old)
