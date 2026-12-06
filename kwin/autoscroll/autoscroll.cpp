/*
    Firefox-style middle-click autoscroll, implemented inside KWin.

    Behaviour mirrors Firefox (toolkit/actors/AutoScrollChild.sys.mjs and
    toolkit/content/widgets/browser-custom-element.mjs):
      * "click" mode: middle click (no movement) -> autoscroll toggles on
      * "smart" mode (default): a quick middle click goes to the app as
        normal; press and hold still (LongPressMs) then release -> toggles on
      * middle press + move > 10 px, then release -> scrolls while held
      * speed: v = d / 12 ; px per 20 ms = v*sqrt(v) - 1  (|v| > 1)
      * any click ends it; the scroll wheel ends it (after a 500 ms grace period)

    Because this runs inside the compositor:
      * the app never sees pointer motion while autoscrolling, so it keeps
        scrolling the widget you clicked on even as the cursor moves;
      * a phantom button held on our own virtual device keeps KWin's pointer
        focus on the starting window (like during a drag), so it keeps
        scrolling even when the cursor leaves the window, like Firefox;
      * clicks outside the starting window end autoscroll and go through;
      * games (locked/confined pointer) and fullscreen windows are skipped;
      * KWin's own scroll cursors are used (same as on-button scrolling).

    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include "autoscroll.h"
#include "indicator.h"

#include "pointer_input.h"
#include "wayland/seat.h"
#include "wayland_server.h"
#include "window.h"

#include <KConfigGroup>
#include <KSharedConfig>

#include <linux/input-event-codes.h>

#include <cmath>

namespace
{
constexpr qreal BaseSpeed = 12.0; // Firefox: baseSpeed
constexpr qreal Snap = 10.0; // Firefox: _AUTOSCROLL_SNAP
constexpr qint64 MaxTimeDeltaMs = 100; // Firefox: maxTimeDelta
constexpr qint64 WheelCooldownMs = 500; // Firefox: apz.autoscroll.scroll_wheel_cooldown
constexpr int FrameIntervalMs = 7; // ~144 Hz
constexpr quint32 HoldButton = BTN_TASK; // phantom button; never reaches apps

std::chrono::microseconds now()
{
    return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch());
}
}

// ---------------------------------------------------------------- device

QString AutoscrollInputDevice::name() const
{
    return QStringLiteral("Autoscroll virtual device");
}
bool AutoscrollInputDevice::isEnabled() const
{
    return true;
}
void AutoscrollInputDevice::setEnabled(bool)
{
}
bool AutoscrollInputDevice::isKeyboard() const
{
    return false;
}
bool AutoscrollInputDevice::isPointer() const
{
    return true;
}
bool AutoscrollInputDevice::isTouchpad() const
{
    return false;
}
bool AutoscrollInputDevice::isTouch() const
{
    return false;
}
bool AutoscrollInputDevice::isTabletTool() const
{
    return false;
}
bool AutoscrollInputDevice::isTabletPad() const
{
    return false;
}
bool AutoscrollInputDevice::isTabletModeSwitch() const
{
    return false;
}
bool AutoscrollInputDevice::isLidSwitch() const
{
    return false;
}

// ---------------------------------------------------------------- filter

// Runs after the lock screen, screen edges, Alt+Tab, global shortcuts,
// effects, popups, window decorations and window actions; before events are
// forwarded to apps.
AutoscrollFilter::AutoscrollFilter()
    : KWin::Plugin()
    , KWin::InputEventFilter(KWin::InputFilterOrder::InternalWindow)
    , m_device(std::make_unique<AutoscrollInputDevice>())
    , m_configWatcher(KConfigWatcher::create(KSharedConfig::openConfig(QStringLiteral("kwinrc"))))
{
    loadConfig();
    connect(m_configWatcher.get(), &KConfigWatcher::configChanged, this, [this](const KConfigGroup &group) {
        if (group.name() == QLatin1String("Autoscroll")) {
            loadConfig();
        }
    });

    m_clock.start();
    m_frameTimer.setTimerType(Qt::PreciseTimer);
    m_frameTimer.setInterval(FrameIntervalMs);
    connect(&m_frameTimer, &QTimer::timeout, this, &AutoscrollFilter::frame);

    m_longPressTimer.setSingleShot(true);
    connect(&m_longPressTimer, &QTimer::timeout, this, [this] {
        // smart mode: held still long enough -> releasing will leave autoscroll on
        if (m_pending) {
            pendingToActive();
        }
    });

    KWin::input()->addInputDevice(m_device.get());
    KWin::input()->installInputEventFilter(this);
    qInfo("kwin-autoscroll 1.0.0: loaded (mode=%s, enabled=%d)", m_mode == Mode::Smart ? "smart" : "click", m_enabled);
}

AutoscrollFilter::~AutoscrollFilter()
{
    m_frameTimer.stop();
    if (KWin::input()) {
        KWin::input()->uninstallInputEventFilter(this);
        KWin::input()->removeInputDevice(m_device.get());
    }
}

void AutoscrollFilter::loadConfig()
{
    const KConfigGroup group = m_configWatcher->config()->group(QStringLiteral("Autoscroll"));
    m_enabled = group.readEntry("Enabled", true);
    m_mode = group.readEntry("Mode", QStringLiteral("smart")) == QLatin1String("click") ? Mode::Click : Mode::Smart;
    m_longPressMs = std::clamp(group.readEntry("LongPressMs", 300), 100, 2000);
    m_speed = std::clamp(group.readEntry("Speed", 1.0), 0.1, 10.0);
    m_exclude = group.readEntry("ExcludedApps",
                                QStringList{QStringLiteral("firefox"), QStringLiteral("org.mozilla.firefox"),
                                            QStringLiteral("librewolf"), QStringLiteral("io.gitlab.librewolf-community"),
                                            QStringLiteral("plasmashell"), QStringLiteral("org.kde.plasmashell"),
                                            QStringLiteral("krunner"), QStringLiteral("org.kde.krunner")});
    if (!m_enabled) {
        // Turned off while in use: finish cleanly. (A pending middle press
        // that never reaches the app is harmless; its release is still eaten.)
        if (m_pending) {
            cancelPending();
        }
        stop();
    }
}

bool AutoscrollFilter::shouldStart(KWin::Window *window) const
{
    if (!window || window->isInternal() || window->isDesktop() || window->isDock() || window->isFullScreen()) {
        return false;
    }
    KWin::PointerInputRedirection *pointer = KWin::input()->pointer();
    if (pointer->isConstrained() || pointer->decoration()) { // games with locked pointer / title bars
        return false;
    }
    return !m_exclude.contains(window->resourceClass(), Qt::CaseInsensitive);
}

bool AutoscrollFilter::pointerButton(KWin::PointerButtonEvent *event)
{
    if (event->device == m_device.get()) {
        // Our phantom hold button is eaten (KWin tracks it, apps never see it).
        // Middle clicks we replay in smart mode go through to the app.
        return event->nativeButton == HoldButton;
    }
    const quint32 button = event->nativeButton;
    const bool pressed = event->state == KWin::PointerButtonState::Pressed;

    if (m_pending) {
        if (!pressed && button == BTN_MIDDLE) {
            // Smart mode, quick click: give the app its normal middle click
            // (close tab, open link in new tab, paste...).
            cancelPending();
            m_swallow.remove(BTN_MIDDLE);
            emitMiddle(KWin::PointerButtonState::Pressed);
            emitMiddle(KWin::PointerButtonState::Released);
            syncPointerToClient();
            return true;
        }
        if (pressed) {
            // Another button while middle is held: deliver the middle press
            // first, then this one; middle's own release will go through too.
            cancelPending();
            m_swallow.remove(BTN_MIDDLE);
            emitMiddle(KWin::PointerButtonState::Pressed);
            syncPointerToClient();
            return false;
        }
    }

    if (m_active) {
        if (pressed) {
            // Any press ends autoscroll. Inside the starting window the click is
            // eaten (like Firefox); anywhere else it goes through as normal.
            const bool outside = KWin::input()->findToplevel(event->position) != m_window;
            stop();
            if (outside) {
                // focus was held on the starting window; move it to what's
                // actually under the cursor before this click is delivered
                KWin::input()->pointer()->update();
                return false;
            }
            m_swallow.insert(button);
            return true;
        }
        if (button == BTN_MIDDLE) {
            if (m_ignoreMouseEvents) {
                m_ignoreMouseEvents = false; // end of the starting click: stay on (toggle mode)
            } else {
                stop(); // end of a press-and-drag
            }
        }
    }

    if (!pressed && m_swallow.remove(button)) {
        return true;
    }

    if (pressed && button == BTN_MIDDLE && !m_active && !m_pending && m_enabled) {
        KWin::Window *window = KWin::input()->findToplevel(event->position);
        if (shouldStart(window)) {
            if (m_mode == Mode::Click) {
                start(event->position, window); // Firefox: click toggles autoscroll
            } else {
                beginPending(event->position, window); // wait: click, drag or long press?
            }
            m_swallow.insert(button);
            return true;
        }
    }
    return false;
}

void AutoscrollFilter::beginPending(const QPointF &pos, KWin::Window *window)
{
    m_pending = true;
    m_anchor = m_cursor = pos;
    m_window = window;
    m_longPressTimer.start(m_longPressMs);
}

void AutoscrollFilter::cancelPending()
{
    m_pending = false;
    m_longPressTimer.stop();
}

void AutoscrollFilter::pendingToActive()
{
    cancelPending();
    if (!m_window) {
        return; // window closed meanwhile
    }
    const QPointF cursor = m_cursor;
    start(m_anchor, m_window);
    m_cursor = cursor;
}

void AutoscrollFilter::emitMiddle(KWin::PointerButtonState state)
{
    Q_EMIT m_device->pointerButtonChanged(BTN_MIDDLE, state, now(), m_device.get());
    Q_EMIT m_device->pointerFrame(m_device.get());
}

void AutoscrollFilter::syncPointerToClient()
{
    // The app hasn't been told about pointer motion for a while; tell it
    // where the pointer really is now, so the next click lands correctly.
    if (auto server = KWin::waylandServer()) {
        server->seat()->notifyPointerMotion(KWin::input()->pointer()->pos());
        server->seat()->notifyPointerFrame();
    }
}

bool AutoscrollFilter::pointerMotion(KWin::PointerMotionEvent *event)
{
    if (m_pending) {
        m_cursor = event->position;
        const QPointF d = m_cursor - m_anchor;
        if (std::abs(d.x()) > Snap || std::abs(d.y()) > Snap) {
            // Smart mode: middle press + drag -> scroll while held.
            pendingToActive();
            m_ignoreMouseEvents = false; // so releasing middle ends it
            if (m_indicator) {
                m_indicator->setOffset(d);
            }
        }
        return true; // keep the app's pointer at the press point (for a replayed click, or scrolling)
    }
    if (!m_active) {
        return false;
    }
    m_cursor = event->position;
    const QPointF d = m_cursor - m_anchor;
    if (std::abs(d.x()) > Snap || std::abs(d.y()) > Snap) {
        m_ignoreMouseEvents = false;
    }
    if (m_indicator) {
        m_indicator->setOffset(d);
    }
    // Don't tell the app the pointer moved, so it keeps scrolling the widget
    // that was clicked.
    return true;
}

bool AutoscrollFilter::pointerAxis(KWin::PointerAxisEvent *event)
{
    if (!m_active || event->device == m_device.get()) {
        return false;
    }
    // A real scroll wheel ends autoscroll (after a short grace period) and is eaten.
    if (m_clock.elapsed() - m_startMs > WheelCooldownMs) {
        stop();
    }
    return true;
}

static qreal accelerate(qreal curr, qreal start, qreal speedMultiplier)
{
    // Firefox AutoScrollChild.accelerate()
    const qreal speed = std::max<qreal>(1.0, BaseSpeed / speedMultiplier);
    const qreal val = (curr - start) / speed;
    if (val > 1) {
        return val * std::sqrt(val) - 1;
    }
    if (val < -1) {
        return val * std::sqrt(-val) + 1;
    }
    return 0;
}

void AutoscrollFilter::start(const QPointF &pos, KWin::Window *window)
{
    m_active = true;
    m_ignoreMouseEvents = true;
    m_anchor = m_cursor = pos;
    m_window = window;
    m_errX = m_errY = 0;
    m_scrolledX = m_scrolledY = false;
    m_startMs = m_lastFrameMs = m_clock.elapsed();

    if (!m_indicator) {
        m_indicator = std::make_unique<AutoscrollIndicator>();
    }
    m_indicator->showAt(pos);
    m_frameTimer.start();

    // Hold the phantom button so pointer focus stays on this window.
    Q_EMIT m_device->pointerButtonChanged(HoldButton, KWin::PointerButtonState::Pressed, now(), m_device.get());
    Q_EMIT m_device->pointerFrame(m_device.get());
}

void AutoscrollFilter::stop()
{
    if (!m_active) {
        return;
    }
    m_active = false;
    m_frameTimer.stop();
    if (m_indicator) {
        m_indicator->hide();
    }
    // Finish the scroll gesture (also restores the normal cursor).
    if (m_scrolledX) {
        emitAxis(KWin::PointerAxis::Horizontal, 0);
    }
    if (m_scrolledY) {
        emitAxis(KWin::PointerAxis::Vertical, 0);
    }
    if (m_scrolledX || m_scrolledY) {
        Q_EMIT m_device->pointerFrame(m_device.get());
    }
    m_scrolledX = m_scrolledY = false;

    Q_EMIT m_device->pointerButtonChanged(HoldButton, KWin::PointerButtonState::Released, now(), m_device.get());
    Q_EMIT m_device->pointerFrame(m_device.get());

    syncPointerToClient();
    m_window.clear();
}

void AutoscrollFilter::emitAxis(KWin::PointerAxis axis, qreal delta)
{
    Q_EMIT m_device->pointerAxisChanged(axis, delta, 0, KWin::PointerAxisSource::Continuous,
                                        false, /*autoscroll=*/true, now(), m_device.get());
}

void AutoscrollFilter::frame()
{
    if (!m_active) {
        return;
    }
    if (!m_window) { // the window closed
        stop();
        return;
    }

    const qint64 t = m_clock.elapsed();
    const qint64 dt = std::min(MaxTimeDeltaMs, t - m_lastFrameMs);
    m_lastFrameMs = t;

    const qreal timeCompensation = dt / 20.0; // Firefox scrolled accelerate() px every 20 ms
    m_errX += accelerate(m_cursor.x(), m_anchor.x(), m_speed) * timeCompensation;
    m_errY += accelerate(m_cursor.y(), m_anchor.y(), m_speed) * timeCompensation;
    const qreal stepX = std::trunc(m_errX);
    const qreal stepY = std::trunc(m_errY);
    m_errX -= stepX;
    m_errY -= stepY;

    if (stepX != 0) {
        emitAxis(KWin::PointerAxis::Horizontal, stepX);
        m_scrolledX = true;
    }
    if (stepY != 0) {
        emitAxis(KWin::PointerAxis::Vertical, stepY);
        m_scrolledY = true;
    }
    if (stepX != 0 || stepY != 0) {
        Q_EMIT m_device->pointerFrame(m_device.get());
    }
}
