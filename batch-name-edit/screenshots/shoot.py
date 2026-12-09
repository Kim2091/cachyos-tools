"""Render the main window with a sample folder to a PNG (offscreen).
Usage: shoot.py OUT.png [REVIEW.png]. Environment: BNE_SHOT_LAYOUT=all shows every step at once;
BNE_SHOT_DARK=1 uses a dark palette and hides the folder panel (for published screenshots)."""
import os, shutil, sys, tempfile, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication
app = QApplication([])
if os.environ.get("BNE_SHOT_DARK"):
    from PySide6.QtGui import QColor, QPalette
    app.setStyle("Fusion")
    pal = QPalette()
    for role, c in ((QPalette.Window, "#202124"), (QPalette.WindowText, "#e8eaed"), (QPalette.Base, "#17181a"),
                    (QPalette.AlternateBase, "#1f2023"), (QPalette.Text, "#e8eaed"), (QPalette.Button, "#2b2c30"),
                    (QPalette.ButtonText, "#e8eaed"), (QPalette.Highlight, "#3d7fd6"),
                    (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, "#2b2c30"),
                    (QPalette.ToolTipText, "#e8eaed"), (QPalette.PlaceholderText, "#9aa0a6"),
                    (QPalette.Mid, "#3c3d42"), (QPalette.Dark, "#111214"), (QPalette.Light, "#3a3b40")):
        pal.setColor(role, QColor(c))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        pal.setColor(QPalette.Disabled, role, QColor("#6f7378"))
    app.setPalette(pal)
state = tempfile.mkdtemp(prefix="bne-shot-state-")
os.environ["XDG_STATE_HOME"] = state
os.environ["XDG_CONFIG_HOME"] = state
from batch_name_edit.gui.mainwindow import MainWindow
from batch_name_edit.gui.steps import recipe_from_text
d = tempfile.mkdtemp(prefix="Holiday 2025 ")
names = [f"IMG_{i:04d}.JPG" for i in range(1, 13)] + ["notes.txt", "Beach video.MP4", "photo_0005.jpg", "README"]
for n in names:
    open(os.path.join(d, n), "w").close()
os.mkdir(os.path.join(d, "Raw files"))
w = MainWindow(); w.resize(1280, 800); w.show()
if os.environ.get("BNE_SHOT_LAYOUT") == "all":
    w.resize(1600, 1000); w.set_steps_layout("all")
if os.environ.get("BNE_SHOT_DARK"):
    w.tree_dock.hide()
def spin(cond, t=10):
    end = time.time() + t
    while not cond() and time.time() < end:
        app.processEvents(QEventLoop.AllEvents, 20)
w.open_folder(d); spin(w.s.is_idle)
w.steps.set_recipe(recipe_from_text('replace:{"rows": [{"find": "IMG_", "with": "Beach "}]}\ncase:mode=title\n'
                          'extension:mode=lower'))
spin(w.s.is_idle)
w.steps.list.setCurrentRow(2)
ids = [w.s.shown[r] for r in range(0, 9)] + [i for i in w.s.shown if w.s.snapshot.entries[i].text == "Raw files"]
w.s.user_select(ids, "menu"); spin(lambda: False, 0.4); spin(w.s.is_idle)
app.processEvents()
w.grab().save(sys.argv[1])
if len(sys.argv) > 2:                       # also the review dialog
    w.request_review()
    spin(lambda: False, 0.3)
    w.review_dialog.grab().save(sys.argv[2])
    w.review_dialog.reject()
print("saved", sys.argv[1])
w.s.shutdown()
shutil.rmtree(d); shutil.rmtree(state)
os._exit(0)
