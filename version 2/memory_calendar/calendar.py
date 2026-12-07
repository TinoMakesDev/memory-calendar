"""calendar scene cards and the calendar view.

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
from collections import OrderedDict

# Decoded card previews live across scene rebuilds. Returning from the
# gallery must show pictures immediately, without a second disk decode.
_CAL_PIX_CACHE = OrderedDict()
_CAL_PIX_CACHE_MAX = 240


def _cal_cache_get(key_hash, size):
    key = (key_hash, int(size))
    pix = _CAL_PIX_CACHE.get(key)
    if pix is not None:
        _CAL_PIX_CACHE.move_to_end(key)
    return pix


def _cal_cache_put(key_hash, size, pixmap):
    if pixmap is None or pixmap.isNull():
        return
    key = (key_hash, int(size))
    _CAL_PIX_CACHE[key] = pixmap
    _CAL_PIX_CACHE.move_to_end(key)
    while len(_CAL_PIX_CACHE) > _CAL_PIX_CACHE_MAX:
        _CAL_PIX_CACHE.popitem(last=False)


def clear_calendar_pixmap_cache():
    _CAL_PIX_CACHE.clear()



# ============================================================
#                     CALENDAR CARD
# ============================================================
class CalendarCardItem(QGraphicsItem):
    def __init__(self, key, count, x, y, size):
        super().__init__()
        self.key = key
        self.count = count
        self.size = size
        self.pixmap = None
        self._hover = False
        self.setPos(x, y)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptHoverEvents(True)

    def boundingRect(self):
        m = 8
        return QRectF(-m, -m, self.size + 2 * m, self.size + 2 * m)

    def hoverEnterEvent(self, event):
        self._hover = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hover = False
        self.update()
        super().hoverLeaveEvent(event)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(0, 0, self.size, self.size)
        hover = self._hover
        shadow_alpha = int(15 + 45 * hover) if CURRENT_THEME == "light" else int(5 + 15 * hover)
        shadow_offset = 2 + 2 * hover
        painter.setBrush(QColor(0, 0, 0, shadow_alpha))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(
            rect.translated(shadow_offset * 0.4, shadow_offset * 0.6).adjusted(2, 2, 2, 2), 14, 14)

        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.setClipPath(path)
        painter.fillPath(path, QColor(COLOR_SURFACE))

        # NB-11: Null QPixmap is truthy in Qt - use isNull().
        # Before: .scaled() ran on null pixmap, drew nothing, wasted CPU.
        if self.pixmap is not None and not self.pixmap.isNull():
            scaled = self.pixmap.scaled(self.size, self.size,
                                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                        Qt.TransformationMode.SmoothTransformation)
            x_off = (scaled.width() - self.size) // 2
            y_off = (scaled.height() - self.size) // 2
            painter.drawPixmap(-x_off, -y_off, scaled)
        else:
            if self.count == 0:
                # Placeholder cell: a dormant frame instead of a broken tile.
                painter.setPen(QPen(QColor(COLOR_BORDER), 1, Qt.PenStyle.DashLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(10, 10, -10, -10), 10, 10)
                glyph = QRectF(self.size * 0.34, self.size * 0.28,
                               self.size * 0.32, self.size * 0.24)
                painter.setPen(QPen(QColor(COLOR_MUTED), 2))
                painter.drawRoundedRect(glyph, 4, 4)
                painter.drawEllipse(QRectF(glyph.left() + 6, glyph.top() + 6, 7, 7))
                painter.drawLine(QPointF(glyph.left() + 4, glyph.bottom() - 4),
                                 QPointF(glyph.left() + 16, glyph.center().y()))
                painter.drawLine(QPointF(glyph.left() + 16, glyph.center().y()),
                                 QPointF(glyph.right() - 4, glyph.bottom() - 4))
            else:
                painter.setPen(QColor(COLOR_MUTED))
                painter.setFont(QFont(FONT_FAMILY, 11))
                painter.drawText(QRectF(0, 0, self.size, self.size),
                                 Qt.AlignmentFlag.AlignCenter, t("no_preview"))

        if self.count > 0:
            badge_h = 26
            text = f" {self.count} "
            painter.setFont(QFont(FONT_FAMILY, 10, QFont.Weight.Bold))
            fm = painter.fontMetrics()
            badge_w = max(badge_h, fm.horizontalAdvance(text) + 16)
            badge_rect = QRectF(self.size - badge_w - 8, self.size - badge_h - 8, badge_w, badge_h)
            painter.setBrush(QColor(0, 0, 0, 200))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge_rect, badge_h / 2, badge_h / 2)
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, str(self.count))

        painter.setClipping(False)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if hover:
            painter.setPen(QPen(QColor(COLOR_PRIMARY), 2.0))
        else:
            painter.setPen(QPen(QColor(COLOR_BORDER), 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)


# ============================================================
#                     CALENDAR VIEW
# ============================================================
class CalendarView(QGraphicsView):
    item_selected = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        # [PATCH-1.1-FIX4-04a]
        self.items = {}
        # One shared pool for every surface: three private pools (calendar,
        # gallery, duplicates) competed for the same disks and starved the UI.
        self.threadpool = get_render_pool()
        self._bg_pool = get_render_pool()
        self._data_sig = None
        # [PATCH-1.1-FIX8-06a]
        self._bg_pending = 0
        self._first_load_done = False
        self.setAcceptDrops(False)
        self.current_mode = "days"
        self.cache_dir = None
        self._pending = []
        # [PATCH-1.1-FIX15-B3] key -> (item, fps) for in-flight async
        # loads, so on_loaded() can retry on transient null.
        self._pending_by_key = {}
        self._retry_keys = set()
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(50)
        self._load_timer.timeout.connect(self._load_visible)
        self.verticalScrollBar().valueChanged.connect(self._schedule)
        self.horizontalScrollBar().valueChanged.connect(self._schedule)
        self.update_theme()

    def update_theme(self):
        self.setStyleSheet(f"border: none; background-color: {COLOR_BG};")

    def _schedule(self, *_):  # unified signature
        if self._pending:
            self._load_timer.start()

    # [PATCH-1.1-FIX7-05]
    def _load_visible(self):
        if not self._pending:
            return
        _bg = getattr(self.window(), "config", {}).get("bg_thumb_gen", False)
        vp = self.viewport().rect()
        src = self.mapToScene(vp).boundingRect()
        still = []
        _visible_items = []
        _invisible_items = []
        for item, fps in self._pending:
            try:
                rect = item.sceneBoundingRect()
            except RuntimeError:
                continue
            if rect.intersects(src):
                _visible_items.append((item, fps))
            else:
                _invisible_items.append((item, fps))

        # [PATCH-1.1-FIX8C-07]
        # Fallback when layout not ready yet (first load only)
        if not _visible_items and not getattr(self, "_first_load_done", True):
            self._first_load_done = True
            _fb_items = self._pending[:10]
            _visible_items.extend(_fb_items)
            _fb_ids = {id(it) for it, _ in _fb_items}
            _invisible_items = [(it, fps) for it, fps in _invisible_items
                                if id(it) not in _fb_ids]

        # PHASE 1: sync cache for all visible cards (instant)
        async_queued = 0
        SYNC_MAX = 50
        _visible_still = []
        for idx, (item, fps) in enumerate(_visible_items):
            if idx < SYNC_MAX:
                _sync_loaded = False
                try:
                    key_parts = "|".join(fps[:4])
                    try:
                        mtimes = [str(os.stat(f).st_mtime_ns) for f in fps[:4] if os.path.exists(f)]
                        key_parts += "|" + "|".join(mtimes)
                    except OSError:
                        pass
                    key_hash = hashlib.sha1(key_parts.encode()).hexdigest()
                    cached_pix = _cal_cache_get(key_hash, item.size)
                    if cached_pix is not None:
                        item.pixmap = cached_pix
                        item.update()
                        _sync_loaded = True
                    cache_path = Path(self.cache_dir) / f"q_{key_hash}.jpg"
                    if not _sync_loaded and cache_path.exists():
                        _qi = QImage(str(cache_path))
                        if not _qi.isNull():
                            item.pixmap = QPixmap.fromImage(_qi)
                            _cal_cache_put(key_hash, item.size, item.pixmap)
                            item.update()
                            _sync_loaded = True
                except Exception:
                    pass
                if _sync_loaded:
                    continue
            # Async limit per tick
            if async_queued >= 4:
                _visible_still.append((item, fps))
                continue
            w = ThumbnailLoader(fps, key=item.key, is_single=False,
                                cache_dir=self.cache_dir)
            w.signals.result.connect(self.on_loaded)
            # [PATCH-1.1-FIX15-B3] remember so null result can retry
            self._pending_by_key[item.key] = (item, fps)
            self.threadpool.start(w)
            async_queued += 1

        self._pending = _visible_still + _invisible_items

        # PHASE 2: bg generation for off-screen items
        if _bg and self._pending:
            _to_load = 4
            still_after = []
            for item, fps in self._pending:
                if _to_load <= 0:
                    still_after.append((item, fps))
                    continue
                w = ThumbnailLoader(fps, key=item.key, is_single=False,
                                    cache_dir=self.cache_dir, is_bg=True)
                w._bg_gen = self.window()._bg_gen  # [PATCH-1.1-FIX9b]
                w.signals.result.connect(self.on_loaded)
                self._bg_pool.start(w)
                self._bg_pending += 1
                # indeterminate in calendar mode -- no _bg_total
                _to_load -= 1
            self._pending = still_after
            if self._bg_pending > 0:
                try:
                    self.window()._update_bg_progress()
                except Exception:
                    pass

        # [PATCH-1.1-FIX9-02a]
        # Only restart timer if there is visible work or bg enabled.
        # Previously restarted unconditionally: with bg_thumb_gen=False
        # and only off-screen items left, the 50ms tick kept firing
        # forever (CPU waste + looked like bg generation still running).
        if self._pending and (_bg or _visible_still):
            self._load_timer.start()

    # [PATCH-1.1-FIX8-06b]
    def update_data(self, data, categories, mode, cache_dir):
        # Returning from the gallery used to rebuild the whole scene and
        # reload every preview. If the content is unchanged, keep it.
        try:
            cal_name = getattr(self.window(), "current_cal_name", "")
            sig = (mode, cal_name,
                   tuple((k, len(v)) for k, v in sorted(data.items())),
                   tuple(sorted((k, len(v)) for k, v in
                                (categories or {}).items())))
        except Exception:
            sig = None
        if sig is not None and sig == self._data_sig and self.items:
            return
        self._data_sig = sig
        self.scene_.clear()
        self.items.clear()
        self._pending.clear()
        # [PATCH-1.1-FIX15-B3] clear retry state so old keys
        # don't accumulate across calendar switches.
        self._pending_by_key.clear()
        self._retry_keys.clear()
        self._first_load_done = False
        self.window()._flush_bg_queue()  # [PATCH-1.1-FIX9c]
        self.current_mode = mode
        self.cache_dir = cache_dir
        if not data and mode != "events":
            self._draw_empty()
        elif mode == "days":
            self.draw_days(data)
        elif mode == "months":
            self.draw_months(data)
        elif mode == "years":
            self.draw_years(data)
        elif mode == "events":
            self.draw_events(categories)
            # NB-107: no visible cards = empty state. Previously
            # Events view with zero (or only-missing) categories
            # rendered an empty scene - inconsistent with Days /
            # Months / Years which show "Nothing here yet".
            if not self.items:
                self._draw_empty()
        self.setSceneRect(self.scene_.itemsBoundingRect())
        self._schedule()

    # draw_loading_state removed 

    def _draw_empty(self):
        # The empty state has to explain the next step, not just look tidy:
        # a first run with no folders is the most common dead end.
        h = QGraphicsTextItem(t("empty_state_title"))
        h.setFont(QFont(FONT_FAMILY, 22, QFont.Weight.DemiBold))
        h.setDefaultTextColor(QColor(COLOR_TEXT))
        h.setPos(0, 40)
        self.scene_.addItem(h)
        txt = QGraphicsTextItem(t("empty_state_body"))
        txt.setFont(QFont(FONT_FAMILY, 14))
        txt.setDefaultTextColor(QColor(COLOR_MUTED))
        txt.setPos(0, 92)
        self.scene_.addItem(txt)
        hint = QGraphicsTextItem(t("empty_state_hint"))
        hint.setFont(QFont(FONT_FAMILY, 12))
        hint.setDefaultTextColor(QColor(COLOR_MUTED))
        hint.setPos(0, 128)
        self.scene_.addItem(hint)

    def _add_month_header(self, title, y):
        h = QGraphicsTextItem(title)
        h.setFont(QFont(FONT_FAMILY, 26, QFont.Weight.Bold))
        h.setDefaultTextColor(QColor(COLOR_TEXT))
        h.setPos(0, y)
        self.scene_.addItem(h)
        return y + 58

    def draw_days(self, data):
        _date_re = re.compile(r'^\d{4}-\d{2}-\d{2}$')
        dates = sorted(k for k in data.keys() if isinstance(k, str) and _date_re.match(k))
        months = {}
        for d in dates:
            months.setdefault(d[:7], []).append(d)
        y = 20
        cell = 180
        sp = 15
        colw = cell + sp
        for mkey, days in months.items():
            year, month = map(int, mkey.split("-"))
            y = self._add_month_header(f"{month_name(month)} {year}", y)
            for i in range(7):
                wd = QGraphicsTextItem(weekday_name(i))
                wd.setFont(QFont(FONT_FAMILY, 11, QFont.Weight.Bold))
                wd.setDefaultTextColor(QColor(COLOR_DANGER if i >= 5 else COLOR_MUTED))
                wd.setPos(i * colw + 10, y)
                self.scene_.addItem(wd)
            y += 26
            first = datetime.date(year, month, 1)
            first_wd = first.weekday()
            days_in_month = (datetime.date(year + (month == 12),
                                           (month % 12) + 1, 1)
                             - datetime.timedelta(days=1)).day
            keys = ([f"{year:04d}-{month:02d}-{d:02d}"
                     for d in range(1, days_in_month + 1)]
                    if self._show_placeholders() else days)
            for day_str in keys:
                dd = datetime.datetime.strptime(day_str, "%Y-%m-%d").date()
                if dd.month != month:
                    continue
                files = data.get(day_str, [])
                col = dd.weekday()
                row = (dd.day + first_wd - 1) // 7
                item = CalendarCardItem(day_str, len(files),
                                        col * colw, y + row * (cell + sp), cell)
                self.scene_.addItem(item)
                self.items[day_str] = item
                if files:
                    self._pending.append((item, files[:4]))
            rows_used = (days_in_month + first_wd - 1) // 7 + 1
            y += max(1, rows_used) * (cell + sp) + 30

    def invalidate_data_cache(self):
        """Force the next update_data() to rebuild (after an edit)."""
        self._data_sig = None

    def _show_placeholders(self):
        try:
            return bool(getattr(self.window(), "config", {}).get(
                "show_empty_placeholders", True))
        except Exception:
            return True

    def draw_months(self, data):
        _date_re = re.compile(r'^\d{4}-\d{2}-\d{2}$')
        years = {}
        for ds, files in data.items():
            if not isinstance(ds, str) or not _date_re.match(ds) or not isinstance(files, list):
                continue
            years.setdefault(ds[:4], {}).setdefault(ds[:7], []).extend(files)  # filtered
        y = 20
        cell = 180
        sp = 15
        colw = cell + sp
        for ykey in sorted(years.keys()):
            y = self._add_month_header(f"{ykey}", y)
            md = years[ykey]
            for row in range(2):
                for col in range(6):
                    mi = row * 6 + col
                    if mi >= 12:
                        continue
                    hh = QGraphicsTextItem(month_name(mi + 1))
                    hh.setFont(QFont(FONT_FAMILY, 11, QFont.Weight.Bold))
                    hh.setDefaultTextColor(QColor(COLOR_MUTED))
                    hh.setPos(col * colw + 10, y)
                    self.scene_.addItem(hh)
                y += 26
                for col in range(6):
                    mi = row * 6 + col
                    if mi >= 12:
                        continue
                    ms = f"{ykey}-{mi+1:02d}"
                    files = md.get(ms) if ms in md else None
                    show = self._show_placeholders()
                    if files is not None or show:
                        files = files or []
                        item = CalendarCardItem(ms, len(files), col * colw, y, cell)
                        self.scene_.addItem(item)
                        self.items[ms] = item
                        if files:
                            self._pending.append((item, files[:4]))
                y += cell + sp
            y += 30

    def draw_years(self, data):
        _date_re = re.compile(r'^\d{4}-\d{2}-\d{2}$')
        years = {}
        for ds, files in data.items():
            if not isinstance(ds, str) or not _date_re.match(ds) or not isinstance(files, list):
                continue
            years.setdefault(ds[:4], []).extend(files)  # filtered
        y = 20
        cell = 220
        sp = 20
        colw = cell + sp
        rowh = cell + 40 + sp
        cols = 5
        col = 0
        row = 0
        for ykey in sorted(years.keys()):
            files = years[ykey]
            x = col * colw
            yy = y + row * rowh
            h = QGraphicsTextItem(f"{ykey}")
            h.setFont(QFont(FONT_FAMILY, 15, QFont.Weight.Bold))
            h.setDefaultTextColor(QColor(COLOR_TEXT))
            h.setPos(x + 8, yy)
            self.scene_.addItem(h)
            item = CalendarCardItem(ykey, len(files), x, yy + 34, cell)
            self.scene_.addItem(item)
            self.items[ykey] = item
            if files:
                self._pending.append((item, files[:4]))
            col += 1
            if col >= cols:
                col = 0
                row += 1

    def draw_events(self, categories):
        y = 20
        cell = 180
        sp = 15
        colw = cell + sp
        rowh = cell + 26 + sp  # header 26 + cell + spacing (was overlapping)
        cols = 6
        col = 0
        row = 0
        for ev_name, files in categories.items():
            valid = [f for f in files if os.path.exists(f)]
            if not valid:
                continue
            x = col * colw
            yy = y + row * rowh
            h = QGraphicsTextItem(ev_name)
            h.setFont(QFont(FONT_FAMILY, 11, QFont.Weight.Bold))
            h.setDefaultTextColor(QColor(COLOR_MUTED))
            h.setPos(x + 10, yy)
            self.scene_.addItem(h)
            item = CalendarCardItem(ev_name, len(valid), x, yy + 26, cell)
            self.scene_.addItem(item)
            self.items[ev_name] = item
            self._pending.append((item, valid[:4]))
            col += 1
            if col >= cols:
                col = 0
                row += 1

    # [PATCH-1.1-FIX4-04e]
    # [PATCH-1.1-FIX7-06c]
    # [PATCH-1.1-FIX8-08]
    @Slot(QImage, str)
    def on_loaded(self, qimg, key):
        _sender = self.sender()
        if _sender is not None:
            _worker = getattr(_sender, "_worker", None)
            if getattr(_sender, "is_bg", False):
                # [PATCH-1.1-FIX16-C14] check generation BEFORE decrementing
                if _worker is not None and getattr(_worker, "_bg_gen", -1) == self.window()._bg_gen:
                    self._bg_pending = max(0, self._bg_pending - 1)
                    try:
                        self.window()._bg_done += 1
                        QTimer.singleShot(
                            0, self.window()._update_bg_progress)
                    except Exception:
                        pass
                else:
                    return  # stale task, do not touch _bg_pending
            # [PATCH-1.1-FIX9-03] QRunnable has no .deleteLater() --
            # previous code raised AttributeError on every thumbnail.
            # Break the Python ref cycle so the runnable can be GC'd.
            try:
                _sender._worker = None
            except Exception:
                pass
        # [PATCH-1.1-FIX11] retry on transient null
        # [PATCH-1.1-FIX15-B3] use _pending_by_key - the (item, fps)
        # pair was removed from _pending when the async task started,
        # so the old lookup could never find it and retry never fired.
        if qimg.isNull():
            if key not in self._retry_keys:
                _pair = self._pending_by_key.get(key)
                if _pair is not None:
                    self._retry_keys.add(key)
                    self._pending.append(_pair)
                    self._schedule()
            return
        # success - drop from retry map
        _pair = self._pending_by_key.pop(key, None)
        self._retry_keys.discard(key)
        if key in self.items and not qimg.isNull():
            try:
                self.items[key].pixmap = QPixmap.fromImage(qimg)
                if _pair is not None:
                    _cal_cache_put(self._key_hash_for(_pair[1]),
                                   self.items[key].size,
                                   self.items[key].pixmap)
                self.items[key].update()
            except RuntimeError:
                pass

    @staticmethod
    def _key_hash_for(fps):
        try:
            key_parts = "|".join(fps[:4])
            try:
                mtimes = [str(os.stat(f).st_mtime_ns)
                          for f in fps[:4] if os.path.exists(f)]
                key_parts += "|" + "|".join(mtimes)
            except OSError:
                pass
            return hashlib.sha1(key_parts.encode()).hexdigest()
        except Exception:
            return ""

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if isinstance(item, CalendarCardItem):
            self.item_selected.emit(item.key, self.current_mode)
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        _zoom_mod = (Qt.KeyboardModifier.ControlModifier
                     | Qt.KeyboardModifier.MetaModifier
                     if platform.system() == "Darwin"
                     else Qt.KeyboardModifier.ControlModifier)
        if event.modifiers() & _zoom_mod:
            f = 1.15 if event.angleDelta().y() > 0 else 0.85
            self.scale(f, f)
            event.accept()
        else:
            super().wheelEvent(event)

    def resizeEvent(self, event):
        # re-schedule visible load - after resize, previously
        # off-screen cards may now be in viewport. Without this they
        # stay placeholder until user scrolls manually.
        super().resizeEvent(event)
        self._schedule()


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
