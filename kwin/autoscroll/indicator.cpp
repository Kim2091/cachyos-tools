/*
    The round autoscroll indicator drawn at the click point.
    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include "indicator.h"

#include <QPainter>
#include <QPainterPath>
#include <QSurfaceFormat>

namespace
{
constexpr int Size = 40; // 32 px circle + room for the border, like Firefox's popup
constexpr qreal DeadZone = 12.0;
}

AutoscrollIndicator::AutoscrollIndicator()
{
    QSurfaceFormat format;
    format.setAlphaBufferSize(8);
    setFormat(format);
    setFlags(Qt::ToolTip | Qt::FramelessWindowHint | Qt::WindowTransparentForInput
             | Qt::WindowDoesNotAcceptFocus | Qt::BypassWindowManagerHint);
    resize(Size, Size);
}

void AutoscrollIndicator::showAt(const QPointF &center)
{
    m_dir = 0;
    setPosition(qRound(center.x() - Size / 2.0), qRound(center.y() - Size / 2.0));
    show();
    update();
}

void AutoscrollIndicator::setOffset(const QPointF &offset)
{
    int dir = 0;
    if (offset.y() < -DeadZone) dir |= 1;
    if (offset.y() > DeadZone) dir |= 2;
    if (offset.x() < -DeadZone) dir |= 4;
    if (offset.x() > DeadZone) dir |= 8;
    if (dir != m_dir) {
        m_dir = dir;
        update();
    }
}

void AutoscrollIndicator::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing);
    p.setCompositionMode(QPainter::CompositionMode_Source);
    p.fillRect(QRect(0, 0, width(), height()), Qt::transparent);
    p.setCompositionMode(QPainter::CompositionMode_SourceOver);

    const QPointF c(Size / 2.0, Size / 2.0);

    // circle
    p.setPen(QPen(QColor(0x8f, 0x8f, 0x9d), 1.0));
    p.setBrush(QColor(0xf9, 0xf9, 0xfb, 242));
    p.drawEllipse(c, 16, 16);

    // arrows
    const QColor idle(0x3a, 0x39, 0x44);
    const QColor lit(0x00, 0x60, 0xdf);
    struct Arrow {
        qreal dx, dy;
        int bit;
    };
    const Arrow arrows[] = {{0, -1, 1}, {0, 1, 2}, {-1, 0, 4}, {1, 0, 8}};
    p.setPen(Qt::NoPen);
    for (const Arrow &a : arrows) {
        const QPointF tip = c + QPointF(a.dx, a.dy) * 12;
        const QPointF base = c + QPointF(a.dx, a.dy) * 6;
        const QPointF perp(a.dy * 4, a.dx * 4);
        QPainterPath path;
        path.moveTo(tip);
        path.lineTo(base + perp);
        path.lineTo(base - perp);
        path.closeSubpath();
        p.setBrush((m_dir & a.bit) ? lit : idle);
        p.drawPath(path);
    }

    // centre dot
    p.setBrush(idle);
    p.drawEllipse(c, 2, 2);
}
