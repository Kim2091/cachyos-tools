/*
 Taskbar Preview Cycle for KWin (Plasma 6).

 Meta+1..9 activate taskbar entry N like Plasma's own shortcut, and when the
 app has several windows, a strip of their previews appears above the taskbar
 icon. Pressing the same key again steps through them. Click a preview to switch
 to that window, middle-click it to close the window.

 SPDX-License-Identifier: GPL-2.0-or-later
*/

import QtQuick
import QtQml.Models
import org.kde.kwin as KWin
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami

Item {
    id: root

    property var group: []          // windows of the app being cycled
    property var current: null      // currently active window in that group
    property bool shown: false
    property int shownEntry: 0      // taskbar entry the strip belongs to
    property var prevActive: null   // window focused before a plasmashell activation

    // Taskbar slot calibration, learned whenever plasmashell activates entry N:
    // slot k's icon centre = slotPos + (k - slotN) * pitch along the panel axis.
    property int slotN: 0
    property real slotPos: 0
    property real pitch: 0
    property bool slotVertical: false

    readonly property int thumbW: 260
    readonly property int thumbH: 160

    // Ask plasmashell to activate its own task manager entry; with
    // "Clicking grouped task: Cycles through tasks" this steps through the group
    // and keeps the real taskbar order.
    KWin.DBusCall {
        id: invoke
        service: "org.kde.kglobalaccel"
        path: "/component/plasmashell"
        dbusInterface: "org.kde.kglobalaccel.Component"
        method: "invokeShortcut"
    }

    Instantiator {
        model: 9
        delegate: KWin.ShortcutHandler {
            required property int index
            name: "Taskbar Preview Cycle " + (index + 1)
            text: "Activate task manager entry " + (index + 1) + " (with window previews)"
            sequence: "Meta+" + (index + 1)
            onActivated: root.trigger(index + 1)
        }
    }

    // Window between our D-Bus call and the activation it causes.
    Timer { id: armed; interval: 600 }
    // Long enough to reach the strip with the mouse. The pointer position is asked
    // for instead of relying on enter/leave events, which can go missing when the
    // strip shrinks under the pointer after a window was closed.
    Timer {
        id: hideTimer
        interval: 1500
        onTriggered: {
            if (root.pointerOnStrip()) restart();
            else root.shown = false;
        }
    }

    function pointerOnStrip() {
        const p = KWin.Workspace.cursorPos;
        return p.x >= dialog.x && p.x < dialog.x + dialog.width
            && p.y >= dialog.y && p.y < dialog.y + dialog.height;
    }

    function trigger(n) {
        // Repeat press while the strip is up: cycle locally, no plasmashell round trip.
        if (shown && n === shownEntry && group.length > 0) {
            const i = group.indexOf(current);
            current = group[(i + 1) % group.length];
            KWin.Workspace.activeWindow = current;
            hideTimer.restart();
            return;
        }
        shown = false;
        shownEntry = n;
        const a = KWin.Workspace.activeWindow;
        // Windows behaviour: pressing the key of the app that already has focus
        // only opens the strip; the next press switches.
        if (a && iconInSlot(a, n) && groupFor(a).length > 1) {
            showFor(a);
            return;
        }
        prevActive = a;
        armed.restart();
        invoke.arguments = ["activate task manager entry " + n];
        invoke.call();
    }

    function iconOf(w) {
        const g = w ? w.iconGeometry : null;
        return (g && g.width > 0) ? g : null;
    }

    function isVerticalPanel(icon, w) {
        const area = KWin.Workspace.clientArea(KWin.Workspace.MaximizeArea, w.output,
                                               KWin.Workspace.currentDesktop);
        return icon.x + icon.width < area.x + 16 || icon.x > area.x + area.width - 16;
    }

    function calibrate(n, w) {
        const icon = iconOf(w);
        if (!icon) return;
        slotVertical = isVerticalPanel(icon, w);
        slotN = n;
        slotPos = slotVertical ? icon.y + icon.height / 2 : icon.x + icon.width / 2;
        pitch = slotVertical ? icon.height : icon.width;
    }

    function iconInSlot(w, n) {
        const icon = iconOf(w);
        if (!icon || slotN === 0 || pitch <= 0) return false;
        const pos = slotVertical ? icon.y + icon.height / 2 : icon.x + icon.width / 2;
        return Math.abs(pos - (slotPos + (n - slotN) * pitch)) < pitch / 2;
    }

    function appKey(w) {
        return w.desktopFileName || w.resourceClass;
    }

    function onThisDesktop(w) {
        const ws = KWin.Workspace;
        const deskOk = w.onAllDesktops || w.desktops.indexOf(ws.currentDesktop) !== -1;
        const actOk = w.activities.length === 0 || w.activities.indexOf(ws.currentActivity) !== -1;
        return deskOk && actOk;
    }

    function groupFor(w) {
        const key = appKey(w);
        const all = KWin.Workspace.windows;
        const out = [];
        for (let i = 0; i < all.length; i++) {
            const c = all[i];
            if (c && c.normalWindow && !c.skipTaskbar && appKey(c) === key && onThisDesktop(c))
                out.push(c);
        }
        return out;
    }

    function showFor(w) {
        if (!w || !w.normalWindow) {
            shown = false;
            return;
        }
        const g = groupFor(w);
        if (g.length < 2) {
            shown = false;
            return;
        }
        dialog.area = KWin.Workspace.clientArea(KWin.Workspace.MaximizeArea,
                                                w.output,
                                                KWin.Workspace.currentDesktop);
        group = g;
        current = w;
        // Anchor to the taskbar icon (the task manager publishes it per window).
        let icon = w.iconGeometry;
        for (let i = 0; (!icon || icon.width <= 0) && i < g.length; i++)
            icon = g[i].iconGeometry;
        dialog.icon = (icon && icon.width > 0) ? Qt.rect(icon.x, icon.y, icon.width, icon.height)
                                               : Qt.rect(0, 0, 0, 0);
        shown = true;
        hideTimer.restart();
    }

    Connections {
        target: KWin.Workspace
        function onWindowActivated(w) {
            if (armed.running) {
                armed.stop();
                const a = root.prevActive;
                root.prevActive = null;
                // Entry N was the focused single window: plasmashell minimized it and
                // KWin focused some unrelated window. Entry N is `a`, not `w`.
                if (a && a !== w && a.minimized) {
                    root.calibrate(root.shownEntry, a);
                    root.shown = false;
                    return;
                }
                root.calibrate(root.shownEntry, w);
                // Calibration was missing/stale and plasmashell cycled inside the
                // already-focused app: undo the switch, just show the strip.
                if (a && w && a !== w && root.appKey(a) === root.appKey(w)
                        && root.groupFor(a).indexOf(w) !== -1) {
                    KWin.Workspace.activeWindow = a;
                    root.showFor(a);
                    return;
                }
                root.showFor(w);
            } else if (root.shown && root.group.indexOf(w) !== -1) {
                root.current = w;
            } else if (root.shown && !root.pointerOnStrip()) {
                root.shown = false;   // focus moved elsewhere
            }
        }
        function onWindowRemoved(w) {
            if (root.shown && root.group.indexOf(w) !== -1) {
                root.group = root.group.filter(c => c !== w);
                if (root.current === w) root.current = null;
                if (root.group.length === 0) root.shown = false;
                else hideTimer.restart();
            }
        }
    }

    PlasmaCore.Dialog {
        id: dialog
        visible: root.shown
        location: PlasmaCore.Types.Floating
        flags: Qt.ToolTip | Qt.X11BypassWindowManagerHint

        property rect area: Qt.rect(0, 0, 1920, 1080)
        property rect icon: Qt.rect(0, 0, 0, 0)
        readonly property bool hasIcon: icon.width > 0
        readonly property int gap: Kirigami.Units.smallSpacing
        // Panel side, guessed from where the icon sits relative to the work area.
        readonly property bool iconBelow: hasIcon && icon.y + icon.height / 2 > area.y + area.height / 2
        readonly property bool iconLeft: hasIcon && icon.x + icon.width < area.x + gap * 4
        readonly property bool iconRight: hasIcon && icon.x > area.x + area.width - gap * 4
        readonly property bool vertical: iconLeft || iconRight

        function clamp(v, lo, hi) { return Math.max(lo, Math.min(v, hi)); }

        x: !hasIcon ? area.x + Math.round((area.width - width) / 2)
           : iconLeft ? area.x + gap
           : iconRight ? area.x + area.width - width - gap
           : clamp(Math.round(icon.x + icon.width / 2 - width / 2), area.x + gap, area.x + area.width - width - gap)
        y: !hasIcon ? area.y + area.height - height - Kirigami.Units.gridUnit
           : vertical ? clamp(Math.round(icon.y + icon.height / 2 - height / 2), area.y + gap, area.y + area.height - height - gap)
           : iconBelow ? area.y + area.height - height - gap
           : area.y + gap

        mainItem: Row {
            spacing: Kirigami.Units.largeSpacing
            width: implicitWidth
            height: implicitHeight

            Repeater {
                model: root.group
                delegate: Item {
                    id: cell
                    required property var modelData
                    readonly property bool isCurrent: modelData === root.current
                    width: root.thumbW
                    height: root.thumbH + label.height + Kirigami.Units.smallSpacing * 3

                    Rectangle {
                        anchors.fill: parent
                        radius: Kirigami.Units.cornerRadius
                        color: cell.isCurrent ? Qt.alpha(Kirigami.Theme.highlightColor, 0.25)
                                              : (mouse.containsMouse ? Qt.alpha(Kirigami.Theme.highlightColor, 0.12) : "transparent")
                        border.width: cell.isCurrent ? 2 : 0
                        border.color: Kirigami.Theme.highlightColor
                    }

                    Item {
                        id: thumbBox
                        x: Kirigami.Units.smallSpacing
                        y: Kirigami.Units.smallSpacing
                        width: parent.width - 2 * Kirigami.Units.smallSpacing
                        height: root.thumbH - Kirigami.Units.smallSpacing

                        KWin.WindowThumbnail {
                            anchors.fill: parent
                            wId: cell.modelData.internalId
                        }
                        Kirigami.Icon {
                            anchors.centerIn: parent
                            width: Kirigami.Units.iconSizes.huge
                            height: width
                            source: cell.modelData.icon
                            visible: cell.modelData.minimized
                        }
                    }

                    Text {
                        id: label
                        anchors.top: thumbBox.bottom
                        anchors.topMargin: Kirigami.Units.smallSpacing
                        x: Kirigami.Units.smallSpacing
                        width: parent.width - 2 * Kirigami.Units.smallSpacing
                        text: cell.modelData.caption
                        elide: Text.ElideRight
                        horizontalAlignment: Text.AlignHCenter
                        color: Kirigami.Theme.textColor
                        font.bold: cell.isCurrent
                    }

                    MouseArea {
                        id: mouse
                        anchors.fill: parent
                        hoverEnabled: true
                        acceptedButtons: Qt.LeftButton | Qt.MiddleButton
                        onClicked: event => {
                            if (event.button === Qt.MiddleButton) {
                                // The strip stays up; the preview goes away once the
                                // window is really gone (it may ask to save first).
                                hideTimer.restart();
                                cell.modelData.closeWindow();
                                return;
                            }
                            root.shown = false;
                            KWin.Workspace.activeWindow = cell.modelData;
                        }
                    }
                }
            }
        }
    }
}
