"""EXIF GPS, offline world outline, map widgets.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403
from .storage import *  # noqa: F401,F403
from .render import *  # noqa: F401,F403
from .gallery_model import *  # noqa: F401,F403
from .showcase import *  # noqa: F401,F403
import unicodedata





# ============================================================
# [V2-PART:geomap] spliced from _v2_scratch/parts/geomap.py
# ============================================================

_GPS_IFD_TAG = 0x8825
_GPS_LAT_REF = 1
_GPS_LAT = 2
_GPS_LON_REF = 3
_GPS_LON = 4
_GPS_ALT_REF = 5
_GPS_ALT = 6

# Mercator clamps: beyond +-85 deg the projection runs to infinity, and no
# photo is taken on the pole itself, so clamping is visually harmless.
_MERC_MAX_LAT = 85.0
_MERC_Y_MAX = math.log(
    math.tan(math.pi / 4.0 + math.radians(_MERC_MAX_LAT) / 2.0))
_RAD2DEG = 180.0 / math.pi

# Module-level memo for the decoded payloads; decoding is pure CPU and
# repeated once per process is enough.
_GEO_MEMO = {}


def _ratio_float(value):
    """Best-effort numeric coercion of one EXIF value (IFDRational, str...).

    Cameras and Pillow versions disagree on how a rational arrives (tuple of
    (num, den), IFDRational, "1/100" text), so every shape is accepted and
    None means "cannot read".
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, bytes):
        try:
            value = value.decode("ascii", "ignore")
        except Exception:
            return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        if "/" in s:
            try:
                num, den = s.split("/", 1)
                den = float(den)
                return float(num) / den if den else None
            except Exception:
                return None
        try:
            return float(s)
        except Exception:
            return None
    if isinstance(value, (tuple, list)):
        if len(value) == 2:
            try:
                num = _ratio_float(value[0])
                den = _ratio_float(value[1])
            except Exception:
                return None
            if num is None or not den:
                return None
            return num / den
        if len(value) == 1:
            return _ratio_float(value[0])
        return None
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        try:
            den = float(value.denominator)
            return float(value.numerator) / den if den else None
        except Exception:
            return None
    try:
        return float(value)
    except Exception:
        return None


def _dms_to_degrees(value):
    """GPSLatitude/GPSLongitude value -> unsigned decimal degrees.

    Accepts (deg, min, sec) of rationals, a single rational, "52/1 31/1
    1204/100" text, plain "52.52" text, and a single float (already
    decimal degrees).
    """
    if value is None:
        return None
    nums = None
    if isinstance(value, bytes):
        try:
            value = value.decode("ascii", "ignore")
        except Exception:
            return None
    if isinstance(value, str):
        text = value.strip().replace(",", " ")
        if not text:
            return None
        if "/" in text:
            parts = [p for p in text.split() if p]
            nums = [_ratio_float(p) for p in parts]
        else:
            found = re.findall(r"[-+]?\d+(?:\.\d+)?", text)
            nums = [float(x) for x in found]
    elif isinstance(value, (tuple, list)):
        # A bare (num, den) pair is one rational, not degrees+minutes.
        if len(value) == 2 and _ratio_float(value) is not None:
            only = _ratio_float(value)
            return abs(only) if only is not None else None
        nums = [_ratio_float(v) for v in value]
    else:
        only = _ratio_float(value)
        return abs(only) if only is not None else None
    if not nums:
        return None
    nums = [n for n in nums if n is not None][:3]
    if not nums:
        return None
    deg = abs(nums[0])
    if len(nums) > 1:
        deg += abs(nums[1]) / 60.0
    if len(nums) > 2:
        deg += abs(nums[2]) / 3600.0
    return deg


def _flag_int(value):
    """Small numeric EXIF flag (GPSAltitudeRef) -> int, bytes-safe.

    Pillow hands back a single raw byte (b"\\x00"/b"\\x01") for BYTE tags on
    some files and an int on others, so both shapes must survive.
    """
    if isinstance(value, bytes):
        if not value:
            return 0
        if len(value) == 1:
            return value[0]
        try:
            return int(float(value.decode("ascii", "ignore").strip(" \x00")))
        except Exception:
            return 0
    if isinstance(value, (tuple, list)):
        return _flag_int(value[0]) if value else 0
    try:
        return int(_ratio_float(value) or 0)
    except Exception:
        return 0


def _gps_ref(value):
    """1/3 tag -> "N"/"S"/"E"/"W" (uppercased first letter, "" if absent)."""
    if isinstance(value, (tuple, list)):
        value = value[0] if value else ""
    if isinstance(value, bytes):
        try:
            value = value.decode("ascii", "ignore")
        except Exception:
            value = ""
    return str(value or "").strip().upper()[:1]


