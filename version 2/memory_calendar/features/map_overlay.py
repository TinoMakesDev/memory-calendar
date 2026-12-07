"""Animated photo preview overlay for the offline map.

Only Qt is imported at module load time. Application helpers (render_image,
translations, theme colours) are resolved inside methods, so map.py can
import this module without an import cycle.
"""
import math

from PySide6.QtCore import (QEasingCurve, QEvent, QObject,
                            QParallelAnimationGroup, QPoint,
                            QPropertyAnimation, QRect, QRectF, QSize,
                            QTimer, Qt, Signal)
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout,
                               QWidget)

MAX_PREVIEWS = 12
ANIM_MS = 240
CORNER = 14.0
CELL_RADIUS = 10.0


def _clamp(value, low, high):
    if high < low:
        return low
    return low if value < low else high if value > high else value


def _rgba(color, alpha):
    clone = QColor(color)
    clone.setAlpha(int(_clamp(alpha, 0, 255)))
    return "rgba(%d,%d,%d,%d)" % (clone.red(), clone.green(),
                                  clone.blue(), clone.alpha())


def _readable_text(background):
    color = QColor(background)
    luminance = (0.299 * color.red() + 0.587 * color.green()
                 + 0.114 * color.blue())
    return "#111827" if luminance > 165 else "#ffffff"


class _PhotoCanvas(QWidget):
    """Collage surface: paints up to four images and reports cell clicks."""

    cellClicked = Signal(str)
    cellActivated = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._paths, self._images = [], []
        self._hover, self._pressed = "", ""
        self._surface = QColor("#ffffff")
        self._border = QColor("#e5e7eb")
        self._muted = QColor("#6b7280")
        self._primary = QColor("#3b82f6")
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)

    def set_colors(self, surface, border, muted, primary):
        self._surface, self._border = QColor(surface), QColor(border)
        self._muted, self._primary = QColor(muted), QColor(primary)
        self.update()

    def set_content(self, paths, images):
        """Keep references only; the overlay owns the QImage lifetime."""
        self._paths, self._images = paths, images
        self._hover = self._pressed = ""
        self.update()

    def _cells(self):
        count = min(len(self._paths), len(self._images), MAX_PREVIEWS)
        area = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        if count <= 0 or area.width() <= 4 or area.height() <= 4:
            return []
        if count == 1:
            return [(self._paths[0], area)]
        gap = 8.0
        columns = 2 if count <= 4 else min(4, int(math.sqrt(count)) + 1)
        rows = max(1, int(math.ceil(float(count) / columns)))
        width = max(1.0, (area.width() - gap * (columns - 1)) / columns)
        height = max(1.0, (area.height() - gap * (rows - 1)) / rows)
        cells = []
        for index in range(count):
            row, column = divmod(index, columns)
            rect = QRectF(area.left() + column * (width + gap),
                          area.top() + row * (height + gap), width, height)
            cells.append((self._paths[index], rect))
        return cells

    def _hit_path(self, point):
        for path, rect in self._cells():
            if rect.contains(point):
                return path
        return ""

    @staticmethod
    def _rounded(rect):
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), CELL_RADIUS, CELL_RADIUS)
        return path

    def _paint_placeholder(self, painter, rect):
        fill = QColor(self._surface)
        fill = fill.darker(106) if fill.lightness() > 80 else fill.lighter(118)
        painter.fillPath(self._rounded(rect), fill)
        ink = QColor(self._muted)
        ink.setAlpha(150)
        painter.save()
        painter.setPen(QPen(ink, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        cx, cy = rect.center().x(), rect.center().y()
        painter.drawLine(cx - 20, cy + 12, cx - 4, cy - 9)
        painter.drawLine(cx - 4, cy - 9, cx + 12, cy + 12)
        painter.drawLine(cx + 2, cy + 4, cx + 13, cy + 13)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(cx + 12, cy - 19, 7, 7)
        painter.restore()

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,
                                  True)
            for index, (path, rect) in enumerate(self._cells()):
                shadow = QPainterPath()
                shadow.addRoundedRect(rect.translated(0, 2), CELL_RADIUS,
                                      CELL_RADIUS)
                painter.fillPath(shadow, QColor(15, 23, 42, 34))
                clip = self._rounded(rect)
                painter.save()
                painter.setClipPath(clip)
                image = self._images[index] if index < len(self._images) \
                    else QImage()
                if image is None or image.isNull() or image.width() < 1:
                    self._paint_placeholder(painter, rect)
                else:
                    # Fit with aspect ratio; never blow a tiny source up
                    # more than 2x because that only adds buffer blur.
                    scale = min(rect.width() / float(image.width()),
                                rect.height() / float(image.height()), 2.0)
                    width, height = image.width() * scale, image.height() * scale
                    target = QRectF(rect.center().x() - width / 2.0,
                                    rect.center().y() - height / 2.0,
                                    width, height)
                    painter.drawImage(target, image, QRectF(image.rect()))
                if path and path == self._hover:
                    wash = QColor(self._primary)
                    wash.setAlpha(22)
                    painter.fillPath(clip, wash)
                painter.restore()
                pen = self._primary if path == self._hover else self._border
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(pen), 1.0))
                painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5),
                                        CELL_RADIUS, CELL_RADIUS)
        finally:
            painter.end()

    def mouseMoveEvent(self, event):
        path = self._hit_path(event.position())
        if path != self._hover:
            self._hover = path
            self.update()
        event.accept()

    def leaveEvent(self, event):
        if self._hover:
            self._hover = ""
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._hit_path(event.position())
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            path = self._hit_path(event.position())
            if path and path == self._pressed:
                self.cellClicked.emit(path)
            self._pressed = ""
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            path = self._hit_path(event.position())
            if not path and self._paths:
                path = self._paths[0]
            if path:
                self.cellActivated.emit(path)
        event.accept()


