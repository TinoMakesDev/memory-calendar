"""slideshow, album HTML/PDF export.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403
from .storage import *  # noqa: F401,F403
from .render import *  # noqa: F401,F403
from .gallery_model import *  # noqa: F401,F403
from PySide6.QtCore import QEasingCurve, QPropertyAnimation
from PySide6.QtGui import QLinearGradient



# ============================================================
# [V2-PART:showcase] spliced from _v2_scratch/parts/showcase.py
# ============================================================

SLIDESHOW_INTERVALS = (2, 3, 5, 10)
SLIDESHOW_INTERVAL_MIN = 1.0
SLIDESHOW_INTERVAL_MAX = 60.0
SLIDESHOW_PRELOAD_LEAD_MS = 1500


def clamp_interval(seconds):
    """Clamp a user-supplied interval into the supported 1..60 s window.

    Returns a float so callers can keep sub-second values internally
    (tests, future "fast" presets) without a second entry point.
    """
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return float(SLIDESHOW_INTERVALS[2])
    if value != value:  # NaN
        return float(SLIDESHOW_INTERVALS[2])
    return max(SLIDESHOW_INTERVAL_MIN, min(SLIDESHOW_INTERVAL_MAX, value))


def is_slideshow_photo(path):
    """True when `path` is an existing, playable still image.

    Videos are dropped by extension only (matching ImageViewer.load_image,
    which does the same) so a slideshow never blocks on a decoder.
    """
    try:
        if not path:
            return False
        ext = os.path.splitext(str(path))[1].lower()
        if ext in VIDEO_EXTS:
            return False
        return os.path.isfile(path)
    except (OSError, TypeError, ValueError):
        return False


class SlideshowController(QObject):
    """Playback clock for the viewer, kept free of any window ownership.

    The viewer keeps owning the scene/pixmap; this object only decides
    *which* file is due next and when. One single-shot QTimer is re-armed
    every tick, so a long slideshow cannot drift the way a repeating
    QTimer does, and pausing simply keeps the remaining time.
    """

    showRequested = Signal(str)
    preloadRequested = Signal(str)
    started = Signal()
    stopped = Signal()
    stateChanged = Signal(bool)
    progressChanged = Signal(int, int)
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._files = []
        self._index = -1
        self._playing = False
        self._active = False
        self._interval = float(SLIDESHOW_INTERVALS[2])
        self._tick_kind = "switch"   # "preload" or "switch"
        self._remaining_ms = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_tick)

    # ------------------------------------------------------------ state
    @property
    def is_playing(self):
        return self._playing

    @property
    def is_active(self):
        """True while a session exists, playing or paused."""
        return self._active

    @property
    def files(self):
        return list(self._files)

    @property
    def index(self):
        return self._index

    @property
    def interval(self):
        return self._interval

    @property
    def current_path(self):
        if 0 <= self._index < len(self._files):
            return self._files[self._index]
        return None

    # ------------------------------------------------------- file list
    def set_files(self, paths):
        """Filter once: photos only, existing only, order preserved."""
        if self._playing or self._active:
            self.stop()
        self._files = [str(p) for p in (paths or [])
                       if is_slideshow_photo(p)]
        self._index = -1
        if not self._files:
            logger.debug("slideshow: no playable photos in the given list")
        return len(self._files)

    def set_interval(self, seconds):
        """Change the dwell time; re-arms immediately while playing."""
        self._interval = clamp_interval(seconds)
        if self._playing:
            self._arm_cycle()
        return self._interval

    # ------------------------------------------------------- transport
    def start(self, index=0):
        if not self._files:
            logger.debug("slideshow start ignored: empty list")
            return False
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = 0
        index = max(0, min(index, len(self._files) - 1))
        self._index = index
        self._active = True
        self._playing = True
        self.showRequested.emit(self._files[index])
        self.progressChanged.emit(index, len(self._files))
        self._warm_next(index)
        self.started.emit()
        self.stateChanged.emit(True)
        self._arm_cycle()
        return True

    def stop(self):
        was_playing = self._playing
        was_active = self._active
        self._timer.stop()
        self._playing = False
        self._active = False
        self._tick_kind = "switch"
        self._remaining_ms = 0
        if was_playing:
            self.stateChanged.emit(False)
        if was_active:
            self.stopped.emit()

    def pause(self):
        if not self._playing:
            return
        self._remaining_ms = max(0, self._timer.remainingTime())
        self._timer.stop()
        self._playing = False
        self.stateChanged.emit(False)

    def resume(self):
        if self._playing or not self._active or not self._files:
            return
        self._playing = True
        self.stateChanged.emit(True)
        delay = self._remaining_ms
        if delay <= 0:
            delay = self._delay_for(self._tick_kind)
        self._arm(delay)

    def toggle(self):
        if self._playing:
            self.pause()
        elif self._active:
            self.resume()
        else:
            self.start(0)

    def next(self):
        self._advance(1)

    def previous(self):
        self._advance(-1)

    # -------------------------------------------------------- internals
    def _lead_ms(self, total_ms):
        """Preload window, kept inside a third of very short intervals."""
        return min(SLIDESHOW_PRELOAD_LEAD_MS, max(120, total_ms // 3))

    def _preload_delay(self):
        total = int(self._interval * 1000)
        return max(1, total - self._lead_ms(total))

    def _switch_delay(self):
        total = int(self._interval * 1000)
        return max(1, self._lead_ms(total))

    def _arm_cycle(self):
        """Arm the preload fire; it re-arms itself for the switch."""
        self._tick_kind = "preload"
        self._remaining_ms = self._preload_delay()
        self._arm(self._remaining_ms)

    def _arm(self, delay_ms):
        self._timer.start(max(1, int(delay_ms)))

    def _warm_next(self, index):
        nxt = index + 1
        if 0 <= nxt < len(self._files):
            self.preloadRequested.emit(self._files[nxt])

    def _next_photo_path(self):
        nxt = self._index + 1
        if 0 <= nxt < len(self._files):
            return self._files[nxt]
        return None

    def _on_tick(self):
        if not self._playing:
            return
        if self._tick_kind == "preload":
            # Preload window: warm the decoder, then wait out the lead.
            path = self._next_photo_path()
            if path:
                self.preloadRequested.emit(path)
            self._tick_kind = "switch"
            self._remaining_ms = self._switch_delay()
            self._arm(self._remaining_ms)
            return
        self._advance(1)

    def _advance(self, step):
        if not self._files:
            return
        nxt = self._index + step
        if nxt >= len(self._files):
            # End of the album: stop cleanly, do not wrap silently.
            self.stop()
            self.finished.emit()
            return
        if nxt < 0:
            nxt = 0
        self._index = nxt
        self.showRequested.emit(self._files[nxt])
        self.progressChanged.emit(nxt, len(self._files))
        self._warm_next(nxt)
        if self._playing:
            self._arm_cycle()


class SlideshowControls(QWidget):
    """Translucent transport bar drawn on top of the photo.

    Painted by hand instead of styled: the bar sits over arbitrary photo
    pixels, so it needs real translucency and its own rounded corners,
    which a child-widget stylesheet cannot give reliably.
    """

    playPauseClicked = Signal()
    previousClicked = Signal()
    nextClicked = Signal()
    exitClicked = Signal()
    intervalChanged = Signal(int)

    HIDE_DELAY_MS = 5000
    _BTN_QSS = (
        "QPushButton { background: transparent; border: none;"
        " color: #f5f5f5; font-size: 15px; padding: 2px 7px;"
        " border-radius: 6px; }"
        "QPushButton:hover { background: rgba(255, 255, 255, 85);"
        " border: 1px solid rgba(255,255,255,150); }"
        "QPushButton:pressed { background: rgba(255, 255, 255, 70); }"
    )
    _LABEL_QSS = "color: #f5f5f5; font-size: 12px; background: transparent;"
    _COMBO_QSS = (
        "QComboBox { background: rgba(255, 255, 255, 30);"
        " color: #f5f5f5; border: 1px solid rgba(255, 255, 255, 70);"
        " border-radius: 6px; padding: 2px 6px; font-size: 12px; }"
        "QComboBox::drop-down { border: none; width: 14px; }"
        "QComboBox QAbstractItemView { background: #2b2b2b; color: #f5f5f5;"
        " border: 1px solid rgba(255, 255, 255, 70); outline: 0;"
        " selection-background-color: rgba(255, 255, 255, 50); }"
        "QComboBox QAbstractItemView::item { min-height: 24px;"
        " padding: 3px 8px; background: #2b2b2b; color: #f5f5f5; }"
        "QComboBox QAbstractItemView::item:selected {"
        " background: rgba(255, 255, 255, 60); }"
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._playing = False
        self._suppress = False
        self._last_secs = int(SLIDESHOW_INTERVALS[2])
        self._corner = "br"
        self._margin = 18
        self._host = None
        self._prog_start = 0.0
        self._prog_ms = 0
        self._prog_frac = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 9, 14, 8)
        outer.setSpacing(6)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self.btn_prev = QPushButton("", self)
        self.btn_play = QPushButton("", self)
        self.btn_next = QPushButton("", self)
        self.btn_exit = QPushButton("", self)
        for btn in (self.btn_prev, self.btn_play, self.btn_next,
                    self.btn_exit):
            btn.setFixedSize(30, 28)
            btn.setIconSize(QSize(15, 15))
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(self._BTN_QSS)
        self.btn_exit.setStyleSheet(
            self._BTN_QSS.replace("#f5f5f5", "#ff9b9b", 1))
        try:
            from .ui.icons import icon as _icon
            self.btn_prev.setIcon(_icon("previous", "#f5f5f5", 15))
            self.btn_play.setIcon(_icon("play", "#f5f5f5", 15))
            self.btn_next.setIcon(_icon("next", "#f5f5f5", 15))
            self.btn_exit.setIcon(_icon("close", "#ff9b9b", 15))
        except Exception:
            self.btn_prev.setText("\u2039")
            self.btn_play.setText("\u25b6")
            self.btn_next.setText("\u203a")
            self.btn_exit.setText("\u2715")

        self.lbl_next = QLabel(self)
        self.lbl_next.setFixedSize(64, 38)
        self.lbl_next.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_next.setStyleSheet(
            "background: rgba(255,255,255,22); border-radius: 6px;")
        self.lbl_next.hide()

        self.lbl_counter = QLabel("", self)
        self.lbl_counter.setStyleSheet(self._LABEL_QSS)
        self.lbl_counter.setMinimumWidth(64)
        self.lbl_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.combo = QComboBox(self)
        self.combo.setStyleSheet(self._COMBO_QSS)
        self.combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.combo.setToolTip(t("slideshow_interval"))
        for secs in SLIDESHOW_INTERVALS:
            self.combo.addItem(t("slideshow_interval_item", n=secs), secs)
        self.combo.addItem(t("slideshow_interval_custom"), 0)
        self.combo.activated.connect(self._on_interval_activated)

        row.addWidget(self.btn_prev)
        row.addWidget(self.btn_play)
        row.addWidget(self.btn_next)
        row.addSpacing(8)
        row.addWidget(self.lbl_next)
        row.addWidget(self.lbl_counter)
        row.addSpacing(6)
        row.addWidget(self.combo)
        row.addSpacing(4)
        row.addWidget(self.btn_exit)
        outer.addLayout(row)
        # Kept for compatibility with older callers; the visible progress is
        # painted directly in paintEvent() so it can be a segmented strip.
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()

        self.btn_play.clicked.connect(self.playPauseClicked.emit)
        self.btn_prev.clicked.connect(self.previousClicked.emit)
        self.btn_next.clicked.connect(self.nextClicked.emit)
        self.btn_exit.clicked.connect(self.exitClicked.emit)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(self.HIDE_DELAY_MS)
        self._hide_timer.timeout.connect(self._auto_hide)

        # Soft fade of the whole transport bar.
        self._opacity = None
        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        try:
            from PySide6.QtWidgets import QGraphicsOpacityEffect
            self._opacity = QGraphicsOpacityEffect(self)
            self._opacity.setOpacity(1.0)
            self.setGraphicsEffect(self._opacity)
            self._fade_anim = QPropertyAnimation(self._opacity, b"opacity", self)
        except Exception:
            self._opacity = None
        self._fade_anim.setDuration(350)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.InOutQuad)

        self._prog_timer = QTimer(self)
        self._prog_timer.setInterval(50)
        self._prog_timer.timeout.connect(self._tick_progress)

        self.set_interval_value(self.combo.itemData(2))
        self.set_state(False)
        self.set_counter(0, 0)
        self._apply_tooltips()

    # --------------------------------------------------------- overlay
    def attach(self, host, corner="br", margin=18):
        """Become a corner overlay of `host` and follow its resizes."""
        self._host = host
        self._corner = corner
        self._margin = margin
        self.setParent(host)
        try:
            host.installEventFilter(self)
        except (AttributeError, RuntimeError):
            pass
        self.reposition()
        self.show()
        self.notify_activity()

    def set_corner(self, corner, margin=None):
        self._corner = corner
        if margin is not None:
            self._margin = margin
        self.reposition()

    def reposition(self):
        host = self._host if self._host is not None else self.parent()
        if host is None:
            return
        try:
            hint = self.sizeHint()
            w, h = hint.width(), hint.height()
            gx, gy = host.width(), host.height()
            if self._corner == "bc":
                x = (gx - w) // 2
            elif self._corner == "bl":
                x = self._margin
            else:
                x = gx - w - self._margin
            y = gy - h - self._margin
            self.setGeometry(max(0, x), max(0, y), w, h)
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        if obj is self._host and event.type() == QEvent.Type.Resize:
            self.reposition()
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -1.5, -1.5)
        grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        grad.setColorAt(0.0, QColor(24, 26, 30, 205))
        grad.setColorAt(1.0, QColor(14, 15, 18, 225))
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1))
        painter.setBrush(grad)
        painter.drawRoundedRect(rect, 13, 13)

        track = QRectF(14, self.height() - 9, max(1.0, self.width() - 28), 3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 46))
        painter.drawRoundedRect(track, 1.5, 1.5)
        if self._prog_frac > 0:
            fill = QRectF(track.left(), track.top(),
                          track.width() * min(1.0, self._prog_frac),
                          track.height())
            painter.setBrush(QColor(COLOR_PRIMARY))
            painter.drawRoundedRect(fill, 1.5, 1.5)
            painter.setBrush(QColor(255, 255, 255, 210))
            painter.drawEllipse(QPointF(fill.right(), fill.center().y()),
                                2.4, 2.4)
        painter.end()

    # ------------------------------------------------------- mouse/hide
    def enterEvent(self, event):
        self.notify_activity()
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        self.notify_activity()
        super().mouseMoveEvent(event)

    def notify_activity(self):
        """Call on any mouse motion over the viewer: reveal + re-arm hide."""
        try:
            self._fade(1.0)
            if not self.isVisible():
                self.show()
            self.raise_()
            self._hide_timer.start(self.HIDE_DELAY_MS)
        except RuntimeError:
            pass

    def _fade(self, target):
        """Smoothly change the overlay opacity (0.35 s, in/out)."""
        try:
            if self._opacity is None:
                return
            self._fade_anim.stop()
            self._fade_anim.setStartValue(float(self._opacity.opacity()))
            self._fade_anim.setEndValue(float(target))
            self._fade_anim.start()
        except RuntimeError:
            pass

    def _auto_hide(self):
        try:
            if self._popup_open():
                self._hide_timer.start(self.HIDE_DELAY_MS)
                return
            if self.underMouse():
                self._hide_timer.start(self.HIDE_DELAY_MS)
                return
            self._fade(0.0)
            QTimer.singleShot(360, self._hide_if_idle)
        except RuntimeError:
            pass

    def _hide_if_idle(self):
        try:
            if self._opacity is not None and self._opacity.opacity() <= 0.01:
                self.hide()
        except RuntimeError:
            pass

    def _popup_open(self):
        try:
            return bool(self.combo.view().isVisible())
        except (AttributeError, RuntimeError):
            return False

    # ------------------------------------------------------------ state
    def set_state(self, playing):
        self._playing = bool(playing)
        try:
            from .ui.icons import icon as _icon
            self.btn_play.setIcon(
                _icon("pause" if self._playing else "play", "#f5f5f5", 15))
        except Exception:
            self.btn_play.setText("\u275a\u275a" if self._playing else "\u25b6")
        self._apply_tooltips()
        if not self._playing:
            self.bar.setValue(0)
            self._prog_frac = 0.0
        self.update()

    def set_next_preview(self, path=None, image=None):
        """Show a small preview of the photo that comes next."""
        try:
            if image is None or image.isNull():
                self.lbl_next.clear()
                self.lbl_next.hide()
                return
            pm = QPixmap.fromImage(image)
            if pm.isNull():
                self.lbl_next.hide()
                return
            self.lbl_next.setPixmap(pm.scaled(
                64, 38, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation))
            self.lbl_next.setToolTip(os.path.basename(path or ""))
            self.lbl_next.show()
        except Exception:
            self.lbl_next.hide()

    def set_counter(self, index, total):
        try:
            index = int(index)
            total = int(total)
        except (TypeError, ValueError):
            index, total = 0, 0
        if total <= 0:
            self.lbl_counter.setText("")
            return
        self.lbl_counter.setText(
            t("slideshow_counter", cur=index + 1, total=total))

    def refresh_theme(self):
        """Re-apply transport colours after a theme switch."""
        for btn in (self.btn_prev, self.btn_play, self.btn_next,
                    self.btn_exit):
            btn.setStyleSheet(self._BTN_QSS)
        self.btn_exit.setStyleSheet(
            self._BTN_QSS.replace("#f5f5f5", "#ff9b9b", 1))
        self.lbl_counter.setStyleSheet(self._LABEL_QSS)
        self.combo.setStyleSheet(self._COMBO_QSS)
        self.update()

    def set_interval_value(self, seconds):
        """Select the preset matching `seconds` without emitting."""
        try:
            secs = int(round(float(seconds)))
        except (TypeError, ValueError):
            return
        self._last_secs = secs
        idx = -1
        for i in range(self.combo.count() - 1):  # skip the "Custom" row
            if int(self.combo.itemData(i) or 0) == secs:
                idx = i
                break
        self._suppress = True
        try:
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
            else:
                self.combo.setCurrentIndex(self.combo.count() - 1)
                self.combo.setItemText(
                    self.combo.count() - 1,
                    "%s (%ds)" % (t("slideshow_interval_custom"), secs))
        finally:
            self._suppress = False
        self.restart_interval_progress()

    def current_interval(self):
        data = self.combo.currentData()
        try:
            secs = int(data or 0)
        except (TypeError, ValueError):
            secs = 0
        if secs <= 0:
            # The "Custom" row stores no preset value; the real number lives
            # on the widget and must survive reopening the slideshow.
            return clamp_interval(getattr(self, "_last_secs", 0) or
                                  SLIDESHOW_INTERVALS[2])
        return clamp_interval(secs)

    def _on_interval_activated(self, index):
        if self._suppress:
            return
        data = self.combo.itemData(index)
        try:
            secs = int(data or 0)
        except (TypeError, ValueError):
            secs = 0
        if secs > 0:
            self._last_secs = secs
            self.intervalChanged.emit(int(clamp_interval(secs)))
            self.restart_interval_progress()
            return
        # "Custom" row: ask for a value, restore the old one if refused.
        current = int(self._last_secs)
        value, ok = self._ask_custom_interval(current)
        if not ok:
            self.set_interval_value(current)
            return
        secs = int(clamp_interval(value))
        self.set_interval_value(secs)
        self.intervalChanged.emit(secs)

    def _ask_custom_interval(self, current):
        """Themed input dialog; a stock QInputDialog ignores the app palette."""
        from .i18n import (COLOR_BG, COLOR_BORDER, COLOR_PRIMARY,
                           COLOR_SURFACE, COLOR_TEXT)
        dlg = QDialog(self)
        dlg.setWindowTitle(t("slideshow_custom_title"))
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(18, 16, 18, 14)
        lbl = QLabel(t("slideshow_custom_label"))
        lbl.setStyleSheet("color: %s;" % COLOR_TEXT)
        spin = QSpinBox()
        spin.setRange(int(SLIDESHOW_INTERVAL_MIN), int(SLIDESHOW_INTERVAL_MAX))
        spin.setValue(int(current))
        spin.setStyleSheet(
            "QSpinBox { background: %s; color: %s; border: 1px solid %s;"
            " border-radius: 5px; padding: 4px 8px; min-height: 22px; }"
            % (COLOR_BG, COLOR_TEXT, COLOR_BORDER))
        dlg.setStyleSheet(
            "QDialog { background: %s; }" % COLOR_SURFACE)
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        btns.setStyleSheet(
            "QPushButton { background: %s; color: %s; border: 1px solid %s;"
            " border-radius: 6px; padding: 6px 16px; }"
            " QPushButton:hover { background: %s; color: #ffffff; }"
            % (COLOR_SURFACE, COLOR_TEXT, COLOR_BORDER, COLOR_PRIMARY))
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(lbl)
        lay.addWidget(spin)
        lay.addWidget(btns)
        spin.setFocus()
        spin.selectAll()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return (0, False)
        return (int(spin.value()), True)

    # --------------------------------------------------------- progress
    def restart_interval_progress(self):
        ms = int(self.current_interval() * 1000)
        self.begin_interval_progress(ms)

    def begin_interval_progress(self, ms):
        """Start filling the thin bar for a fresh interval."""
        self._prog_ms = max(1, int(ms))
        self._prog_start = time.monotonic()
        self._prog_frac = 0.0
        self.bar.setValue(0)
        self._prog_timer.start()
        self.update()

    def freeze_interval_progress(self):
        self._prog_timer.stop()

    def reset_interval_progress(self):
        self._prog_timer.stop()
        self.bar.setValue(0)
        self._prog_frac = 0.0
        self.update()

    def _tick_progress(self):
        if self._prog_ms <= 0:
            self._prog_timer.stop()
            return
        frac = (time.monotonic() - self._prog_start) / (
            self._prog_ms / 1000.0)
        self._prog_frac = max(0.0, min(1.0, frac))
        self.bar.setValue(int(self._prog_frac * 1000))
        self.update()
        if frac >= 1.0:
            self._prog_timer.stop()

    # ------------------------------------------------------- cosmetics
    def _apply_tooltips(self):
        self.btn_play.setToolTip(
            t("slideshow_pause") if self._playing else t("slideshow_play"))
        self.btn_prev.setToolTip(t("slideshow_prev"))
        self.btn_next.setToolTip(t("slideshow_next"))
        self.btn_exit.setToolTip(t("slideshow_exit"))

    def retranslate(self):
        self._apply_tooltips()
        for i in range(self.combo.count() - 1):
            secs = self.combo.itemData(i)
            self.combo.setItemText(
                i, t("slideshow_interval_item", n=secs))
        if self.combo.currentIndex() == self.combo.count() - 1:
            self.combo.setItemText(self.combo.count() - 1,
                                   t("slideshow_interval_custom"))
        self.combo.setToolTip(t("slideshow_interval"))

    def sizeHint(self):
        return QSize(378, 52)


# ============================================================
#                     ALBUM THEMES
# ============================================================
ALBUM_THEMES = {
    "light": {
        "bg": "#f7f8fa",
        "fg": "#1f2937",
        "accent": "#3b82f6",
        "muted": "#6b7280",
        "font_stack": ("-apple-system, BlinkMacSystemFont, 'Segoe UI',"
                       " Roboto, 'Helvetica Neue', Arial, sans-serif"),
        "card_bg": "#ffffff",
        "radius": 10,
        "gutters": 22,
    },
    "dark": {
        "bg": "#16181c",
        "fg": "#eceff3",
        "accent": "#7aa2f7",
        "muted": "#9aa3b2",
        "font_stack": ("'Segoe UI', 'Helvetica Neue', Roboto, Arial,"
                       " sans-serif"),
        "card_bg": "#1f2229",
        "radius": 10,
        "gutters": 22,
    },
    "warm": {
        "bg": "#fbf3e8",
        "fg": "#3d2b1f",
        "accent": "#c2703d",
        "muted": "#94796a",
        "font_stack": ("Georgia, 'Iowan Old Style', 'Times New Roman',"
                       " serif"),
        "card_bg": "#fffaf3",
        "radius": 6,
        "gutters": 26,
    },
    "minimal": {
        "bg": "#ffffff",
        "fg": "#111111",
        "accent": "#111111",
        "muted": "#8a8a8a",
        "font_stack": ("Helvetica Neue, Helvetica, Arial, sans-serif"),
        "card_bg": "#ffffff",
        "radius": 0,
        "gutters": 14,
    },
}

ALBUM_PAGE_SIZES = ("A4", "Letter")
ALBUM_RENDER_MODE = "album"
ALBUM_JPEG_QUALITY = 85


class AlbumExportOptions(object):
    """Everything the album exporter needs, without any widget coupling."""

    def __init__(self, source_dir="", title="", subtitle="", theme="light",
                 include_dates=True, include_titles=True,
                 include_ratings=False, include_gps=False,
                 include_videos=False, columns=3, page_size="A4",
                 rendered=True, max_edge=1600, include_crop=True,
                 include_adjustments=True):
        self.source_dir = str(source_dir or "")
        self.title = str(title or "")
        self.subtitle = str(subtitle or "")
        self.theme = str(theme or "light")
        self.include_dates = bool(include_dates)
        self.include_titles = bool(include_titles)
        self.include_ratings = bool(include_ratings)
        self.include_gps = bool(include_gps)
        self.include_videos = bool(include_videos)
        self.include_crop = bool(include_crop)
        self.include_adjustments = bool(include_adjustments)
        self.columns = self._clamp_columns(columns)
        self.page_size = (str(page_size)
                          if str(page_size) in ALBUM_PAGE_SIZES else "A4")
        # `rendered=False` remains the explicit "originals only" switch; the
        # two component flags let the user export crop without colour edits.
        self.rendered = bool(rendered) and (self.include_crop
                                           or self.include_adjustments)
        self.max_edge = self._clamp_edge(max_edge)

    def wants_render(self):
        return bool(self.include_crop or self.include_adjustments)

    @staticmethod
    def _clamp_columns(columns):
        try:
            value = int(columns)
        except (TypeError, ValueError):
            value = 3
        return max(2, min(5, value))

    @staticmethod
    def _clamp_edge(max_edge):
        try:
            value = int(max_edge)
        except (TypeError, ValueError):
            value = 1600
        return max(400, min(4000, value))

    def theme_dict(self):
        return ALBUM_THEMES.get(self.theme.lower(),
                               ALBUM_THEMES["light"])

    def effective_title(self):
        if self.title.strip():
            return self.title.strip()
        base = os.path.basename(os.path.normpath(self.source_dir)) \
            if self.source_dir else ""
        return base or t("album_title_default")


# ============================================================
#                  ALBUM HELPERS (module level)
# ============================================================
def _album_escape(text):
    """Minimal HTML escaping (the `html` module is not in the import set)."""
    return (str(text if text is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;")
            .replace("'", "&#39;"))


def _album_sanitize_name(name):
    """Split a source path into a filesystem-safe (stem, ext) pair."""
    base = os.path.basename(str(name or ""))
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "image"
    ext = re.sub(r"[^A-Za-z0-9.]+", "", ext.lower())
    if ext and not ext.startswith("."):
        ext = "." + ext
    return stem, (ext or ".jpg")


def _album_unique_name(stem, ext, used, folder):
    """Pick a name that neither this run nor a previous run has taken."""
    candidate = stem + ext
    n = 1
    while True:
        lowered = candidate.lower()
        path = os.path.join(folder, candidate) if folder else ""
        taken = lowered in used or (path and os.path.exists(path))
        if not taken:
            used.add(lowered)
            return candidate
        candidate = "{}_{}{}".format(stem, n, ext)
        n += 1


def _album_date_text(value):
    """Best-effort ISO-ish date text for a capture_date of unknown type."""
    if value is None:
        return ""
    try:
        if isinstance(value, datetime.datetime):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, datetime.date):
            return value.strftime("%Y-%m-%d")
        text = str(value).strip()
        if not text:
            return ""
        return text.split(" ")[0].split("T")[0]
    except (ValueError, TypeError, AttributeError):
        return ""


def _album_stars(rating):
    try:
        n = max(0, min(5, int(rating)))
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    return "\u2605" * n + "\u2606" * (5 - n)


def _album_coord_text(lat, lon):
    try:
        lat = float(lat)
        lon = float(lon)
    except (TypeError, ValueError):
        return ""
    if lat == 0.0 and lon == 0.0:
        return ""
    return "{:.4f}, {:.4f}".format(lat, lon)


def _album_to_qimage(img):
    """Normalise whatever the shared pipeline returned into a QImage.

    render_image is also used by the viewer/grid, so this part must not
    assume it hands back a QImage specifically.
    """
    if img is None:
        return QImage()
    if isinstance(img, QImage):
        return img
    try:
        if hasattr(img, "convert") and hasattr(img, "tobytes"):
            pil = img if getattr(img, "mode", "") == "RGB" else img.convert(
                "RGB")
            data = pil.tobytes("raw", "RGB")
            return QImage(data, pil.width, pil.height, pil.width * 3,
                          QImage.Format.Format_RGB888).copy()
    except Exception as e:
        logger.warning(f"album: PIL->QImage conversion failed: {e}")
    return QImage()


def _album_scale_to_edge(img, max_edge):
    """Downscale a PIL image in place-ish (returns the image to save)."""
    try:
        w, h = img.size
    except (AttributeError, TypeError):
        return img
    longest = max(int(w or 0), int(h or 0))
    if longest <= max_edge or longest <= 0:
        return img
    try:
        copy_ = img.copy()
        copy_.thumbnail((max_edge, max_edge))
        return copy_
    except Exception as e:
        logger.debug(f"album: thumbnail failed, keeping original: {e}")
        return img


def _album_save_jpeg(img, dest, max_edge=1600):
    """Write `img` (PIL or QImage) to `dest` as JPEG q85. Returns True ok."""
    if isinstance(img, QImage):
        target = img
        if max(target.width(), target.height()) > max_edge:
            target = img.scaled(max_edge, max_edge,
                                Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
        return bool(target.save(dest, "JPEG", ALBUM_JPEG_QUALITY))
    try:
        scaled = _album_scale_to_edge(img, max_edge)
        if getattr(scaled, "mode", "RGB") not in ("RGB", "L"):
            scaled = scaled.convert("RGB")
        scaled.save(dest, "JPEG", quality=ALBUM_JPEG_QUALITY)
        return True
    except Exception as e:
        logger.warning(f"album: could not write {dest}: {e}")
        return False


def _album_elide(painter, text, max_w):
    """Trim `text` with a horizontal ellipsis to fit `max_w` pixels."""
    text = str(text or "")
    fm = painter.fontMetrics()
    if not text or fm.horizontalAdvance(text) <= max_w:
        return text
    ell = "\u2026"
    cut = text
    while cut and fm.horizontalAdvance(cut + ell) > max_w:
        cut = cut[:-1]
    return (cut + ell) if cut else ""


# ============================================================
#                     ALBUM EXPORT WORKER
# ============================================================
class AlbumExportWorker(QObject):
    """Does the actual work; lives on the exporter's QThread.

    Both entry points (run_html / run_pdf) are plain methods so they can
    also be called synchronously by tests without a thread.
    """

    progressChanged = Signal(int, int, str)
    finished = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, store=None, parent=None):
        super().__init__(parent)
        self._store = store
        self._cancel = threading.Event()
        self._kind = "html"
        self._paths = []
        self._options = None

    # ------------------------------------------------------------ setup
    def prepare(self, kind, paths, options):
        self._kind = kind
        self._paths = list(paths or [])
        self._options = options

    def request_cancel(self):
        # Only flips a thread-safe flag, so it is safe to call across
        # threads while the worker is busy running.
        self._cancel.set()

    def is_cancelled(self):
        return self._cancel.is_set()

    @Slot()
    def run(self):
        """Thread entry point: dispatch the prepared job and report."""
        try:
            if self._kind == "pdf":
                self.run_pdf(self._paths, self._options)
            else:
                self.run_html(self._paths, self._options)
        except Exception as e:  # never let an exception cross the thread
            logger.warning(f"album export crashed: {e}")
            self.failed.emit(str(e))

    # ------------------------------------------------------- meta stage
    def _collect_items(self, paths, options):
        """Filter + enrich paths into per-card dicts, in original order."""
        items = []
        for raw in paths:
            path = str(raw)
            if not os.path.isfile(path):
                logger.debug(f"album: skipping missing file {path}")
                continue
            ext = os.path.splitext(path)[1].lower()
            if ext in VIDEO_EXTS and not options.include_videos:
                continue
            meta = {}
            try:
                if self._store is not None:
                    meta = self._store.get_file_meta(path) or {}
            except Exception as e:
                logger.debug(f"album: meta lookup failed for {path}: {e}")
                meta = {}
            date_value = meta.get("capture_date")
            if not date_value:
                try:
                    date_value = get_exif_date(path)
                except Exception:
                    date_value = None
            if not date_value:
                try:
                    date_value = datetime.date.fromtimestamp(
                        os.path.getmtime(path))
                except (OSError, ValueError, OverflowError):
                    date_value = None
            items.append({
                "path": path,
                "name": os.path.basename(path),
                "date": date_value,
                "date_text": _album_date_text(date_value),
                "rating": meta.get("rating", 0) or 0,
                "gps": _album_coord_text(meta.get("gps_lat"),
                                         meta.get("gps_lon")),
                "kind": meta.get("kind") or KIND_PHOTO,
            })
        return items

    def _date_range(self, items):
        stamps = sorted([it["date_text"] for it in items if it["date_text"]])
        if not stamps:
            return ""
        if stamps[0] == stamps[-1]:
            return stamps[0]
        return "{} \u2013 {}".format(stamps[0], stamps[-1])

    # ------------------------------------------------------------ HTML
    def run_html(self, paths, options):
        try:
            return self._run_html(paths, options)
        except Exception as e:
            logger.warning(f"album html export failed: {e}")
            self.failed.emit(str(e))
            return None

    def _run_html(self, paths, options):
        if options is None:
            self.failed.emit(t("album_error_no_dir"))
            return None
        if not paths:
            self.failed.emit(t("album_error_no_images"))
            return None
        out_dir = str(options.source_dir or "")
        if not out_dir:
            self.failed.emit(t("album_error_no_dir"))
            return None
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            self.failed.emit(t("album_error_dir", err=e))
            return None

        items = self._collect_items(paths, options)
        if not items:
            self.failed.emit(t("album_error_no_images"))
            return None
        if self._cancel.is_set():
            self.cancelled.emit()
            return None

        assets_dir = os.path.join(out_dir, "assets")
        try:
            os.makedirs(assets_dir, exist_ok=True)
        except OSError as e:
            self.failed.emit(t("album_error_dir", err=e))
            return None

        total = len(items)
        used = set()
        cards = []
        stage = t("album_stage_render")
        for i, item in enumerate(items):
            if self._cancel.is_set():
                self.cancelled.emit()
                return None
            stem, _ext = _album_sanitize_name(item["name"])
            name = _album_unique_name(stem, ".jpg", used, assets_dir)
            dest = os.path.join(assets_dir, name)
            ok = False
            if options.wants_render():
                try:
                    img = render_image(
                        self._store, item["path"], options.max_edge,
                        ALBUM_RENDER_MODE,
                        ignore_crop=not options.include_crop,
                        use_adjustments=options.include_adjustments)
                except Exception as e:
                    logger.warning(
                        f"album: render_image failed for {item['path']}: {e}")
                    img = None
                if img is not None:
                    ok = _album_save_jpeg(img, dest, options.max_edge)
                    del img
            if not ok:
                # Originals stay untouched: a straight copy is the safe
                # fallback when the pipeline cannot render this file.
                try:
                    shutil.copy2(item["path"], dest)
                    ok = True
                except Exception as e:
                    logger.warning(
                        f"album: copy failed {item['path']}: {e}")
            if not ok:
                used.discard(name.lower())
                continue
            cards.append({
                "asset": "assets/" + name,
                "name": item["name"],
                "date": item["date_text"],
                "rating": item["rating"],
                "gps": item["gps"],
            })
            self.progressChanged.emit(i + 1, total, stage)

        if not cards:
            self.failed.emit(t("album_error_no_images"))
            return None
        if self._cancel.is_set():
            self.cancelled.emit()
            return None

        self.progressChanged.emit(total, total, t("album_stage_write"))
        doc = self._html_document(cards, options,
                                  self._date_range(items))
        index_path = os.path.join(out_dir, "index.html")
        try:
            with open(index_path, "w", encoding="utf-8") as fh:
                fh.write(doc)
        except OSError as e:
            logger.warning(f"album: cannot write {index_path}: {e}")
            self.failed.emit(t("album_error_dir", err=e))
            return None
        self.finished.emit(index_path)
        return index_path

    def _html_document(self, cards, options, date_range):
        theme = options.theme_dict()
        title = _album_escape(options.effective_title())
        subtitle = _album_escape(options.subtitle.strip())
        subtitle_html = ('<p class="sub">%s</p>' % subtitle) if subtitle \
            else ""
        meta_bits = [b for b in (
            _album_escape(date_range) if options.include_dates else "",
            _album_escape(t("album_cover_count", n=len(cards))),
        ) if b]
        range_html = '<p class="range">%s</p>' % ("  \u00b7  ".join(
            meta_bits))

        cols = options.columns
        narrow_cols = min(cols, 3)
        tiny_cols = min(cols, 2)

        css = """