def _gps_from_ifd(ifd):
    """Decode a raw GPS IFD dict -> (lat, lon, alt_or_None) or None.

    Split out from read_exif_gps so the parsing rules are unit-testable
    without a real camera file (Pillow cannot always *write* a GPS IFD).
    """
    if not ifd:
        return None
    try:
        lat = _dms_to_degrees(ifd.get(_GPS_LAT))
        lon = _dms_to_degrees(ifd.get(_GPS_LON))
    except Exception:
        return None
    if lat is None or lon is None:
        return None
    if _gps_ref(ifd.get(_GPS_LAT_REF)) == "S":
        lat = -abs(lat)
    if _gps_ref(ifd.get(_GPS_LON_REF)) in ("W", "S"):
        lon = -abs(lon)
    # Many cameras store 0,0 when there is no fix; that is the Atlantic.
    if abs(lat) < 1e-7 and abs(lon) < 1e-7:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    alt = None
    try:
        alt = _ratio_float(ifd.get(_GPS_ALT))
        if alt is not None:
            if _flag_int(ifd.get(_GPS_ALT_REF)) == 1:
                alt = -abs(alt)
    except Exception:
        alt = None
    return (lat, lon, alt)


def read_exif_gps(path):
    """(lat, lon, alt_or_None) from a file's EXIF GPS IFD, or None."""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if not exif:
                return None
            try:
                ifd = exif.get_ifd(_GPS_IFD_TAG)
            except Exception:
                ifd = None
    except Exception as e:
        logger.debug(f"read_exif_gps failed for {path}: {e}")
        return None
    return _gps_from_ifd(ifd)


def is_video_path(path):
    try:
        return str(path).lower().endswith(VIDEO_EXTS)
    except Exception:
        return False


def batch_read_gps(store, paths, on_progress=None, should_cancel=None):
    """Fill store GPS columns for every path; returns how many were found.

    One unreadable file must never abort the scan, so every failure is
    swallowed into the existing err_meta flag.
    """
    items = list(paths or [])
    total = len(items)
    done = 0
    found = 0
    for path in items:
        if should_cancel is not None:
            try:
                if should_cancel():
                    break
            except Exception:
                pass
        try:
            if not os.path.exists(path):
                try:
                    store.set_error_flag(path, "err_meta")
                except Exception:
                    pass
            elif is_video_path(path):
                pass  # videos carry no EXIF GPS block we can read
            else:
                info = read_exif_gps(path)
                if info is not None:
                    lat, lon, alt = info
                    store.set_gps(path, lat, lon, alt)
                    found += 1
        except Exception as e:
            logger.warning(f"batch_read_gps failed for {path}: {e}")
            try:
                store.set_error_flag(path, "err_meta")
            except Exception:
                pass
        done += 1
        if on_progress is not None:
            try:
                on_progress(done, total)
            except Exception:
                pass
    return found


def _varint(buf, pos):
    """LEB128 unsigned varint read from buf at pos -> (value, next_pos)."""
    value = 0
    shift = 0
    end = len(buf)
    while pos < end:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise ValueError("truncated varint")


def _zigzag(n):
    """Undo zigzag encoding: small negative deltas stay small."""
    return (n >> 1) ^ -(n & 1)


def decode_land_rings():
    """[[(lon, lat), ...], ...] in degrees, decoded once and memoized."""
    cached = _GEO_MEMO.get("land_rings")
    if cached is not None:
        return cached
    rings = []
    try:
        raw = zlib.decompress(
            base64.b85decode("".join(WORLD_LAND_B85)))
        pos = 0
        ring_count, pos = _varint(raw, pos)
        for _ in range(ring_count):
            point_count, pos = _varint(raw, pos)
            lon = 0  # centidegrees, accumulated per ring from (0, 0)
            lat = 0
            ring = []
            for _p in range(point_count):
                dlon, pos = _varint(raw, pos)
                dlat, pos = _varint(raw, pos)
                lon += _zigzag(dlon)
                lat += _zigzag(dlat)
                ring.append((lon / 100.0, lat / 100.0))
            if len(ring) >= 3:
                rings.append(ring)
    except Exception as e:
        logger.warning(f"decode_land_rings failed: {e}")
        rings = []
    _GEO_MEMO["land_rings"] = rings
    return rings


def _norm_xy(lat, lon):
    """lat/lon -> normalized world coords in [0, 1] (y grows southwards)."""
    try:
        lat = float(lat)
        lon = float(lon)
    except Exception:
        return (0.5, 0.5)
    if lat != lat or lon != lon:  # NaN
        return (0.5, 0.5)
    lat = max(-_MERC_MAX_LAT, min(_MERC_MAX_LAT, lat))
    nx = (lon + 180.0) / 360.0
    merc = math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))
    ny = (_MERC_Y_MAX - merc) / (2.0 * _MERC_Y_MAX)
    return (nx, ny)


def _inv_norm_y(ny):
    merc = _MERC_Y_MAX - float(ny) * 2.0 * _MERC_Y_MAX
    try:
        return _RAD2DEG * math.atan(math.sinh(merc))
    except Exception:
        return 0.0


def _ascii_city(name):
    """Fold accents to the English spelling used in the city layer."""
    try:
        return unicodedata.normalize("NFKD", name).encode(
            "ascii", "ignore").decode("ascii")
    except Exception:
        return name


