/*
 Taskbar Preview Cycle for KWin (Plasma 6).

 Meta+1..9 activate taskbar entry N like Plasma's own shortcut, and when the
 app has several windows, a strip of their previews appears above the taskbar
 icon. Pressing the same key again steps through them. Click a preview to switch
 to to that window, middle-click it to close the window, or use the minimize,
 maximize and close buttons in its corner.

 The strip closes when Meta is released, unless the mouse was moved onto it.

 Resting the mouse on a taskbar icon shows the same strip, with media and volume
 controls when the app is playing something.

 SPDX-License-Identifier: GPL-2.0-or-later
*/

import QtQuick
import QtQml.Models
import org.kde.kwin as KWin
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents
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

    ScriptSettings { id: settings }

    // Hovering taskbar icons
    readonly property bool hoverEnabled: settings.showOnHover
    property bool byHover: false        // the strip was opened by the mouse
    property var hoverTarget: null      // window whose icon the mouse rests on
    property bool hoverMuted: false     // icon was clicked: stay away until the mouse leaves it
    property var plasmaTips: []         // Plasma's own tooltip windows

    // Media and volume of the app in the strip
    property var player: null
    property var mediaWindow: null      // the window that gets the controls
    property bool trackInTitle: false
    property var audio: noAudio
    readonly property var noAudio: ({app: "", ids: "", volume: 0, muted: false, badge: 0})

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
        interval: root.byHover ? 400 : 1500
        onTriggered: {
            if (root.pointerOnStrip() || (root.byHover && root.pointerOnOwnIcon())
                    || (!root.byHover && root.keysHeld)) restart();
            else root.shown = false;
        }
    }

    // While Meta is held (it usually still is after Meta+N), KWin treats clicks as
    // its own window actions (Meta+drag moves, Meta+middle-click lowers) and the
    // strip would never see them. Turn those off while the pointer is on the strip.
    // This only changes KWin's memory, not the saved settings.
    readonly property bool pointerOver: shown && pointerOnStrip()
    property var savedActions: null
    onPointerOverChanged: pointerOver ? suspendMetaClicks() : restoreMetaClicks()
    Component.onDestruction: {
        restoreMetaClicks();
        plasmaTips.forEach(t => t.opacity = 1);
    }
    // Starts the helper now, so it hears about unread counts from the beginning.
    Component.onCompleted: requestInfo()
    onShownChanged: if (!shown) byHover = false

    function suspendMetaClicks() {
        if (savedActions) return;
        savedActions = [KWin.Options.commandAll1, KWin.Options.commandAll2, KWin.Options.commandAll3];
        KWin.Options.commandAll1 = KWin.Options.MouseNothing;
        KWin.Options.commandAll2 = KWin.Options.MouseNothing;
        KWin.Options.commandAll3 = KWin.Options.MouseNothing;
    }

    function restoreMetaClicks() {
        if (!savedActions) return;
        KWin.Options.commandAll1 = savedActions[0];
        KWin.Options.commandAll2 = savedActions[1];
        KWin.Options.commandAll3 = savedActions[2];
        savedActions = null;
    }

    function isMaximized(w) {
        return w.maximizeMode === 3;   // both directions
    }

    function toggleMaximized(w) {
        const on = w.minimized ? true : !isMaximized(w);
        w.minimized = false;
        w.setMaximize(on, on);
        KWin.Workspace.activeWindow = w;
    }

    component StripButton: Rectangle {
        id: btn
        property string icon
        property string label
        property bool danger: false
        signal activated()

        property int iconSize: 16

        width: iconSize + 8
        height: width
        opacity: enabled ? 1 : 0.35
        radius: Kirigami.Units.cornerRadius
        color: !area.containsMouse ? "transparent"
               : danger ? "#c42b1c" : Qt.alpha(Kirigami.Theme.textColor, 0.2)
        Accessible.role: Accessible.Button
        Accessible.name: label

        Kirigami.Icon {
            anchors.centerIn: parent
            width: btn.iconSize
            height: width
            source: btn.icon
            isMask: true
            color: btn.danger && area.containsMouse ? "#ffffff" : Kirigami.Theme.textColor
        }
        // Left button only, so a middle-click here still reaches the preview.
        MouseArea {
            id: area
            anchors.fill: parent
            hoverEnabled: true
            onClicked: {
                hideTimer.restart();
                btn.activated();
            }
        }
    }

    function pointerOnStrip() {
        const p = KWin.Workspace.cursorPos;
        return p.x >= dialog.x && p.x < dialog.x + dialog.width
            && p.y >= dialog.y && p.y < dialog.y + dialog.height;
    }

    // ---- hovering taskbar icons ----

    // Icons don't reach the screen edge, but the mouse often rests there: across the
    // taskbar, its whole thickness counts.
    function iconUnder(g, p, taskbar) {
        if (!g || g.width <= 0) return false;
        const t = taskbar.frameGeometry;
        const inBar = g.x >= t.x && g.x < t.x + t.width && g.y >= t.y && g.y < t.y + t.height;
        return inBar && (t.width >= t.height ? p.x >= g.x && p.x < g.x + g.width
                                             : p.y >= g.y && p.y < g.y + g.height);
    }

    // The window (one of them) whose taskbar icon is under the pointer.
    function windowOfIconAt(p) {
        const top = KWin.Workspace.windowAt(p, 1)[0];
        if (!top || !top.dock) return null;   // something covers the taskbar
        const all = KWin.Workspace.windows;
        let found = null;
        for (let i = 0; i < all.length; i++) {
            const w = all[i];
            if (w && w.normalWindow && !w.skipTaskbar && iconUnder(w.iconGeometry, p, top) && onThisDesktop(w)) {
                if (w.active) return w;
                found = found || w;
            }
        }
        return found;
    }

    function pointerOnOwnIcon() {
        const w = windowOfIconAt(KWin.Workspace.cursorPos);
        return w !== null && group.indexOf(w) !== -1;
    }

    function checkHover() {
        const w = windowOfIconAt(KWin.Workspace.cursorPos);
        if (w === null) {
            hoverTarget = null;
            hoverMuted = false;
            hoverDelay.stop();
            if (shown && pointerOnStrip()) hideTimer.restart();
        } else if (hoverTarget === null || appKey(hoverTarget) !== appKey(w)) {
            hoverTarget = w;
            hoverMuted = false;
            if (shown && group.indexOf(w) === -1) openByHover();   // sliding along the taskbar
            else if (!shown) hoverDelay.restart();
        } else if (shown) {
            hideTimer.restart();
        }
        updatePlasmaTips();
    }

    function openByHover() {
        const w = windowOfIconAt(KWin.Workspace.cursorPos);
        if (!w || hoverMuted) return;
        byHover = true;
        shownEntry = 0;
        showFor(w, 1);
    }

    function dismissHover() {
        hoverDelay.stop();
        if (hoverTarget === null) return;
        hoverMuted = true;
        if (byHover) shown = false;
    }

    // Plasma has no switch that removes its own pane for open windows completely, so
    // make it invisible while the pointer is on the icon of an open window. Tooltips
    // of pinned apps, the clock and so on stay.
    function updatePlasmaTips() {
        if (plasmaTips.length === 0) return;
        const hide = hoverTarget !== null || (shown && pointerOnStrip());
        plasmaTips.forEach(t => t.opacity = hide ? 0 : 1);
    }

    Timer { id: hoverDelay; interval: 250; onTriggered: root.openByHover() }
    // The pointer moves hundreds of times a second; looking every 40 ms is enough.
    Timer { id: hoverPoll; interval: 40; onTriggered: root.checkHover() }
    Connections {
        target: KWin.Workspace
        enabled: root.hoverEnabled
        function onCursorPosChanged() {
            if (!hoverPoll.running) hoverPoll.start();
        }
        function onWindowAdded(w) {
            if (!w.resourceClass.includes("plasmashell")) return;
            if (w.tooltip) {
                root.plasmaTips = root.plasmaTips.concat([w]);
                root.updatePlasmaTips();
            } else if (w.popupWindow && root.hoverTarget !== null) {
                root.dismissHover();   // the icon's right-click menu
            }
        }
        function onWindowRemoved(w) {
            if (root.plasmaTips.indexOf(w) !== -1)
                root.plasmaTips = root.plasmaTips.filter(t => t !== w);
            if (root.hoverTarget === w) root.hoverTarget = null;
        }
    }

    // ---- media and volume ----

    Loader {
        id: players
        source: "PlayerSource.qml"
    }
    Connections {
        target: players.item
        function onPlayersChanged() { root.updatePlayer(); }
    }

    function updatePlayer() {
        player = null;
        trackInTitle = false;
        mediaWindow = group.length > 0 ? group[0] : null;
        if (!shown || !players.item) return;
        for (let i = 0; i < group.length && !player; i++)
            player = players.item.playerFor(appKey(group[i]), group[i].pid);
        const w = player && player.track ? group.find(c => c.caption.includes(player.track)) : undefined;
        if (w) {
            mediaWindow = w;
            trackInTitle = true;
        }
    }

    // Like Plasma: with several windows, or in a browser, the cover only replaces the
    // preview when the window title names the track. Otherwise it may be another tab.
    function showsCover(w) {
        return player && player.artUrl.toString() !== "" && w === mediaWindow
            && (trackInTitle || (group.length === 1 && !isBrowser(w)));
    }

    function isBrowser(w) {
        return /firefox|librewolf|waterfox|zen|chrom|brave|vivaldi|opera|edge|falkon|konqueror|epiphany|floorp/i.test(appKey(w));
    }

    component HelperCall: KWin.DBusCall {
        service: "io.github.Kim2091.TaskbarPreview"
        path: "/io/github/Kim2091/TaskbarPreview"
        dbusInterface: "io.github.Kim2091.TaskbarPreview"
    }
    HelperCall {
        id: infoCall
        method: "Info"
        onFinished: reply => {
            // Ignore answers about another app, or from before a volume change.
            if (!root.shown || root.group.length === 0 || volumeHold.running) return;
            const a = JSON.parse(reply[0]);
            if (a.app === root.appKey(root.group[0])) root.audio = a;
        }
    }
    HelperCall { id: volumeCall; method: "SetVolume" }
    HelperCall { id: muteCall; method: "SetMuted" }

    function requestInfo() {
        // Only text: numbers change type on the way to D-Bus.
        infoCall.arguments = [group.map(w => "" + w.pid).join(",") || "0",
                              group.length > 0 ? "" + appKey(group[0]) : ""];
        infoCall.call();
    }
    Timer { interval: 1000; repeat: true; running: root.shown; onTriggered: root.requestInfo() }
    Timer { id: volumeHold; interval: 500 }
    Timer {
        id: volumeSend   // at most one change every 60 ms while dragging
        property int percent: 0
        interval: 60
        onTriggered: {
            volumeCall.arguments = ["" + root.audio.ids, "" + percent];
            volumeCall.call();
        }
    }

    function setVolume(percent) {
        audio = Object.assign({}, audio, {volume: percent, muted: percent === 0});
        volumeHold.restart();
        hideTimer.restart();
        volumeSend.percent = percent;
        if (!volumeSend.running) volumeSend.start();
    }

    function toggleMuted() {
        const on = !audio.muted;
        audio = Object.assign({}, audio, {muted: on});
        volumeHold.restart();
        muteCall.arguments = ["" + audio.ids, on ? "1" : "0"];
        muteCall.call();
    }

    // ---- Meta+N ----

    // KWin doesn't tell scripts about released keys, so the helper answers this call
    // once Meta is up. Without the helper, the strip closes by itself after a moment.
    property bool keysHeld: false
    property bool releasedEarly: false  // let go before the window switch came through
    property point pointerStart         // where the mouse was when the keys were pressed
    HelperCall {
        id: releaseCall
        method: "WaitForRelease"
        onFinished: reply => {
            if (reply[0] === "held") call();   // still down, ask again
            else if (reply[0] === "released") root.keysReleased();
            else root.keysHeld = false;
        }
        onFailed: root.keysHeld = false
    }
    // Tapping Meta+N again soon after letting go continues to the next window.
    Timer { id: recentRelease; interval: 1500 }

    function keysReleased() {
        if (!keysHeld) return;
        keysHeld = false;
        recentRelease.restart();
        releasedEarly = !shown;
        if (byHover || !shown) return;
        // Moved onto the strip to use it: then it stays until the mouse leaves.
        const p = KWin.Workspace.cursorPos;
        const moved = Math.abs(p.x - pointerStart.x) + Math.abs(p.y - pointerStart.y) > 10;
        if (moved && pointerOnStrip()) hideTimer.restart();
        else shown = false;
    }

    function trigger(n) {
        if (!keysHeld) {
            keysHeld = true;
            pointerStart = KWin.Workspace.cursorPos;
            releaseCall.call();
        }
        // Repeat press while the strip is up: cycle locally, no plasmashell round trip.
        releasedEarly = false;
        if (!shown && n === shownEntry && recentRelease.running
                && group.indexOf(KWin.Workspace.activeWindow) !== -1)
            showFor(KWin.Workspace.activeWindow);
        if (shown && n === shownEntry && group.length > 0) {
            const i = group.indexOf(current);
            current = group[(i + 1) % group.length];
            KWin.Workspace.activeWindow = current;
            hideTimer.restart();
            return;
        }
        shown = false;
        hoverDelay.stop();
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

    function showFor(w, least = 2) {
        if (!w || !w.normalWindow) {
            shown = false;
            return;
        }
        const g = groupFor(w);
        if (g.length < least) {
            shown = false;
            return;
        }
        if (g[0] !== group[0] || g.length !== group.length) audio = noAudio;
        group = g;
        current = byHover ? (w.active ? w : null) : w;
        // Anchor to the taskbar icon (the task manager publishes it per window).
        let icon = w.iconGeometry;
        for (let i = 0; (!icon || icon.width <= 0) && i < g.length; i++)
            icon = g[i].iconGeometry;
        dialog.icon = (icon && icon.width > 0) ? Qt.rect(icon.x, icon.y, icon.width, icon.height)
                                               : Qt.rect(0, 0, 0, 0);
        // The screen the taskbar is on, which may not be the window's screen.
        const screen = dialog.hasIcon ? KWin.Workspace.screenAt(Qt.point(icon.x + icon.width / 2, icon.y + icon.height / 2))
                                      : null;
        dialog.area = KWin.Workspace.clientArea(KWin.Workspace.MaximizeArea,
                                                screen || w.output,
                                                KWin.Workspace.currentDesktop);
        if (releasedEarly && !byHover) {
            shown = false;
            return;
        }
        shown = true;
        updatePlayer();
        requestInfo();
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
            } else if (root.hoverTarget !== null && !root.pointerOnStrip()) {
                root.dismissHover();   // the icon was clicked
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
                root.updatePlayer();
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

        mainItem: Grid {
            spacing: Kirigami.Units.largeSpacing
            // Wrap onto more rows when the previews don't fit next to each other.
            columns: Math.max(1, Math.floor((dialog.area.width - Kirigami.Units.gridUnit * 2)
                                            / (root.thumbW + spacing)))
            width: implicitWidth
            height: implicitHeight

            Repeater {
                model: root.group
                delegate: Item {
                    id: cell
                    required property var modelData
                    readonly property bool isCurrent: modelData === root.current
                    // Read once: KWin doesn't announce changes to these.
                    property bool canMinimize: true
                    property bool canMaximize: true
                    Component.onCompleted: {
                        canMinimize = modelData.minimizable;
                        canMaximize = modelData.maximizable;
                    }
                    width: root.thumbW
                    readonly property bool hasMedia: modelData === root.mediaWindow && root.player !== null
                    readonly property bool hasVolume: modelData === root.mediaWindow && root.audio.ids !== ""
                    height: root.thumbH + header.height + Kirigami.Units.smallSpacing * 3 + controls.height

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
                        anchors.top: header.bottom
                        anchors.topMargin: Kirigami.Units.smallSpacing
                        width: parent.width - 2 * Kirigami.Units.smallSpacing
                        height: root.thumbH - Kirigami.Units.smallSpacing

                        readonly property bool showsCover: root.showsCover(cell.modelData) && cover.status !== Image.Error

                        KWin.WindowThumbnail {
                            anchors.fill: parent
                            wId: cell.modelData.internalId
                            visible: !thumbBox.showsCover
                        }
                        Image {
                            id: cover
                            anchors.fill: parent
                            visible: thumbBox.showsCover
                            source: root.showsCover(cell.modelData) ? root.player.artUrl : ""
                            sourceSize: Qt.size(width * 2, height * 2)
                            fillMode: Image.PreserveAspectFit
                            asynchronous: true
                        }
                        Kirigami.Icon {
                            anchors.centerIn: parent
                            width: Kirigami.Units.iconSizes.huge
                            height: width
                            source: cell.modelData.icon
                            visible: cell.modelData.minimized && !thumbBox.showsCover
                        }
                    }

                    MouseArea {
                        id: mouse
                        anchors.fill: parent
                        hoverEnabled: true
                        acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
                        onClicked: event => {
                            if (event.button === Qt.MiddleButton) {
                                // The strip stays up; the preview goes away once the
                                // window is really gone (it may ask to save first).
                                hideTimer.restart();
                                cell.modelData.closeWindow();
                                return;
                            }
                            const w = cell.modelData;
                            root.shown = false;
                            KWin.Workspace.activeWindow = w;
                            if (event.button === Qt.RightButton)
                                KWin.Workspace.slotWindowOperations();   // KWin's window menu
                        }
                    }

                    // Above the MouseArea, so the buttons get their own clicks.
                    Item {
                        id: header
                        x: Kirigami.Units.smallSpacing
                        y: Kirigami.Units.smallSpacing
                        width: parent.width - 2 * Kirigami.Units.smallSpacing
                        height: 24

                        Text {
                            anchors.left: parent.left
                            anchors.leftMargin: Kirigami.Units.smallSpacing
                            anchors.right: buttons.left
                            anchors.rightMargin: Kirigami.Units.smallSpacing
                            anchors.verticalCenter: parent.verticalCenter
                            text: cell.modelData.caption
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: Kirigami.Theme.textColor
                            font.bold: cell.isCurrent
                        }
                        Row {
                            id: buttons
                            anchors.right: parent.right
                            Rectangle {   // unread count
                                visible: root.audio.badge > 0 && cell.modelData === root.group[0]
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(height, count.implicitWidth + 10)
                                height: 18
                                radius: 9
                                color: Kirigami.Theme.highlightColor
                                Text {
                                    id: count
                                    anchors.centerIn: parent
                                    text: root.audio.badge
                                    font: Kirigami.Theme.smallFont
                                    color: Kirigami.Theme.highlightedTextColor
                                }
                            }
                            StripButton {
                                visible: cell.canMinimize
                                icon: cell.modelData.minimized ? "window-restore-symbolic" : "window-minimize-symbolic"
                                label: cell.modelData.minimized ? "Restore" : "Minimize"
                                onActivated: cell.modelData.minimized = !cell.modelData.minimized
                            }
                            StripButton {
                                readonly property bool maximized: root.isMaximized(cell.modelData)
                                visible: cell.canMaximize
                                icon: maximized ? "window-restore-symbolic" : "window-maximize-symbolic"
                                label: maximized ? "Restore size" : "Maximize"
                                onActivated: root.toggleMaximized(cell.modelData)
                            }
                            StripButton {
                                visible: cell.modelData.closeable
                                danger: true
                                icon: "window-close-symbolic"
                                label: "Close"
                                onActivated: cell.modelData.closeWindow()
                            }
                        }
                    }

                    Column {
                        id: controls
                        x: Kirigami.Units.smallSpacing * 2
                        anchors.top: thumbBox.bottom
                        anchors.topMargin: Kirigami.Units.smallSpacing
                        width: parent.width - 2 * x
                        bottomPadding: height > 0 ? Kirigami.Units.smallSpacing : 0

                        Item {
                            visible: cell.hasMedia
                            width: parent.width
                            height: visible ? 40 : 0
                            MouseArea { anchors.fill: parent }   // a near miss shouldn't switch windows

                            Column {
                                anchors.left: parent.left
                                anchors.right: mediaButtons.left
                                anchors.rightMargin: Kirigami.Units.smallSpacing
                                anchors.verticalCenter: parent.verticalCenter
                                Text {
                                    width: parent.width
                                    text: root.player ? root.player.track : ""
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    color: Kirigami.Theme.textColor
                                }
                                Text {
                                    width: parent.width
                                    visible: text !== ""
                                    text: root.player ? root.player.artist : ""
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    font: Kirigami.Theme.smallFont
                                    opacity: 0.75
                                    color: Kirigami.Theme.textColor
                                }
                            }
                            Row {
                                id: mediaButtons
                                readonly property bool playing: root.player !== null && players.item.isPlaying(root.player)
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                StripButton {
                                    iconSize: 22
                                    icon: "media-skip-backward-symbolic"
                                    label: "Previous track"
                                    enabled: root.player !== null && root.player.canGoPrevious
                                    onActivated: root.player.Previous()
                                }
                                StripButton {
                                    iconSize: 22
                                    icon: mediaButtons.playing ? "media-playback-pause-symbolic" : "media-playback-start-symbolic"
                                    label: mediaButtons.playing ? "Pause" : "Play"
                                    enabled: root.player !== null && (mediaButtons.playing ? root.player.canPause : root.player.canPlay)
                                    onActivated: mediaButtons.playing ? root.player.Pause() : root.player.Play()
                                }
                                StripButton {
                                    iconSize: 22
                                    icon: "media-skip-forward-symbolic"
                                    label: "Next track"
                                    enabled: root.player !== null && root.player.canGoNext
                                    onActivated: root.player.Next()
                                }
                            }
                        }

                        Item {
                            visible: cell.hasVolume
                            width: parent.width
                            height: visible ? 28 : 0
                            MouseArea { anchors.fill: parent }   // a near miss shouldn't switch windows

                            StripButton {
                                id: muteButton
                                anchors.verticalCenter: parent.verticalCenter
                                icon: root.audio.muted ? "audio-volume-muted-symbolic"
                                      : root.audio.volume <= 25 ? "audio-volume-low-symbolic"
                                      : root.audio.volume <= 75 ? "audio-volume-medium-symbolic" : "audio-volume-high-symbolic"
                                label: root.audio.muted ? "Unmute" : "Mute"
                                onActivated: root.toggleMuted()
                            }
                            PlasmaComponents.Slider {
                                id: slider
                                anchors.left: muteButton.right
                                anchors.right: percent.left
                                anchors.margins: Kirigami.Units.smallSpacing
                                anchors.verticalCenter: parent.verticalCenter
                                from: 0
                                to: 100
                                stepSize: 1
                                opacity: root.audio.muted ? 0.5 : 1
                                Accessible.name: "Volume"
                                onMoved: root.setVolume(Math.round(value))
                                Binding on value {
                                    value: Math.min(100, root.audio.volume)
                                    when: !slider.pressed
                                    restoreMode: Binding.RestoreNone
                                }
                            }
                            Text {
                                id: percent
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                width: widest.advanceWidth
                                horizontalAlignment: Text.AlignRight
                                text: root.audio.volume + "%"
                                color: Kirigami.Theme.textColor
                                TextMetrics { id: widest; font: percent.font; text: "100%" }
                            }
                        }
                    }
                }
            }
        }
    }
}
