"""Map page: offline world outline, photo clusters and the city table.

Loading is asynchronous and cached by the store revision. The previous
implementation queried every file row (up to 500k) on the GUI thread twice per
open, which is why the Map tab visibly froze.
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
from .onboarding import *  # noqa: F401,F403
from .features.map_overlay import MapPreviewController


class MapLoadSignals(QObject):
    done = Signal(object, object, int, int)   # points, cities, revision, rows
    failed = Signal(str)


class MapLoadTask(QRunnable):
    """Build map points off the GUI thread."""

    def __init__(self, store, revision):
        super().__init__()
        self.store = store
        self.revision = int(revision or 0)
        self.signals = MapLoadSignals()

    def run(self):
        try:
            rows = self.store.gps_points() if self.store else []
            points, cities = build_map_points(rows)
            self.signals.done.emit(points, cities, self.revision, len(rows))
        except Exception as e:
            logger.exception("map load failed")
            self.signals.failed.emit(str(e))


class MapPage(QWidget):
    """Offline world map of geotagged photos, plus the city table."""

    photo_activated = Signal(str)
    photos_activated = Signal(list, str)
    back_requested = Signal()

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self._points = []
        self._cities = []
        self._loading = False
        self._revision = -1
        self._task = None
        self._thumbs = {}
        self._thumb_pending = set()
        self._suppress_double_click = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

        head = QHBoxLayout()
        self.lbl_title = QLabel(t("map_page_title"))
        self.lbl_title.setStyleSheet(
            f"font-size: 22px; font-weight: 600; color: {COLOR_TEXT};")
        self.btn_refresh = QPushButton(t("map_refresh"))
        self.btn_refresh.clicked.connect(self.reload_points)
        self.btn_back = QPushButton(t("btn_back"))
        self.btn_back.clicked.connect(self.back_requested.emit)
        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 12px;")
        head.addWidget(self.btn_back)
        head.addWidget(self.lbl_title)
        head.addSpacing(12)
        head.addWidget(self.lbl_status, 1)
        try:
            self.spin_collage = QSpinBox()
            self.spin_collage.setRange(1, 12)
            self.spin_collage.setToolTip(t("settings_map_collage_tip"))
            win = self.window()
            self.spin_collage.setValue(int(
                (getattr(win, "config", {}) or {}).get(
                    "map_collage_count", 4) or 4))
            self.spin_collage.valueChanged.connect(self._on_collage_changed)
            head.addWidget(QLabel(t("settings_map_collage")))
            head.addWidget(self.spin_collage)
            self.spin_zoom = QSpinBox()
            self.spin_zoom.setRange(128, 4096)
            self.spin_zoom.setSingleStep(128)
            self.spin_zoom.setValue(int(
                (getattr(win, "config", {}) or {}).get("map_max_zoom", 512) or 512))
            self.spin_zoom.setToolTip(t("settings_map_max_zoom_tip"))
            self.spin_zoom.valueChanged.connect(self._on_max_zoom_changed)
            head.addWidget(QLabel(t("settings_map_max_zoom")))
            head.addWidget(self.spin_zoom)
        except Exception:
            self.spin_collage = None
            self.spin_zoom = None
        head.addWidget(self.btn_refresh)
        layout.addLayout(head)

        self.map = WorldMapWidget(self)
        try:
            self.map.set_max_zoom(
                (getattr(self.window(), "config", {}) or {}).get(
                    "map_max_zoom", 512))
        except Exception:
            pass
        self.map.set_thumbnail_provider(self._map_thumbnail)
        self.cities = CityTableWidget(self)
        self.cities.hide()
        layout.addWidget(self.map, 1)

        self.map.pointActivated.connect(self._on_point)
        self.map.clusterActivated.connect(self._on_cluster)
        self.map.photosActivated.connect(self._on_map_double)
        self.cities.cityActivated.connect(self._on_city)
        self.preview = MapPreviewController(self.map, self)
        self.preview.viewerRequested.connect(self.photos_activated.emit)
        try:
            from .ui.icons import icon as _icon
            self.btn_back.setIcon(_icon("back", COLOR_MUTED, 16))
            self.btn_refresh.setIcon(_icon("refresh", COLOR_MUTED, 16))
        except Exception:
            pass

    # ---- loading ----------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self.activate()

    def activate(self):
        """Load once per library revision; a cache hit is instant."""
        if self._loading:
            return
        try:
            revision = self.store.revision() if self.store else 0
        except Exception:
            revision = 0
        if self._points and revision == self._revision:
            return
        self.reload_points()

    def reload_points(self):
        if self._loading or self.store is None:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)
        self.lbl_status.setText(t("map_loading"))
        revision = self.store.revision()
        task = MapLoadTask(self.store, revision)
        task.signals.done.connect(self._on_loaded)
        task.signals.failed.connect(self._on_failed)
        self._task = task
        get_render_pool().start(task)

    def _on_loaded(self, points, cities, revision, rows):
        self._loading = False
        self.btn_refresh.setEnabled(True)
        if int(revision or 0) != self._revision:
            # Edits may change the marker thumbnails, so do not keep them
            # across a library revision.
            self._thumbs.clear()
            self._thumb_pending.clear()
        self._points = list(points or [])
        self._cities = list(cities or [])
        self._revision = int(revision or 0)
        self.map.set_points(self._points)
        self.cities.set_rows(self._cities)
        if self._points:
            self.lbl_status.setText(
                t("map_status", n=len(self._points), cities=len(self._cities)))
        else:
            self.lbl_status.setText(t("map_no_points"))

    def _on_failed(self, message):
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.lbl_status.setText(str(message))

    # ---- map thumbnails -------------------------------------------------
    def _map_thumbnail(self, path):
        """Cached thumbnail for a single marker; never decodes in paint."""
        pm = self._thumbs.get(path)
        if pm is not None:
            return pm
        if path not in self._thumb_pending and self.store is not None:
            self._thumb_pending.add(path)
            try:
                request_thumbnail(self.store, path, 96, "fill", self,
                                  self._on_map_thumbnail)
            except Exception as e:
                self._thumb_pending.discard(path)
                logger.debug(f"map thumbnail request failed: {e}")
        return None

    def _on_map_thumbnail(self, path, image, _key=None):
        self._thumb_pending.discard(path)
        try:
            if image is None or image.isNull():
                return
            pm = QPixmap.fromImage(image)
            if pm.isNull():
                return
            self._thumbs[path] = pm
            if len(self._thumbs) > 512:
                # Keep the cache bounded independently of the library size.
                self._thumbs.pop(next(iter(self._thumbs)), None)
            self.map.update()
        except Exception:
            pass

    # ---- interaction ------------------------------------------------
    def _anchor(self):
        try:
            return self.map.mapFromGlobal(self.map.cursor().pos())
        except Exception:
            return self.map.rect().center()

    def _collage_limit(self):
        try:
            config = getattr(self.window(), "config", {}) or {}
            return max(1, min(12, int(config.get("map_collage_count", 4))))
        except (TypeError, ValueError):
            return 4

    def _on_collage_changed(self, value):
        win = self.window()
        try:
            win.config["map_collage_count"] = max(1, min(12, int(value)))
            win._save_config_timer.start()
        except Exception:
            pass

    def _on_max_zoom_changed(self, value):
        win = self.window()
        try:
            value = max(128, min(4096, int(value)))
            win.config["map_max_zoom"] = value
            win._save_config_timer.start()
            self.map.set_max_zoom(value)
        except Exception:
            pass

    def _on_map_double(self, paths, first=""):
        # Rapid clicks on a cluster can be interpreted by Qt as a double
        # click. When the preview card is already open, keep it open instead
        # of jumping straight into the viewer.
        if getattr(self.preview, "is_open", False):
            return
        self.photos_activated.emit(paths, first)

    def _on_point(self, path):
        if not path:
            return
        self.preview.show([path], self._anchor(), self.store,
                          max_cells=self._collage_limit())

    def _on_cluster(self, lat, lon, count, paths=None):
        """Open the cluster as a paged collage (never jump into the viewer).

        Large groups are paged inside the card, so a single click always
        produces the same, predictable result.
        """
        paths = [p for p in (paths or ()) if p]
        if not paths:
            self.map.center_on(lat, lon, min(self.map.zoom() * 1.6,
                                             self.map.MAX_ZOOM))
            return
        self.preview.show(paths, self._anchor(), self.store,
                          max_cells=self._collage_limit())

    def show_preview(self, paths, anchor=None, title=""):
        """Public entry for callers that already resolved the anchor."""
        paths = [p for p in (paths or ()) if p]
        if paths:
            self.preview.show(paths, anchor or self._anchor(),
                              self.store, title,
                              max_cells=self._collage_limit())

    def _on_city(self, lat, lon):
        self.map.center_on(lat, lon, 8.0)

    def viewport_state(self):
        """Remembered so Esc from the viewer returns to the same view."""
        return {"zoom": self.map.zoom(),
                "center": self.map.center_latlon()}

    def restore_viewport(self, state):
        if not state:
            return
        try:
            lat, lon = state.get("center", (25.0, 10.0))
            self.map.center_on(lat, lon, state.get("zoom", 1.0))
        except Exception:
            pass

    def retranslate(self):
        self.lbl_title.setText(t("map_page_title"))
        self.btn_refresh.setText(t("map_refresh"))
        self.btn_back.setText(t("btn_back"))

    def update_theme(self):
        self.lbl_title.setStyleSheet(
            f"font-size: 22px; font-weight: 600; color: {COLOR_TEXT};")
        try:
            self.map.set_theme()
            self.cities.set_theme()
        except Exception as e:
            logger.debug(f"map theme update failed: {e}")


def build_map_points(rows):
    """Collapse GPS rows into map points and city aggregates.

    The nearest city is resolved once per rounded coordinate instead of once
    per photo: a ten-year library has far fewer places than files.
    """
    by_pos = {}
    by_city = {}
    for r in rows or ():
        lat = r.get("gps_lat")
        lon = r.get("gps_lon")
        if lat is None or lon is None:
            continue
        try:
            lat = float(lat)
            lon = float(lon)
        except (TypeError, ValueError):
            continue
        key = (round(lat, 3), round(lon, 3))
        slot = by_pos.get(key)
        city = None
        if slot is None:
            city = nearest_city(lat, lon)
            slot = {"lat": lat, "lon": lon, "count": 0, "paths": [],
                    "path": "", "city": city["name"] if city else "",
                    "_ck": cs_key(city) if city else None}
            by_pos[key] = slot
            if city:
                cs = by_city.get(cs_key(city))
                if cs is None:
                    cs = {"city": city["name"], "country": city["country"],
                          "count": 0, "first": "", "last": "",
                          "lat": city["lat"], "lon": city["lon"]}
                    by_city[cs_key(city)] = cs
        path = r.get("path")
        if path:
            slot["paths"].append(path)
            if not slot["path"]:
                slot["path"] = path
        slot["count"] += 1
        cs = by_city.get(slot.get("_ck")) if slot.get("_ck") else None
        if cs is not None:
            cs["count"] += 1
            d = str(r.get("capture_date") or "")[:10]
            if d:
                if not cs["first"] or d < cs["first"]:
                    cs["first"] = d
                if not cs["last"] or d > cs["last"]:
                    cs["last"] = d
    cities = sorted(by_city.values(), key=lambda c: -c["count"])
    return list(by_pos.values()), cities


def cs_key(city):
    return (city["name"], city["country"])


_CITY_GRID_CACHE = {}


def _city_grid():
    """One-degree buckets of the embedded city list (built once)."""
    if _CITY_GRID_CACHE:
        return _CITY_GRID_CACHE
    try:
        for c in decode_cities():
            key = (int(math.floor(c["lat"])), int(math.floor(c["lon"])))
            _CITY_GRID_CACHE.setdefault(key, []).append(c)
    except Exception as e:
        logger.warning(f"city grid build failed: {e}")
    return _CITY_GRID_CACHE


def nearest_city(lat, lon, max_km=60.0):
    """Closest embedded city within max_km."""
    grid = _city_grid()
    step = 1.0
    best = None
    best_d = max_km
    ci = int(math.floor(lat / step))
    cj = int(math.floor(lon / step))
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for c in grid.get((ci + di, cj + dj), ()):
                d = _geo_distance_km(lat, lon, c["lat"], c["lon"])
                if d < best_d:
                    best_d = d
                    best = c
    return best


def _geo_distance_km(lat1, lon1, lat2, lon2):
    """Equirectangular approximation, good enough for a 60 km city radius."""
    try:
        dlat = math.radians(lat2 - lat1)
        dlon = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
        return 6371.0 * math.sqrt(dlat * dlat + dlon * dlon)
    except Exception:
        return 1e9


__all__ = [n for n in globals() if not n.startswith("__")]