def decode_cities():
    """[{name, country, lat, lon, pop, nx, ny}, ...] sorted by population."""
    cached = _GEO_MEMO.get("cities")
    if cached is not None:
        return cached
    cities = []
    try:
        raw = zlib.decompress(
            base64.b85decode("".join(WORLD_CITIES_B85)))
        data = json.loads(raw.decode("utf-8"))
        for item in data:
            try:
                lat = float(item[2])
                lon = float(item[3])
            except Exception:
                continue
            try:
                pop = int(item[4] or 0)
            except Exception:
                pop = 0
            nx, ny = _norm_xy(lat, lon)
            cities.append({
                "name": _ascii_city(str(item[0] or "")),
                "country": str(item[1] or ""),
                "lat": lat,
                "lon": lon,
                "pop": pop,
                "nx": nx,
                "ny": ny,
            })
    except Exception as e:
        logger.warning(f"decode_cities failed: {e}")
        cities = []
    cities.sort(key=lambda c: -c["pop"])
    _GEO_MEMO["cities"] = cities
    return cities


def _lerp_color(a, b, frac):
    """Blend two QColors channel-wise (alpha taken from a)."""
    try:
        frac = max(0.0, min(1.0, float(frac)))
        return QColor(
            int(a.red() + (b.red() - a.red()) * frac),
            int(a.green() + (b.green() - a.green()) * frac),
            int(a.blue() + (b.blue() - a.blue()) * frac),
            a.alpha())
    except Exception:
        return a


# ============================================================
#                   WORLD MAP (offline, no tiles)
# ============================================================

_LAND_UNITS = 1000.0  # the cached land path lives in these "world units"


