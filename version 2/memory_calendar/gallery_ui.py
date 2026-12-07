"""gallery widget, filter bar wiring, shims.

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
from .ui.icons import icon as _gallery_icon
from .calendar import *  # noqa: F401,F403



# ============================================================
#                     GALLERY
# ============================================================
class DuplicateThumbnail(QLabel):
    def __init__(self, filepath, cache_dir, icon_size, threadpool=None):
        super().__init__()
        self.filepath = filepath
        self.icon_size = icon_size
        self.is_selected = False
        self.setFixedSize(icon_size, icon_size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setText("...")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(f"background-color: {COLOR_BG}; border: 1px solid {COLOR_BORDER}; border-radius: 6px;")
        self.original_pixmap = QPixmap()
        self._retry_done = False
        self._cache_dir = cache_dir
        self._threadpool = threadpool
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._load_thumb()

    def _load_thumb(self):
        if self._threadpool is None:
            return
        try:
            w = ThumbnailLoader(
                [self.filepath], key=self.filepath,
                is_single=True, cache_dir=self._cache_dir)
            w.signals.result.connect(self._on_thumb)
            self._threadpool.start(w)
        except Exception as e:
            logger.debug(f"DuplicateThumbnail load failed: {e}")

    # [PATCH-1.1-FIX8-12]
    def _on_thumb(self, qimg, _):
        _sender = self.sender()
        if _sender is not None:
            # [PATCH-1.1-FIX9-03] break ref cycle; QRunnable has no
            # .deleteLater() -- old call raised AttributeError.
            try:
                _sender._worker = None
            except Exception:
                pass
        # [PATCH-1.1-FIX11] retry on transient null
        if qimg.isNull():
            if not getattr(self, "_retry_done", False):
                self._retry_done = True
                try:
                    _w = ThumbnailLoader(
                        [self.filepath], key=self.filepath,
                        is_single=True, cache_dir=self._cache_dir)
                    _w.signals.result.connect(self._on_thumb)
                    if self._threadpool:
                        self._threadpool.start(_w)
                except Exception:
                    pass
            return
        try:
            if not qimg.isNull():
                self.original_pixmap = QPixmap.fromImage(qimg)
                # NB-39: video play overlay - same style as
                # GalleryListWidget._on_thumb. Without it users could
                # not tell video from image in Duplicates view until
                # they opened the file. Overlay is baked into
                # original_pixmap (400x400 from ThumbnailLoader);
                # _update_pixmap scales it down with icon_size.
                _ext = os.path.splitext(self.filepath)[1].lower()
                if _ext in VIDEO_EXTS:
                    _w = self.original_pixmap.width()
                    _h = self.original_pixmap.height()
                    _r = max(_w, _h) // 8
                    if _r > 0:
                        p = QPainter(self.original_pixmap)
                        p.setRenderHint(QPainter.RenderHint.Antialiasing)
                        c = QPoint(_w // 2, _h // 2)
                        p.setBrush(QColor(0, 0, 0, 160))
                        p.setPen(Qt.PenStyle.NoPen)
                        p.drawEllipse(c, _r, _r)
                        p.setBrush(QColor(255, 255, 255))
                        p.drawPolygon(QPolygonF([
                            QPointF(c.x() - _r // 3, c.y() - _r // 2),
                            QPointF(c.x() - _r // 3, c.y() + _r // 2),
                            QPointF(c.x() + _r // 2, c.y()),
                        ]))
                        p.end()
                self._update_pixmap()
        except RuntimeError:
            pass

    def _update_pixmap(self):
        try:
            if not self.original_pixmap.isNull():
                pix = self.original_pixmap.scaled(self.icon_size, self.icon_size,
                                                  Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)
                self.setPixmap(pix)
        except RuntimeError:
            pass

    def set_icon_size(self, size):
        self.icon_size = size
        # (re-apply ): C++ object may already be deleted
        # (deleteLater queued) while Ctrl+wheel iterates cards.
        try:
            self.setFixedSize(size, size)
        except RuntimeError:
            return
        self._update_pixmap()

    def set_selected(self, selected):
        self.is_selected = selected
        border = f"2px solid {COLOR_PRIMARY}" if selected else f"1px solid {COLOR_BORDER}"
        self.setStyleSheet(f"background-color: {COLOR_BG}; border: {border}; border-radius: 6px;")


class DuplicateGroupWidget(QFrame):
    def __init__(self, group_name, files, cache_dir, thumb_size, gallery, threadpool=None):
        super().__init__()
        self.files = files
        self.thumb_size = thumb_size
        self.setStyleSheet("QFrame { background-color: transparent; border: none; }")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.lbl = QLabel(group_name)
        self.lbl.setStyleSheet(f"color: {COLOR_TEXT}; font-weight: bold; font-size: 13px;")
        self.lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.lbl)
        self.inner_grid = QGridLayout()
        self.inner_grid.setSpacing(10)
        self.thumbs = []
        for i, f in enumerate(files):
            thumb = DuplicateThumbnail(f, cache_dir, thumb_size, threadpool=threadpool)
            self.inner_grid.addWidget(thumb, i // 3, i % 3)
            self.thumbs.append(thumb)
        self.inner_grid.setColumnStretch(3, 1)
        layout.addLayout(self.inner_grid)
        self.update_size()

    def update_size(self):
        cols = min(3, len(self.thumbs)) or 1
        w = cols * self.thumb_size + (cols - 1) * 10
        rows = (len(self.thumbs) + 2) // 3
        h = rows * self.thumb_size + (rows - 1) * 10 + 30
        self.setFixedSize(w, h)

    def set_thumb_size(self, size):
        self.thumb_size = size
        # (re-apply ): group widget may be deleted mid-iteration
        try:
            for th in self.thumbs:
                th.set_icon_size(size)
            self.update_size()
        except RuntimeError:
            pass


class DuplicateInnerWidget(QWidget):
    def __init__(self, gallery):
        super().__init__()
        self.gallery = gallery
        self.setMouseTracking(True)

    def mousePressEvent(self, e): self.gallery.on_mouse_press(e)
    def mouseMoveEvent(self, e): self.gallery.on_mouse_move(e)
    def mouseReleaseEvent(self, e): self.gallery.on_mouse_release(e)
    def mouseDoubleClickEvent(self, e): self.gallery.on_mouse_double_click(e)
    def contextMenuEvent(self, e): self.gallery.on_context_menu(e)


class DuplicateGalleryWidget(QScrollArea):
    open_image = Signal(str, list)
    context_menu_requested = Signal(QPoint, str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.inner = DuplicateInnerWidget(self)
        self.grid = QGridLayout(self.inner)
        self.grid.setSpacing(15)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.setWidget(self.inner)
        self.cards = []
        self.thumbnails = []
        self.thumb_size = 150
        self.groups = []
        self.cache_dir = None
        self.cols = 2
        self.rubberBand = QRubberBand(QRubberBand.Shape.Rectangle, self.inner)
        self.origin = QPoint()
        self.is_selecting = False
        # own threadpool 
        self.threadpool = get_render_pool()

    def get_thumb_at(self, pos):
        for t in self.thumbnails:
            try:
                tr_ = QRect(t.mapTo(self.inner, QPoint(0, 0)), t.size())
                if tr_.contains(pos):
                    return t
            except RuntimeError:
                continue
        return None

    def on_mouse_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # QMouseEvent.pos() is deprecated in Qt6
            pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            clicked = self.get_thumb_at(pos)
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if clicked:
                if not ctrl:
                    for th in self.thumbnails:
                        th.set_selected(False)
                clicked.set_selected(True)
            else:
                if not ctrl:
                    for th in self.thumbnails:
                        th.set_selected(False)
            self.origin = pos
            self.rubberBand.setGeometry(QRect(self.origin, QSize()))
            self.rubberBand.show()
            self.is_selecting = True

    def on_mouse_move(self, event):
        if self.is_selecting:
            _pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            rect = QRect(self.origin, _pos).normalized()
            self.rubberBand.setGeometry(rect)
            for th in self.thumbnails:
                try:
                    tr_ = QRect(th.mapTo(self.inner, QPoint(0, 0)), th.size())
                    if rect.intersects(tr_):
                        th.set_selected(True)
                except RuntimeError:
                    continue

    def on_mouse_release(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.is_selecting:
            self.is_selecting = False
            self.rubberBand.hide()

    def on_mouse_double_click(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
            clicked = self.get_thumb_at(pos)
            if clicked:
                all_files = [th.filepath for th in self.thumbnails]
                self.open_image.emit(clicked.filepath, all_files)

    def on_context_menu(self, event):
        _pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
        clicked = self.get_thumb_at(_pos)
        if clicked:
            if not clicked.is_selected:
                for th in self.thumbnails:
                    th.set_selected(False)
                clicked.set_selected(True)
            self.context_menu_requested.emit(self.inner.mapToGlobal(_pos), clicked.filepath)

    def set_groups(self, groups, cache_dir, cols=2):
        self.groups = groups
        self.cache_dir = cache_dir
        self.cols = max(1, min(4, cols))
        self._clear()
        for i in range(10):
            self.grid.setColumnStretch(i, 0)
        if self.cols == 1:
            self.grid.setColumnStretch(0, 1)
            self.grid.setColumnStretch(1, 0)
            self.grid.setColumnStretch(2, 1)
            start_col = 1
        else:
            for i in range(self.cols):
                self.grid.setColumnStretch(i, 1)
            start_col = 0
        cur_row = 0
        cur_col = start_col
        for name, files in groups:
            span = self.cols if len(files) > 3 else 1
            if cur_col + span > self.cols + start_col:
                cur_row += 1
                cur_col = start_col
            card = DuplicateGroupWidget(name, files, cache_dir, self.thumb_size, self, threadpool=self.threadpool)
            self.grid.addWidget(card, cur_row, cur_col, 1, span, Qt.AlignmentFlag.AlignHCenter)
            self.cards.append(card)
            cur_col += span
        self.thumbnails = [th for card in self.cards for th in card.thumbs]
        self.grid.setRowStretch(cur_row + 1, 1)

    def wheelEvent(self, event):
        _zoom_mod = (Qt.KeyboardModifier.ControlModifier
                     | Qt.KeyboardModifier.MetaModifier
                     if platform.system() == "Darwin"
                     else Qt.KeyboardModifier.ControlModifier)
        if event.modifiers() & _zoom_mod:
            d = event.angleDelta().y()
            self.thumb_size = min(400, self.thumb_size + 20) if d > 0 else max(100, self.thumb_size - 20)
            self.inner.setUpdatesEnabled(False)
            for card in self.cards:
                card.set_thumb_size(self.thumb_size)
            self.grid.invalidate()
            self.inner.adjustSize()
            self.inner.setUpdatesEnabled(True)
            event.accept()
        else:
            super().wheelEvent(event)

    def get_selected_files(self):
        return [th.filepath for th in self.thumbnails if th.is_selected]

    def select_all(self):
        for th in self.thumbnails:
            th.set_selected(True)

    def _clear(self):
        for c in self.cards:
            c.deleteLater()
        self.cards.clear()
        self.thumbnails.clear()
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()


class GalleryListShim(QObject):
    """Compatibility layer for code written against the old QListWidget.

    MainWindow reaches into `gallery_view.list_widget` for scroll position,
    selection, cache bookkeeping and item lookup. The gallery now runs on a
    model/view pair, so this shim translates those calls instead of
    rewriting two dozen call sites at once.
    """

    files_moved_externally = Signal(list)
    itemDoubleClicked = Signal(object)
    customContextMenuRequested = Signal(object)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.owner = host
        self._pending = {}
        self._file_to_item = {}
        self._bg_pending = 0
        self.threadpool = get_render_pool()
        self._bg_pool = get_render_pool()
        self.cache_dir = None

    # ---- QListView passthroughs
    def __getattr__(self, name):
        # Only reached when the attribute is not defined here: delegate the
        # Qt surface (verticalScrollBar, selectAll, update, ...) to the view.
        view = self.__dict__.get("host")
        if view is not None and hasattr(view, "view"):
            try:
                return getattr(view.view, name)
            except AttributeError:
                pass
        raise AttributeError(name)

    # ---- selection, in the old item-based shapes
    def selectedItems(self):
        out = []
        for path in self.host.view.selected_paths():
            out.append(_ShimItem(path))
        return out

    def currentItem(self):
        path = self.host.view.current_path()
        return _ShimItem(path) if path else None

    def count(self):
        model = self.host.model
        return model.file_count() if model is not None else 0

    # ---- cache / refresh hooks used by MainWindow
    def clear_all(self):
        self._file_to_item.clear()
        self._pending.clear()
        if self.host.model is not None:
            self.host.model.reload()

    def remove_item_by_filepath(self, filepath):
        if self.host.model is not None:
            self.host.model.remove_path(filepath)
        self._file_to_item.pop(filepath, None)

    def update_thumbnail_for_file(self, filepath):
        try:
            self.host.view.refresh_tiles()
        except Exception:
            pass

    def start_loading(self, *args, **kwargs):
        return None

    def _schedule(self, *args, **kwargs):
        return None

    def _update_headers(self, *args, **kwargs):
        return None

    def update_theme(self):
        self.host.view.update_theme()

    def setDragDropMode(self, *args, **kwargs):
        return None


class _ShimItem(object):
    """Minimal stand-in for QListWidgetItem with a filepath."""

    def __init__(self, path):
        self._path = path

    def data(self, role):
        if role == ROLE_FILEPATH:
            return self._path
        return None

    def text(self):
        return os.path.basename(self._path or "")

    def setText(self, _text):
        return None


class GalleryWidget(QWidget):
    go_back = Signal()
    open_image = Signal(str, list)
    files_moved_externally = Signal(list)  # forward from the view
    assign_category = Signal(list)
    remove_from_event = Signal(list)
    delete_duplicates = Signal()
    undo_requested = Signal()
    redo_requested = Signal()
    export_media_requested = Signal()
    rating_requested = Signal(int, list)   # (value, paths)
    album_requested = Signal()
    edit_requested = Signal(list)
    reset_crop_requested = Signal(list)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(10)

        self.btn_back = QPushButton(t("btn_back"))
        self.btn_back.clicked.connect(self.go_back.emit)
        self.lbl_title = QLabel(t("gallery_title"))
        self.lbl_title.setStyleSheet(
            f"font-size: 22px; font-weight: 600; color: {COLOR_TEXT};")

        # ---- model / view gallery (v2)
        self.store = None
        self.model = None
        self.view = GalleryView()
        self.filter_bar = FilterBar()
        self.filter_bar.filtersChanged.connect(self._on_filters_changed)
        self.view.ratingRequested.connect(self._on_rating_key)
        self.view.filesMovedExternally.connect(self.files_moved_externally.emit)
        self.view.doubleClicked.connect(self._on_double_clicked)
        self.view.backRequested.connect(self.go_back.emit)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.show_context_menu)
        self.list_widget = GalleryListShim(self)

        self.dup_gallery = DuplicateGalleryWidget()
        self.dup_gallery.open_image.connect(lambda fp, fs: self.open_image.emit(fp, fs))
        self.dup_gallery.context_menu_requested.connect(self.show_dup_context_menu)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.dup_gallery)

        self.btn_scroll_top = QPushButton("")
        self.btn_scroll_top.setFixedSize(30, 30)
        self.btn_scroll_top.setToolTip(t("scroll_top"))
        self.btn_scroll_top.clicked.connect(self.scroll_to_top)
        self.btn_scroll_bottom = QPushButton("")
        self.btn_scroll_bottom.setFixedSize(30, 30)
        self.btn_scroll_bottom.setToolTip(t("scroll_bottom"))
        self.btn_scroll_bottom.clicked.connect(self.scroll_to_bottom)

        # Sort lives in the FilterBar now; the combo stays as a hidden alias
        # so older wiring code (and saved layouts) keep working.
        self.combo_sort = QComboBox()
        self.combo_sort.addItems([t("sort_name"), t("sort_date"),
                                  t("sort_photos_first"), t("sort_videos_first")])
        self.combo_sort.hide()
        self.lbl_sort = QLabel(t("sort_label"))
        self.lbl_sort.hide()

        top.addWidget(self.btn_back)
        top.addSpacing(12)
        top.addWidget(self.lbl_title)
        top.addStretch()
        top.addWidget(self.btn_scroll_top)
        top.addWidget(self.btn_scroll_bottom)
        top.addSpacing(15)

        self.btn_undo = QPushButton(t("btn_undo"))
        self.btn_undo.clicked.connect(self.undo_requested.emit)
        self.btn_redo = QPushButton(t("btn_redo"))
        self.btn_redo.clicked.connect(self.redo_requested.emit)

        self.btn_cut = QPushButton(t("btn_cut"))
        self.btn_copy = QPushButton(t("btn_copy"))
        self.btn_delete = QPushButton(t("btn_delete"))
        self.btn_export_media = QPushButton(t("btn_export_media"))
        self.btn_export_media.clicked.connect(self.export_media_requested.emit)
        self.btn_export_media.hide()
        self.btn_delete_dups = QPushButton(t("btn_delete_dups"))
        self.btn_delete_dups.clicked.connect(self.delete_duplicates.emit)
        self.btn_delete_dups.hide()
        self.btn_album = QPushButton(t("btn_album"))
        self.btn_album.setToolTip(t("btn_album_tip"))
        self.btn_album.clicked.connect(self.album_requested.emit)
        self.btn_edit = QPushButton(t("btn_edit_photo"))
        self.btn_edit.setToolTip(t("btn_edit_photo_tip"))
        self.btn_edit.clicked.connect(self._on_edit_clicked)

        top.addWidget(self.btn_undo)
        top.addWidget(self.btn_redo)
        top.addWidget(self.btn_delete_dups)
        top.addWidget(self.btn_cut)
        top.addWidget(self.btn_edit)
        top.addWidget(self.btn_copy)
        top.addWidget(self.btn_delete)
        top.addWidget(self.btn_album)
        top.addWidget(self.btn_export_media)

        layout.addLayout(top)
        layout.addWidget(self.filter_bar)
        layout.addWidget(self.stack, 1)

        self.is_dups_mode = False
        self.current_files = []
        self.raw_grouped_data = {}
        self.raw_duplicates = frozenset()
        self._active_state = None
        self._active_title = t("gallery_title")
        self._dups_stale = False
        self.model_group_by = "month"
        self._apply_icons()

    def _apply_icons(self):
        color = COLOR_MUTED
        pairs = (
            (self.btn_back, "back"), (self.btn_undo, "undo"),
            (self.btn_redo, "redo"), (self.btn_cut, "cut"),
            (self.btn_copy, "copy"), (self.btn_delete, "delete"),
            (self.btn_album, "gallery"), (self.btn_edit, "adjust"),
            (self.btn_scroll_top, "previous"),
            (self.btn_scroll_bottom, "next"),
        )
        for button, name in pairs:
            try:
                button.setIcon(_gallery_icon(name, color, 16))
                button.setIconSize(QSize(16, 16))
            except Exception:
                pass

    # ---- wiring
    def set_store(self, store):
        self.store = store
        try:
            # The delegate talks to the render pipeline; it needs the store
            # even before a model is attached.
            self.view._delegate.set_store(store)
        except Exception as e:
            logger.debug(f"gallery set_store failed: {e}")

    def set_events(self, names):
        try:
            self.filter_bar.set_events(names)
        except Exception as e:
            logger.debug(f"set_events failed: {e}")

    def set_calendars(self, names, show=True):
        """Offer a calendar dropdown on the library-wide gallery."""
        try:
            self.filter_bar.set_calendars(names, show=show)
        except Exception as e:
            logger.debug(f"set_calendars failed: {e}")

    def _on_filters_changed(self, state):
        """Re-query the store for the new filter state (no rebuild storm)."""
        if self.model is None or self.is_dups_mode:
            return
        try:
            self.model.set_filter_state(state)
            self._active_state = state
            self.current_files = self.model.loaded_paths()
        except Exception:
            logger.exception("gallery filter update failed")

    def _on_edit_clicked(self):
        """Edit the selection, or the current tile when nothing is selected."""
        paths = self.view.selected_paths()
        if not paths:
            cp = self.view.current_path()
            paths = [cp] if cp else []
        if paths:
            self.edit_requested.emit(list(paths))

    def _on_rating_key(self, value):
        paths = self.view.selected_paths()
        if not paths:
            cp = self.view.current_path()
            paths = [cp] if cp else []
        if paths:
            self.rating_requested.emit(int(value), list(paths))

    def _on_double_clicked(self, index):
        try:
            path = index.data(ROLE_G_PATH)
        except Exception:
            path = None
        if not path:
            return
        self.current_files = self._playlist()
        self.open_image.emit(path, self.current_files)

    def _playlist(self):
        """Ordered list handed to the viewer and the slideshow.

        Only the pages the model has already loaded are returned: querying
        every row here blocked the double-click for hundreds of milliseconds
        on large libraries. The viewer extends the list lazily as the user
        walks forward.
        """
        try:
            if self.model is not None:
                loaded = self.model.loaded_paths()
                if loaded:
                    return loaded
        except Exception:
            pass
        return list(self.current_files or [])

    # ---- state
    def apply_scope(self, state, title="", group_by="month"):
        """Point the gallery at a filter scope (calendar month, event, all)."""
        self.is_dups_mode = False
        self.stack.setCurrentIndex(0)
        self.btn_delete_dups.hide()
        self.btn_back.setVisible(True)
        self.btn_album.setVisible(True)
        self.btn_edit.setVisible(True)
        self.filter_bar.setVisible(True)
        if self.model is None:
            self.model = MediaGalleryModel(self.store, group_by=group_by,
                                           parent=self)
            self.view.attach_model(self.model)
        else:
            _gb = None if group_by in (None, "none") else group_by
            if self.model.group_by != _gb:
                self.model.group_by = _gb
        self._active_state = state
        self._active_title = title or t("gallery_title")
        self.lbl_title.setText(self._active_title)
        try:
            self.filter_bar.blockSignals(True)
            self.filter_bar.set_state(state)
            self.filter_bar.blockSignals(False)
        except Exception as e:
            logger.debug(f"filter bar sync failed: {e}")
        self.model.set_filter_state(state)
        self.current_files = self.model.loaded_paths()
        self.filter_bar.set_results(len(self.current_files),
                                    self.model.row_count_hint())
        self._dups_stale = False

    def set_grouped_files(self, title, grouped_data, duplicates_set, cache_dir):
        """v1.x entry point, kept for calendar-mode callers.

        It cannot express a date range, so it is translated into an
        explicit path list on the model instead of a SQL scope.
        """
        self.raw_grouped_data = grouped_data
        self.raw_duplicates = duplicates_set or frozenset()
        self.is_dups_mode = False
        self.stack.setCurrentIndex(0)
        self.btn_delete_dups.hide()
        self.btn_back.setVisible(True)
        self.btn_edit.setVisible(True)
        if self.model is None:
            self.model = MediaGalleryModel(self.store, parent=self)
            self.view.attach_model(self.model)
        paths = []
        for files in grouped_data.values():
            paths.extend(files)
        self.lbl_title.setText(title)
        self._active_title = title
        self.model.set_paths(paths)
        self.current_files = self.model.loaded_paths()
        self.filter_bar.set_results(len(self.current_files), len(paths))

    def set_duplicate_groups(self, groups, cache_dir, cols=2):
        self.is_dups_mode = True
        self.stack.setCurrentIndex(1)
        self.btn_delete_dups.show()
        self.btn_back.hide()
        self.btn_export_media.hide()
        self.btn_album.setVisible(False)
        self.btn_edit.setVisible(False)
        self.filter_bar.setVisible(False)
        self.lbl_title.setText(t("gallery_duplicates_title", n=len(groups)))
        self.dup_gallery.set_groups(groups, cache_dir, cols)

    def refresh_view(self):
        """Reload the current scope (used after delete / undo / resort)."""
        if self.is_dups_mode:
            return
        if self.model is not None:
            self.model.reload()
            self.current_files = self.model.loaded_paths()

    def refresh_ratings(self, paths=None):
        try:
            if self.model is not None:
                self.model.notify_ratings_changed(list(paths or []))
        except Exception as e:
            logger.debug(f"refresh_ratings failed: {e}")

    def refresh_edits(self, paths=None):
        """Repaint tiles whose pixels changed (rotate, crop, adjustments)."""
        paths = list(paths or [])
        try:
            if self.model is not None:
                self.model.notify_edit_changed(paths)
        except Exception as e:
            logger.debug(f"refresh_edits model failed: {e}")
        try:
            self.view.refresh_tiles()
            self.view.viewport().update()
        except Exception as e:
            logger.debug(f"refresh_edits view failed: {e}")

    def scroll_to_path(self, path):
        """Restore the viewport after rows were removed above the anchor."""
        if not path or self.model is None:
            return False
        try:
            row = self.model.row_of_path(path)
            if row is not None and row >= 0:
                index = self.model.index(row, 0)
                self.view.scrollTo(
                    index, QAbstractItemView.ScrollHint.PositionAtTop)
                return True
        except Exception as e:
            logger.debug(f"scroll_to_path failed: {e}")
        return False

    def delete_anchor(self):
        """(path at top of the viewport, scrollbar value) before deletion."""
        try:
            bar = self.view.verticalScrollBar()
            path = None
            if self.model is not None:
                # The very top cell is often a group header, and in icon mode
                # the first item does not start at x=0 (view spacing), so
                # probe a few x positions until a real file row is found.
                width = max(1, self.view.viewport().width())
                for y in range(0, max(1, self.view.viewport().height()), 24):
                    for x in (10, width // 4, width // 2):
                        index = self.view.indexAt(QPoint(x, y))
                        if index is not None and index.isValid():
                            candidate = self.model.path_at(index.row())
                            if candidate:
                                path = candidate
                                break
                    if path:
                        break
            return (path, bar.value())
        except Exception:
            return (None, 0)

    def restore_delete_anchor(self, anchor):
        if not anchor:
            return
        path, value = anchor
        try:
            restored = self.scroll_to_path(path) if path else False
            if not restored:
                self.view.verticalScrollBar().setValue(value)
        except Exception:
            pass

    def scroll_to_top(self):
        if self.stack.currentIndex() == 1:
            self.dup_gallery.verticalScrollBar().setValue(0)
        else:
            self.view.scrollToTop()

    def scroll_to_bottom(self):
        if self.stack.currentIndex() == 1:
            bar = self.dup_gallery.verticalScrollBar()
            bar.setValue(bar.maximum())
        else:
            self.view.scrollToBottom()

    def get_files_to_delete_as_dups(self):
        try:
            return list(self.dup_gallery.get_selected_files())
        except Exception:
            return []

    def get_selected_items(self):
        if self.stack.currentIndex() == 1:
            return [_ShimItem(fp) for fp in self.get_files_to_delete_as_dups()]
        return [_ShimItem(p) for p in self.view.selected_paths()]

    def get_selected_paths(self):
        return [p for p in self.view.selected_paths() if p]

    def retranslate(self):
        self.btn_back.setText(t("btn_back"))
        self.lbl_sort.setText(t("sort_label"))
        for i, k in enumerate(["sort_name", "sort_date",
                                "sort_photos_first", "sort_videos_first"]):
            self.combo_sort.setItemText(i, t(k))
        self.btn_undo.setText(t("btn_undo"))
        self.btn_redo.setText(t("btn_redo"))
        self.btn_cut.setText(t("btn_cut"))
        self.btn_copy.setText(t("btn_copy"))
        self.btn_delete.setText(t("btn_delete"))
        self.btn_delete_dups.setText(t("btn_delete_dups"))
        self.btn_export_media.setText(t("btn_export_media"))
        self.btn_album.setText(t("btn_album"))
        self.btn_album.setToolTip(t("btn_album_tip"))
        self.btn_edit.setText(t("btn_edit_photo"))
        self.btn_edit.setToolTip(t("btn_edit_photo_tip"))
        self.btn_scroll_top.setToolTip(t("scroll_top"))
        self.btn_scroll_bottom.setToolTip(t("scroll_bottom"))
        try:
            self.filter_bar.retranslate()
            self.lbl_title.setText(self._active_title)
        except Exception:
            pass

    def update_theme(self):
        self.lbl_title.setStyleSheet(
            f"font-size: 22px; font-weight: 600; color: {COLOR_TEXT};")
        try:
            self.view.update_theme()
            self.filter_bar.update_theme()
        except Exception as e:
            logger.debug(f"gallery theme update failed: {e}")
        if self.model is not None:
            try:
                self.model.refresh_delegate_theme()
            except Exception as e:
                logger.debug(f"delegate theme refresh failed: {e}")
        for b in (self.btn_delete, self.btn_delete_dups):
            b.setStyleSheet(
                f"QPushButton {{ background-color: {COLOR_DANGER}; color: white; "
                f"border: 1px solid {COLOR_DANGER}; border-radius: 8px; padding: 8px 14px; "
                f"font-weight: 600; font-size: 13px; }} "
                f"QPushButton:hover {{ background-color: {COLOR_DANGER_DK}; }}")

    def _start_preview_count(self, grouped_data):
        return None

    def _sorted_files(self, filepaths, sort_mode):
        files = list(filepaths)
        if sort_mode == 0:
            files.sort(key=lambda f: os.path.basename(f).lower())
        elif sort_mode == 2:
            files.sort(key=lambda f: (not f.lower().endswith(VIDEO_EXTS),
                                      os.path.basename(f).lower()))
        elif sort_mode == 3:
            files.sort(key=lambda f: (f.lower().endswith(VIDEO_EXTS),
                                      os.path.basename(f).lower()))
        return files

    def on_item_double_clicked(self, item):
        fp = item.data(ROLE_FILEPATH) if hasattr(item, "data") else None
        if not fp:
            return
        ext = os.path.splitext(fp)[1].lower()
        if ext in VIDEO_EXTS:
            QDesktopServices.openUrl(QUrl.fromLocalFile(fp))
        else:
            self.open_image.emit(fp, self.current_files)

    def show_dup_context_menu(self, global_pos, filepath):
        menu = QMenu(self)
        a_open = menu.addAction(t("menu_open"))
        a_show = menu.addAction(t("menu_show_in_folder"))
        menu.addSeparator()
        a_copy = menu.addAction(t("menu_copy_path"))
        act = menu.exec(global_pos)
        if act == a_open:
            self.open_image.emit(filepath, self.get_files_to_delete_as_dups())
        elif act == a_show:
            show_in_explorer(filepath)
        elif act == a_copy:
            QApplication.clipboard().setText(filepath)

    def show_context_menu(self, pos):
        index = self.view.indexAt(pos)
        if not index or not index.isValid():
            return
        path = index.data(ROLE_G_PATH)
        if not path:
            return
        _selected = False
        try:
            _selected = bool(
                self.view.selectionModel()
                and self.view.selectionModel().isSelected(index))
        except Exception:
            _selected = False
        if _selected:
            targets = self.view.selected_paths() or [path]
        else:
            # Rating/copying must act on the photo the user right-clicked,
            # not on an unrelated previous multi-selection.
            self.view.setCurrentIndex(index)
            self.view.selectionModel().select(
                index,
                self.view.selectionModel().SelectionFlag.ClearAndSelect)
            targets = [path]
        menu = QMenu(self)
        a_open = menu.addAction(t("menu_open"))
        a_show = menu.addAction(t("menu_show_in_folder"))
        a_copy_path = menu.addAction(t("menu_copy_path"))
        menu.addSeparator()
        a_assign = menu.addAction(
            t("menu_assign_event_many", n=len(targets)))
        a_remove = menu.addAction(
            t("menu_remove_event_many", n=len(targets)))
        menu.addSeparator()
        rate_menu = menu.addMenu(t("menu_rating"))
        rate_acts = {}
        for n in range(0, 6):
            label = t("menu_rating_n", n=n) if n else t("menu_rating_clear")
            rate_acts[rate_menu.addAction(label)] = n
        menu.addSeparator()
        a_edit = menu.addAction(t("btn_edit_photo"))
        a_reset_crop = menu.addAction(t("menu_reset_crop"))
        a_album = menu.addAction(t("btn_album"))
        act = menu.exec(self.view.viewport().mapToGlobal(pos))
        if act is None:
            return
        if act == a_open:
            self._on_double_clicked(index)
        elif act == a_show:
            show_in_explorer(path)
        elif act == a_copy_path:
            QApplication.clipboard().setText(path)
        elif act == a_assign:
            self.assign_category.emit(list(targets))
        elif act == a_remove:
            self.remove_from_event.emit(list(targets))
        elif act == a_edit:
            self.edit_requested.emit(list(targets))
        elif act == a_reset_crop:
            self.reset_crop_requested.emit(list(targets))
        elif act == a_album:
            self.album_requested.emit()
        elif act in rate_acts:
            self.rating_requested.emit(rate_acts[act], list(targets))


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
