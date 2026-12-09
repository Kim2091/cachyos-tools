"""``batch-name-edit [FOLDER] [--folder DIR] [--items PATH...]`` (PLAN §7.7)."""
from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="batch-name-edit", description="Safe bulk renaming of files and folders")
    ap.add_argument("folder", nargs="?", help="folder to list (nothing is selected)")
    ap.add_argument("--folder", dest="folder_opt", help="folder to list (nothing is selected)")
    ap.add_argument("--items", nargs="+", help="exactly these items, listed and selected")
    a, qt_args = ap.parse_known_args(argv)
    if os.geteuid() == 0:
        print("batch-name-edit: refusing to run as root", file=sys.stderr)
        return 1

    from PySide6.QtWidgets import QApplication

    from .mainwindow import MainWindow
    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName("Batch Name Edit")
    app.setDesktopFileName("batch-name-edit")
    from PySide6.QtGui import QIcon
    bundled = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "batch-name-edit.svg")
    app.setWindowIcon(QIcon.fromTheme("batch-name-edit", QIcon(bundled)))
    from .instance import InstanceServer, folder_request, items_request, send
    folder = a.folder_opt or a.folder
    if a.items:
        req = items_request([os.fsencode(os.path.abspath(p)) for p in a.items])
    elif folder:
        req = folder_request(os.fsencode(os.path.abspath(os.path.expanduser(folder))))
    else:
        req = {}
    ans = send(req)
    if ans is not None:                         # a window already runs: it takes the request
        if not ans.get("ok"):
            from PySide6.QtWidgets import QMessageBox
            print(f"batch-name-edit: {ans.get('why')}", file=sys.stderr)
            QMessageBox.information(None, "Batch Name Edit", ans.get("why", "The running window refused."))
            return 1
        return 0
    w = MainWindow()
    server = InstanceServer(lambda: w.batch is not None or w.cli_run is not None, w)
    server.request.connect(w.forwarded)
    if not server.listen():
        print("batch-name-edit: could not listen for other invocations; they will open their own window",
              file=sys.stderr)
    w.show()
    if a.items:
        w.s.open_items([os.fsencode(os.path.abspath(p)) for p in a.items])
    elif folder:
        w.open_folder(folder)
    from PySide6.QtCore import QTimer
    QTimer.singleShot(0, w.check_interrupted)      # an interrupted batch first (§5.10)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