class WorldMapWidget(QWidget):
    """Interactive offline world map with clustered photo markers.

    Everything is painted by hand: a cached QPainterPath of the Natural
    Earth land rings plus bubble markers. No network, no tiles, no per-point
    widgets, so 20k points stay smooth.
    """

    pointActivated = Signal(str)          # single photo marker clicked
    clusterActivated = Signal(float, float, int, list)  # lat, lon, count, paths
    photosActivated = Signal(list, str)   # paths, first path (double click)
    viewChanged = Signal(float)           # new zoom factor

    MIN_ZOOM = 1.0
    MAX_ZOOM = 256.0
    CLUSTER_CELL = 34                     # px, greedy grid cell size
    CITY_LABEL_MAX = 120                  # labels painted per frame

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(280, 200)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self._points = []
        self._clusters = []
        self._zoom = 1.0
        self._cnx, self._cny = _norm_xy(25.0, 10.0)
        self._land_paths = None
        self._show_cities = False
        self._max_count = 1
        self._hover = -1
        self._press = None            # (QPointF, cnx, cny) while dragging
        self._press_moved = False
        self._right_drag = False
        self._panning = False
        self._text_w = {}             # city label widths, cached per theme
        self._thumb_provider = None

    def set_thumbnail_provider(self, provider):
        """Set a callable path -> QPixmap (must be non-blocking)."""
        self._thumb_provider = provider
        self.update()

    # ---------------- data / view API ----------------

    def set_points(self, points):
        """Feed marker dicts: lat, lon, count, path, city."""
        prepared = []
        for item in points or []:
            try:
                lat = float(item.get("lat"))
                lon = float(item.get("lon"))
            except Exception:
                continue
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                continue
            try:
                count = int(item.get("count") or 1)
            except Exception:
                count = 1
            if count < 1:
                count = 1
            nx, ny = _norm_xy(lat, lon)
            paths = []
            raw_paths = item.get("paths") or ()
            if isinstance(raw_paths, (list, tuple)):
                paths = [str(p) for p in raw_paths if p]
            elif item.get("path"):
                paths = [str(item.get("path"))]
            prepared.append({
                "lat": lat, "lon": lon, "nx": nx, "ny": ny, "count": count,
                "path": (paths[0] if paths else ""),
                "paths": paths,
                "city": str(item.get("city") or ""),
            })
        self._points = prepared
        self._max_count = max([p["count"] for p in prepared] or [1])
        self._hover = -1
        self._rebuild_clusters()
        self.update()

    def set_city_labels(self, enabled):
        self._show_cities = bool(enabled)
        self.update()

    def set_theme(self):
        """Theme refresh hook: colours are resolved at paint time."""
        self._text_w = {}
        self.update()

    def zoom(self):
        return self._zoom

    def center_latlon(self):
        return (_inv_norm_y(self._cny), self._cnx * 360.0 - 180.0)

    def reset_view(self):
        self._zoom = self.MIN_ZOOM
        self._max_zoom = self.MAX_ZOOM
        self._cnx, self._cny = _norm_xy(25.0, 10.0)
        self._after_view_change()
        self.viewChanged.emit(self._zoom)

    def set_max_zoom(self, value):
        try:
            self._max_zoom = max(64.0, min(4096.0, float(value)))
        except (TypeError, ValueError):
            return
        if self._zoom > self._max_zoom:
            self._zoom = self._max_zoom
            self._after_view_change()

    def center_on(self, lat, lon, zoom=None):
        """Move the view onto a coordinate (used by the city list)."""
        self._cnx, self._cny = _norm_xy(lat, lon)
        if zoom is not None:
            try:
                self._zoom = max(self.MIN_ZOOM,
                                 min(self._max_zoom, float(zoom)))
            except Exception:
                pass
        self._after_view_change()
        self.viewChanged.emit(self._zoom)

    # ---------------- projection ----------------

    def _scale(self):
        # Uniform scale keeps shapes intact; the world always fits at zoom 1.
        return max(1.0, float(min(self.width(), self.height()))) * self._zoom

    def project(self, lat, lon):
        nx, ny = _norm_xy(lat, lon)
        s = self._scale()
        return QPointF(self.width() * 0.5 + (nx - self._cnx) * s,
                       self.height() * 0.5 + (ny - self._cny) * s)

    def unproject(self, x, y):
        s = self._scale()
        nx = self._cnx + (float(x) - self.width() * 0.5) / s
        ny = self._cny + (float(y) - self.height() * 0.5) / s
        return (_inv_norm_y(ny), nx * 360.0 - 180.0)

    def _clamp_center(self):
        s = self._scale()
        w = max(1, self.width())
        h = max(1, self.height())
        half_x = w / (2.0 * s)
        half_y = h / (2.0 * s)
        if half_x * 2.0 >= 1.0:
            self._cnx = 0.5
        else:
            self._cnx = min(max(self._cnx, half_x), 1.0 - half_x)
        if half_y * 2.0 >= 1.0:
            self._cny = 0.5
        else:
            self._cny = min(max(self._cny, half_y), 1.0 - half_y)

    def _after_view_change(self, emit_signal=False):
        self._clamp_center()
        self._rebuild_clusters()
        self._hover = -1
        self.update()
        if emit_signal:
            self.viewChanged.emit(self._zoom)

    # ---------------- clustering ----------------

    def _rebuild_clusters(self):
        """Greedy pixel-grid clustering; runs once per view change only."""
        clusters = []
        points = self._points
        if not points:
            self._clusters = clusters
            return
        w = max(1, self.width())
        h = max(1, self.height())
        s = self._scale()
        cx = self._cnx
        cy = self._cny
        cell = float(self.CLUSTER_CELL)
        ox = w * 0.5 - cx * s
        oy = h * 0.5 - cy * s
        buckets = {}
        for p in points:
            px = ox + p["nx"] * s
            if px < -cell or px > w + cell:
                continue
            py = oy + p["ny"] * s
            if py < -cell or py > h + cell:
                continue
            key = (int(px // cell), int(py // cell))
            bucket = buckets.get(key)
            if bucket is None:
                buckets[key] = [px, py, 1, p["path"], p["city"],
                                p["lat"], p["lon"], p["count"],
                                list(p.get("paths") or ())]
            else:
                n = bucket[2] + 1
                bucket[0] = bucket[0] + (px - bucket[0]) / n
                bucket[1] = bucket[1] + (py - bucket[1]) / n
                bucket[2] = n
                bucket[5] += p["lat"]
                bucket[6] += p["lon"]
                if not bucket[4] and p["city"]:
                    bucket[4] = p["city"]
                bucket[7] += p["count"]
                bucket[8].extend(p.get("paths") or ())
        for bucket in buckets.values():
            n = bucket[2]
            clusters.append({
                "x": bucket[0],
                "y": bucket[1],
                "n": n,
                "path": bucket[3],
                "city": bucket[4],
                "lat": bucket[5] / n,
                "lon": bucket[6] / n,
                "count": bucket[7],
                "paths": bucket[8],
            })
        # Big bubbles first so small ones stay clickable on top.
        clusters.sort(key=lambda c: -c["count"])
        self._clusters = clusters

    def _cluster_radius(self, count):
        return min(16.0, 4.5 + 2.0 * math.sqrt(max(1, count)))

    def _cluster_color(self, count, pal):
        if self._max_count <= 1 or count <= 1:
            base = QColor(pal["marker"])
        else:
            frac = math.log1p(count) / math.log1p(self._max_count)
            base = _lerp_color(pal["marker"], pal["marker_hot"], frac)
        base.setAlpha(215)
        return base

    def _hit_test(self, x, y):
        best = -1
        best_d = 1e9
        for idx, c in enumerate(self._clusters):
            dx = c["x"] - x
            dy = c["y"] - y
            d = dx * dx + dy * dy
            reach = max(20.0, self._cluster_radius(c["count"]) + 18.0)
            if d <= reach * reach and d < best_d:
                best_d = d
                best = idx
        return best

    # ---------------- palette ----------------

    def _palette(self):
        theme = THEMES.get(CURRENT_THEME) or THEMES.get("light") or {}
        ocean = "#a9c7e4" if CURRENT_THEME != "dark" else "#1e242b"
        return {
            "ocean": QColor(ocean),
            "land": QColor(theme.get("surface") or COLOR_SURFACE),
            "coast": QColor(theme.get("border") or COLOR_BORDER),
            "marker": QColor(theme.get("primary") or COLOR_PRIMARY),
            "marker_hot": QColor(theme.get("danger_dk") or COLOR_DANGER_DK),
            "city": QColor(theme.get("muted") or COLOR_MUTED),
            "text": QColor(theme.get("text") or COLOR_TEXT),
            "surface": QColor(theme.get("surface") or COLOR_SURFACE),
            "tip_bg": QColor(COLOR_TEXT),
            "tip_fg": QColor(COLOR_TOOLTIP_TEXT),
        }

    # ---------------- painting ----------------

    def _build_land_paths(self):
        """Cache one QPainterPath per polygon plus its world-unit bbox.

        Keeping rings separate lets a deep zoom skip the hundred off-screen
        ones; the whole geometry is still built exactly once per process.
        """
        paths = []
        for ring in decode_land_rings():
            path = QPainterPath()
            xs = []
            ys = []
            first = True
            for lon, lat in ring:
                nx, ny = _norm_xy(lat, lon)
                x = nx * _LAND_UNITS
                y = ny * _LAND_UNITS
                xs.append(x)
                ys.append(y)
                if first:
                    path.moveTo(QPointF(x, y))
                    first = False
                else:
                    path.lineTo(QPointF(x, y))
            path.closeSubpath()
            box = QRectF(min(xs), min(ys),
                         max(xs) - min(xs), max(ys) - min(ys))
            paths.append((box, path))
        self._land_paths = paths

    def paintEvent(self, event):
        pal = self._palette()
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.fillRect(self.rect(), pal["ocean"])
            if self._land_paths is None:
                self._build_land_paths()
            w = float(max(1, self.width()))
            h = float(max(1, self.height()))
            s = self._scale()
            k = s / _LAND_UNITS
            # Visible rectangle expressed in world units, for ring culling.
            view = QRectF(_LAND_UNITS * self._cnx - w * 0.5 / k,
                          _LAND_UNITS * self._cny - h * 0.5 / k,
                          w / k, h / k)
            painter.save()
            painter.translate(w * 0.5 - self._cnx * s,
                              h * 0.5 - self._cny * s)
            painter.scale(k, k)
            pen = QPen(pal["coast"])
            pen.setWidthF(1.0 / k if k > 0 else 1.0)
            painter.setPen(pen)
            painter.setBrush(pal["land"])
            for box, path in self._land_paths:
                if view.intersects(box):
                    painter.drawPath(path)
            painter.restore()
            if self._zoom >= 4.0:
                self._paint_graticule(painter, pal)
            if self._show_cities or self._zoom >= 4.0:
                self._paint_cities(painter, pal)
            self._paint_clusters(painter, pal)
            self._paint_hover_tip(painter, pal)
            if not self._points:
                self._paint_empty_hint(painter, pal)
        finally:
            painter.end()

    def _paint_graticule(self, painter, pal):
        """Faint lat/lon grid that appears when the map is close enough."""
        w, h = self.width(), self.height()
        s = self._scale()
        ox = w * 0.5 - self._cnx * s
        oy = h * 0.5 - self._cny * s
        color = QColor(pal["coast"])
        color.setAlpha(55)
        painter.save()
        painter.setPen(QPen(color, 1.0))
        step = 10 if self._zoom < 12 else 5 if self._zoom < 40 else 1
        for lon in range(-180, 181, step):
            nx, _ny = _norm_xy(0.0, lon)
            x = ox + nx * s
            if -20 <= x <= w + 20:
                painter.drawLine(int(x), 0, int(x), h)
        for lat in range(-80, 81, step):
            _nx, ny = _norm_xy(lat, 0.0)
            y = oy + ny * s
            if -20 <= y <= h + 20:
                painter.drawLine(0, int(y), w, int(y))
        painter.restore()

    def _paint_cities(self, painter, pal):
        cities = decode_cities()
        if not cities:
            return
        w = self.width()
        h = self.height()
        s = self._scale()
        # Megacities only when zoomed out; the bar shrinks as you zoom in.
        threshold = 2500000.0 / (self._zoom ** 1.7)
        ox = w * 0.5 - self._cnx * s
        oy = h * 0.5 - self._cny * s
        placed = []
        drawn = 0
        tried = 0
        for city in cities:
            if city["pop"] < threshold:
                continue
            tried += 1
            if tried > 400:
                break
            x = ox + city["nx"] * s
            y = oy + city["ny"] * s
            if x < 6.0 or y < 10.0 or x > w - 6.0 or y > h - 18.0:
                continue
            name = city["name"]
            tw = self._text_w.get(name)
            if tw is None:
                tw = painter.boundingRect(
                    QRectF(0.0, 0.0, 400.0, 20.0), int(Qt.AlignLeft),
                    name).width()
                self._text_w[name] = tw
            box = QRectF(x - 3.0, y - 9.0, tw + 12.0, 18.0)
            overlap = False
            for other in placed:
                if other.intersects(box):
                    overlap = True
                    break
            if overlap:
                continue
            placed.append(box)
            if self._zoom >= 8.0:
                # At street-ish zoom the dot alone is too sparse; a soft
                # urban halo conveys city extent without pretending to be
                # an administrative boundary.
                halo = QColor(pal["city"])
                halo.setAlpha(55)
                radius = 4.0 + max(0.0, (city["pop"] / 1000000.0)) * 0.8
                painter.setPen(QPen(halo, 1.2))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(x, y), radius, radius)
            painter.setPen(Qt.NoPen)
            painter.setBrush(pal["city"])
            painter.drawEllipse(QPointF(x, y), 2.5, 2.5)
            painter.setPen(QPen(pal["text"]))
            painter.drawText(QRectF(x + 6.0, y - 9.0, tw + 6.0, 18.0),
                             int(Qt.AlignVCenter | Qt.AlignLeft), name)
            drawn += 1
            if drawn >= self.CITY_LABEL_MAX:
                break
        if drawn == 0:
            # Nothing passed the population bar yet: show the biggest city
            # so the layer never looks broken.
            for city in cities[:1]:
                x = ox + city["nx"] * s
                y = oy + city["ny"] * s
                if 6.0 < x < w - 6.0 and 10.0 < y < h - 18.0:
                    painter.setPen(QPen(pal["text"]))
                    painter.drawText(QRectF(x + 6.0, y - 9.0, 160.0, 18.0),
                                     int(Qt.AlignVCenter | Qt.AlignLeft),
                                     city["name"])

    def _paint_clusters(self, painter, pal):
        clusters = self._clusters
        if not clusters:
            return
        painter.setRenderHint(QPainter.Antialiasing, True)
        font = painter.font()
        big_font = QFont(font)
        big_font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        for idx, c in enumerate(clusters):
            r = self._cluster_radius(c["count"])
            thumb = None
            if (c.get("n") == 1 and c.get("count") == 1
                    and self._zoom >= 1.6 and self._thumb_provider
                    and c.get("path") and not self._panning):
                try:
                    thumb = self._thumb_provider(c["path"])
                except Exception:
                    thumb = None
            if thumb is not None and not thumb.isNull():
                side = min(38.0, 22.0 + self._zoom * 2.0)
                box = QRectF(c["x"] - side * 0.5, c["y"] - side * 0.5,
                             side, side)
                painter.save()
                try:
                    pth = QPainterPath()
                    pth.addRoundedRect(box.adjusted(-2, -2, 2, 2), 7, 7)
                    painter.setClipPath(pth)
                    painter.drawPixmap(box.toRect(), thumb)
                finally:
                    painter.restore()
                painter.setPen(QPen(QColor(255, 255, 255, 210), 1.2))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(box.adjusted(-2, -2, 2, 2), 7, 7)
                continue
            if idx == self._hover:
                ring_pen = QPen(pal["text"])
                ring_pen.setWidthF(2.0)
                painter.setPen(ring_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(c["x"], c["y"]),
                                    r + 4.0, r + 4.0)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._cluster_color(c["count"], pal))
            painter.drawEllipse(QPointF(c["x"], c["y"]), r, r)
            if r >= 9.0:
                painter.setFont(big_font)
                painter.setPen(QPen(QColor("#ffffff")))
                painter.drawText(
                    QRectF(c["x"] - r, c["y"] - r, 2.0 * r, 2.0 * r),
                    int(Qt.AlignCenter), str(c["count"]))
                painter.setFont(font)

    def _paint_hover_tip(self, painter, pal):
        if self._hover < 0 or self._hover >= len(self._clusters):
            return
        c = self._clusters[self._hover]
        try:
            text = t("map_n_photos", n=int(c["count"]))
        except Exception:
            text = str(int(c["count"]))
        city = c.get("city") or ""
        if city:
            text = city + " - " + text
        rect = painter.boundingRect(
            QRectF(0.0, 0.0, 420.0, 24.0),
            int(Qt.AlignLeft | Qt.AlignVCenter), text)
        pad = 6.0
        box = QRectF(c["x"] + 12.0, c["y"] - rect.height() - 10.0,
                     rect.width() + pad * 2.0, rect.height() + 6.0)
        if box.right() > self.width() - 4.0:
            box.moveLeft(c["x"] - box.width() - 12.0)
        if box.top() < 4.0:
            box.moveTop(c["y"] + 12.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(pal["tip_bg"])
        painter.drawRoundedRect(box, 5.0, 5.0)
        painter.setPen(QPen(pal["tip_fg"]))
        painter.drawText(box.adjusted(pad, 0.0, -pad, 0.0),
                         int(Qt.AlignLeft | Qt.AlignVCenter), text)

    def _paint_empty_hint(self, painter, pal):
        try:
            text = t("map_no_points")
        except Exception:
            text = ""
        if not text:
            return
        painter.setPen(QPen(pal["text"]))
        painter.drawText(self.rect(), int(Qt.AlignCenter), text)

    # ---------------- interaction ----------------

    def wheelEvent(self, event):
        try:
            dy = event.angleDelta().y()
        except Exception:
            dy = 0
        if not dy:
            # macOS trackpads and some Linux drivers only report pixels.
            try:
                dy = event.pixelDelta().y() * 2
            except Exception:
                dy = 0
        if not dy:
            return
        try:
            pos = event.position()
        except Exception:
            pos = QPointF(self.width() * 0.5, self.height() * 0.5)
        steps = dy / 120.0
        factor = math.pow(1.25, steps)
        self._zoom_at(pos, factor)
        event.accept()

    def _zoom_at(self, pos, factor):
        lat, lon = self.unproject(pos.x(), pos.y())
        new_zoom = max(self.MIN_ZOOM,
                       min(self._max_zoom, self._zoom * factor))
        if abs(new_zoom - self._zoom) < 1e-9:
            return
        self._zoom = new_zoom
        nx, ny = _norm_xy(lat, lon)
        s = self._scale()
        # Keep the anchor point pinned under the cursor.
        self._cnx = nx - (pos.x() - self.width() * 0.5) / s
        self._cny = ny - (pos.y() - self.height() * 0.5) / s
        self._after_view_change(emit_signal=True)

    def mousePressEvent(self, event):
        self.setFocus(Qt.OtherFocusReason)
        pos = QPointF(event.position())
        if event.button() == Qt.RightButton:
            self._right_drag = True
            self._press = (pos, self._cnx, self._cny)
            self._press_moved = False
            return
        if event.button() == Qt.LeftButton:
            self.setCursor(Qt.ClosedHandCursor)
            self._press = (pos, self._cnx, self._cny)
            self._press_moved = False

    def mouseMoveEvent(self, event):
        pos = QPointF(event.position())
        if self._press is not None:
            dx = pos.x() - self._press[0].x()
            dy = pos.y() - self._press[0].y()
            if abs(dx) > 3.0 or abs(dy) > 3.0:
                self._press_moved = True
                self._panning = True
                if self._hover != -1:
                    self._hover = -1
            s = self._scale()
            self._cnx = self._press[1] - dx / s
            self._cny = self._press[2] - dy / s
            self._after_view_change()
            return
        hit = self._hit_test(pos.x(), pos.y())
        if hit != self._hover:
            self._hover = hit
            self.update()
        if hit >= 0:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.setCursor(Qt.OpenHandCursor)

    def mouseReleaseEvent(self, event):
        was_right = self._right_drag
        pos = QPointF(event.position())
        pressed = self._press is not None
        moved = self._press_moved
        self._press = None
        self._press_moved = False
        self._right_drag = False
        self._panning = False
        self.update()
        self.setCursor(Qt.OpenHandCursor)
        if was_right:
            if not moved and pressed:
                # Right-click without a drag is the quick "reset" gesture.
                self.reset_view()
            return
        if not pressed or moved:
            return
        hit = self._hit_test(pos.x(), pos.y())
        if hit < 0:
            return
        c = self._clusters[hit]
        if c["n"] > 1 or c["count"] > 1:
            self.clusterActivated.emit(float(c["lat"]), float(c["lon"]),
                                      int(c["count"]), list(c.get("paths") or ()))
        elif c["path"]:
            self.pointActivated.emit(c["path"])

    def mouseDoubleClickEvent(self, event):
        """Double click opens the photos under the cursor; empty space zooms."""
        pos = QPointF(event.position())
        hit = self._hit_test(pos.x(), pos.y())
        if hit >= 0:
            cluster = self._clusters[hit]
            paths = list(cluster.get("paths") or ())
            if not paths and cluster.get("path"):
                paths = [cluster["path"]]
            if paths:
                # A quick second click on the same marker is usually an
                # impatient double click, not a request to leave the map.
                if getattr(self, "_suppress_double_click", False):
                    event.accept()
                    return
                self.photosActivated.emit(paths, paths[0])
                event.accept()
                return
        self._zoom_at(pos, 1.8)
        event.accept()

    def leaveEvent(self, event):
        if self._hover != -1:
            self._hover = -1
            self.update()
        self.unsetCursor()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Home, Qt.Key_0):
            self.reset_view()
            event.accept()
            return
        if key in (Qt.Key_Plus, Qt.Key_Equal):
            self._zoom_at(QPointF(self.width() * 0.5,
                                  self.height() * 0.5), 1.4)
            event.accept()
            return
        if key == Qt.Key_Minus:
            self._zoom_at(QPointF(self.width() * 0.5,
                                  self.height() * 0.5), 1.0 / 1.4)
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._after_view_change()


