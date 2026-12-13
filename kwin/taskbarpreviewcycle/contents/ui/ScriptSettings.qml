/*
 The script's saved settings, from [Script-taskbarpreviewcycle] in kwinrc.

 A file of its own because main.qml imports org.kde.kwin as "KWin", which hides
 the object of the same name that reads settings.

 SPDX-License-Identifier: GPL-2.0-or-later
*/

import QtQml

QtObject {
    readonly property bool showOnHover: String(KWin.readConfig("ShowOnHover", true)) !== "false"
}
