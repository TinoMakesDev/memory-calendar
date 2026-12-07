"""first-run tour overlay and script.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403
from .storage import *  # noqa: F401,F403
from .render import *  # noqa: F401,F403
from .gallery_model import *  # noqa: F401,F403
from .showcase import *  # noqa: F401,F403
from .geo import *  # noqa: F401,F403
from .i18n import *  # noqa: F401,F403
from .media import *  # noqa: F401,F403
from .calendar import *  # noqa: F401,F403
from .gallery_ui import *  # noqa: F401,F403
from .viewer import *  # noqa: F401,F403



# ============================================================
#                     ONBOARDING (v2)
# ============================================================
class OnboardingOverlay(QWidget):
    """Semi-transparent tour that spotlights one widget per step.

    The spotlight is drawn from the target widget's geometry, so the tour
    follows the real layout at any window size instead of relying on fixed
    coordinates. It never blocks the app permanently: Esc, Skip and "don't
    show again" all dismiss it, and Help can restart it.
    """

    finished = Signal(bool)      # True when the user asked not to see it again

    def __init__(self, parent, steps, start_index=0):
        super().__init__(parent)
        self.setObjectName("onboarding_overlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.steps = list(steps)
        self.index = max(0, min(start_index, len(self.steps) - 1))
        self._dont_show = False
        self._rect = QRect()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch(1)
        self.card = QFrame()
        self.card.setObjectName("onboarding_card")
        self.card.setFixedWidth(420)
        # The card sits on top of the dimmed app, so it needs its own solid
        # background: without it the tour text is unreadable over content.
        self.card.setStyleSheet(
            f"QFrame#onboarding_card {{ background-color: {COLOR_SURFACE};"
            f" border: 1px solid {COLOR_BORDER}; border-radius: 12px; }}")
        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(20, 18, 20, 16)
        card_lay.setSpacing(10)
        self.lbl_step = QLabel("")
        self.lbl_step.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px;")
        self.lbl_title = QLabel("")
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setStyleSheet(
            f"color: {COLOR_TEXT}; font-size: 16px; font-weight: 600;")
        self.lbl_body = QLabel("")
        self.lbl_body.setWordWrap(True)
        self.lbl_body.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 13px;")
        self.chk_dont = QCheckBox(t("tutorial_dont_show"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_back = QPushButton(t("tutorial_back"))
        self.btn_next = QPushButton(t("tutorial_next"))
        self.btn_next.setObjectName("primary")
        self.btn_skip = QPushButton(t("tutorial_skip"))
        row.addWidget(self.chk_dont, 1)
        row.addWidget(self.btn_skip)
        row.addWidget(self.btn_back)
        row.addWidget(self.btn_next)
        card_lay.addWidget(self.lbl_step)
        card_lay.addWidget(self.lbl_title)
        card_lay.addWidget(self.lbl_body)
        card_lay.addSpacing(4)
        card_lay.addLayout(row)
        holder = QHBoxLayout()
        holder.setContentsMargins(24, 0, 24, 24)
        holder.addWidget(self.card, 0, Qt.AlignmentFlag.AlignLeft)
        holder.addStretch(1)
        lay.addLayout(holder)

        self.btn_next.clicked.connect(self._next)
        self.btn_back.clicked.connect(self._back)
        self.btn_skip.clicked.connect(self.dismiss)

        if parent is not None:
            self.setGeometry(parent.rect())
        # The card must not be painted at its temporary default position.
        self.card.hide()
        self._apply_step()
        self.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self._apply_step()
        self.card.show()
        self.raise_()

    # ---- painting
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        shade = QColor(0, 0, 0, 150)
        if self._rect.isNull() or not self._rect.isValid():
            p.fillRect(self.rect(), shade)
            return
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        hole = QPainterPath()
        hole.addRoundedRect(QRectF(self._rect.adjusted(-6, -6, 6, 6)), 10, 10)
        p.fillPath(path.subtracted(hole), shade)
        p.setPen(QPen(QColor(COLOR_PRIMARY), 2))
        p.drawRoundedRect(
            QRectF(self._rect.adjusted(-6, -6, 6, 6)), 10, 10)

    # ---- steps
    def _apply_step(self):
        if not self.steps:
            self.dismiss()
            return
        step = self.steps[self.index]
        self.lbl_step.setText(
            t("tutorial_step_of", cur=self.index + 1, total=len(self.steps)))
        self.lbl_title.setText(step.get("title", ""))
        self.lbl_body.setText(step.get("body", ""))
        self.btn_back.setEnabled(self.index > 0)
        self.btn_next.setText(
            t("tutorial_finish") if self.index == len(self.steps) - 1
            else t("tutorial_next"))
        _show = step.get("show")
        if callable(_show) and getattr(self, "_shown_index", None) != self.index:
            self._shown_index = self.index
            try:
                _show()
            except Exception:
                logger.debug("tutorial step navigation failed", exc_info=True)
        _widget = step.get("widget")
        QTimer.singleShot(80, lambda w=_widget: self._spotlight(w))

    def _spotlight(self, widget):
        rect = QRect()
        try:
            if widget is not None and widget.isVisible():
                top_left = widget.mapTo(self.parentWidget(), QPoint(0, 0))
                rect = QRect(top_left, widget.size())
        except Exception:
            rect = QRect()
        self._rect = rect
        self.update()
        self._place_card(rect)

    def _place_card(self, rect):
        geo = self.geometry()
        card_h = self.card.sizeHint().height()
        if rect.isNull():
            x = max(24, geo.width() - self.card.width() - 40)
            y = geo.height() - card_h - 40
        else:
            below = rect.bottom() + 18
            if below + card_h + 40 < geo.height():
                y = below
            else:
                y = max(24, rect.top() - card_h - 18)
            x = min(max(24, rect.left()), max(24, geo.width() - self.card.width() - 24))
        self.card.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self._apply_step()

    # ---- navigation
    def _next(self):
        if self.index >= len(self.steps) - 1:
            self.dismiss(complete=True)
            return
        self.index += 1
        self._apply_step()

    def _back(self):
        if self.index > 0:
            self.index -= 1
            self._apply_step()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.dismiss()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                     Qt.Key.Key_Space, Qt.Key.Key_Right):
            self._next()
        elif key == Qt.Key.Key_Left:
            self._back()
        else:
            super().keyPressEvent(event)

    def dismiss(self, complete=False):
        self._dont_show = self.chk_dont.isChecked()
        # Stop every navigation callback: a hidden/deleted overlay must never
        # react to a later resize and jump the user to Calendar.
        self.steps = []
        self.finished.emit(self._dont_show)
        self.hide()
        self.deleteLater()


def build_tour_steps(main):
    """Tour script: every step points at a live widget of the running app."""
    return [
        {"title": t("tutorial_s1_title"), "body": t("tutorial_s1_body"),
         "widget": getattr(main, "btn_import", None),
         "show": lambda: main.show_calendar_home()},
        {"title": t("tutorial_s2_title"), "body": t("tutorial_s2_body"),
         "widget": getattr(main, "btn_nav_all", None),
         "show": lambda: main.open_all_media()},
        {"title": t("tutorial_s3_title"), "body": t("tutorial_s3_body"),
         "widget": main.gallery_view.filter_bar
         if hasattr(main, "gallery_view") else None,
         "show": lambda: main.open_all_media()},
        {"title": t("tutorial_s4_title"), "body": t("tutorial_s4_body"),
         "widget": getattr(main, "btn_nav_map", None),
         "show": lambda: main.open_map()},
        {"title": t("tutorial_s5_title"), "body": t("tutorial_s5_body"),
         "widget": getattr(main, "btn_nav_set", None),
         "show": lambda: main.switch_tab(2)},
        {"title": t("tutorial_s6_title"), "body": t("tutorial_s6_body"),
         "widget": getattr(main, "btn_nav_cal", None),
         "show": lambda: main.show_calendar_home()},
    ]


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