# ============================================================
#                CITY LIST (table of visited places)
# ============================================================


class _CityTableModel(QAbstractTableModel):
    """Flat read-only model; filtering and sorting live here so the widget
    needs no proxy model (fewer moving parts at splice time)."""

    HEADER_KEYS = ("map_col_city", "map_col_country", "map_col_photos",
                   "map_col_first", "map_col_last")
    COL_CITY = 0
    COL_COUNTRY = 1
    COL_COUNT = 2
    COL_FIRST = 3
    COL_LAST = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._view = []
        self._filter = ""
        self._sort_col = self.COL_COUNT
        self._sort_asc = False

    # -- Qt API --

    def rowCount(self, parent=QModelIndex()):
        if parent is not None and parent.isValid():
            return 0
        return len(self._view)

    def columnCount(self, parent=QModelIndex()):
        if parent is not None and parent.isValid():
            return 0
        return len(self.HEADER_KEYS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            try:
                return t(self.HEADER_KEYS[section])
            except Exception:
                return ""
        return str(section + 1)

    def data(self, index, role=Qt.DisplayRole):
        if index is None or not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self._view):
            return None
        item = self._view[row]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == self.COL_CITY:
                return item.get("city") or ""
            if col == self.COL_COUNTRY:
                return item.get("country") or ""
            if col == self.COL_COUNT:
                return str(int(item.get("count") or 0))
            if col == self.COL_FIRST:
                return item.get("first") or ""
            if col == self.COL_LAST:
                return item.get("last") or ""
            return ""
        if role == Qt.TextAlignmentRole and col == self.COL_COUNT:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            parts = [item.get("city") or "", item.get("country") or ""]
            label = ", ".join([p for p in parts if p])
            try:
                return label + " - " + t("map_n_photos",
                                         n=int(item.get("count") or 0))
            except Exception:
                return label
        return None

    def flags(self, index):
        if index is None or not index.isValid():
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable

    def sort(self, column, order=Qt.AscendingOrder):
        self._sort_col = int(column)
        self._sort_asc = (order == Qt.AscendingOrder)
        self._rebuild()

    # -- own API --

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows or [])
        self._refilter()
        self.endResetModel()

    def set_filter(self, text):
        text = str(text or "").strip().lower()
        if text == self._filter:
            return
        self.beginResetModel()
        self._filter = text
        self._refilter()
        self.endResetModel()

    def row_at(self, row):
        if 0 <= row < len(self._view):
            return self._view[row]
        return None

    def visible_count(self):
        return len(self._view)

    def _sort_key(self):
        col = self._sort_col

        def key(item):
            if col == self.COL_CITY:
                return (item.get("city") or "").lower()
            if col == self.COL_COUNTRY:
                return (item.get("country") or "").lower()
            if col == self.COL_COUNT:
                return int(item.get("count") or 0)
            if col == self.COL_FIRST:
                return item.get("first") or ""
            return item.get("last") or ""

        return key

    def _refilter(self):
        text = self._filter
        if text:
            view = []
            for item in self._rows:
                hay = (item.get("city") or "").lower()
                if text not in hay and text not in \
                        (item.get("country") or "").lower():
                    continue
                view.append(item)
        else:
            view = list(self._rows)
        try:
            view.sort(key=self._sort_key(), reverse=not self._sort_asc)
        except Exception as e:
            logger.warning(f"city table sort failed: {e}")
        self._view = view

    def _rebuild(self):
        self.beginResetModel()
        self._refilter()
        self.endResetModel()