class _Card(QWidget):
    """Rounded card with the transport row and the collage."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._surface, self._border = QColor("#ffffff"), QColor("#e5e7eb")
        self.setMinimumSize(200, 140)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 10, 13, 13)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.btn_prev = QPushButton("‹", self)
        self.btn_next = QPushButton("›", self)
        try:
            from ..i18n import t as _t
            _prev_text, _next_text = _t("map_prev_page"), _t("map_next_page")
        except Exception:
            _prev_text, _next_text = "Prev", "Next"
        for _b in (self.btn_prev, self.btn_next):
            _b.setCursor(Qt.CursorShape.PointingHandCursor)
            _b.setFixedSize(58, 30)
            _b.setText(_prev_text if _b is self.btn_prev else _next_text)
            _b.setStyleSheet(
                "QPushButton { background: #e9eaec; color: #1f2937;"
                " border: 1px solid #c7cbd1; border-radius: 6px;"
                " font-size: 11px; font-weight: 700; padding: 0 6px; }"
                " QPushButton:hover { background: #ffffff;"
                " border-color: #6b7280; }")
            _b.hide()
        self.title = QLabel("", self)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored,
                                 QSizePolicy.Policy.Preferred)
        self.btn_view = QPushButton("View in viewer", self)
        self.btn_view.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_view.setFixedHeight(29)
        self.btn_view.setIconSize(QSize(13, 13))
        self.btn_close = QPushButton("", self)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFixedSize(29, 29)
        self.btn_close.setFlat(True)
        header.addWidget(self.title, 1)
        header.addWidget(self.btn_prev)
        header.addWidget(self.btn_next)
        header.addWidget(self.btn_view)
        header.addWidget(self.btn_close)
        layout.addLayout(header)
        self.canvas = _PhotoCanvas(self)
        layout.addWidget(self.canvas, 1)

    def set_colors(self, surface, text, muted, border, primary):
        self._surface, self._border = QColor(surface), QColor(border)
        text_name = QColor(text).name()
        muted_name = QColor(muted).name()
        border_name = QColor(border).name()
        primary_name = QColor(primary).name()
        self.title.setStyleSheet(
            "color: %s; font-size: 13px; font-weight: 600;" % text_name)
        self.btn_view.setStyleSheet(
            "QPushButton { background: %s; color: %s; border: none;"
            " border-radius: 7px; padding: 0 11px; font-size: 12px;"
            " font-weight: 600; } QPushButton:hover { background: %s; }"
            " QPushButton:disabled { background: %s; color: %s; }"
            % (primary_name, _readable_text(primary_name),
               QColor(primary_name).lighter(112).name(), border_name,
               muted_name))
        self.btn_close.setStyleSheet(
            "QPushButton { background: transparent; border: none;"
            " border-radius: 6px; } QPushButton:hover { background: %s; }"
            % _rgba(border_name, 110))
        self.btn_prev.setStyleSheet(
            "QPushButton { background: #e9eaec; color: #1f2937;"
            " border: 1px solid #c7cbd1; border-radius: 6px;"
            " font-size: 11px; font-weight: 700; padding: 0 6px; }"
            " QPushButton:hover { background: #ffffff;"
            " border-color: %s; }" % primary_name)
        self.btn_next.setStyleSheet(self.btn_prev.styleSheet())
        self.canvas.set_colors(surface, border, muted, primary)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(self._border, 1.0))
            painter.setBrush(self._surface)
            painter.drawRoundedRect(rect, CORNER, CORNER)
        finally:
            painter.end()


class PhotoPreviewOverlay(QWidget):
    """Map-sized backdrop plus an animated photo preview card."""

    viewerRequested = Signal(list, str)   # paths, first path
    closed = Signal()

    def __init__(self, host, parent=None):
        super().__init__(parent if parent is not None else host)
        if host is None:
            raise ValueError("PhotoPreviewOverlay needs a host widget")
        self._host = host
        self._mode = "closed"
        self._paths, self._images = [], []
        self._limit = 4
        self._page = 0
        self._title_text = ""
        self._store = None
        self._anchor = QPoint(0, 0)
        self._render_size = QSize()

        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(host.rect())
        self.hide()
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity_effect)

        self._card = _Card(self)
        self._card.hide()
        self._card.btn_close.clicked.connect(self.collapse)
        self._card.btn_view.clicked.connect(self._emit_all)
        self._card.canvas.cellClicked.connect(self._emit_one)
        self._card.canvas.cellActivated.connect(self._emit_one)
        self._card.btn_prev.clicked.connect(self.prev_page)
        self._card.btn_next.clicked.connect(self.next_page)

        self._geometry_anim = QPropertyAnimation(self._card, b"geometry", self)
        self._geometry_anim.setDuration(ANIM_MS)
        self._geometry_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._opacity_anim = QPropertyAnimation(self._opacity_effect,
                                                b"opacity", self)
        self._opacity_anim.setDuration(ANIM_MS)
        self._opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation = QParallelAnimationGroup(self)
        self._animation.addAnimation(self._geometry_anim)
        self._animation.addAnimation(self._opacity_anim)
        self._geometry_anim.valueChanged.connect(lambda _v: self.update())
        self._opacity_anim.valueChanged.connect(lambda _v: self.update())
        self._animation.finished.connect(self._on_animation_finished)
        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(140)
        self._reload_timer.timeout.connect(self._reload_images)

        host.installEventFilter(self)
        for child in (self._card, self._card.canvas,
                      self._card.btn_view, self._card.btn_close):
            child.installEventFilter(self)

    @property
    def is_open(self):
        return self._mode in ("opening", "open") and self.isVisible()

    @property
    def current_paths(self):
        return list(self._paths)

    def show_cluster(self, paths, anchor_point, store, title="", max_cells=4):
        """Open the preview, growing from an anchor in host coordinates."""
        clean = [str(p) for p in (paths or ()) if p]
        if not clean:
            self.collapse()
            return
        try:
            self._limit = max(1, min(MAX_PREVIEWS, int(max_cells)))
        except (TypeError, ValueError):
            self._limit = 4
        self._reload_timer.stop()
        self._animation.stop()
        self._paths = clean
        self._page = 0
        self._title_text = str(title or "")
        self._store = store
        try:
            self._anchor = QPoint(int(anchor_point.x()),
                                  int(anchor_point.y()))
        except Exception:
            self._anchor = QPoint(self._host.width() // 2,
                                  self._host.height() // 2)

        # Lay out before showing, so opening a second cluster never flashes
        # the previous card position.
        self._mode = "closed"
        self.setGeometry(self._host.rect())
        target = self._target_rect()
        self._card.setGeometry(target)
        self._render_size = target.size()
        self._apply_theme()
        self._refresh_texts()
        self._load_images(self._target_px())
        self._card.setEnabled(True)
        self.show()
        self.raise_()
        self._card.show()
        self._card.raise_()
        self._opacity_effect.setOpacity(0.0)
        self._card.setGeometry(self._start_rect())
        self._mode = "opening"
        self._geometry_anim.setStartValue(self._card.geometry())
        self._geometry_anim.setEndValue(target)
        self._opacity_anim.setStartValue(0.0)
        self._opacity_anim.setEndValue(1.0)
        self._animation.start()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def collapse(self):
        """Animate back to the anchor, hide, then emit ``closed``."""
        if self._mode in ("closed", "closing"):
            return
        self._animation.stop()
        self._reload_timer.stop()
        self._mode = "closing"
        self._card.setEnabled(False)
        self._geometry_anim.setStartValue(self._card.geometry())
        self._geometry_anim.setEndValue(self._start_rect())
        self._opacity_anim.setStartValue(self._opacity_effect.opacity())
        self._opacity_anim.setEndValue(0.0)
        self._animation.start()

    def eventFilter(self, watched, event):
        if watched is self._host and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._host.rect())
            self._place_card()
            return False
        if event.type() == QEvent.Type.KeyPress and \
                event.key() == Qt.Key.Key_Escape and \
                self._mode in ("opening", "open"):
            self.collapse()
            return True
        return super().eventFilter(watched, event)

    def _page_paths(self):
        if not self._paths:
            return []
        start = self._page * self._limit
        return self._paths[start:start + self._limit]

    @property
    def page_count(self):
        if not self._paths:
            return 0
        return int(math.ceil(float(len(self._paths)) / max(1, self._limit)))

    def next_page(self):
        if self._page + 1 < self.page_count:
            self._page += 1
            self._load_images(self._target_px())
            self._refresh_texts()

    def prev_page(self):
        if self._page > 0:
            self._page -= 1
            self._load_images(self._target_px())
            self._refresh_texts()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._mode in ("opening", "open"):
            self.collapse()
            event.accept()
            return
        if self._mode == "open":
            if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
                self.next_page()
                event.accept()
                return
            if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
                self.prev_page()
                event.accept()
                return
        super().keyPressEvent(event)

    def _target_rect(self):
        host_w, host_h = max(1, self._host.width()), max(1, self._host.height())
        margin = 18
        width = min(max(280, int(host_w * 0.55)),
                    max(120, host_w - 2 * margin))
        height = min(max(220, int(host_h * 0.68)),
                     max(140, host_h - 2 * margin))
        x = _clamp(self._anchor.x() - width // 2, margin,
                   max(margin, host_w - width - margin))
        y = _clamp(self._anchor.y() - height // 2, margin,
                   max(margin, host_h - height - margin))
        return QRect(x, y, width, height)

    def _start_rect(self):
        box_w, box_h = 44, 34
        x = _clamp(self._anchor.x() - box_w // 2, 4,
                   max(4, self.width() - box_w - 4))
        y = _clamp(self._anchor.y() - box_h // 2, 4,
                   max(4, self.height() - box_h - 4))
        return QRect(x, y, box_w, box_h)

    def _target_px(self):
        """Render target in pixels: never below the card's painted footprint."""
        try:
            dpr = max(1.0, float(self.devicePixelRatioF()))
        except Exception:
            dpr = 1.0
        return max(1200, int(max(self.width(), 320, self.height(), 240)
                             * dpr))

    def _place_card(self):
        if self._mode == "closed":
            return
        if self._mode == "closing":
            self._animation.stop()
            self._finish_collapse()
            return
        if self._mode == "opening":
            self._animation.stop()
            self._mode = "open"
            self._opacity_effect.setOpacity(1.0)
        target = self._target_rect()
        self._card.setGeometry(target)
        self._card.update()
        self.update()
        previous = self._render_size
        if previous.isValid() and previous.width() > 0 and \
                target.width() * target.height() > \
                max(1, previous.width() * previous.height()) * 1.2:
            self._reload_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._mode != "closed":
            self._place_card()

    def paintEvent(self, _event):
        painter = QPainter(self)
        try:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 110))
            if self._card.isVisible():
                shadow = QPainterPath()
                shadow.addRoundedRect(
                    QRectF(self._card.geometry()).adjusted(2, 5, -2, 1),
                    CORNER, CORNER)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.fillPath(shadow, QColor(0, 0, 0, 45))
        finally:
            painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and \
                not self._card.geometry().contains(event.position().toPoint()):
            self.collapse()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        event.accept()

    def wheelEvent(self, event):
        event.accept()

    def _load_images(self, target_px=None):
        """Show the card immediately and fill cells as decodes arrive.

        Decoding on the GUI thread made opening a big cluster feel like a
        freeze. The overlay now paints placeholders at once and each image
        lands through the shared render pool.
        """
        from ..render import request_thumbnail

        target_px = int(target_px or self._target_px())
        if self._limit > 4:
            target_px = max(480, int(target_px / math.sqrt(self._limit / 4.0)))
        page = self._page_paths()
        self._images = [QImage() for _ in page]
        self._card.canvas.set_content(page, self._images)
        self._load_gen = getattr(self, "_load_gen", 0) + 1
        gen = self._load_gen
        for index, path in enumerate(page):
            slot = (lambda p, img, _k, i=index, g=gen:
                    self._on_single_loaded(g, i, p, img))
            try:
                request_thumbnail(self._store, path, target_px, "fit",
                                  self, slot)
            except Exception:
                pass

    def _on_single_loaded(self, gen, index, path, image):
        if gen != getattr(self, "_load_gen", -1):
            return
        page = self._page_paths()
        if not (0 <= index < len(page)) or page[index] != path:
            return
        if image is None or image.isNull():
            return
        try:
            self._images[index] = image
            self._card.canvas.set_content(page, self._images)
            self._card.canvas.update()
        except Exception:
            pass

    def _reload_images(self):
        if self._mode != "open" or not self._paths:
            return
        self._render_size = self._target_rect().size()
        self._load_images(self._target_px())

    def _refresh_texts(self):
        try:
            from ..i18n import t
            count_text = t("map_n_photos", n=len(self._paths))
            close_text = t("btn_close")
        except Exception:
            count_text, close_text = "%d photos" % len(self._paths), "Close"
        if self._title_text:
            text = self._title_text
        elif self.page_count > 1:
            start = self._page * self._limit + 1
            end = min(len(self._paths), start + self._limit - 1)
            text = "%d–%d / %d" % (start, end, len(self._paths))
        else:
            text = count_text
        self._card.title.setText(text)
        self._card.title.setToolTip(text)
        self._card.btn_prev.setVisible(self._page > 0)
        self._card.btn_next.setVisible(self._page + 1 < self.page_count)
        self._card.btn_view.setText("View in viewer")
        self._card.btn_view.setEnabled(bool(self._paths))
        self._card.btn_close.setToolTip(close_text)
        self._card.btn_close.setAccessibleName(close_text)

    def _palette(self):
        """Lazy theme lookup: a theme switch applies on the next open."""
        from ..i18n import (COLOR_BORDER, COLOR_MUTED, COLOR_PRIMARY,
                            COLOR_SURFACE, COLOR_TEXT)
        return {"surface": QColor(COLOR_SURFACE), "text": QColor(COLOR_TEXT),
                "muted": QColor(COLOR_MUTED), "border": QColor(COLOR_BORDER),
                "primary": QColor(COLOR_PRIMARY)}

    def _apply_theme(self):
        from ..ui.icons import icon as ui_icon

        palette = self._palette()
        self._card.set_colors(palette["surface"], palette["text"],
                              palette["muted"], palette["border"],
                              palette["primary"])
        try:
            dpr = max(1.0, float(self.devicePixelRatioF()))
        except Exception:
            dpr = 1.0
        self._card.btn_close.setIcon(
            ui_icon("close", palette["muted"].name(), 16, dpr))
        self._card.btn_view.setIcon(
            ui_icon("play", _readable_text(palette["primary"]), 14, dpr))
        self._card.update()
        self.update()

    def _emit_all(self):
        if self._paths:
            self.viewerRequested.emit(list(self._paths), self._paths[0])

    def _emit_one(self, path):
        if not path:
            return
        # Pass the whole page so the viewer can move left/right through the
        # photos the user is looking at in the collage.
        page = self._page_paths() or list(self._paths)
        if path not in page:
            page = list(self._paths) or [str(path)]
        self.viewerRequested.emit([str(p) for p in page], str(path))

    def _on_animation_finished(self):
        if self._mode == "closing":
            self._finish_collapse()
        elif self._mode == "opening":
            self._mode = "open"
            self._opacity_effect.setOpacity(1.0)
            self._card.setGeometry(self._target_rect())
            self._card.setEnabled(True)
            self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _finish_collapse(self):
        """Release decoded buffers before hiding; the images die with them."""
        self._images = []
        self._load_gen = getattr(self, "_load_gen", 0) + 1
        self._card.canvas.set_content([], [])
        self._render_size = QSize()
        self._paths = []
        self._title_text = ""
        self._store = None
        self._card.hide()
        self.hide()
        self._opacity_effect.setOpacity(0.0)
        self._mode = "closed"
        self.closed.emit()


class MapPreviewController(QObject):
    """Owns one overlay for a host; exposes the two calls MapPage needs."""

    viewerRequested = Signal(list, str)
    closed = Signal()

    def __init__(self, host, parent=None):
        super().__init__(parent if parent is not None else host)
        self.overlay = PhotoPreviewOverlay(host)
        self.overlay.viewerRequested.connect(self.viewerRequested.emit)
        self.overlay.closed.connect(self.closed.emit)

    @property
    def is_open(self):
        return self.overlay.is_open

    @property
    def current_paths(self):
        return self.overlay.current_paths

    def show(self, paths, anchor, store, title="", max_cells=4):
        self.overlay.show_cluster(paths, anchor, store, title, max_cells)

    def collapse(self):
        self.overlay.collapse()


__all__ = ["PhotoPreviewOverlay", "MapPreviewController"]
