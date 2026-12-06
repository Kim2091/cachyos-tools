/*
    Firefox-style middle-click autoscroll, implemented inside KWin.

    SPDX-License-Identifier: GPL-2.0-or-later
*/
#pragma once

#include "plugin.h"

#include "core/inputdevice.h"
#include "input.h"
#include "input_event.h"

#include <KConfigWatcher>

#include <QElapsedTimer>
#include <QPointer>
#include <QSet>
#include <QTimer>

#include <memory>

namespace KWin
{
class Window;
}

class AutoscrollIndicator;

// A virtual pointer device that only ever emits scroll events.
class AutoscrollInputDevice : public KWin::InputDevice
{
    Q_OBJECT

public:
    QString name() const override;
    bool isEnabled() const override;
    void setEnabled(bool enabled) override;
    bool isKeyboard() const override;
    bool isPointer() const override;
    bool isTouchpad() const override;
    bool isTouch() const override;
    bool isTabletTool() const override;
    bool isTabletPad() const override;
    bool isTabletModeSwitch() const override;
    bool isLidSwitch() const override;
};

class AutoscrollFilter : public KWin::Plugin, public KWin::InputEventFilter
{
    Q_OBJECT

public:
    AutoscrollFilter();
    ~AutoscrollFilter() override;

    bool pointerButton(KWin::PointerButtonEvent *event) override;
    bool pointerMotion(KWin::PointerMotionEvent *event) override;
    bool pointerAxis(KWin::PointerAxisEvent *event) override;

private:
    void loadConfig();
    bool shouldStart(KWin::Window *window) const;
    void start(const QPointF &pos, KWin::Window *window);
    void beginPending(const QPointF &pos, KWin::Window *window);
    void cancelPending();
    void pendingToActive();
    void emitMiddle(KWin::PointerButtonState state);
    void syncPointerToClient();
    void stop();
    void frame();
    void emitAxis(KWin::PointerAxis axis, qreal delta);

    std::unique_ptr<AutoscrollInputDevice> m_device;
    std::unique_ptr<AutoscrollIndicator> m_indicator;
    KConfigWatcher::Ptr m_configWatcher;

    bool m_active = false;
    bool m_pending = false; // smart mode: middle is down, not yet decided between click and scroll
    QTimer m_longPressTimer;
    bool m_ignoreMouseEvents = false; // Firefox's _ignoreMouseEvents: true until first release or >10px movement
    QPointF m_anchor;
    QPointF m_cursor;
    QPointer<KWin::Window> m_window;
    QSet<quint32> m_swallow; // buttons whose release we must also eat
    QTimer m_frameTimer;
    QElapsedTimer m_clock;
    qint64 m_lastFrameMs = 0;
    qint64 m_startMs = 0;
    qreal m_errX = 0;
    qreal m_errY = 0;
    bool m_scrolledX = false;
    bool m_scrolledY = false;

    // settings ([Autoscroll] group in kwinrc)
    enum class Mode { Smart, Click };
    bool m_enabled = true;
    Mode m_mode = Mode::Smart;
    int m_longPressMs = 300;
    qreal m_speed = 1.0;
    QStringList m_exclude;
};