class CityTableWidget(QWidget):
    """Searchable, sortable table of cities with photo counts and dates."""

    cityActivated = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        layout.addWidget(self.search)
        self.model = _CityTableModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(_CityTableModel.COL_CITY,
                                    QHeaderView.Stretch)
        header.setSectionResizeMode(_CityTableModel.COL_COUNTRY,
                                    QHeaderView.Stretch)
        for col in (_CityTableModel.COL_COUNT, _CityTableModel.COL_FIRST,
                    _CityTableModel.COL_LAST):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSortIndicator(_CityTableModel.COL_COUNT, Qt.DescendingOrder)
        self.table.setSortingEnabled(True)
        self.table.doubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table, 1)
        self.set_theme()

    # ---------------- API ----------------

    def set_rows(self, rows):
        """rows: dicts with city, country, count, first, last, lat, lon."""
        clean = []
        for item in rows or []:
            try:
                lat = float(item.get("lat"))
                lon = float(item.get("lon"))
            except Exception:
                continue
            name = item.get("city")
            if name is None:
                name = item.get("name")
            try:
                count = int(item.get("count") or item.get("photos") or 0)
            except Exception:
                count = 0
            clean.append({
                "city": str(name or ""),
                "country": str(item.get("country") or ""),
                "count": count,
                "first": str(item.get("first") or ""),
                "last": str(item.get("last") or ""),
                "lat": lat,
                "lon": lon,
            })
        self.model.set_rows(clean)
        if not clean:
            try:
                self.search.setPlaceholderText(t("map_no_matches"))
            except Exception:
                pass

    def set_filter_text(self, text):
        """Set the search box and the model together, so they cannot drift."""
        text = str(text or "")
        self.search.setText(text)
        self.model.set_filter(text)

    def set_theme(self):
        try:
            self.search.setPlaceholderText(t("map_search_cities"))
        except Exception:
            pass
        theme = THEMES.get(CURRENT_THEME) or THEMES.get("light") or {}
        surface = theme.get("surface") or COLOR_SURFACE
        border = theme.get("border") or COLOR_BORDER
        text = theme.get("text") or COLOR_TEXT
        hover = theme.get("hover") or COLOR_HOVER
        primary = theme.get("primary") or COLOR_PRIMARY
        muted = theme.get("muted") or COLOR_MUTED
        self.search.setStyleSheet(
            f"QLineEdit {{ padding: 6px 8px; border: 1px solid {border};"
            f" border-radius: 8px; background: {surface}; color: {text}; }}"
            f" QLineEdit:focus {{ border: 1px solid {primary}; }}")
        self.table.setStyleSheet(
            f"QTableView {{ background: {surface}; color: {text};"
            f" border: 1px solid {border}; border-radius: 10px;"
            f" gridline-color: {border}; selection-background-color:"
            f" {primary}; selection-color: {COLOR_TOOLTIP_TEXT}; }}"
            f" QTableView::item {{ padding: 5px; }}"
            f" QHeaderView::section {{ background: {hover}; color: {muted};"
            f" border: none; border-bottom: 1px solid {border};"
            f" padding: 6px; font-weight: 600; }}")
        self.table.viewport().update()

    # ---------------- slots ----------------

    def _on_search(self, text):
        self.model.set_filter(text)

    def _on_double_click(self, index):
        if index is None or not index.isValid():
            return
        row = self.model.row_at(index.row())
        if not row:
            return
        self.cityActivated.emit(float(row["lat"]), float(row["lon"]))


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