:root {
  --bg: %(bg)s; --fg: %(fg)s; --accent: %(accent)s;
  --muted: %(muted)s; --card: %(card_bg)s;
  --radius: %(radius)dpx; --gap: %(gutters)dpx;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%%; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font-family: %(font_stack)s; line-height: 1.5; }
header { padding: calc(var(--gap) * 2.2) var(--gap) var(--gap); }
h1 { margin: 0; font-size: clamp(24px, 3.2vw, 40px);
  letter-spacing: -0.02em; }
.sub { margin: .55rem 0 0; color: var(--muted); font-size: 1.05rem; }
.range { margin: .7rem 0 0; color: var(--muted); font-size: .82rem;
  letter-spacing: .06em; text-transform: uppercase; }
header::after { content: ""; display: block; height: 3px;
  width: 72px; margin-top: 1.1rem; background: var(--accent); }
main { padding: var(--gap); }
.album-grid { column-count: %(cols)d; column-gap: var(--gap); }
figure { margin: 0 0 var(--gap); background: var(--card);
  border-radius: var(--radius); overflow: hidden; break-inside: avoid;
  page-break-inside: avoid; display: inline-block; width: 100%%; }
figure img { display: block; width: 100%%; height: auto; }
figcaption { padding: .55rem .8rem .7rem; font-size: .85rem; }
.name { font-weight: 600; }
.meta { color: var(--muted); font-size: .95em; margin-top: .15rem; }
.stars { color: var(--accent); letter-spacing: .1em; }
footer { padding: var(--gap); color: var(--muted); font-size: .8rem;
  border-top: 1px solid var(--muted); margin: 0 var(--gap) var(--gap); }
