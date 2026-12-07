"""Vector icons for the desktop UI.

The application must not depend on emoji fonts: their glyph coverage differs
between Windows, macOS and Linux, and a missing glyph shows as tofu. These
icons are painted with Qt primitives at the device pixel ratio requested by
the caller and cached as QIcon objects, so the visual language stays the same
on every platform.
"""
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


@lru_cache(maxsize=256)
def icon(name, color="#6b7280", size=20, dpr=1.0) -> QIcon:
    """Return a small, platform-independent vector icon.

    Unknown names produce an empty icon instead of raising into a paint path.
    """
    name = str(name or "info")
    try:
        dpr = max(1.0, float(dpr))
    except (TypeError, ValueError):
        dpr = 1.0
    px = max(12, int(size))
    pm = QPixmap(QSize(int(px * dpr), int(px * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    stroke = QPen(QColor(color), max(1.4, px * 0.07))
    stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(stroke)

    def path(points, close=True):
        pp = QPainterPath()
        pp.moveTo(*points[0])
        for pt in points[1:]:
            pp.lineTo(*pt)
        if close:
            pp.closeSubpath()
        return pp

    def u(v):
        return v * px / 24.0

    r = u
    try:
        if name == "calendar":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawRoundedRect(QRectF(r(3), r(5), r(18), r(16)), r(3), r(3))
            p.setBrush(QColor(color))
            p.drawLine(QPointF(r(3), r(10), ), QPointF(r(21), r(10)))
            for x in (8, 16):
                p.drawLine(QPointF(r(x), r(3)), QPointF(r(x), r(7)))
            for x, y in ((8, 14), (13, 14), (18, 14), (8, 18), (13, 18)):
                p.drawEllipse(QRectF(r(x - 1), r(y - 1), r(2), r(2)))
        elif name in ("gallery", "photo"):
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawRoundedRect(QRectF(r(3), r(4), r(18), r(16)), r(3), r(3))
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(r(7), r(8), r(3), r(3)))
            p.drawPath(path([(r(4), r(18)), (r(10), r(12)),
                             (r(14), r(16)), (r(17), r(13)), (r(21), r(18))]))
        elif name == "organize":
            p.drawRect(QRectF(r(3), r(4), r(7), r(6)))
            p.drawRect(QRectF(r(14), r(4), r(7), r(6)))
            p.drawRect(QRectF(r(3), r(14), r(7), r(6)))
            p.drawRect(QRectF(r(14), r(14), r(7), r(6)))
        elif name == "map":
            p.setBrush(QColor(0, 0, 0, 0))
            pp = QPainterPath()
            pp.moveTo(r(12), r(22))
            pp.cubicTo(r(10), r(18), r(4), r(12), r(4), r(8))
            pp.cubicTo(r(4), r(2), r(20), r(2), r(20), r(8))
            pp.cubicTo(r(20), r(12), r(14), r(18), r(12), r(22))
            p.drawPath(pp)
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(r(9), r(6), r(6), r(6)))
        elif name == "settings":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(r(7), r(7), r(10), r(10)))
            p.drawEllipse(QRectF(r(10), r(10), r(4), r(4)))
            for i in range(8):
                import math
                a = i * math.pi / 4
                x1, y1 = r(12 + math.cos(a) * 7), r(12 + math.sin(a) * 7)
                x2, y2 = r(12 + math.cos(a) * 10), r(12 + math.sin(a) * 10)
                p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        elif name == "help":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(r(3), r(3), r(18), r(18)))
            p.setBrush(QColor(color))
            pp = QPainterPath()
            pp.moveTo(r(9), r(9))
            pp.cubicTo(r(10), r(5), r(16), r(6), r(16), r(10))
            pp.cubicTo(r(16), r(13), r(12), r(13), r(12), r(16))
            p.drawPath(pp)
            p.drawEllipse(QRectF(r(11), r(19), r(2), r(2)))
        elif name == "info":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(r(3), r(3), r(18), r(18)))
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(r(11), r(6), r(2), r(2)))
            p.drawRoundedRect(QRectF(r(10.5), r(10), r(3), r(8)), r(1), r(1))
        elif name == "add_folder":
            p.drawPath(path([(r(2), r(6)), (r(9), r(6)), (r(12), r(9)),
                             (r(22), r(9)), (r(22), r(20)), (r(2), r(20))]))
            p.setBrush(QColor(255, 255, 255, 180))
            p.drawRoundedRect(QRectF(r(9), r(12), r(8), r(5)), r(1), r(1))
        elif name == "refresh":
            p.setBrush(QColor(0, 0, 0, 0))
            pp = QPainterPath()
            pp.arcMoveTo(QRectF(r(4), r(4), r(16), r(16)), 45)
            pp.arcTo(QRectF(r(4), r(4), r(16), r(16)), 315, 250)
            p.drawPath(pp)
            p.drawPath(path([(r(4), r(4)), (r(5), r(10)), (r(11), r(8))]))
        elif name in ("paste", "copy"):
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawRoundedRect(QRectF(r(7), r(7), r(14), r(14)), r(2), r(2))
            p.drawRoundedRect(QRectF(r(3), r(3), r(10), r(8)), r(2), r(2))
        elif name == "close":
            p.drawLine(QPointF(r(5), r(5)), QPointF(r(19), r(19)))
            p.drawLine(QPointF(r(19), r(5)), QPointF(r(5), r(19)))
        elif name == "cut":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(r(5), r(5), r(6), r(6)))
            p.drawEllipse(QRectF(r(14), r(14), r(6), r(6)))
            p.drawLine(QPointF(r(9), r(10)), QPointF(r(18), r(20)))
            p.drawLine(QPointF(r(10), r(9)), QPointF(r(20), r(18)))
        elif name == "delete":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawRoundedRect(QRectF(r(5), r(7), r(14), r(14)), r(2), r(2))
            p.drawLine(QPointF(r(3), r(6)), QPointF(r(21), r(6)))
            p.drawLine(QPointF(r(9), r(3)), QPointF(r(15), r(3)))
            p.drawLine(QPointF(r(10), r(11)), QPointF(r(10), r(17)))
            p.drawLine(QPointF(r(14), r(11)), QPointF(r(14), r(17)))
        elif name in ("event", "tag"):
            pp = QPainterPath()
            pp.moveTo(r(3), r(5))
            pp.lineTo(r(12), r(5))
            pp.lineTo(r(21), r(12))
            pp.lineTo(r(12), r(21))
            pp.lineTo(r(3), r(21))
            pp.closeSubpath()
            p.drawPath(pp)
            p.setBrush(QColor(255, 255, 255, 180))
            p.drawEllipse(QRectF(r(6), r(8), r(4), r(4)))
        elif name == "search":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(r(3), r(3), r(13), r(13)))
            p.drawLine(QPointF(r(14), r(14)), QPointF(r(21), r(21)))
        elif name == "video":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawRoundedRect(QRectF(r(3), r(6), r(18), r(12)), r(2), r(2))
            p.drawPath(path([(r(10), r(9)), (r(16), r(12)), (r(10), r(15))]))
        elif name == "error":
            p.drawPath(path([(r(12), r(2)), (r(23), r(21)), (r(1), r(21))]))
            p.setBrush(QColor(255, 255, 255, 180))
            p.drawRoundedRect(QRectF(r(11), r(8), r(2), r(7)), r(1), r(1))
            p.drawEllipse(QRectF(r(11), r(18), r(2), r(2)))
        elif name == "slideshow":
            p.drawPath(path([(r(8), r(4)), (r(20), r(12)), (r(8), r(20))]))
        elif name == "crop":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawLine(QPointF(r(7), r(3)), QPointF(r(3), r(3)))
            p.drawLine(QPointF(r(3), r(3)), QPointF(r(3), r(7)))
            p.drawLine(QPointF(r(17), r(21)), QPointF(r(21), r(21)))
            p.drawLine(QPointF(r(21), r(21)), QPointF(r(21), r(17)))
            p.drawLine(QPointF(r(3), r(9)), QPointF(r(9), r(3)))
            p.drawLine(QPointF(r(15), r(21)), QPointF(r(21), r(15)))
        elif name == "rotate":
            p.setBrush(QColor(0, 0, 0, 0))
            pp = QPainterPath()
            pp.arcMoveTo(QRectF(r(5), r(5), r(14), r(14)), 60)
            pp.arcTo(QRectF(r(5), r(5), r(14), r(14)), 330, 250)
            p.drawPath(pp)
            p.drawPath(path([(r(5), r(4)), (r(5), r(10)), (r(11), r(8))]))
        elif name == "pause":
            p.drawRoundedRect(QRectF(r(6), r(5), r(4), r(14)), r(1), r(1))
            p.drawRoundedRect(QRectF(r(14), r(5), r(4), r(14)), r(1), r(1))
        elif name == "play":
            p.drawPath(path([(r(7), r(4)), (r(20), r(12)), (r(7), r(20))]))
        elif name == "next":
            p.drawPath(path([(r(6), r(6)), (r(16), r(12)), (r(6), r(18))]))
            p.drawLine(QPointF(r(19), r(6)), QPointF(r(19), r(18)))
        elif name == "previous":
            p.drawPath(path([(r(18), r(6)), (r(8), r(12)), (r(18), r(18))]))
            p.drawLine(QPointF(r(5), r(6)), QPointF(r(5), r(18)))
        elif name == "undo":
            p.setBrush(QColor(0, 0, 0, 0))
            pp = QPainterPath()
            pp.arcMoveTo(QRectF(r(5), r(5), r(14), r(14)), 120)
            pp.arcTo(QRectF(r(5), r(5), r(14), r(14)), 300, 200)
            p.drawPath(pp)
            p.drawPath(path([(r(5), r(5)), (r(5), r(11)), (r(11), r(8))]))
        elif name == "redo":
            p.setBrush(QColor(0, 0, 0, 0))
            pp = QPainterPath()
            pp.arcMoveTo(QRectF(r(5), r(5), r(14), r(14)), 60)
            pp.arcTo(QRectF(r(5), r(5), r(14), r(14)), 240, 200)
            p.drawPath(pp)
            p.drawPath(path([(r(19), r(5)), (r(19), r(11)), (r(13), r(8))]))
        elif name == "back":
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawLine(QPointF(r(20), r(12)), QPointF(r(5), r(12)))
            p.drawPath(path([(r(11), r(5)), (r(4), r(12)), (r(11), r(19))]))
        else:
            p.setBrush(QColor(0, 0, 0, 0))
            p.drawEllipse(QRectF(r(3), r(3), r(18), r(18)))
            p.drawLine(QPointF(r(7), r(12)), QPointF(r(17), r(12)))
    finally:
        p.end()
    return QIcon(pm)
