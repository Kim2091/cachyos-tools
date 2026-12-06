/*
 Windows 11-style task switcher for KWin (Plasma 6).

 Layout: a rounded dark (or light) panel centred on screen. Each window is a
 tile with its app icon + title on top and a live preview below. Tiles keep the
 window's shape, wrap onto extra rows when there are many, and the selected
 tile gets a rounded outline.

 SPDX-License-Identifier: GPL-2.0-or-later
*/

import QtQuick
import QtQuick.Layouts
import org.kde.plasma.core as PlasmaCore
import org.kde.kwin as KWin
import org.kde.kirigami as Kirigami

KWin.TabBoxSwitcher {
    id: tabBox

    Instantiator {
        active: tabBox.visible
        delegate: PlasmaCore.Dialog {
            location: PlasmaCore.Types.Floating
            visible: true
            backgroundHints: PlasmaCore.Dialog.NoBackground
            flags: Qt.ToolTip | Qt.X11BypassWindowManagerHint
            x: tabBox.screenGeometry.x + Math.round((tabBox.screenGeometry.width - root.width) / 2)
            y: tabBox.screenGeometry.y + Math.round((tabBox.screenGeometry.height - root.height) / 2)

            mainItem: FocusScope {
                id: root
                focus: true

                // ---------- Look ----------
                readonly property bool dark: {
                    const c = Kirigami.Theme.backgroundColor;
                    return (0.299 * c.r + 0.587 * c.g + 0.114 * c.b) < 0.5;
                }
                readonly property color panelColor:  dark ? Qt.rgba(0.125, 0.125, 0.125, 0.96) : Qt.rgba(0.953, 0.953, 0.953, 0.96)
                readonly property color panelBorder: dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.10)
                readonly property color textColor:   dark ? "#ffffff" : "#1b1b1b"
                readonly property color selectColor: dark ? "#ffffff" : "#1b1b1b"
                readonly property color hoverColor:  dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.05)
                readonly property color closeHover:  "#c42b1c"

                // ---------- Sizes ----------
                readonly property int panelPad: 14
                readonly property int tileSpacing: 6
                readonly property int tilePad: 8
                readonly property int headerH: 28
                readonly property int thumbH: Math.max(120, Math.min(220, Math.round(tabBox.screenGeometry.height * 0.14)))
                readonly property int tileH: tilePad * 2 + headerH + 4 + thumbH
                readonly property int minThumbW: Math.round(thumbH * 0.75)
                readonly property real maxAspect: 2.4
                readonly property int maxContentW: Math.round(tabBox.screenGeometry.width * 0.8) - panelPad * 2
                readonly property int maxContentH: Math.round(tabBox.screenGeometry.height * 0.8) - panelPad * 2

                // ---------- Computed layout ----------
                property var positions: []
                property var rows: []          // array of arrays of indices
                property int contentW: minThumbW + tilePad * 2
                property int contentH: tileH

                width: contentW + panelPad * 2
                height: Math.min(contentH, maxContentH) + panelPad * 2

                function tileWidth(i) {
                    const it = tiles.itemAt(i);
                    return it ? it.preferredWidth : Math.round(thumbH * 16 / 9) + tilePad * 2;
                }

                function relayout() {
                    const n = tiles.count;
                    if (n === 0) {
                        positions = []; rows = [];
                        contentW = 320; contentH = 120;
                        return;
                    }
                    const r = [];
                    let row = [], rowW = 0;
                    for (let i = 0; i < n; ++i) {
                        const w = tileWidth(i);
                        if (row.length && rowW + tileSpacing + w > maxContentW) {
                            r.push({ items: row, w: rowW });
                            row = []; rowW = 0;
                        }
                        rowW += (row.length ? tileSpacing : 0) + w;
                        row.push(i);
                    }
                    r.push({ items: row, w: rowW });

                    let maxW = 0;
                    for (const rr of r) maxW = Math.max(maxW, rr.w);

                    const pos = new Array(n);
                    let y = 0;
                    for (const rr of r) {
                        let x = Math.round((maxW - rr.w) / 2);   // centre each row
                        for (const i of rr.items) {
                            pos[i] = { x: x, y: y };
                            x += tileWidth(i) + tileSpacing;
                        }
                        y += tileH + tileSpacing;
                    }
                    positions = pos;
                    rows = r.map(rr => rr.items);
                    contentW = maxW;
                    contentH = y - tileSpacing;
                    ensureVisible();
                }

                function rowOf(i) {
                    for (let r = 0; r < rows.length; ++r)
                        if (rows[r].indexOf(i) !== -1) return r;
                    return 0;
                }

                function moveVertical(dir) {
                    if (rows.length < 2) return;
                    const cur = tabBox.currentIndex;
                    const target = rows[(rowOf(cur) + dir + rows.length) % rows.length];
                    const cx = positions[cur].x + tileWidth(cur) / 2;
                    let best = target[0], bestD = Infinity;
                    for (const i of target) {
                        const d = Math.abs(positions[i].x + tileWidth(i) / 2 - cx);
                        if (d < bestD) { bestD = d; best = i; }
                    }
                    tabBox.currentIndex = best;
                }

                function ensureVisible() {
                    const p = positions[tabBox.currentIndex];
                    if (!p) return;
                    if (p.y < flick.contentY)
                        flick.contentY = p.y;
                    else if (p.y + tileH > flick.contentY + flick.height)
                        flick.contentY = p.y + tileH - flick.height;
                }

                Connections {
                    target: tabBox
                    function onCurrentIndexChanged() { root.ensureVisible(); }
                }

                Keys.onPressed: (event) => {
                    const n = tiles.count;
                    if (n === 0) return;
                    if (event.key === Qt.Key_Left) {
                        tabBox.currentIndex = (tabBox.currentIndex - 1 + n) % n;
                    } else if (event.key === Qt.Key_Right) {
                        tabBox.currentIndex = (tabBox.currentIndex + 1) % n;
                    } else if (event.key === Qt.Key_Up) {
                        root.moveVertical(-1);
                    } else if (event.key === Qt.Key_Down) {
                        root.moveVertical(1);
                    } else {
                        return;
                    }
                    event.accepted = true;
                }

                // ---------- Panel ----------
                Rectangle {
                    anchors.fill: parent
                    radius: 8
                    color: root.panelColor
                    border.width: 1
                    border.color: root.panelBorder
                }

                Flickable {
                    id: flick
                    anchors.fill: parent
                    anchors.margins: root.panelPad
                    contentWidth: root.contentW
                    contentHeight: root.contentH
                    interactive: contentHeight > height
                    boundsBehavior: Flickable.StopAtBounds
                    clip: true

                    Repeater {
                        id: tiles
                        model: tabBox.model
                        onItemAdded: Qt.callLater(root.relayout)
                        onItemRemoved: Qt.callLater(root.relayout)

                        delegate: Item {
                            id: tile

                            readonly property bool selected: index === tabBox.currentIndex
                            readonly property real aspect: (thumb.implicitWidth > 0 && thumb.implicitHeight > 0)
                                                           ? thumb.implicitWidth / thumb.implicitHeight : 16 / 9
                            readonly property int preferredWidth:
                                Math.max(root.minThumbW, Math.round(root.thumbH * Math.min(aspect, root.maxAspect))) + root.tilePad * 2

                            width: preferredWidth
                            height: root.tileH
                            x: root.positions[index] ? root.positions[index].x : 0
                            y: root.positions[index] ? root.positions[index].y : 0
                            onPreferredWidthChanged: Qt.callLater(root.relayout)

                            Accessible.name: model.caption
                            Accessible.role: Accessible.ListItem

                            // Hover fill + selection outline
                            Rectangle {
                                anchors.fill: parent
                                radius: 8
                                color: (hover.containsMouse || tile.selected) ? root.hoverColor : "transparent"
                                border.width: tile.selected ? 3 : 0
                                border.color: root.selectColor
                            }

                            MouseArea {
                                id: hover
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: tabBox.model.activate(index)
                            }

                            // Header: icon + title (+ close button)
                            RowLayout {
                                id: header
                                anchors {
                                    top: parent.top
                                    left: parent.left
                                    right: parent.right
                                    topMargin: root.tilePad
                                    leftMargin: root.tilePad + 2
                                    rightMargin: root.tilePad
                                }
                                height: root.headerH
                                spacing: 8

                                Kirigami.Icon {
                                    source: model.icon
                                    Layout.preferredWidth: 20
                                    Layout.preferredHeight: 20
                                    Layout.alignment: Qt.AlignVCenter
                                }

                                Text {
                                    text: model.caption
                                    textFormat: Text.PlainText
                                    color: root.textColor
                                    font.family: Kirigami.Theme.defaultFont.family
                                    font.pixelSize: 13
                                    elide: Text.ElideRight
                                    verticalAlignment: Text.AlignVCenter
                                    Layout.fillWidth: true
                                    Layout.alignment: Qt.AlignVCenter
                                }

                                Rectangle {
                                    id: closeBtn
                                    visible: model.closeable && typeof tabBox.model.close !== "undefined"
                                             && (hover.containsMouse || closeArea.containsMouse)
                                    Layout.preferredWidth: 24
                                    Layout.preferredHeight: 24
                                    Layout.alignment: Qt.AlignVCenter
                                    radius: 4
                                    color: closeArea.containsMouse ? root.closeHover : "transparent"

                                    Kirigami.Icon {
                                        anchors.centerIn: parent
                                        width: 14; height: 14
                                        source: "window-close-symbolic"
                                        color: closeArea.containsMouse ? "#ffffff" : root.textColor
                                        isMask: true
                                    }

                                    MouseArea {
                                        id: closeArea
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        onClicked: tabBox.model.close(index)
                                    }
                                }
                            }

                            // Live window preview
                            Item {
                                anchors {
                                    top: header.bottom
                                    topMargin: 4
                                    left: parent.left
                                    right: parent.right
                                    bottom: parent.bottom
                                    leftMargin: root.tilePad
                                    rightMargin: root.tilePad
                                    bottomMargin: root.tilePad
                                }

                                KWin.WindowThumbnail {
                                    id: thumb
                                    anchors.fill: parent
                                    wId: windowId
                                }
                            }
                        }
                    }
                }

                Text {
                    anchors.centerIn: parent
                    visible: tiles.count === 0
                    text: i18ndc("kwin", "@info:placeholder no entries in the task switcher", "No open windows")
                    color: root.textColor
                    font.pixelSize: 14
                }

                Component.onCompleted: Qt.callLater(relayout)
            }

            onSceneGraphError: () => {
                // Intentionally blank: avoids a fatal error on graphics reset.
            }
        }
    }
}
