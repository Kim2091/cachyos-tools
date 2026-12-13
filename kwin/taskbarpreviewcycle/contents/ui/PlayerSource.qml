/*
 Finds the media player that belongs to a window.

 Kept apart from main.qml because it uses a private Plasma module: if a Plasma
 update changes that module, only the media controls go away.

 SPDX-License-Identifier: GPL-2.0-or-later
*/

import QtQuick
import org.kde.plasma.private.mpris as Mpris

Item {
    id: source
    signal playersChanged()

    Mpris.Mpris2Model {
        id: mpris
        onRowsInserted: source.playersChanged()
        onRowsRemoved: source.playersChanged()
    }

    function playerFor(appId, pid) {
        return mpris.playerForLauncherUrl("applications:" + appId + ".desktop", pid);
    }

    function isPlaying(player) {
        return player.playbackStatus === Mpris.PlaybackStatus.Playing;
    }
}
