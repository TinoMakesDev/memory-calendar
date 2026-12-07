"""fullscreen photo viewer.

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
from .features.photo_edit import PhotoEditDialog
from .ui.icons import icon as _viewer_icon
from .calendar import *  # noqa: F401,F403
from .gallery_ui import *  # noqa: F401,F403



#                     ASSIGN EVENT DIALOG
# ============================================================
class AssignEventDialog(QDialog):
    def __init__(self, category_names, parent=None, default_name=None):
        super().__init__(parent)
        self.setWindowTitle(t("title_assign_event"))
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        if category_names:
            layout.addWidget(QLabel(t("label_existing_events")))
            self.combo = QComboBox()
            self.combo.addItems(category_names)
            if default_name:
                # Preselect the event used last time: repeating the same
                # album is the common case and should cost one click.
                idx = self.combo.findText(str(default_name))
                if idx >= 0:
                    self.combo.setCurrentIndex(idx)
            self.combo.setStyleSheet("padding: 8px; font-size: 14px; min-height: 28px;")
            layout.addWidget(self.combo)
            layout.addSpacing(6)
        layout.addWidget(QLabel(t("label_new_event")))
        self.input = QLineEdit()
        self.input.setPlaceholderText(t("placeholder_new_event"))
        self.input.setStyleSheet("padding: 8px; font-size: 14px;")
        layout.addWidget(self.input)
        hint = QLabel(t("hint_assign_event"))
        hint.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px;")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        btns = QDialogButtonBox()
        btns.addButton(t("dialog_ok"), QDialogButtonBox.ButtonRole.AcceptRole)
        btns.addButton(t("dialog_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def get_name(self):
        new = self.input.text().strip()
        if new:
            return new
        if hasattr(self, "combo") and self.combo.currentText():
            return self.combo.currentText().strip()
        return ""


# ============================================================
#                     IMAGE VIEWER
# ============================================================
# [PATCH-1.1-01a]
class ViewerGraphicsView(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_filepath = None
        self.drag_start_pos = None
        self._is_fitted = True  # True when image is at fit-zoom

    def wheelEvent(self, event):
        # wheel zoom on QGraphicsView
        if self.scene() and self.scene().items():
            factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
            self.scale(factor, factor)
            self._is_fitted = False
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        # Left-drag starts file DnD when image is at fit zoom
        _can_dnd = self._is_fitted or bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if (event.buttons() & Qt.MouseButton.LeftButton
                and self.current_filepath and os.path.exists(self.current_filepath)
                and _can_dnd):
            if self.drag_start_pos is not None:
                if (event.position().toPoint() - self.drag_start_pos).manhattanLength() > QApplication.startDragDistance():
                    _win = self.window()
                    _paths, _rendered = prepare_drag_paths(
                        getattr(_win, "store", None),
                        [self.current_filepath],
                        getattr(_win, "config", {}) or {})
                    mime = QMimeData()
                    mime.setUrls([QUrl.fromLocalFile(p) for p in _paths])
                    drag = QDrag(self)
                    drag.setMimeData(mime)
                    drag.exec(Qt.DropAction.CopyAction)
                    self.drag_start_pos = None
                    return
        super().mouseMoveEvent(event)


# [PATCH-1.1-FIX15-H2] dedicated exception for rotate refusals
# whose message is already user-complete and localized (multi-frame,
# HEIF unavailable). Bypasses the "Could not rotate: <err>" wrapper.
class _RotateRefusedError(Exception):
    pass


class ImageViewer(QWidget):
    def eventFilter(self, watched, event):
        # Any pointer activity over the photo reveals the slideshow transport
        # and re-arms its auto-hide timer.
        try:
            if watched is self.view and event.type() in (
                    QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
                    QEvent.Type.Enter):
                self.slideshow_controls.notify_activity()
        except Exception:
            pass
        return super().eventFilter(watched, event)
    go_back = Signal()
    file_deleted = Signal(str, str)
    file_rotated = Signal(str)
    assign_event = Signal(str)
    remove_from_event = Signal(str)
    copy_to_clipboard = Signal(str)  # sync with MainWindow
    undo_requested = Signal()
    redo_requested = Signal()
    ratingRequested = Signal(int)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.top_bar = QWidget()
        top = QHBoxLayout(self.top_bar)
        top.setContentsMargins(20, 12, 20, 12)

        self.btn_undo = QPushButton(t("btn_undo"))
        self.btn_undo.clicked.connect(self.undo_requested.emit)
        self.btn_redo = QPushButton(t("btn_redo"))
        self.btn_redo.clicked.connect(self.redo_requested.emit)
        self.btn_close = QPushButton(t("btn_close"))
        self.btn_close.clicked.connect(self.go_back.emit)
        self.btn_rotate_left = QPushButton(t("btn_rotate_left"))
        self.btn_rotate_right = QPushButton(t("btn_rotate_right"))
        self.btn_event = QPushButton(t("btn_event"))
        self.btn_copy = QPushButton(t("btn_copy"))
        self.btn_delete = QPushButton(t("btn_delete"))
        self.btn_crop = QPushButton(t("btn_crop"))
        self.btn_edit = QPushButton(t("btn_edit_photo"))
        self.btn_crop.setObjectName("accent")
        self.btn_edit.setObjectName("accent")
        self.btn_reset_edits = QPushButton(t("btn_reset_edits"))
        self.btn_play = QPushButton(t("btn_slideshow"))
        self.btn_rotate_left.clicked.connect(lambda: self.rotate_image(90))
        self.btn_rotate_right.clicked.connect(lambda: self.rotate_image(-90))
        self.btn_event.clicked.connect(self._emit_assign_event)
        self.btn_copy.clicked.connect(self.copy_current)
        self.btn_delete.clicked.connect(self.delete_current)
        self.btn_crop.clicked.connect(self.open_crop_editor)
        self.btn_edit.clicked.connect(self.open_photo_editor)
        self.btn_reset_edits.clicked.connect(self.reset_edits)
        self.btn_crop.setToolTip(t("btn_crop_tip"))
        self.btn_reset_edits.setToolTip(t("btn_reset_edits_tip"))
        self.btn_play.setToolTip(t("btn_slideshow_tip"))
        self.lbl_title = QLabel("")
        self.lbl_counter = QLabel("")
        self.lbl_rating = QLabel("")
        self.lbl_rating.setToolTip(t("rating_label"))

        top.addWidget(self.btn_undo)
        top.addWidget(self.btn_redo)
        top.addSpacing(10)
        top.addWidget(self.btn_close)
        top.addSpacing(16)
        top.addWidget(self.btn_rotate_left)
        top.addWidget(self.btn_rotate_right)
        top.addWidget(self.btn_crop)
        top.addWidget(self.btn_edit)
        top.addWidget(self.btn_event)
        top.addWidget(self.btn_copy)
        top.addWidget(self.btn_delete)
        top.addWidget(self.btn_play)
        self.btn_reset_edits.hide()
        top.addSpacing(16)
        top.addWidget(self.lbl_title)
        top.addStretch()
        top.addWidget(self.lbl_rating)
        top.addWidget(self.lbl_counter)

        self.view = ViewerGraphicsView()
        self.view.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scene_ = QGraphicsScene()
        self.view.setScene(self.scene_)
        self.pixmap_item = None

        layout.addWidget(self.top_bar)
        layout.addWidget(self.view)

        self.current_index = -1
        self.files = []
        # NB-24: saved QTransform to re-apply on next/prev (zoom/pan
        # preservation). Cleared on load_image (new gallery) and after
        # being applied once. None = fitInView path.
        self._saved_transform = None
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(
            lambda pos: self.show_context_menu(self.view.mapTo(self, pos)))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # [PATCH-1.1-FIX15-H2] reentrancy guard for rotate - HEIC
        # encode is slow (E9); a second click during the encode used
        # to start a second parallel rotate and produce a duplicate
        # refusal / save dialog.
        self._rotating = False
        # [V2] library store + slideshow transport
        self.store = None
        self.slideshow_controls = SlideshowControls(self)
        self.view.installEventFilter(self)
        try:
            self.slideshow_controls.attach(self, "br", 18)
        except Exception:
            pass
        self.slideshow_controls.hide()

        # QShortcut -> QAction refactor. Widget-context actions
        # created by rebind_hotkeys(config) -- called from
        # MainWindow.setup_shortcuts after config is loaded.
        # NOTE: delete (Del) and copy (Ctrl+C) are handled by
        # MainWindow ApplicationShortcut dispatch -- see
        # _on_delete_action / _on_copy_action. They are NOT
        # registered here to avoid Qt shortcut ambiguity.
        self._actions = {}
        self.update_theme()
        self._apply_icons()

    def _apply_icons(self):
        color = COLOR_MUTED
        pairs = (
            (self.btn_undo, "undo"), (self.btn_redo, "redo"),
            (self.btn_close, "close"), (self.btn_rotate_left, "rotate"),
            (self.btn_rotate_right, "rotate"), (self.btn_crop, "crop"),
            (self.btn_edit, "settings"), (self.btn_event, "event"),
            (self.btn_copy, "copy"), (self.btn_delete, "delete"),
            (self.btn_play, "slideshow"),
        )
        for button, name in pairs:
            try:
                button.setIcon(_viewer_icon(name, color, 16))
                button.setIconSize(QSize(16, 16))
            except Exception:
                pass

    def retranslate(self):
        self.btn_undo.setText(t("btn_undo"))
        self.btn_redo.setText(t("btn_redo"))
        self.btn_close.setText(t("btn_close"))
        self.btn_rotate_left.setText(t("btn_rotate_left"))
        self.btn_rotate_right.setText(t("btn_rotate_right"))
        self.btn_event.setText(t("btn_event"))
        self.btn_copy.setText(t("btn_copy"))
        self.btn_delete.setText(t("btn_delete"))

    def update_theme(self):
        self.top_bar.setStyleSheet(f"background: {COLOR_SURFACE}; border-bottom: 1px solid {COLOR_BORDER};")
        btn_style = (f"QPushButton {{ background-color: {COLOR_SURFACE}; color: {COLOR_TEXT}; "
                     f"border: 1px solid {COLOR_MUTED}; padding: 8px 16px; border-radius: 6px; font-weight: 600; }} "
                     f"QPushButton:hover {{ background-color: {COLOR_PRIMARY_LT}; border-color: {COLOR_PRIMARY}; }}")
        btn_danger = (f"QPushButton {{ background-color: {COLOR_DANGER}; color: white; border: none; "
                      f"padding: 8px 16px; border-radius: 6px; font-weight: 600; }} "
                      f"QPushButton:hover {{ background-color: {COLOR_DANGER_DK}; }}")
        for b in (self.btn_close, self.btn_rotate_left, self.btn_rotate_right,
                  self.btn_event, self.btn_copy, self.btn_undo, self.btn_redo,
                  self.btn_crop, self.btn_edit, self.btn_reset_edits,
                  self.btn_play):
            b.setStyleSheet(btn_style)
        self.btn_delete.setStyleSheet(btn_danger)
        self.view.setStyleSheet(f"background-color: {COLOR_BG}; border: none;")
        self.lbl_title.setStyleSheet(f"color: {COLOR_TEXT}; font-size: 14px;")
        self.lbl_counter.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 13px;")
        try:
            self.slideshow_controls.refresh_theme()
        except Exception:
            pass

    def keyPressEvent(self, event):
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.NoModifier:
            key = event.key()
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_5:
                self.ratingRequested.emit(int(key) - int(Qt.Key.Key_0))
                event.accept()
                return
            if key == Qt.Key.Key_0:
                self.ratingRequested.emit(0)
                event.accept()
                return
        super().keyPressEvent(event)

    def rebind_hotkeys(self, config):
        """widget-context hotkeys. Create actions on first
        call, then only setShortcut on subsequent calls (live rebind).
        Only widget-ctx actions live here: assign_event (Ctrl+E),
        prev/next (Left/Right), close_viewer (Esc).
        """
        if not hasattr(self, "_actions"):
            self._actions = {}
        specs = (
            ("prev_image",   self.prev_image),
            ("next_image",   self.next_image),
            ("close_viewer", self.go_back.emit),
        )
        for aid, slot in specs:
            key = _resolved_hotkey(config, aid)
            if aid not in self._actions:
                act = QAction(self)
                act.setShortcutContext(
                    Qt.ShortcutContext.WidgetWithChildrenShortcut)
                act.triggered.connect(slot)
                self.addAction(act)
                self._actions[aid] = act
            self._actions[aid].setShortcut(
                QKeySequence(key) if key else QKeySequence()
            )

    def _emit_assign_event(self):
        if 0 <= self.current_index < len(self.files):
            self.assign_event.emit(self.files[self.current_index])

    def show_context_menu(self, pos):
        menu = QMenu(self)
        a_rl = menu.addAction(t("menu_rotate_left"))
        a_rr = menu.addAction(t("menu_rotate_right"))
        a_crop = menu.addAction(t("btn_crop"))
        a_reset = menu.addAction(t("btn_reset_edits"))
        menu.addSeparator()
        a_ev = menu.addAction(t("menu_assign_event_sc"))
        a_rm_ev = menu.addAction(t("menu_remove_from_event"))
        menu.addSeparator()
        a_show = menu.addAction(t("menu_show_in_folder"))
        a_copy = menu.addAction(t("menu_copy"))
        a_del = menu.addAction(t("menu_delete"))
        act = menu.exec(self.mapToGlobal(pos))
        if act == a_rl:
            self.rotate_image(90)
        elif act == a_rr:
            self.rotate_image(-90)
        elif act == a_crop:
            self.open_crop_editor()
        elif act == a_reset:
            self.reset_edits()
        elif act == a_ev:
            self._emit_assign_event()
        elif act == a_rm_ev:
            if 0 <= self.current_index < len(self.files):
                self.remove_from_event.emit(self.files[self.current_index])
        elif act == a_show:
            if 0 <= self.current_index < len(self.files):
                show_in_explorer(self.files[self.current_index])
        elif act == a_copy:
            self.copy_current()
        elif act == a_del:
            self.delete_current()

    def load_image(self, filepath, file_list):
        self.files = [f for f in file_list
                      if os.path.splitext(f)[1].lower() not in VIDEO_EXTS and os.path.exists(f)]
        self._saved_transform = None  # NB-24: new gallery - no zoom carryover
        self.current_index = -1
        self.pixmap_item = None
        self.scene_.clear()
        if filepath in self.files:
            self.current_index = self.files.index(filepath)
            self.update_view()
        else:
            self.lbl_title.setText(t("file_unavailable"))
            self.lbl_counter.setText("")
        self.setFocus()

    def update_view(self, preloaded_pixmap=None):
        if not (0 <= self.current_index < len(self.files)):
            return
        fp = self.files[self.current_index]
        self.view.current_filepath = fp
        self.scene_.clear()
        self.pixmap_item = None
        # [PATCH-1.1-FIX12] use in-memory pixmap after rotate -
        # skips full HEIC re-decode (~200-500ms saved per rotate)
        if preloaded_pixmap is not None and not preloaded_pixmap.isNull():
            pixmap = preloaded_pixmap
        elif self.store is not None and edit_signature(self.store, fp) != (0, None, 1):
            # An edited file must go through the render pipeline, otherwise
            # the viewer would show the untouched original.
            img = render_image(self.store, fp, 0, "fit", use_cache=False)
            pixmap = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        else:
            # [PATCH-1.1-FIX12] skip Qt attempt for HEIC - no HEIF
            # plugin on most Windows/macOS; saves 10-30ms per open
            _ext_v = os.path.splitext(fp)[1].lower()
            pixmap = QPixmap()
            if _ext_v not in (".heic", ".heif"):
                reader = QImageReader(fp)
                reader.setAutoTransform(True)
                img = reader.read()
                if img.isNull():
                    pixmap = QPixmap(fp)
                else:
                    pixmap = QPixmap.fromImage(img)
            # QImageReader can't decode HEIC without Qt plugin - PIL fallback
            if pixmap.isNull():
                try:
                    with Image.open(fp) as raw:
                        pil_img = ImageOps.exif_transpose(raw).convert("RGB")
                    data = pil_img.tobytes("raw", "RGB")
                    qimg = QImage(data, pil_img.width, pil_img.height,
                                  pil_img.width * 3,
                                  QImage.Format.Format_RGB888).copy()
                    pixmap = QPixmap.fromImage(qimg)
                except Exception as e:
                    logger.debug(f"viewer PIL fallback failed: {e}")
                    if _ext_v not in (".heic", ".heif"):
                        pixmap = QPixmap(fp)  # last resort
        if pixmap.isNull():
            self.lbl_title.setText(t("cannot_load", name=os.path.basename(fp)))
            return
        self.pixmap_item = self.scene_.addPixmap(pixmap)
        self.scene_.setSceneRect(self.pixmap_item.boundingRect())
        # [PATCH-1.1-01d]
        # Aspect-aware transform preservation:
        #  - same orientation (diff < 20%) -> keep zoom
        #  - orientation change -> auto-fit
        _applied_saved = False
        if self._saved_transform is not None:
            try:
                _saved_tf, _old_aspect = self._saved_transform
                _new_aspect = 0.0
                _pm = self.pixmap_item.pixmap() if self.pixmap_item else None
                if _pm is not None and not _pm.isNull() and _pm.height() > 0:
                    _new_aspect = _pm.width() / _pm.height()
                if (_old_aspect > 0 and _new_aspect > 0
                        and abs(_new_aspect - _old_aspect) / _old_aspect < 0.20):
                    self.view.setTransform(_saved_tf)
                    _applied_saved = True
            except (RuntimeError, AttributeError, TypeError):
                pass
            self._saved_transform = None
        if not _applied_saved:
            self.view.fitInView(self.pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            self.view._is_fitted = True
            QTimer.singleShot(0, self._fit_current)
            QTimer.singleShot(50, self._fit_current)
        self.view.setFocus()
        self.lbl_title.setText(os.path.basename(fp))
        self.lbl_counter.setText(f"{self.current_index + 1} / {len(self.files)}")
        self.refresh_rating()

    # [PATCH-1.1-01e]
    def _fit_current(self):
        if not self.pixmap_item:
            return
        try:
            self.view.fitInView(self.pixmap_item,
                                Qt.AspectRatioMode.KeepAspectRatio)
            self.view._is_fitted = True
        except RuntimeError:
            pass

    # [PATCH-1.1-01f]
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.pixmap_item:
            try:
                self.view.fitInView(self.pixmap_item,
                                    Qt.AspectRatioMode.KeepAspectRatio)
                self.view._is_fitted = True
            except RuntimeError:
                self.pixmap_item = None

    # wheelEvent removed; handled in ViewerGraphicsView

    # ---- non-destructive editing
    def set_store(self, store):
        """Attach the library store so edits can be persisted."""
        self.store = store

    def current_file(self):
        if 0 <= self.current_index < len(self.files):
            return self.files[self.current_index]
        return None

    def _edit_state(self):
        fp = self.current_file()
        if not fp or self.store is None:
            return (0, None, 1)
        try:
            return edit_signature(self.store, fp)
        except Exception as e:
            logger.debug(f"_edit_state failed: {e}")
            return (0, None, 1)

    def _invalidate(self, fp):
        """Tell the rest of the app that this file's pixels changed."""
        try:
            self.file_rotated.emit(fp)
        except Exception as e:
            logger.debug(f"_invalidate emit failed: {e}")

    def rotate_image(self, angle):
        """Rotate the DISPLAY, never the file.

        v1.x rewrote the JPEG in place on every rotate (temp file + replace),
        which made a single click a data-loss risk and left no way back.
        v2 stores clockwise degrees in the library database; the render
        pipeline applies them, so rotating is instant and reversible.
        """
        fp = self.current_file()
        if not fp:
            return
        _mw = self.window()
        if hasattr(_mw, "_guard_scan") and _mw._guard_scan():
            return
        if self.store is None:
            logger.warning("rotate ignored: viewer has no store")
            return
        cur_rotate, _crop, _rev = self._edit_state()
        # rotate_image(90) has always meant "quarter turn to the left"
        step = -90 if angle > 0 else 90
        new_rotate = (int(cur_rotate) + step) % 360
        if not self.store.set_edit(fp, rotate=new_rotate):
            return
        self.update_view()
        self._invalidate(fp)
        self.lbl_title.setText(t("status_rotated", name=os.path.basename(fp)))

    def reset_edits(self):
        """Drop rotation and crop for the current file."""
        fp = self.current_file()
        if not fp or self.store is None:
            return
        if not self.store.set_edit(fp, clear=True):
            return
        self.update_view()
        self._invalidate(fp)
        self.lbl_title.setText(t("status_edits_reset",
                                  name=os.path.basename(fp)))

    def open_photo_editor(self):
        """Open the colour editor for the current photo."""
        fp = self.current_file()
        if not fp or self.store is None:
            return
        try:
            dlg = PhotoEditDialog(self.store, [fp], self)
        except Exception:
            logger.exception("photo editor failed to open")
            return
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.update_view()
            self._invalidate(fp)

    def open_crop_editor(self):
        """Open the non-destructive crop dialog for the current file."""
        fp = self.current_file()
        if not fp or self.store is None:
            return
        try:
            dlg = CropDialog(fp, self.store, self)
        except Exception:
            logger.exception("crop dialog failed to open")
            return
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.update_view()
            self._invalidate(fp)
            self.lbl_title.setText(t("status_crop_applied",
                                      name=os.path.basename(fp)))

    def refresh_rating(self):
        """Show the stored rating of the current file."""
        try:
            fp = self.current_file()
            rating = 0
            if fp and self.store is not None:
                meta = self.store.get_file_meta(fp)
                rating = int((meta or {}).get("rating") or 0)
            self.lbl_rating.setText(self._stars_text(rating))
        except Exception as e:
            logger.debug(f"refresh_rating failed: {e}")

    @staticmethod
    def _stars_text(rating):
        rating = max(0, min(5, int(rating or 0)))
        if rating <= 0:
            return ""
        return "\u2605" * rating + "\u2606" * (5 - rating)

    # ---- slideshow
    def set_slideshow_active(self, active):
        """Hide the chrome while a slideshow runs, restore it after."""
        try:
            self.top_bar.setVisible(not active)
            if active:
                self.slideshow_controls.raise_()
                self.slideshow_controls.reposition()
                self.slideshow_controls.show()
            else:
                self.slideshow_controls.hide()
        except Exception as e:
            logger.debug(f"set_slideshow_active failed: {e}")

    def show_file(self, filepath):
        """Show a file that is already part of self.files (slideshow path)."""
        try:
            idx = self.files.index(filepath)
        except ValueError:
            return
        if idx == self.current_index:
            return
        self.current_index = idx
        self._saved_transform = None
        self.update_view()
    def delete_current(self):
        if not (0 <= self.current_index < len(self.files)):
            return
        # F17 symmetry: btn_delete and context menu call this
        # method directly (NOT via MainWindow._on_delete_action),
        # so those two paths bypassed the scan protection.
        # rotate_image in the same class already does this check.
        _mw = self.window()
        if hasattr(_mw, "_guard_scan") and _mw._guard_scan():
            return
        # NB-12: hold MainWindow._busy across the whole confirm+move
        # window. QMessageBox.question spins a nested event loop, so
        # _watch_cut_files (1.5s timer) can fire inside the loop and
        # mutate self.files between the click and the pop. Setting
        # _busy makes _watch_cut_files no-op for the duration. The
        # scan-part was already guarded by I50; this adds the
        # busy-part. Ctrl+Z during the modal is blocked (documented).
        _busy_set = False
        if hasattr(_mw, "_busy"):
            if _mw._busy:
                return
            _mw._busy = True
            _busy_set = True
        try:
            fp = self.files[self.current_index]
            # don't clear scene before confirm - white flash on cancel
            reply = QMessageBox.question(
                self, t("confirm_delete"), t("confirm_delete_file"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                defaultButton=QMessageBox.StandardButton.Yes)  # undoable op
            if reply == QMessageBox.StandardButton.Yes:
                self.scene_.clear()
                self.pixmap_item = None
                ok, trash_path, err = move_to_trash(fp)
                if ok:
                    self.file_deleted.emit(fp, trash_path or "")
                    self.files.pop(self.current_index)
                    if not self.files:
                        self.go_back.emit()
                    else:
                        if self.current_index >= len(self.files):
                            self.current_index = len(self.files) - 1
                        self.update_view()
                else:
                    QMessageBox.warning(self, t("error_title"), t("error_delete", err=str(err)))
                    self.update_view()
            else:
                self.update_view()
        finally:
            if _busy_set:
                _mw._busy = False

    def copy_current(self):
        if not (0 <= self.current_index < len(self.files)):
            return
        fp = self.files[self.current_index]
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(fp)])
        QApplication.clipboard().setMimeData(mime)
        self.lbl_title.setText(f"{t('btn_copy')}: {os.path.basename(fp)}")
        self.copy_to_clipboard.emit(fp)  # sync internal clipboard

    # [PATCH-1.1-01b]
    def next_image(self):
        if self.current_index < len(self.files) - 1:
            # Every frame opens fitted to the window. Carrying the previous
            # zoom over made some photos look cropped or too large.
            self._saved_transform = None
            self.current_index += 1
            self.update_view()

    # [PATCH-1.1-01c]
    def prev_image(self):
        if self.current_index > 0:
            self._saved_transform = None
            self.current_index -= 1
            self.update_view()


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
