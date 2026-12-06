/*
    The round autoscroll indicator drawn at the click point.
    SPDX-License-Identifier: GPL-2.0-or-later
*/
#pragma once

#include <QRasterWindow>

class AutoscrollIndicator : public QRasterWindow
{
    Q_OBJECT

public:
    AutoscrollIndicator();

    void showAt(const QPointF &center);
    void setOffset(const QPointF &offset); // cursor position relative to the anchor

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    int m_dir = 0; // bit flags: 1 up, 2 down, 4 left, 8 right
};