@media (max-width: 1100px) {
  .album-grid { column-count: %(narrow)d; }
}
@media (max-width: 700px) {
  .album-grid { column-count: %(tiny)d; }
}
@media print {
  body { background: #fff; }
  .album-grid { column-count: %(pc)d; }
  figure { border: 1px solid #ddd; }
}
""" % {
            "bg": theme["bg"], "fg": theme["fg"], "accent": theme["accent"],
            "muted": theme["muted"], "card_bg": theme["card_bg"],
            "radius": int(theme["radius"]), "gutters": int(theme["gutters"]),
            "font_stack": theme["font_stack"], "cols": cols,
            "narrow": narrow_cols, "tiny": tiny_cols,
            "pc": max(2, min(3, cols)),
        }

        chunks = []
        for card in cards:
            parts = []
            if options.include_titles:
                parts.append('<div class="name">%s</div>'
                             % _album_escape(card["name"]))
            meta_line = []
            if options.include_dates and card["date"]:
                meta_line.append(_album_escape(card["date"]))
            if options.include_gps and card["gps"]:
                meta_line.append(_album_escape(card["gps"]))
            if meta_line:
                parts.append('<div class="meta">%s</div>'
                             % " \u00b7 ".join(meta_line))
            if options.include_ratings:
                stars = _album_stars(card["rating"])
                if stars:
                    parts.append('<div class="stars">%s</div>'
                                 % _album_escape(stars))
            caption = ('<figcaption>%s</figcaption>' % "".join(parts)) \
                if parts else ""
            chunks.append(
                '<figure><img src="%s" alt="%s" loading="lazy"'
                ' decoding="async">%s</figure>'
                % (_album_escape(card["asset"]),
                   _album_escape(card["name"]), caption))

        return """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s</title>
<style>%(css)s</style>
</head>
<body>
<header>
<h1>%(title)s</h1>
%(subtitle)s
%(range)s
</header>
<main>
<div class="album-grid">
%(cards)s
</div>
</main>
<footer>%(footer)s</footer>
</body>
</html>
""" % {
            "title": title,
            "subtitle": subtitle_html,
            "range": range_html,
            "css": css,
            "cards": "\n".join(chunks),
            "footer": _album_escape(t("album_generated_by")),
        }

    # ------------------------------------------------------------- PDF
    def run_pdf(self, paths, options):
        try:
            return self._run_pdf(paths, options)
        except Exception as e:
            logger.warning(f"album pdf export failed: {e}")
            self.failed.emit(str(e))
            return None

    def _run_pdf(self, paths, options):
        if options is None:
            self.failed.emit(t("album_error_no_dir"))
            return None
        if not paths:
            self.failed.emit(t("album_error_no_images"))
            return None
        out_dir = str(options.source_dir or "")
        if not out_dir:
            self.failed.emit(t("album_error_no_dir"))
            return None
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            self.failed.emit(t("album_error_dir", err=e))
            return None

        items = self._collect_items(paths, options)
        if not items:
            self.failed.emit(t("album_error_no_images"))
            return None
        if self._cancel.is_set():
            self.cancelled.emit()
            return None

        stem = _album_sanitize_name(options.effective_title())[0]
        pdf_path = os.path.join(out_dir, stem + ".pdf")
        n = 1
        while os.path.exists(pdf_path):
            pdf_path = os.path.join(out_dir, "{}_{}.pdf".format(stem, n))
            n += 1

        dpi = 150
        writer = QPdfWriter(pdf_path)
        writer.setResolution(dpi)
        try:
            writer.setCreator("Memory Calendar v2.0")
            writer.setTitle(options.effective_title())
        except (AttributeError, TypeError):
            pass
        page_id = (QPageSize.PageSizeId.Letter
                   if options.page_size == "Letter"
                   else QPageSize.PageSizeId.A4)
        try:
            writer.setPageSize(QPageSize(page_id))
            writer.setPageOrientation(QPageLayout.Orientation.Portrait)
        except (AttributeError, TypeError, RuntimeError) as e:
            logger.debug(f"album pdf: page setup fallback: {e}")

        try:
            page_rect = writer.pageLayout().paintRectPixels(dpi)
            page_w, page_h = page_rect.width(), page_rect.height()
        except (AttributeError, RuntimeError):
            page_w, page_h = writer.width(), writer.height()
        if page_w <= 0 or page_h <= 0:
            self.failed.emit(t("album_error_dir", err="empty page size"))
            return None

        gap = max(6.0, page_w * 0.018)
        mx = page_w * 0.052
        my = page_h * 0.048
        content_w = page_w - 2 * mx
        content_h = page_h - 2 * my
        cols = options.columns
        cell_w = (content_w - gap * (cols - 1)) / float(cols)
        caption_h = (cell_w * 0.16) if (options.include_dates
                                        or options.include_titles) else 2.0
        want_h = cell_w * 0.78
        rows = int((content_h + gap) // (want_h + caption_h + gap))
        rows = max(1, min(6, rows))
        per_page = cols * rows
        cell_h = (content_h - gap * (rows - 1)) / float(rows)
        img_h = max(20.0, cell_h - caption_h)
        total_pages = 1 + int((len(items) + per_page - 1) // per_page)

        painter = QPainter()
        try:
            if not painter.begin(writer):
                self.failed.emit(t("album_error_dir", err="PDF device"))
                return None
            base_font = QFont(FONT_FAMILY)
            date_range = self._date_range(items)
            self._draw_cover(painter, options, len(items), date_range,
                             page_w, page_h, mx, my, base_font)

            stage = t("album_stage_pdf")
            for page_idx in range(1, total_pages):
                if self._cancel.is_set():
                    painter.end()
                    try:
                        os.unlink(pdf_path)
                    except OSError:
                        pass
                    self.cancelled.emit()
                    return None
                writer.newPage()
                self._draw_grid_page(
                    painter, items, options, page_idx, total_pages,
                    page_w, page_h, mx, my, content_w, cell_w, cell_h,
                    img_h, caption_h, gap, cols, rows, per_page,
                    base_font, stage)
            painter.end()
        except Exception as e:
            try:
                painter.end()
            except Exception:
                pass
            logger.warning(f"album pdf drawing failed: {e}")
            self.failed.emit(str(e))
            try:
                if os.path.exists(pdf_path):
                    os.unlink(pdf_path)
            except OSError:
                pass
            return None

        if self._cancel.is_set():
            # Cancel arrived inside the last page, after the loop's check.
            try:
                os.unlink(pdf_path)
            except OSError:
                pass
            self.cancelled.emit()
            return None

        try:
            size = os.path.getsize(pdf_path)
        except OSError:
            size = 0
        if size <= 0:
            self.failed.emit(t("album_error_dir", err="empty PDF"))
            return None
        self.finished.emit(pdf_path)
        return pdf_path

    def _draw_footer(self, painter, text, page_w, page_h, my):
        font = QFont(FONT_FAMILY)
        font.setPixelSize(max(8, int(page_h * 0.0125)))
        painter.setFont(font)
        painter.setPen(QPen(QColor(140, 140, 140)))
        painter.drawText(
            QRectF(0, page_h - my * 0.72, page_w - my * 0.5,
                   my * 0.6),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            _album_elide(painter, text, page_w * 0.5))

    def _draw_cover(self, painter, options, count, date_range,
                    page_w, page_h, mx, my, base_font):
        theme_bg = QColor(250, 250, 250)
        painter.fillRect(QRectF(0, 0, page_w, page_h), theme_bg)
        accent = QColor(COLOR_PRIMARY)
        painter.fillRect(QRectF(mx, page_h * 0.30, page_w * 0.10,
                                max(3.0, page_h * 0.006)), accent)

        title_font = QFont(base_font)
        title_font.setPixelSize(max(14, int(page_h * 0.075)))
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QPen(QColor(31, 41, 55)))
        box_w = page_w - 2 * mx
        painter.drawText(
            QRectF(mx, page_h * 0.35, box_w, page_h * 0.14),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            _album_elide(painter, options.effective_title(), box_w))

        y = page_h * 0.35 + page_h * 0.14
        if options.subtitle.strip():
            sub_font = QFont(base_font)
            sub_font.setPixelSize(max(10, int(page_h * 0.030)))
            painter.setFont(sub_font)
            painter.setPen(QPen(QColor(90, 90, 96)))
            painter.drawText(
                QRectF(mx, y, box_w, page_h * 0.05),
                int(Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignTop),
                _album_elide(painter, options.subtitle.strip(), box_w))
            y += page_h * 0.06

        info_font = QFont(base_font)
        info_font.setPixelSize(max(9, int(page_h * 0.022)))
        painter.setFont(info_font)
        painter.setPen(QPen(QColor(120, 120, 126)))
        lines = []
        if date_range and options.include_dates:
            lines.append(date_range)
        lines.append(t("album_cover_count", n=count))
        for line in lines:
            painter.drawText(
                QRectF(mx, y, box_w, page_h * 0.04),
                int(Qt.AlignmentFlag.AlignLeft
                    | Qt.AlignmentFlag.AlignTop),
                _album_elide(painter, line, box_w))
            y += page_h * 0.032

        self._draw_footer(painter, t("album_generated_by"),
                          page_w, page_h, my)

    def _draw_grid_page(self, painter, items, options, page_idx,
                        total_pages, page_w, page_h, mx, my, content_w,
                        cell_w, cell_h, img_h, caption_h, gap, cols, rows,
                        per_page, base_font, stage):
        painter.fillRect(QRectF(0, 0, page_w, page_h),
                         QColor(255, 255, 255))
        start = (page_idx - 1) * per_page
        name_font = QFont(base_font)
        name_font.setPixelSize(max(8, int(cell_w * 0.055)))
        meta_font = QFont(base_font)
        meta_font.setPixelSize(max(7, int(cell_w * 0.045)))
        total = len(items)

        for slot in range(per_page):
            idx = start + slot
            if idx >= total:
                break
            if self._cancel.is_set():
                return
            item = items[idx]
            row = slot // cols
            col = slot % cols
            x = mx + col * (cell_w + gap)
            y = my + row * (cell_h + gap)

            target_px = int(min(options.max_edge,
                                max(320.0, 2.0 * max(cell_w, img_h))))
            qimg = QImage()
            if options.wants_render():
                try:
                    raw = render_image(
                        self._store, item["path"], target_px,
                        ALBUM_RENDER_MODE,
                        ignore_crop=not options.include_crop,
                        use_adjustments=options.include_adjustments)
                    qimg = _album_to_qimage(raw)
                    del raw
                except Exception as e:
                    logger.debug(f"album pdf: render failed {item['path']}:"
                                 f" {e}")
                    qimg = QImage()
            if qimg.isNull():
                # Fall back to plain decoding so one bad file cannot
                # leave a hole in the album.
                reader = QImageReader(item["path"])
                reader.setAutoTransform(True)
                qimg = reader.read()
            if qimg.isNull():
                painter.setPen(QPen(QColor(160, 160, 160)))
                painter.setFont(meta_font)
                painter.drawText(
                    QRectF(x, y, cell_w, img_h),
                    int(Qt.AlignmentFlag.AlignCenter),
                    _album_elide(painter, item["name"], cell_w))
            else:
                scaled = qimg.scaled(max(16, int(cell_w)),
                                     max(16, int(img_h)),
                                     Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode
                                     .SmoothTransformation)
                qimg = QImage()  # release the full-size decode at once
                sw, sh = scaled.width(), scaled.height()
                painter.drawImage(
                    QRectF(x + (cell_w - sw) / 2.0,
                           y + (img_h - sh) / 2.0, sw, sh), scaled)
                scaled = QImage()

            cap_y = y + img_h + max(1.0, caption_h * 0.10)
            cap_h = max(4.0, caption_h * 0.9)
            painter.setPen(QPen(QColor(31, 41, 55)))
            painter.setFont(name_font)
            if options.include_titles:
                painter.drawText(
                    QRectF(x, cap_y, cell_w, cap_h * 0.55),
                    int(Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignTop),
                    _album_elide(painter, item["name"], cell_w))
            foot_bits = []
            if options.include_dates and item["date_text"]:
                foot_bits.append(item["date_text"])
            if options.include_ratings:
                stars = _album_stars(item["rating"])
                if stars:
                    foot_bits.append(stars)
            if options.include_gps and item["gps"]:
                foot_bits.append(item["gps"])
            if foot_bits:
                painter.setPen(QPen(QColor(125, 125, 132)))
                painter.setFont(meta_font)
                painter.drawText(
                    QRectF(x, cap_y + cap_h * 0.55, cell_w, cap_h * 0.45),
                    int(Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignTop),
                    _album_elide(painter, "  \u00b7  ".join(foot_bits),
                                 cell_w))
            self.progressChanged.emit(min(total, idx + 1), total, stage)

        self._draw_footer(
            painter, t("album_page_of", cur=page_idx, total=total_pages),
            page_w, page_h, my)


# ============================================================
#                     ALBUM EXPORTER (thread owner)
# ============================================================
class AlbumExporter(QObject):
    """Owns the worker thread; the only object the UI should talk to."""

    progressChanged = Signal(int, int, str)
    finished = Signal(str)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, store=None, parent=None):
        super().__init__(parent)
        self._store = store
        self._thread = None
        self._worker = None

    @property
    def is_running(self):
        return self._thread is not None

    def export_html(self, paths, options):
        return self._start("html", paths, options)

    def export_pdf(self, paths, options):
        return self._start("pdf", paths, options)

    def cancel(self):
        worker = self._worker
        if worker is not None:
            try:
                worker.request_cancel()
            except RuntimeError:
                pass

    def _start(self, kind, paths, options):
        if self._thread is not None:
            self.failed.emit(t("album_error_busy"))
            return None
        if not paths:
            self.failed.emit(t("album_error_no_images"))
            return None
        if options is None or not str(options.source_dir or ""):
            self.failed.emit(t("album_error_no_dir"))
            return None
        try:
            worker = AlbumExportWorker(self._store)
            worker.prepare(kind, list(paths), options)
            thread = QThread(self)
            worker.moveToThread(thread)
            thread.started.connect(worker.run)
            worker.progressChanged.connect(self.progressChanged)
            worker.finished.connect(self._on_worker_done)
            worker.failed.connect(self._on_worker_error)
            worker.cancelled.connect(self._on_worker_cancelled)
            # The worker outlives every signal above, so hand its
            # destruction to the thread's own event loop.
            thread.finished.connect(worker.deleteLater)
            self._worker = worker
            self._thread = thread
            thread.start()
            return thread
        except Exception as e:
            logger.warning(f"album export could not start: {e}")
            self._worker = None
            self._thread = None
            self.failed.emit(str(e))
            return None

    def _teardown(self):
        thread = self._thread
        self._thread = None
        self._worker = None
        if thread is None:
            return
        try:
            thread.quit()
            thread.wait(3000)
            thread.deleteLater()
        except RuntimeError:
            pass

    def _on_worker_done(self, output_path):
        self._teardown()
        self.finished.emit(output_path)

    def _on_worker_error(self, message):
        self._teardown()
        self.failed.emit(message)

    def _on_worker_cancelled(self):
        self._teardown()
        self.cancelled.emit()


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
