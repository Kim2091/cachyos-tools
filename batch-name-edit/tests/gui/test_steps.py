"""M8: the step cards. Every field maps to a real engine setting, untouched cards change
nothing, settings survive a round trip through a recipe (presets), and the keyboard reaches
every step."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from batch_name_edit.engine import presets
from batch_name_edit.engine.model import Recipe, Step
from batch_name_edit.gui.steps import CARDS, EXTRAS, OPTIONS, StepPanel, check, defaults_of
from gui_fixtures import folder, win  # noqa: F401  (fixtures)

ALL = CARDS + EXTRAS


@pytest.fixture
def panel(qtbot):
    p = StepPanel()
    qtbot.addWidget(p)
    return p


def test_fields_are_engine_settings():
    for kind, _, fields in ALL:
        d = defaults_of(kind)
        keys = [f.key for f in fields]
        assert sorted(keys) == sorted(d), f"{kind}: card fields {keys} vs engine settings {sorted(d)}"
        for f in fields:
            for k in f.when:
                assert k in keys, f"{kind}.{f.key}: shown-when names unknown field {k}"
            if f.type == "choice":
                assert d[f.key] in [v for v, _ in f.choices], f"{kind}.{f.key}: default not offered"
                for value, _ in f.choices:
                    msg = check(kind, {f.key: value})
                    assert "must be one of" not in msg, f"{kind}.{f.key}={value!r}: {msg}"


def test_untouched_cards_change_nothing(panel):
    assert panel.recipe() == Recipe()
    assert all(not c.active for c in panel.cards.values())


def test_each_field_reaches_the_recipe(panel):
    for kind, _, fields in ALL:
        card = panel.cards[kind]
        for f in fields:
            card.reset()
            w = card.w[f.key]
            if f.type in ("text", "words"):
                w.setText("x")
            elif f.type in ("int", "float"):
                w.setValue(w.value() + 1 if w.value() < w.maximum() else w.value() - 1)
            elif f.type == "bool":
                w.setChecked(not w.isChecked())
            elif f.type == "choice":
                w.setCurrentIndex((w.currentIndex() + 1) % w.count())
            else:
                w.setItem(0, 0, type(w.item(0, 0))("x"))
            if kind == "dupsuffix":
                card.enabled_cb.setChecked(True)
            steps = {s.kind: s for s in panel.recipe().steps}
            assert kind in steps and f.key in steps[kind].params, f"{kind}.{f.key} did not reach the recipe"
        card.reset()
    assert panel.recipe() == Recipe()


def test_recipe_round_trip(panel, qtbot):
    r = Recipe((
        Step("regex", True, {"pattern": "(\\d+)", "replacement": "n\\1", "ignore_case": True}),
        Step("replace", True, {"rows": [{"find": "a", "with": "b"}, {"find": "c", "with": ""}],
                               "occurrence": "nth", "n": 2}),
        Step("case", False, {"mode": "smart", "exceptions": ["iPhone", "NASA"]}),
        Step("translate", True, {"table": [{"from": "ä", "to": "ae"}]}),
        Step("date", True, {"mode": "suffix", "format": "custom", "custom_format": "%Y", "offset_hours": 1.5}),
        Step("numbering", True, {"mode": "both", "start": -3, "type": "roman", "case": "lower"}),
        Step("unicode", True, {"form": "NFC"}),
        Step("dupsuffix", True, {"format": "{name} ({n})"}),
    ), {"tar_extension": False})
    presets.validate_recipe(r)
    with qtbot.waitSignal(panel.recipe_changed) as sig:
        panel.set_recipe(r)
    got = panel.recipe()
    assert sig.args[0] == got
    # the pipeline order is fixed (PLAN §4.2), so the panel lists steps in that order
    assert {s.kind: s for s in got.steps} == {s.kind: s for s in r.steps}
    assert got.options == r.options
    panel.reset()
    assert panel.recipe() == Recipe()


def test_dupsuffix_is_a_switch(panel):
    c = panel.cards["dupsuffix"]
    assert c.step() is None
    c.enabled_cb.setChecked(True)
    assert panel.recipe().steps == (Step("dupsuffix", True, {}),)


def test_options(panel):
    key, _, default = OPTIONS[1]
    panel.options[key].setChecked(not default)
    assert panel.recipe().options == {key: not default}


def test_invalid_settings_are_flagged(panel):
    c = panel.cards["extension"]
    c.w["mode"].setCurrentIndex(c.w["mode"].findData("fixed"))     # fixed with empty text: engine refuses
    assert not c.error.isHidden() and c.error.text()
    assert panel.list.item(11).text().startswith("⚠")
    assert panel.problems() and panel.problems()[0][0] == "Extension"
    c.w["text"].setText("txt")
    assert c.error.isHidden() and panel.list.item(11).text().startswith("●")


def test_fields_shown_only_when_they_apply(panel):
    c = panel.cards["name"]
    assert c.w["text"].isHidden()
    c.w["mode"].setCurrentIndex(c.w["mode"].findData("fixed"))
    assert not c.w["text"].isHidden() and c.w["width"].isHidden()


def test_alt_number_focuses_the_step(win, qtbot):
    win.activateWindow()
    win.steps.focus_step(4)
    assert win.steps.list.currentRow() == 4
    assert QApplication.focusWidget() is win.steps.cards["case"].w["mode"]
    qtbot.keyClick(win, Qt.Key_3, Qt.AltModifier)
    assert win.steps.list.currentRow() == 2
    qtbot.keyClick(win, Qt.Key_0, Qt.AltModifier)
    assert win.steps.list.currentRow() == 9


def test_editing_a_card_updates_the_preview(win, folder, qtbot):
    win.open_folder(str(folder))
    qtbot.waitUntil(win.s.is_idle, timeout=10_000)
    win.s.select_all()
    c = win.steps.cards["add"]
    c.w["suffix"].setText("_new")
    qtbot.waitUntil(lambda: win.s.is_idle() and win.s.preview is not None
                    and all(r.new_text.split(".")[0].endswith("_new") for r in win.s.preview.preview.rows),
                    timeout=10_000)
    win.reset_btn.click()
    qtbot.waitUntil(lambda: win.s.is_idle() and not any(r.changed for r in win.s.preview.preview.rows),
                    timeout=10_000)


def test_all_steps_at_once_shares_the_cards(panel, qtbot):
    """The second layout shows every step in a grid; switching moves the same cards, so no
    setting is lost or duplicated, and edits in either layout reach the recipe."""
    panel.resize(1200, 600)
    panel.show()
    panel.cards["case"].w["mode"].setCurrentIndex(1)
    before = panel.recipe()
    assert before != Recipe()
    panel.set_layout_mode("all")
    assert panel.outer.currentWidget() is panel.all_view and panel.recipe() == before
    assert all(c.isVisibleTo(panel) for c in panel.cards.values())
    assert all(g.isVisibleTo(panel) for g in panel.all_view.groups)
    for kind, card in panel.cards.items():         # every card sits inside its own group
        assert any(g.isAncestorOf(card) for g in panel.all_view.groups), kind
    case_cb = panel.cards["case"].enabled_cb                  # the switch is the step's heading
    assert case_cb.text() == "● 5  Case" and panel.all_view.groups[4].title() == ""
    assert case_cb.accessibleName() == "Use step 5  Case, in use"
    assert panel.cards["regex"].enabled_cb.text() == "1  Regex"
    assert panel.all_view.groups[-1].title() == "Extras"
    assert panel.cards["unicode"].enabled_cb.text() == "Unicode form"
    assert panel.cards["dupsuffix"].enabled_cb.text() == "Number duplicates"
    case_cb.setChecked(False)                                 # unticking the heading turns the step off
    assert not {s.kind: s for s in panel.recipe().steps}["case"].enabled
    assert not panel.cards["case"].active and case_cb.text() == "5  Case"
    case_cb.setChecked(True)
    panel.cards["extension"].w["mode"].setCurrentIndex(panel.cards["extension"].w["mode"].findData("lower"))
    after = panel.recipe()
    assert {s.kind for s in after.steps} == {"case", "extension"}
    panel.set_layout_mode("pages")
    assert panel.outer.currentWidget() is not panel.all_view and panel.recipe() == after
    assert case_cb.text() == "Use this step" and not case_cb.font().bold()
    for page, scroll, _ in panel._slots:            # each page is back in its own scroll area
        assert scroll.widget() is page
    panel.list.setCurrentRow(11)
    assert panel.cards["extension"].isVisible()
    panel.set_layout_mode("nonsense")              # ignored
    assert panel.mode == "pages"


def test_all_steps_columns_follow_the_width(panel, qtbot):
    panel.set_layout_mode("all")
    panel.show()
    seen = []
    for width in (400, 800, 1600):
        panel.resize(width, 500)
        QApplication.processEvents()
        assert panel.all_view.cols == max(1, panel.all_view.viewport().width() // panel.all_view.COLUMN_WIDTH)
        seen.append(panel.all_view.cols)
    assert seen[0] == 1 and seen[0] < seen[1] < seen[2]
    g = panel.all_view.grid
    positions = [g.getItemPosition(g.indexOf(w))[:2] for w in panel.all_view.groups]
    assert positions == sorted(positions)            # pipeline order, row by row


def test_alt_number_in_all_steps_layout(win, qtbot):
    win.set_steps_layout("all")
    win.activateWindow()
    qtbot.keyClick(win, Qt.Key_5, Qt.AltModifier)
    assert QApplication.focusWidget() is win.steps.cards["case"].w["mode"]
