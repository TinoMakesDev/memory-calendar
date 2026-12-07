"""filter state, paged model, delegate, view.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403
from .storage import *  # noqa: F401,F403
from .render import *  # noqa: F401,F403
from PySide6.QtCore import QDate
from PySide6.QtGui import QTextCharFormat
from PySide6.QtWidgets import QDateEdit





# ============================================================
# [V2-PART:gallery_model] spliced from _v2_scratch/parts/gallery_model.py
# ============================================================

"""Paged gallery model, tile delegate, tile view and filter bar (v2)."""


GALLERY_PAGE = 200
GALLERY_TILE_MIN = 100
GALLERY_TILE_MAX = 400
GALLERY_TILE_DEFAULT = 200

# Roles live above Qt's own range and above ROLE_FILEPATH/ROLE_LOADED so a
# QListWidget-based leftover cannot read them by accident.
_GALLERY_ROLE_BASE = int(Qt.ItemDataRole.UserRole) + 100
ROLE_G_PATH = _GALLERY_ROLE_BASE + 0
ROLE_G_NAME = _GALLERY_ROLE_BASE + 1
ROLE_G_KIND = _GALLERY_ROLE_BASE + 2
ROLE_G_RATING = _GALLERY_ROLE_BASE + 3
ROLE_G_CAPTURE = _GALLERY_ROLE_BASE + 4
ROLE_G_ERRORS = _GALLERY_ROLE_BASE + 5
ROLE_G_EDITED = _GALLERY_ROLE_BASE + 6
ROLE_G_HEADER = _GALLERY_ROLE_BASE + 7
ROLE_G_PAYLOAD = _GALLERY_ROLE_BASE + 8

# Column order of the store's error flags, most severe first.  Kept local
# because ERROR_FLAGS is not part of the part-file contract, but the names
# are the SQLite columns and must not drift.
GALLERY_ERROR_FLAGS = ("err_missing", "err_unreadable", "err_unsupported",
                       "err_thumb", "err_meta")
_GALLERY_ERROR_LABELS = (
    ("err_missing", "gallery_err_missing"),
    ("err_unreadable", "gallery_err_unreadable"),
    ("err_unsupported", "gallery_err_unsupported"),
    ("err_thumb", "gallery_err_thumb"),
    ("err_meta", "gallery_err_meta"),
)

# GUI-thread-only pixmap cache.  Keyed by (path, edit-generation, size) so a
# rotate/crop bump invalidates exactly one file instead of the whole grid.
_GALLERY_PIX_CACHE = {}
_GALLERY_EDIT_GEN = {}
_GALLERY_CACHE_MAX = 512


def _gallery_gen(path):
    """Edit generation counter for one path (bumped by the model)."""
    return _GALLERY_EDIT_GEN.get(path, 0)


def _gallery_cache_put(key, pix):
    if len(_GALLERY_PIX_CACHE) >= _GALLERY_CACHE_MAX:
        # Cheap eviction: drop the oldest 1/8 instead of an exact LRU order.
        for k in list(_GALLERY_PIX_CACHE.keys())[:_GALLERY_CACHE_MAX // 8]:
            _GALLERY_PIX_CACHE.pop(k, None)
    _GALLERY_PIX_CACHE[key] = pix


def _gallery_invalidate(path):
    """Forget cached renders of one path after an edit."""
    _GALLERY_EDIT_GEN[path] = _gallery_gen(path) + 1
    for k in [k for k in _GALLERY_PIX_CACHE if k[0] == path]:
        _GALLERY_PIX_CACHE.pop(k, None)


def _gallery_fallback_image(path, size_px):
    """Last-resort decode when the shared render pipeline is absent.

    Returns a QImage or None; never raises and never touches the GUI state
    beyond building an image.
    """
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        src = reader.size()
        if src.isValid() and src.width() > 0 and src.height() > 0:
            scale = float(size_px) / float(max(src.width(), src.height()))
            if scale < 1.0:
                reader.setScaledSize(QSize(max(1, int(src.width() * scale)),
                                           max(1, int(src.height() * scale))))
        img = reader.read()
        if img is None or img.isNull():
            return None
        return img
    except Exception as e:
        logger.debug(f"gallery fallback decode failed for {path}: {e}")
        return None


# ============================================================
#                     FILTER STATE
# ============================================================
class MediaFilterState:
    """Everything that decides which rows the gallery shows.

    The store is the only execution engine; this object is the serializable
    description of a query, so the calendar view, the gallery and the
    "all media" screen can share one vocabulary and the model never has to
    re-derive filters from widget state.
    """

    SCOPE_CALENDAR = "calendar"
    SCOPE_ALL = "all"
    SCOPE_EVENT = "event"
    SCOPE_DUPLICATES = "duplicates"
    SCOPE_ORDER = ("calendar", "all", "event", "duplicates")

    SORTS = ("date_desc", "date_asc", "name_asc", "name_desc",
             "rating_desc", "rating_asc")

    def __init__(self, scope="all", scope_value=None, text="", kinds=None,
                 date_from=None, date_to=None, min_rating=0, errors=None,
                 rated_only=False, sort="date_desc"):
        self.scope = scope if scope in self.SCOPE_ORDER else self.SCOPE_ALL
        self.scope_value = scope_value
        self.text = text or ""
        self.kinds = set(kinds) if kinds else set()
        self.date_from = date_from
        self.date_to = date_to
        self.min_rating = int(min_rating or 0)
        self.errors = set(errors) if errors else set()
        self.rated_only = bool(rated_only)
        self.sort = sort if sort in self.SORTS else "date_desc"

    @classmethod
    def default(cls):
        return cls()

    def clone(self):
        return MediaFilterState(
            scope=self.scope, scope_value=self.scope_value, text=self.text,
            kinds=set(self.kinds), date_from=self.date_from,
            date_to=self.date_to, min_rating=self.min_rating,
            errors=set(self.errors), rated_only=self.rated_only,
            sort=self.sort)

    def to_query_kwargs(self, limit=None, offset=None):
        """Keywords for ``MediaStore.query_files/count_files``.

        ``scope == "duplicates"`` has no store predicate: duplicate
        membership lives in ``dup_files`` and is filtered by the caller, so
        the store side only narrows to the plain library.
        """
        kw = {
            "text": self.text or "",
            "min_rating": int(self.min_rating or 0),
            "rated_only": bool(self.rated_only),
            "sort": self.sort,
        }
        if self.scope == self.SCOPE_CALENDAR and self.scope_value:
            kw["calendar"] = self.scope_value
        elif self.scope == self.SCOPE_EVENT and self.scope_value:
            kw["event"] = self.scope_value
        # Only send kinds when it is a real restriction: "both" is the fast
        # path (no IN clause) and keeps the store's index choice stable.
        both = set((KIND_PHOTO, KIND_VIDEO))
        if self.kinds and set(self.kinds) != both:
            kw["kinds"] = [k for k in (KIND_PHOTO, KIND_VIDEO)
                           if k in self.kinds]
        if self.date_from:
            kw["date_from"] = str(self.date_from)
        if self.date_to:
            kw["date_to"] = str(self.date_to)
        if self.errors:
            kw["errors"] = [f for f in GALLERY_ERROR_FLAGS if f in self.errors]
        if limit is not None:
            kw["limit"] = int(limit)
        if offset is not None:
            kw["offset"] = int(offset)
        return kw

    def is_default(self):
        """True when this is the plain "everything, newest first" view."""
        return (self.scope == self.SCOPE_ALL and not self.scope_value
                and not self.text and not self.kinds and not self.date_from
                and not self.date_to and not self.min_rating
                and not self.errors and not self.rated_only
                and self.sort == "date_desc")

    def describe(self):
        """Short human summary for the result counter / status bar."""
        parts = []
        if self.scope == self.SCOPE_CALENDAR and self.scope_value:
            parts.append(t("filter_summary_calendar", name=self.scope_value))
        elif self.scope == self.SCOPE_EVENT and self.scope_value:
            parts.append(t("filter_summary_event", name=self.scope_value))
        elif self.scope == self.SCOPE_DUPLICATES:
            parts.append(t("filter_summary_duplicates"))
        if self.text:
            parts.append(t("filter_summary_text", text=self.text))
        if self.kinds and set(self.kinds) == set((KIND_PHOTO,)):
            parts.append(t("filter_photos_only"))
        elif self.kinds and set(self.kinds) == set((KIND_VIDEO,)):
            parts.append(t("filter_videos_only"))
        if self.min_rating:
            parts.append(t("filter_summary_rating", n=self.min_rating))
        if self.errors:
            parts.append(t("filter_summary_errors"))
        if self.rated_only:
            parts.append(t("filter_summary_rated_only"))
        if self.date_from or self.date_to:
            parts.append(t("filter_summary_dates",
                           a=self.date_from or "\u2026",
                           b=self.date_to or "\u2026"))
        if not parts:
            return t("filter_summary_all")
        return " \u00b7 ".join(parts)

    def __repr__(self):
        return ("MediaFilterState(scope=%r, value=%r, text=%r, kinds=%r, "
                "sort=%r)" % (self.scope, self.scope_value, self.text,
                              sorted(self.kinds), self.sort))


# ============================================================
#                      GALLERY MODEL
# ============================================================
class MediaGalleryModel(QAbstractListModel):
    """Lazily paged list of store rows plus optional group headers.

    ``data()`` is a pure dictionary read: it never queries the store, so
    scrolling, repainting and the delegate can call it as often as they
    like.  Every store call happens in ``fetchMore``/``reload`` only.
    """

    def __init__(self, store=None, filter_state=None, group_by="month",
                 parent=None):
        super().__init__(parent)
        self.store = store
        self.group_by = group_by if group_by in ("month", "day") else None
        self._filter = filter_state.clone() if filter_state else \
            MediaFilterState.default()
        self._rows = []          # [(is_header, payload, group_key)]
        self._loaded = 0         # file rows fetched so far (page offset)
        self._exhausted = False
        self._total_hint = 0
        self._paths = None      # explicit list mode

    # ---- filter / scope ------------------------------------------------
    def filter_state(self):
        return self._filter.clone()

    def set_store(self, store):
        self.store = store
        self.reload()

    def set_group_by(self, group_by):
        group_by = group_by if group_by in ("month", "day") else None
        if group_by == self.group_by:
            return
        self.group_by = group_by
        self.reload()

    def set_filter_state(self, state):
        """Apply a new filter and restart from page 0."""
        self._filter = state.clone() if state else MediaFilterState.default()
        self._paths = None
        self.reload()

    def set_paths(self, paths):
        """Show an explicit path list instead of a store query.

        Calendar modes already know their exact buckets, and rebuilding that
        knowledge as a SQL filter would cost a full re-query. The list is
        kept in order, which is what the day/month/year views expect.
        """
        self._paths = [str(p) for p in (paths or []) if p]
        self._filter = MediaFilterState.default()
        self.reload()

    def remove_path(self, path):
        """Drop one file from the view without a full reload."""
        if not path:
            return
        try:
            row = self.row_of_path(path)
        except Exception:
            row = -1
        if row is None or row < 0:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        try:
            del self._rows[row]
        finally:
            self.endRemoveRows()
        if self._paths:
            try:
                self._paths.remove(path)
            except ValueError:
                pass
        self._loaded = max(0, self._loaded - 1)
        self._total_hint = max(0, self._total_hint - 1)

    def reload(self):
        self._reset()

    def refresh_delegate_theme(self):
        """Drop cached fonts/elides so tiles repaint with the new palette."""
        try:
            view = self.parent()
            delegate = getattr(view, "_delegate", None)
            if delegate is not None:
                delegate._fonts.clear()
                delegate._elide_cache.clear()
        except Exception:
            pass
        if self._rows:
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(len(self._rows) - 1, 0), [])

    def _reset(self):
        self.beginResetModel()
        self._rows = []
        self._loaded = 0
        self._exhausted = False
        self._total_hint = (len(self._paths) if self._paths is not None
                            else self.row_count_hint())
        self.endResetModel()
        if self._total_hint:
            self.fetchMore()

    # ---- paging ---------------------------------------------------------
    def row_count_hint(self):
        """Total matching files, per the store. Never used for rowCount()."""
        if self.store is None:
            return 0
        try:
            kwargs = self._filter.to_query_kwargs()
            return int(self.store.count_files(**kwargs))
        except Exception as e:
            logger.warning(f"gallery count_files failed: {e}")
            return 0

    def total_hint(self):
        return self._total_hint

    def is_exhausted(self):
        return self._exhausted

    def canFetchMore(self, parent=QModelIndex()):
        if parent.isValid() or self.store is None or self._exhausted:
            return False
        if self._paths is not None:
            return self._loaded < len(self._paths)
        if self._total_hint and self._loaded >= self._total_hint:
            return False
        return True

    def fetchMore(self, parent=QModelIndex()):
        if parent.isValid() or self.store is None or self._exhausted:
            return
        try:
            if self._paths is not None:
                page = self._paths[self._loaded:self._loaded + GALLERY_PAGE]
                rows = self.store.query_paths(page) if self.store else [
                    {"path": p} for p in page]
            else:
                rows = self.store.query_files(
                    **self._filter.to_query_kwargs(limit=GALLERY_PAGE,
                                                   offset=self._loaded))
        except Exception as e:
            logger.warning(f"gallery query failed: {e}")
            self._exhausted = True
            return
        rows = rows or []
        if not rows:
            self._exhausted = True
            self._total_hint = self._loaded
            return
        grouped = self._grouping_active()
        batch = []
        last_key = self._last_group_key()
        for row in rows:
            key = self._group_key(row) if grouped else None
            if grouped and key != last_key:
                batch.append((True, self._group_label(key), key))
                last_key = key
            batch.append((False, row, key))
        start = len(self._rows)
        self.beginInsertRows(QModelIndex(), start, start + len(batch) - 1)
        self._rows.extend(batch)
        self._loaded += len(rows)
        self.endInsertRows()
        if len(rows) < GALLERY_PAGE:
            self._exhausted = True
            self._total_hint = self._loaded

    def _grouping_active(self):
        # Headers only make sense on a date-ordered page; interleaving them
        # into a name/rating order would produce repeated groups.
        if not self.group_by:
            return False
        return self._filter.sort in ("date_desc", "date_asc")

    def _group_key(self, row):
        captured = str(row.get("capture_date") or "")[:10]
        if len(captured) < 10:
            return ""
        if self.group_by == "day":
            return captured
        return captured[:7]

    def _last_group_key(self):
        for is_header, _payload, key in reversed(self._rows):
            if not is_header:
                return key
        return None

    def _group_label(self, key):
        if not key:
            return t("group_undated")
        try:
            if self.group_by == "day":
                d = datetime.datetime.strptime(key, "%Y-%m-%d")
                return "%d %s %d" % (d.day, t("month_%d" % d.month), d.year)
            year, month = key.split("-")[:2]
            return "%s %d" % (t("month_%d" % int(month)), int(year))
        except Exception:
            return key

    # ---- Qt model API ---------------------------------------------------
    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            return 0
        return len(self._rows)

    def _row_tuple(self, index):
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self._rows):
            return None
        return self._rows[row]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        item = self._row_tuple(index)
        if item is None:
            return None
        is_header, payload, _key = item
        if role == ROLE_G_HEADER:
            return is_header
        if is_header:
            if role in (Qt.ItemDataRole.DisplayRole, ROLE_G_NAME,
                        ROLE_G_CAPTURE):
                return payload
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return os.path.basename(payload.get("path") or "")
        if role == ROLE_G_PATH:
            return payload.get("path")
        if role == ROLE_G_NAME:
            return os.path.basename(payload.get("path") or "")
        if role == ROLE_G_KIND:
            return payload.get("kind") or KIND_PHOTO
        if role == ROLE_G_RATING:
            return int(payload.get("rating") or 0)
        if role == ROLE_G_CAPTURE:
            return payload.get("capture_date") or ""
        if role == ROLE_G_ERRORS:
            return tuple(f for f in GALLERY_ERROR_FLAGS if payload.get(f))
        if role == ROLE_G_EDITED:
            return bool(payload.get("rotate")
                        or (payload.get("crop_w") and payload.get("crop_h")))
        if role == ROLE_G_PAYLOAD:
            return payload
        return None

    def flags(self, index):
        item = self._row_tuple(index)
        if item is None:
            return Qt.ItemFlag.NoItemFlags
        if item[0]:
            # Headers must not be selectable or draggable: selection-driven
            # actions (delete/export/drag-out) read paths and would choke.
            return Qt.ItemFlag.ItemIsEnabled
        return (Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsDragEnabled)

    def headerData(self, section, orientation,
                  role=Qt.ItemDataRole.DisplayRole):
        if (orientation == Qt.Orientation.Vertical
                and role == Qt.ItemDataRole.DisplayRole):
            return section + 1
        return None

    # ---- lookups --------------------------------------------------------
    def row_at(self, row):
        """The store row dict for a model row, or None for headers."""
        if row < 0 or row >= len(self._rows):
            return None
        is_header, payload, _key = self._rows[row]
        return None if is_header else payload

    def path_at(self, row):
        row_dict = self.row_at(row)
        return row_dict.get("path") if row_dict else None

    def row_of_path(self, path):
        for row, (is_header, payload, _key) in enumerate(self._rows):
            if not is_header and payload.get("path") == path:
                return row
        return -1

    def rows_for_paths(self, paths):
        wanted = set(paths or ())
        if not wanted:
            return []
        return [i for i, (is_header, payload, _key) in enumerate(self._rows)
                if not is_header and payload.get("path") in wanted]

    def file_rows(self):
        return [i for i, (is_header, _p, _k) in enumerate(self._rows)
                if not is_header]

    def file_count(self):
        """Number of file rows loaded so far (headers excluded)."""
        return self._loaded

    def loaded_paths(self):
        return [p.get("path") for _h, p, _k in self._rows
                if isinstance(p, dict) and p.get("path")]

    # ---- mutations ------------------------------------------------------
    def set_rating(self, rows, value):
        """Persist a rating for the given model rows and repaint just them."""
        value = max(0, min(5, int(value)))
        paths = [p for p in (self.path_at(r) for r in rows) if p]
        if not paths:
            return 0
        changed = 0
        if self.store is not None:
            try:
                self.store.set_rating(paths, value)
            except Exception as e:
                logger.warning(f"gallery set_rating failed: {e}")
                return 0
        for path in paths:
            row = self.row_of_path(path)
            if row < 0:
                continue
            payload = self._rows[row][1]
            if int(payload.get("rating") or 0) == value:
                continue
            payload["rating"] = value
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [ROLE_G_RATING])
            changed += 1
        for path in paths:
            _gallery_invalidate(path)
        return changed

    def notify_ratings_changed(self, paths):
        """Refresh stars in place after a rating action."""
        rows = self.rows_for_paths(paths)
        if not rows:
            return
        ratings = {}
        if self.store is not None:
            try:
                ratings = self.store.ratings_for(paths)
            except Exception:
                ratings = {}
        for row in rows:
            payload = self._rows[row][1]
            path = payload.get("path")
            payload["rating"] = int(
                ratings.get(_canon_path(path), payload.get("rating") or 0))
        top = self.index(min(rows), 0)
        bottom = self.index(max(rows), 0)
        self.dataChanged.emit(top, bottom, [ROLE_G_RATING])

    def notify_edit_changed(self, paths):
        """Repaint rows whose pixels changed (rotate/crop/fresh thumbnail)."""
        rows = self.rows_for_paths(paths)
        for path in paths or ():
            _gallery_invalidate(path)
        if not rows:
            return
        top = self.index(min(rows), 0)
        bottom = self.index(max(rows), 0)
        self.dataChanged.emit(top, bottom, [])

    # ---- helpers used by the delegate/view ------------------------------
    def error_text(self, row):
        """Short label for the worst problem recorded on a row."""
        row_dict = self.row_at(row)
        if not row_dict:
            return ""
        for flag, key in _GALLERY_ERROR_LABELS:
            if row_dict.get(flag):
                return t(key)
        return ""


# ============================================================
#                      TILE DELEGATE
# ============================================================
# cos/sin pairs for a 5-point star, starting at 12 o'clock. Hardcoded because
# `math` is not in the imported-stdlib list and a star is drawn for every
# rated tile.
_GALLERY_STAR_UNIT = ((0.0, -1.0), (0.5878, -0.8090), (0.9511, -0.3090),
                      (0.9511, 0.3090), (0.5878, 0.8090), (0.0, 1.0),
                      (-0.5878, 0.8090), (-0.9511, 0.3090),
                      (-0.9511, -0.3090), (-0.5878, -0.8090))


class MediaTileDelegate(QStyledItemDelegate):
    """Draws square ACDSee-style plates: picture, caption, badge row.

    Everything here runs on the GUI thread.  The delegate only ever asks the
    shared pipeline for a finished QPixmap/QImage; it never starts work that
    would build a QPixmap outside the GUI thread.
    """

    def __init__(self, parent=None, tile=GALLERY_TILE_DEFAULT, store=None):
        super().__init__(parent)
        self._tile = max(GALLERY_TILE_MIN, min(GALLERY_TILE_MAX, int(tile)))
        self._fonts = {}
        self._elide_cache = {}
        self._store = store
        self._pending_sizes = {}   # path -> {requested plate sizes}

    def set_store(self, store):
        """The store is only used to ask the shared render pipeline."""
        self._store = store

    # ---- geometry -------------------------------------------------------
    def tile_size(self):
        return self._tile

    def set_tile_size(self, px):
        """Change the plate size.  Repaint-free: the view relayouts."""
        px = max(GALLERY_TILE_MIN, min(GALLERY_TILE_MAX, int(px)))
        if px == self._tile:
            return
        self._tile = px
        self._elide_cache.clear()

    def _header_height(self):
        return max(24, min(40, self._tile // 6))

    def _metrics(self, width):
        font_px = max(9, min(14, width // 16))
        name_h = font_px + 5
        badge_h = max(10, min(15, width // 15))
        pad = max(3, width // 40)
        plate = max(48, width - 2 * pad - name_h - badge_h - 4)
        return font_px, name_h, badge_h, pad, plate

    def sizeHint(self, option, index):
        if index.data(ROLE_G_HEADER):
            # A header has to span the row, not sit in a square tile. The
            # view therefore runs with uniformItemSizes(False).
            width = 240
            parent = self.parent()
            viewport = getattr(parent, "viewport", lambda: None)()
            if viewport is not None:
                width = max(140, viewport.width() - 8)
            return QSize(width, self._header_height())
        return QSize(self._tile, self._tile)

    def _font(self, px, bold=False):
        key = (px, bool(bold))
        font = self._fonts.get(key)
        if font is None:
            font = QFont(FONT_FAMILY)
            font.setPixelSize(max(8, int(px)))
            font.setBold(bool(bold))
            self._fonts[key] = font
        return font

    # ---- painting -------------------------------------------------------
    def paint(self, painter, option, index):
        if not index.isValid():
            return
        if index.data(ROLE_G_HEADER):
            self._paint_header(painter, option, index)
            return
        self._paint_tile(painter, option, index)

    def _paint_header(self, painter, option, index):
        """Full-width group band: "November 2026" or a day heading."""
        band = option.rect.adjusted(4, 2, -4, -2)
        if band.width() < 20 or band.height() < 10:
            return
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.fillRect(band, QColor(COLOR_SURFACE))
            pen = QPen(QColor(COLOR_BORDER))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.drawLine(band.left(), band.bottom(),
                             band.right(), band.bottom())
            painter.setPen(QColor(COLOR_PRIMARY))
            painter.drawLine(band.left(), band.bottom(),
                             band.left() + min(48, band.width()), band.bottom())
            px = 15
            font = self._font(px, bold=True)
            painter.setFont(font)
            painter.setPen(QColor(COLOR_TEXT))
            text = str(index.data(ROLE_G_NAME) or "")
            fm = QFontMetrics(font)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight,
                                   max(1, band.width() - 20))
            painter.drawText(band.adjusted(10, 0, -10, -2),
                             int(Qt.AlignmentFlag.AlignLeft
                                 | Qt.AlignmentFlag.AlignVCenter), elided)
        finally:
            painter.restore()

    def _paint_tile(self, painter, option, index):
        row = index.data(ROLE_G_PAYLOAD) or {}
        rect = option.rect
        state = option.state
        selected = bool(state & QStyle.StateFlag.State_Selected)
        current = bool(state & QStyle.StateFlag.State_HasFocus)
        hovered = bool(state & QStyle.StateFlag.State_MouseOver)
        font_px, name_h, badge_h, pad, plate = self._metrics(rect.width())
        left = rect.x() + (rect.width() - plate) // 2
        plate_rect = QRect(left, rect.y() + pad, plate, plate)
        name_rect = QRect(rect.x() + pad, plate_rect.bottom() + 2,
                          max(1, rect.width() - 2 * pad), name_h)
        badge_rect = QRect(name_rect.x(), name_rect.bottom() + 2,
                           name_rect.width(), badge_h)
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,
                                  True)
            path = QPainterPath()
            path.addRoundedRect(QRectF(plate_rect), 7.0, 7.0)
            painter.fillPath(path, QColor(COLOR_HOVER if hovered
                                          else COLOR_SURFACE))
            pixmap = self._pixmap_for(row, plate)
            if pixmap is not None and not pixmap.isNull():
                painter.save()
                painter.setClipPath(path)
                painter.drawPixmap(self._fit_rect(pixmap.size(), plate_rect),
                                   pixmap)
                painter.restore()
            else:
                self._paint_placeholder(painter, path, plate_rect)
            if (row.get("kind") or KIND_PHOTO) == KIND_VIDEO:
                self._paint_play(painter, plate_rect)
            if selected:
                pen = QPen(QColor(COLOR_PRIMARY_DK if current
                                  else COLOR_PRIMARY))
                pen.setWidth(3 if current else 2)
            else:
                pen = QPen(QColor(COLOR_PRIMARY if hovered else COLOR_BORDER))
                pen.setWidth(1)
            if selected:
                # Strong, obvious selection: tint the whole plate and add a
                # check badge, so the first click is unambiguous.
                wash = QColor(COLOR_PRIMARY)
                wash.setAlpha(72 if current else 54)
                painter.fillPath(path, wash)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(plate_rect.adjusted(1, 1, -2, -2),
                                    7.0, 7.0)
            if selected:
                badge_r = 11.0
                center = QPointF(plate_rect.right() - badge_r - 3,
                                 plate_rect.top() + badge_r + 3)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(COLOR_PRIMARY))
                painter.drawEllipse(center, badge_r, badge_r)
                check = QPen(QColor(255, 255, 255), 2.0)
                check.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(check)
                painter.drawLine(QPointF(center.x() - 4.2, center.y() + 0.2),
                                 QPointF(center.x() - 1.0, center.y() + 3.4))
                painter.drawLine(QPointF(center.x() - 1.0, center.y() + 3.4),
                                 QPointF(center.x() + 4.4, center.y() - 3.0))
            self._paint_caption(painter, name_rect, row, font_px)
            self._paint_badges(painter, badge_rect, index, row, badge_h)
        finally:
            painter.restore()

    def _paint_placeholder(self, painter, path, plate_rect):
        """Neutral frame while the pipeline is still decoding."""
        painter.fillPath(path, QColor(COLOR_BG))
        inner = plate_rect.adjusted(plate_rect.width() // 4,
                                    plate_rect.height() // 3,
                                    -plate_rect.width() // 4,
                                    -plate_rect.height() // 3)
        pen = QPen(QColor(COLOR_BORDER))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(inner, 3.0, 3.0)

    def _paint_play(self, painter, plate_rect):
        radius = max(7.0, min(plate_rect.width(), plate_rect.height()) / 11.0)
        cx = plate_rect.x() + radius + 6.0
        cy = plate_rect.bottom() - radius - 6.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 140))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)
        painter.setBrush(QColor(255, 255, 255, 235))
        painter.drawPolygon(QPolygonF([
            QPointF(cx - radius * 0.32, cy - radius * 0.48),
            QPointF(cx - radius * 0.32, cy + radius * 0.48),
            QPointF(cx + radius * 0.5, cy),
        ]))

    def _paint_caption(self, painter, rect, row, font_px):
        name = os.path.basename(row.get("path") or "")
        if not name or rect.width() < 12:
            return
        font = self._font(font_px)
        fm = QFontMetrics(font)
        text = self._elide_middle(name, fm, rect.width())
        painter.setFont(font)
        painter.setPen(QColor(COLOR_TEXT))
        flags = int(Qt.AlignmentFlag.AlignHCenter
                    | Qt.AlignmentFlag.AlignVCenter)
        painter.drawText(rect, flags, text)

    def _paint_badges(self, painter, rect, index, row, size):
        if rect.height() < 6:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        y = float(rect.y()) + rect.height() / 2.0
        radius = max(3.5, size / 2.0)
        x = float(rect.x())
        rating = int(row.get("rating") or 0)
        for i in range(max(0, min(5, rating))):
            self._draw_star(painter, x + radius + i * (2.0 * radius + 2.0), y,
                            radius)
        if rating:
            x += rating * (2.0 * radius + 2.0) + 4.0
        if (row.get("kind") or KIND_PHOTO) == KIND_VIDEO:
            width = size + 4.0
            badge = QRectF(x, y - size / 2.0, width, float(size))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLOR_MUTED))
            painter.drawRoundedRect(badge, 3.0, 3.0)
            painter.setBrush(QColor(255, 255, 255))
            painter.drawPolygon(QPolygonF([
                QPointF(badge.x() + width * 0.3, badge.y() + size * 0.2),
                QPointF(badge.x() + width * 0.3, badge.y() + size * 0.8),
                QPointF(badge.x() + width * 0.78, badge.y() + size * 0.5),
            ]))
            x += width + 4.0
        if index.data(ROLE_G_ERRORS):
            side = float(size)
            left = float(rect.right()) - side + 1.0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLOR_DANGER))
            painter.drawPolygon(QPolygonF([
                QPointF(left + side / 2.0, y - side / 2.0),
                QPointF(left, y + side / 2.0),
                QPointF(left + side, y + side / 2.0),
            ]))
            painter.setBrush(QColor(255, 255, 255))
            painter.drawRect(QRectF(left + side / 2.0 - 0.6, y - side * 0.16,
                                    1.2, side * 0.34))
            painter.drawEllipse(QPointF(left + side / 2.0, y + side * 0.3),
                                0.8, 0.8)

    def _draw_star(self, painter, cx, cy, radius):
        points = []
        for i, (ux, uy) in enumerate(_GALLERY_STAR_UNIT):
            scale = radius if i % 2 == 0 else radius * 0.45
            points.append(QPointF(cx + ux * scale, cy + uy * scale))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLOR_PRIMARY))
        painter.drawPolygon(QPolygonF(points))

    @staticmethod
    def _fit_rect(source, target):
        """Letterbox ``source`` inside ``target`` without distortion."""
        sw, sh = max(1, source.width()), max(1, source.height())
        tw, th = max(1, target.width()), max(1, target.height())
        scale = min(float(tw) / sw, float(th) / sh)
        width = max(1, int(sw * scale))
        height = max(1, int(sh * scale))
        return QRect(target.x() + (tw - width) // 2,
                     target.y() + (th - height) // 2, width, height)

    def _elide_middle(self, text, fm, width):
        """Middle elision: keeps both the folder hint and the extension."""
        width = int(width)
        if width <= 0:
            return ""
        if fm.horizontalAdvance(text) <= width:
            return text
        key = (text, width)
        cached = self._elide_cache.get(key)
        if cached is not None:
            return cached
        ellipsis = "\u2026"
        ell_w = fm.horizontalAdvance(ellipsis)
        if ell_w >= width:
            result = ellipsis
        else:
            prefix = [0]
            for ch in text:
                prefix.append(prefix[-1] + fm.horizontalAdvance(ch))
            budget = width - ell_w
            count = len(text)
            result = ellipsis
            for head in range(count):
                if prefix[head] > budget:
                    break
                room = budget - prefix[head]
                low, high = 0, count - head
                while low < high:
                    mid = (low + high + 1) // 2
                    if prefix[count] - prefix[count - mid] <= room:
                        low = mid
                    else:
                        high = mid - 1
                tail = min(low, count - head - 1)
                candidate = text[:head] + ellipsis
                if tail > 0:
                    candidate += text[count - tail:]
                if fm.horizontalAdvance(candidate) <= width:
                    result = candidate
        if len(self._elide_cache) > 2048:
            self._elide_cache.clear()
        self._elide_cache[key] = result
        return result

    # ---- image acquisition ----------------------------------------------
    def _pixmap_for(self, row, size, request=True):
        """GUI-thread pixmap for one row at one plate size, or None.

        Paint must never decode. The previous version called the renderer
        synchronously on a cold tile, so the first paint pass could spend
        more than the double-click interval decoding and swallow the second
        click. A cold tile now returns None (the plate draws a placeholder)
        and the decode is queued through `request_thumbnail`.
        """
        path = row.get("path")
        if not path:
            return None
        size = max(24, int(size))
        key = (path, _gallery_gen(path), size)
        if key in _GALLERY_PIX_CACHE:
            return _GALLERY_PIX_CACHE[key]
        render = globals().get("render_image")
        if not callable(render):
            # Standalone/probe mode without the pipeline: a synchronous read
            # is acceptable because nothing else can supply pixels.
            image = _gallery_fallback_image(path, size)
            if image is None or image.isNull():
                return None
            pixmap = QPixmap.fromImage(image)
            if pixmap.isNull():
                return None
            _gallery_cache_put(key, pixmap)
            return pixmap
        if request:
            self._request_async(path, size)
        return None

    def _request_async(self, path, size):
        """Queue one decode per (path, plate size); dedupe lives upstream."""
        sizes = self._pending_sizes.get(path)
        if sizes is None:
            sizes = set()
            self._pending_sizes[path] = sizes
            if len(self._pending_sizes) > 4096:
                self._pending_sizes.clear()
                self._pending_sizes[path] = sizes
        sizes.add(int(size))
        request = globals().get("request_thumbnail")
        if not callable(request) or self._store is None:
            return
        try:
            request(self._store, path, int(size), receiver=self,
                    slot=self.on_thumbnail_ready)
        except TypeError:
            try:
                request(self._store, path, int(size))
            except Exception as e:
                logger.debug(f"request_thumbnail failed for {path}: {e}")
        except Exception as e:
            logger.debug(f"request_thumbnail failed for {path}: {e}")

    def on_thumbnail_ready(self, path, image, _key=None):
        """Pipeline delivery (GUI thread): cache the plate and repaint."""
        try:
            if image is None or image.isNull():
                return
            pixmap = QPixmap.fromImage(image)
        except (RuntimeError, TypeError):
            return
        if pixmap.isNull():
            return
        generation = _gallery_gen(path)
        for size in self._pending_sizes.pop(str(path), ()):
            _gallery_cache_put((str(path), generation, int(size)), pixmap)
        view = self.parent()
        if view is not None and hasattr(view, "viewport"):
            try:
                view.viewport().update()
            except RuntimeError:
                pass

    def preview_pixmap(self, index, size=96):
        """Small pixmap for drag feedback / tooltips."""
        row = index.data(ROLE_G_PAYLOAD) if index.isValid() else None
        if not row:
            return None
        return self._pixmap_for(row, size)


# ============================================================
#                        TILE VIEW
# ============================================================
def prepare_drag_paths(store, paths, config):
    """Return (urls, rendered) for a drag-out.

    When the user enabled crop/adjustment export for drag-and-drop, the files
    are rendered into temp copies. A Move drop is then unsafe (the temp copy is
    not the library file), so the caller restricts the action to Copy.
    """
    paths = [p for p in (paths or ()) if p]
    config = config or {}
    crop = bool(config.get("dnd_apply_crop", False))
    adjust = bool(config.get("dnd_apply_adjustments", False))
    if not (crop or adjust) or store is None:
        return paths, False
    out_dir = Path(tempfile.gettempdir()) / "MemoryCalendar_dnd"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return paths, False
    rendered = []
    made_copy = False
    for path in paths:
        if not os.path.exists(path) or \
                os.path.splitext(path)[1].lower() in VIDEO_EXTS:
            rendered.append(path)
            continue
        try:
            img = render_image(store, path, 0, "fit",
                               ignore_crop=not crop,
                               use_adjustments=adjust)
            if img.isNull():
                rendered.append(path)
                continue
            tag = hashlib.sha1(
                (path + str(os.path.getmtime(path))).encode(
                    "utf-8", "replace")).hexdigest()[:10]
            dest = out_dir / (Path(path).stem + "_" + tag + ".jpg")
            if img.save(str(dest), "JPEG", 92):
                rendered.append(str(dest))
                made_copy = True
            else:
                rendered.append(path)
        except Exception as e:
            logger.debug(f"drag render failed for {path}: {e}")
            rendered.append(path)
    return rendered, made_copy


class GalleryView(QListView):
    """Icon-mode grid whose tile size lives in the delegate, not in items.

    v1.x rewrote a per-item size hint on every Ctrl+wheel step; on a
    10k-file gallery that froze the UI for seconds.  Here the size is one
    delegate attribute and the view re-runs its layout once.
    """

    filesMovedExternally = Signal(list)
    ratingRequested = Signal(int)
    tileSizeChanged = Signal(int)
    backRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model_ref = None
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        # Headers need a full row; uniform sizes would force them into a
        # square tile cell (the old "band floating in an empty tile" look).
        self.setUniformItemSizes(False)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.setSelectionRectVisible(False)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._delegate = MediaTileDelegate(self, GALLERY_TILE_DEFAULT)
        self.setItemDelegate(self._delegate)
        self.update_theme()

    # ---- theme ----------------------------------------------------------
    def update_theme(self):
        self.setStyleSheet(
            "QListView { background-color: transparent; border: none; }"
            " QListView::item { background: transparent; border: none; }")

    # ---- model ----------------------------------------------------------
    def attach_model(self, model):
        self._model_ref = model
        # The delegate needs the store only to talk to the render pipeline.
        self._delegate.set_store(getattr(model, "store", None))
        self.setModel(model)
        try:
            model.modelReset.connect(self.scrollToTop)
        except Exception:
            pass

    def gallery_model(self):
        return self._model_ref

    # ---- tile size ------------------------------------------------------
    def set_tile_size(self, px):
        px = max(GALLERY_TILE_MIN, min(GALLERY_TILE_MAX, int(px)))
        if px == self._delegate.tile_size():
            return
        self._delegate.set_tile_size(px)
        # One layout pass for the whole grid; no per-item size hints.
        self.scheduleDelayedItemsLayout()
        self.viewport().update()
        self.tileSizeChanged.emit(px)

    def tile_size(self):
        return self._delegate.tile_size()

    def refresh_tiles(self):
        """Repaint after the pipeline produced new thumbnails."""
        self.viewport().update()

    def wheelEvent(self, event):
        zoom_mod = Qt.KeyboardModifier.ControlModifier
        if platform.system() == "Darwin":
            zoom_mod = (Qt.KeyboardModifier.ControlModifier
                        | Qt.KeyboardModifier.MetaModifier)
        if event.modifiers() & zoom_mod:
            delta = event.angleDelta().y()
            if delta:
                step = 20 if self.tile_size() < 240 else 40
                self.set_tile_size(self.tile_size()
                                   + (step if delta > 0 else -step))
            event.accept()
            return
        super().wheelEvent(event)

    # ---- selection helpers ---------------------------------------------
    def selected_paths(self):
        model = self.model()
        if model is None:
            return []
        paths = []
        for index in self.selected_indexes():
            path = model.data(index, ROLE_G_PATH)
            if path:
                paths.append(path)
        return paths

    def current_path(self):
        index = self.currentIndex()
        if index is None or not index.isValid() or self.model() is None:
            return None
        return self.model().data(index, ROLE_G_PATH)

    def index_at_pos(self, pos):
        return self.indexAt(pos)

    def selected_indexes(self):
        """Selectable, path-bearing indexes only (headers excluded)."""
        model = self.model()
        if model is None or self.selectionModel() is None:
            return []
        return [i for i in self.selectionModel().selectedIndexes()
                if model.data(i, ROLE_G_PATH)]

    # ---- drag out -------------------------------------------------------
    def _drag_paths(self, paths):
        window = self.window()
        return prepare_drag_paths(getattr(window, "store", None), paths,
                                  getattr(window, "config", {}) or {})

    def startDrag(self, supportedActions):
        # Snapshot first: drag.exec() runs a nested event loop that may
        # rebuild the model (cut-watch, rescan) while the drag is alive.
        originals = [p for p in self.selected_paths() if os.path.exists(p)]
        if not originals:
            return
        paths, rendered = self._drag_paths(originals)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        drag = QDrag(self)
        drag.setMimeData(mime)
        pixmap = self._delegate.preview_pixmap(self.currentIndex(), 96)
        if pixmap is not None and not pixmap.isNull():
            drag.setPixmap(pixmap)
        allowed = Qt.DropAction.CopyAction
        if not rendered:
            allowed |= Qt.DropAction.MoveAction
        result = drag.exec(allowed)
        if result == Qt.DropAction.MoveAction:
            self.filesMovedExternally.emit(originals)

    # ---- keyboard -------------------------------------------------------
    def keyPressEvent(self, event):
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.NoModifier:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                # Leaving the gallery must not depend on a menu shortcut,
                # which the viewer also claims for closing a photo.
                self.backRequested.emit()
                event.accept()
                return
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_5:
                self.ratingRequested.emit(int(key) - int(Qt.Key.Key_0))
                event.accept()
                return
            if key == Qt.Key.Key_0:
                self.ratingRequested.emit(0)
                event.accept()
                return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        """Open on a double click, never on the first click of a pair.

        Emitting explicitly keeps the gesture working when a slow repaint
        would otherwise make Qt deliver two separate press/release pairs.
        """
        index = self.indexAt(event.position().toPoint()
                             if hasattr(event, "position") else event.pos())
        if index.isValid() and index.data(ROLE_G_PATH):
            self.doubleClicked.emit(index)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


# ============================================================
#                        FILTER BAR
# ============================================================
class FilterBar(QWidget):
    """Compact one-row search/filter strip above the gallery grid.

    It owns no library state: every interaction ends in one
    ``filtersChanged(MediaFilterState)`` signal, and the host decides whether
    to rebuild the model or just re-query.  Signals carry a plain object
    because MediaFilterState is intentionally not a QObject.
    """

    filtersChanged = Signal(object)

    SORT_OPTIONS = (
        ("date_desc", "sort_date_desc"),
        ("date_asc", "sort_date_asc"),
        ("name_asc", "sort_name_asc"),
        ("name_desc", "sort_name_desc"),
        ("rating_desc", "sort_rating_desc"),
        ("rating_asc", "sort_rating_asc"),
    )

    SEARCH_DEBOUNCE_MS = 250

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scope = MediaFilterState.SCOPE_ALL
        self._scope_value = None
        self._results = 0
        self._total = 0
        self._compact = None
        self._rating_compact = None
        self._filtered_parent = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self.edit_search = QLineEdit(self)
        self.edit_search.setMinimumWidth(110)
        self.edit_search.setMaximumWidth(340)
        self.edit_search.setClearButtonEnabled(True)
        self.edit_search.setFixedHeight(28)
        self.edit_search.textChanged.connect(self._on_search_changed)

        self.chk_photos = QCheckBox(self)
        self.chk_videos = QCheckBox(self)
        self.chk_errors = QCheckBox(self)
        for box in (self.chk_photos, self.chk_videos, self.chk_errors):
            box.setFixedHeight(28)
        self.chk_photos.toggled.connect(
            lambda on: self._on_kind_toggled(self.chk_videos, on))
        self.chk_videos.toggled.connect(
            lambda on: self._on_kind_toggled(self.chk_photos, on))
        self.chk_errors.toggled.connect(lambda _on: self._emit())

        self.combo_rating = QComboBox(self)
        self.combo_rating.setFixedHeight(28)
        self.combo_rating.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_rating.setMaximumWidth(140)
        self.combo_rating.currentIndexChanged.connect(lambda _i: self._emit())

        self.combo_sort = QComboBox(self)
        self.combo_sort.setFixedHeight(28)
        self.combo_sort.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_sort.setMaximumWidth(190)
        for key, _label_key in self.SORT_OPTIONS:
            self.combo_sort.addItem("", key)
        self.combo_sort.currentIndexChanged.connect(lambda _i: self._emit())

        self.combo_event = QComboBox(self)
        self.combo_event.setFixedHeight(28)
        self.combo_event.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_event.setMaximumWidth(190)
        self.combo_event.currentIndexChanged.connect(lambda _i: self._emit())
        self.combo_event.hide()

        self.combo_calendar = QComboBox(self)
        self.combo_calendar.setFixedHeight(28)
        self.combo_calendar.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.combo_calendar.setMaximumWidth(190)
        self.combo_calendar.currentIndexChanged.connect(lambda _i: self._emit())
        self.combo_calendar.hide()

        self.date_from = QDateEdit(self)
        self.date_to = QDateEdit(self)
        for edit, text in ((self.date_from, t("filter_date_from")),
                           (self.date_to, t("filter_date_to"))):
            edit.setFixedHeight(28)
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd")
            edit.setMinimumDate(QDate(1900, 1, 1))
            edit.setMaximumDate(QDate(2999, 12, 31))
            edit.setSpecialValueText(text)
            edit.setDate(QDate(1900, 1, 1))
            edit.setFixedWidth(108)
            edit.setToolTip(t("filter_date_tip"))
            edit.dateChanged.connect(lambda _d: self._emit())
            try:
                cal = edit.calendarWidget()
                cal.setGridVisible(False)
                weekend = QTextCharFormat()
                weekend.setForeground(QColor(COLOR_DANGER))

                def _paint_weekends(year=None, month=None, _cal=cal,
                                    _fmt=weekend):
                    try:
                        if year is None:
                            year = _cal.yearShown()
                            month = _cal.monthShown()
                        days = QDate(year, month, 1).daysInMonth()
                        for day in range(1, days + 1):
                            date = QDate(year, month, day)
                            if date.dayOfWeek() in (6, 7):
                                _cal.setDateTextFormat(date, _fmt)
                            else:
                                _cal.setDateTextFormat(date, QTextCharFormat())
                    except Exception:
                        pass

                cal.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend)
                cal.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend)
                cal.currentPageChanged.connect(_paint_weekends)
                _paint_weekends()
            except Exception:
                pass

        self.lbl_counter = QLabel(self)
        self.lbl_counter.setAlignment(Qt.AlignmentFlag.AlignRight
                                      | Qt.AlignmentFlag.AlignVCenter)
        self.lbl_counter.setMaximumWidth(220)
        self.lbl_counter.setStyleSheet(
            "color: %s; font-size: 12px;" % COLOR_MUTED)

        layout.addWidget(self.edit_search, 1)
        layout.addWidget(self.chk_photos, 0)
        layout.addWidget(self.chk_videos, 0)
        layout.addWidget(self.chk_errors, 0)
        layout.addWidget(self.combo_rating, 0)
        layout.addWidget(self.combo_sort, 0)
        layout.addWidget(self.date_from, 0)
        layout.addWidget(self.date_to, 0)
        layout.addWidget(self.combo_calendar, 0)
        layout.addWidget(self.combo_event, 0)
        layout.addWidget(self.lbl_counter, 0)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.SEARCH_DEBOUNCE_MS)
        self._timer.timeout.connect(self._emit)

        # Ctrl+F is a window-level affordance in the v1 layout; scoping the
        # shortcut to this widget keeps it from fighting the global hotkeys.
        self._shortcut_find = QShortcut(
            QKeySequence(QKeySequence.StandardKey.Find), self)
        self._shortcut_find.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_find.activated.connect(self.focus_search)

        self.retranslate()
        self._update_counter()
        self._apply_compact(1000)

    # ---- i18n -----------------------------------------------------------
    def retranslate(self):
        self.edit_search.setPlaceholderText(t("search_placeholder"))
        self.edit_search.setToolTip(t("search_clear_tip"))
        self.chk_photos.setToolTip(t("filter_photos_only_tip"))
        self.chk_videos.setToolTip(t("filter_videos_only_tip"))
        self.chk_errors.setToolTip(t("filter_has_errors_tip"))
        self._apply_kind_labels(bool(self._compact))
        self.combo_rating.setToolTip(t("filter_rating_tip"))
        self.combo_sort.setToolTip(t("filter_sort_tip"))
        self.combo_event.setToolTip(t("filter_event_tip"))
        self.lbl_counter.setToolTip(t("results_count_tip"))
        rating_index = self.combo_rating.currentIndex()
        self._fill_rating_combo(rating_index)
        sort_index = max(0, self.combo_sort.currentIndex())
        for i, (key, label_key) in enumerate(self.SORT_OPTIONS):
            self.combo_sort.setItemText(i, t(label_key))
        self.combo_sort.setCurrentIndex(sort_index)
        if self.combo_event.count():
            self.combo_event.blockSignals(True)
            self.combo_event.setItemText(0, t("filter_event_all"))
            self.combo_event.blockSignals(False)
        self._update_counter()

    def _apply_kind_labels(self, compact):
        """Drop the toggle captions when space is tight; tooltips stay.

        Three unlabelled check boxes are still usable because the tooltip
        and the accessible name carry the label, and this only happens in
        the narrow layout where the alternative is a clipped row.
        """
        labels = ((self.chk_photos, "filter_photos_only"),
                  (self.chk_videos, "filter_videos_only"),
                  (self.chk_errors, "filter_has_errors"))
        for box, key in labels:
            box.setText("" if compact else t(key))
            box.setAccessibleName(t(key))

    def _fill_rating_combo(self, keep_index=0):
        compact = bool(self._rating_compact)
        self.combo_rating.blockSignals(True)
        self.combo_rating.clear()
        self.combo_rating.addItem(t("filter_rating_any"), 0)
        for stars in range(1, 6):
            label = ("\u2605" * stars) if compact else \
                ("\u2605" * stars + " +")
            self.combo_rating.addItem(label, stars)
        self.combo_rating.setCurrentIndex(max(0, min(5, int(keep_index))))
        self.combo_rating.blockSignals(False)

    # ---- external wiring ------------------------------------------------
    def set_scope(self, scope, value=None):
        """Base scope the bar filters within (calendar / all / duplicates)."""
        self._scope = scope if scope in MediaFilterState.SCOPE_ORDER else \
            MediaFilterState.SCOPE_ALL
        self._scope_value = value

    def set_events(self, names):
        """Optional event restriction; hidden while the list is empty."""
        names = [str(n) for n in (names or [])]
        self.combo_event.blockSignals(True)
        self.combo_event.clear()
        self.combo_event.addItem(t("filter_event_all"), None)
        for name in names:
            self.combo_event.addItem(name, name)
        self.combo_event.setCurrentIndex(0)
        self.combo_event.blockSignals(False)
        self.combo_event.setVisible(bool(names) and not self._compact)

    def set_calendars(self, names, show=True):
        """Offer a calendar restriction; used by the All Media page."""
        names = [str(n) for n in (names or [])]
        blocked = self.combo_calendar.blockSignals(True)
        try:
            self.combo_calendar.clear()
            self.combo_calendar.addItem(t("filter_calendar_all"), None)
            for name in names:
                self.combo_calendar.addItem(name, name)
            self.combo_calendar.setCurrentIndex(0)
        finally:
            self.combo_calendar.blockSignals(blocked)
        self.combo_calendar.setVisible(bool(show and names) and not self._compact)

    def set_results(self, shown, total):
        """Counter text; the host calls this after every model reload."""
        self._results = max(0, int(shown))
        self._total = max(0, int(total))
        self._update_counter()

    def set_results_unknown(self):
        self._results = -1
        self._total = -1
        self._update_counter()

    def set_state(self, state):
        """Reflect a host-provided state without emitting filtersChanged."""
        if state is None:
            return
        blocked = self.blockSignals(True)
        try:
            self.edit_search.setText(state.text or "")
            kinds = set(state.kinds or ())
            self.chk_photos.setChecked(KIND_PHOTO in kinds)
            self.chk_videos.setChecked(KIND_VIDEO in kinds)
            self.chk_errors.setChecked(bool(state.errors))
            idx = self.combo_rating.findData(int(state.min_rating or 0))
            if idx >= 0:
                self.combo_rating.setCurrentIndex(idx)
            idx = self.combo_sort.findData(state.sort)
            if idx >= 0:
                self.combo_sort.setCurrentIndex(idx)
            if self.combo_calendar.count():
                idx = self.combo_calendar.findData(
                    state.scope_value
                    if state.scope == MediaFilterState.SCOPE_CALENDAR else None)
                if idx >= 0:
                    self.combo_calendar.setCurrentIndex(idx)
            self._set_date_edit(self.date_from, state.date_from)
            self._set_date_edit(self.date_to, state.date_to)
            self._scope = state.scope
            self._scope_value = state.scope_value
            self._update_counter()
        except Exception as e:
            logger.debug(f"FilterBar.set_state failed: {e}")
        finally:
            self.blockSignals(blocked)

    def state(self):
        kinds = set()
        if self.chk_photos.isChecked():
            kinds.add(KIND_PHOTO)
        if self.chk_videos.isChecked():
            kinds.add(KIND_VIDEO)
        if not kinds:
            kinds = set((KIND_PHOTO, KIND_VIDEO))
        errors = set()
        if self.chk_errors.isChecked():
            errors = set(GALLERY_ERROR_FLAGS)
        scope = self._scope
        scope_value = self._scope_value
        calendar = None
        if (self.combo_calendar.count() > 1
                and self.combo_calendar.isVisibleTo(self)):
            calendar = self.combo_calendar.currentData()
        event = None
        # isVisibleTo ignores the window's own visibility (headless tests
        # build the bar without showing it) but honours an explicit hide().
        if self.combo_event.count() > 1 and self.combo_event.isVisibleTo(self):
            event = self.combo_event.currentData()
        if event:
            scope, scope_value = MediaFilterState.SCOPE_EVENT, event
        elif calendar:
            scope, scope_value = MediaFilterState.SCOPE_CALENDAR, calendar
        return MediaFilterState(
            scope=scope, scope_value=scope_value,
            text=self.edit_search.text().strip(), kinds=kinds,
            date_from=self._date_value(self.date_from),
            date_to=self._date_value(self.date_to),
            min_rating=int(self.combo_rating.currentData() or 0),
            errors=errors, sort=self.combo_sort.currentData() or "date_desc")

    @staticmethod
    def _date_value(edit):
        if edit.date() == QDate(1900, 1, 1):
            return None
        return edit.date().toString(Qt.DateFormat.ISODate)

    @staticmethod
    def _set_date_edit(edit, value):
        edit.blockSignals(True)
        try:
            if not value:
                edit.setDate(QDate(1900, 1, 1))
            else:
                date = QDate.fromString(str(value)[:10],
                                        Qt.DateFormat.ISODate)
                edit.setDate(date if date.isValid() else QDate(1900, 1, 1))
        finally:
            edit.blockSignals(False)

    def reset(self):
        """Back to "everything, newest first" without emitting."""
        for widget in (self.edit_search, self.chk_photos, self.chk_videos,
                       self.chk_errors, self.combo_rating, self.combo_sort,
                       self.combo_event, self.combo_calendar,
                       self.date_from, self.date_to):
            widget.blockSignals(True)
        self.edit_search.clear()
        self.chk_photos.setChecked(False)
        self.chk_videos.setChecked(False)
        self.chk_errors.setChecked(False)
        self.combo_rating.setCurrentIndex(0)
        self.combo_sort.setCurrentIndex(0)
        self.combo_event.setCurrentIndex(0)
        self.combo_calendar.setCurrentIndex(0)
        self.date_from.setDate(QDate(1900, 1, 1))
        self.date_to.setDate(QDate(1900, 1, 1))
        for widget in (self.edit_search, self.chk_photos, self.chk_videos,
                       self.chk_errors, self.combo_rating, self.combo_sort,
                       self.combo_event, self.combo_calendar,
                       self.date_from, self.date_to):
            widget.blockSignals(False)
        self._timer.stop()
        self._update_counter()

    def focus_search(self):
        self.edit_search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.edit_search.selectAll()

    # ---- internals ------------------------------------------------------
    def _on_search_changed(self, _text):
        self._timer.start()

    def _on_kind_toggled(self, other, checked):
        # Photos/Videos are mutually exclusive: the pair describes "kind",
        # and an unchecked pair already means "both".
        if checked and other.isChecked():
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
        self._emit()

    def _emit(self):
        self._timer.stop()
        self.filtersChanged.emit(self.state())

    def _update_counter(self):
        if self._results < 0:
            self.lbl_counter.setText(t("results_count", n="?", total="?"))
            return
        self.lbl_counter.setText(
            t("results_count", n=self._results, total=self._total))

    def _apply_compact(self, width):
        compact = width < 860
        if compact != self._compact:
            self._compact = compact
            self._apply_kind_labels(compact)
            self.combo_event.setVisible(self.combo_event.count() > 1
                                        and not compact)
        rating_compact = width < 820
        if rating_compact != self._rating_compact:
            self._rating_compact = rating_compact
            self._fill_rating_combo(self.combo_rating.currentIndex())
        # Date range needs two fields; on a narrow window the search and kind
        # filters matter more, so the pair steps aside below 1080 px.
        date_visible = width >= 1080
        self.date_from.setVisible(date_visible)
        self.date_to.setVisible(date_visible)
        # The counter is the first thing to go: the status bar repeats it and
        # the sort/rating combos are what the user actually clicks.
        self.lbl_counter.setVisible(width >= 720)

    def _available_width(self):
        """Width the bar may occupy, even when the layout forced it wider.

        A parent layout will not shrink a child below its minimum, so reading
        only ``self.width()`` deadlocks the compact mode: the row stays at its
        wide minimum forever.  The parent's own width breaks that loop.
        """
        parent = self.parentWidget()
        if parent is None:
            return self.width()
        layout = parent.layout()
        if layout is None:
            return parent.width()
        margins = layout.contentsMargins()
        # Deliberately the parent's width, not min(self.width(), ...): the
        # point is to notice that the row is being clipped before the layout
        # ever grants the bar that width.
        return max(0, parent.width() - margins.left() - margins.right())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_compact(self._available_width())

    def showEvent(self, event):
        super().showEvent(event)
        # A parent shoving the row narrower than its minimum does not resize
        # the bar (it clips it), so the parent's own resize must be watched.
        parent = self.parentWidget()
        if parent is not None and self._filtered_parent is not parent:
            if self._filtered_parent is not None:
                try:
                    self._filtered_parent.removeEventFilter(self)
                except Exception:
                    pass
            parent.installEventFilter(self)
            self._filtered_parent = parent
        self._apply_compact(self._available_width())

    def eventFilter(self, watched, event):
        if watched is self._filtered_parent and \
                event.type() == QEvent.Type.Resize:
            self._apply_compact(self._available_width())
        return super().eventFilter(watched, event)

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(max(hint.width(), 360), 40)


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
