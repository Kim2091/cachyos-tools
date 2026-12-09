"""PLAN §7.7: the service menu lists exactly the chosen items (selected) or one folder (nothing
selected); recursion is never on from the file manager."""
import configparser
import pathlib
import xml.etree.ElementTree as ET

PKG = pathlib.Path(__file__).resolve().parents[2] / "packaging"
ICON = pathlib.Path(__file__).resolve().parents[2] / "src/batch_name_edit/gui/resources/batch-name-edit.svg"


def read(name):
    c = configparser.ConfigParser(interpolation=None, strict=True)
    c.optionxform = str
    c.read(PKG / name, encoding="utf-8")
    return c


def test_service_menus():
    items = read("batch-name-edit-servicemenu.desktop")
    assert items["Desktop Action renameItems"]["Exec"] == "batch-name-edit --items %F"
    folder = read("batch-name-edit-servicemenu-folder.desktop")
    assert folder["Desktop Entry"]["MimeType"] == "inode/directory;"
    assert folder["Desktop Entry"]["X-KDE-MaxNumberOfUrls"] == "1"
    assert folder["Desktop Action renameContents"]["Exec"] == "batch-name-edit --folder %f"
    for c in (items, folder):
        for sec in c.sections():
            assert "-r" not in c[sec].get("Exec", "").split() and "subfolders" not in c[sec].get("Exec", "")


def test_app_entry_and_icon():
    app = read("batch-name-edit.desktop")["Desktop Entry"]
    assert app["Exec"] == "batch-name-edit %f" and app["Icon"] == "batch-name-edit"
    assert ET.parse(ICON).getroot().tag.endswith("svg")
