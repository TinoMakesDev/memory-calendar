"""shared decode/edit/scale pipeline and LRU cache.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""

from .core import *  # noqa: F401,F403
from .storage import *  # noqa: F401,F403
from .features.adjustments import (adjustments_from_row,
                                   apply_adjustments_qimage,
                                   profile_signature)





# ============================================================
# [V2-PART:render_edit] spliced from _v2_scratch/parts/render_edit.py
# ============================================================

RENDER_MODE_FIT = "fit"
RENDER_MODE_FILL = "fill"
RENDER_MODE_STRETCH = "stretch"
RENDER_MODES = (RENDER_MODE_FIT, RENDER_MODE_FILL, RENDER_MODE_STRETCH)

ERR_UNREADABLE = "err_unreadable"
ERR_UNSUPPORTED = "err_unsupported"
ERR_THUMB = "err_thumb"

# Rendering happens on every scroll tick; a broken file would otherwise
# re-write its error flag hundreds of times per second.
_ERR_REPORTED = set()
_ERR_LOCK = threading.Lock()

# Keyed by the sha1 built in `_cache_key()`. One shared instance is
# enough: the keys already carry path/mtime/edit_rev/target/mode.
RENDER_CACHE = None       # assigned below, after ImageCacheLRU exists


def _clamp(value, low, high):
    """Clamp that tolerates low > high (returns low) instead of raising."""
    if high < low:
        return low
    if value < low:
        return low
    if value > high:
        return high
    return value


def _normalize_mode(mode):
    m = str(mode or RENDER_MODE_FIT).strip().lower()
    return m if m in RENDER_MODES else RENDER_MODE_FIT


def _report_error(store, path, flag):
    """Best-effort error flag; silent when the store is a stub."""
    if store is None or not flag or not path:
        return
    try:
        key = (str(path), flag)
        with _ERR_LOCK:
            if key in _ERR_REPORTED:
                return
            if len(_ERR_REPORTED) > 4096:
                _ERR_REPORTED.clear()
            _ERR_REPORTED.add(key)
        store.set_error_flag(path, flag)
    except Exception as e:
        logger.debug(f"render error flag {flag} failed: {e}")


def edit_signature(store, path):
    """(rotate, crop_or_None, edit_rev) for `path`, straight from the row.

    Cheap on purpose: one indexed lookup, no file I/O, so callers may
    call it per paint.  `crop` is the normalized (x, y, w, h) tuple of
    the post-rotation image, or None when the file is uncropped.
    """
    meta = None
    if store is not None and path:
        try:
            meta = store.get_file_meta(path)
        except Exception as e:
            logger.debug(f"edit_signature({path}) failed: {e}")
            meta = None
    if not meta:
        return (0, None, 0)
    try:
        rotate = int(meta["rotate"] or 0) % 360
    except (KeyError, IndexError, TypeError, ValueError):
        rotate = 0
    if rotate not in (0, 90, 180, 270):
        # Anything else is a broken row; snapping to 0 beats a skewed
        # render that hides the real problem.
        rotate = 0
    crop = None
    try:
        cx, cy, cw, ch = (meta["crop_x"], meta["crop_y"],
                          meta["crop_w"], meta["crop_h"])
    except (KeyError, IndexError, TypeError):
        cx = cy = cw = ch = None
    if None not in (cx, cy, cw, ch):
        try:
            cx, cy, cw, ch = float(cx), float(cy), float(cw), float(ch)
        except (TypeError, ValueError):
            cx = None
        else:
            if cw > 0.0 and ch > 0.0:
                crop = (cx, cy, cw, ch)
    try:
        rev = int(meta["edit_rev"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        rev = 0
    return (rotate, crop, rev)


def _cache_key_from(path, target_px, mode, rotate, crop, edit_rev,
                    adjust_sig="", ignore_crop=False):
    """sha1 of everything that changes the pixels we hand out."""
    mtime_ns = 0
    size = 0
    try:
        st = os.stat(path)
        mtime_ns = int(st.st_mtime_ns)
        size = int(st.st_size)
    except (OSError, TypeError, ValueError):
        # Unreadable now, readable later: the key still works, it just
        # cannot tell two different versions of the same path apart.
        pass
    if crop is None:
        crop_s = "-"
    else:
        try:
            crop_s = "%.5f,%.5f,%.5f,%.5f" % (crop[0], crop[1],
                                              crop[2], crop[3])
        except (IndexError, TypeError, ValueError):
            crop_s = "?"
    raw = (f"{path}|{mtime_ns}|{size}|{int(edit_rev)}|{int(target_px)}"
           f"|{mode}|{int(rotate)}|{crop_s}|{adjust_sig}"
           f"|{1 if ignore_crop else 0}")
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


def edit_state(store, path):
    """(rotate, crop, edit_rev, adjustment_signature) in one row lookup."""
    meta = None
    if store is not None and path:
        try:
            meta = store.get_file_meta(path)
        except Exception:
            meta = None
    rotate, crop, rev = edit_signature(store, path)
    try:
        sig = profile_signature(meta)
    except Exception:
        sig = ""
    return rotate, crop, rev, sig


def _cache_key(store, path, target_px, mode):
    """Public key builder for callers that do not already hold the sig."""
    rotate, crop, rev, adjust = edit_state(store, path)
    return _cache_key_from(path, target_px, _normalize_mode(mode),
                           rotate, crop, rev, adjust)


def _pil_to_qimage(pil_img):
    """Pillow -> QImage without going through a QPixmap (worker safe)."""
    if pil_img is None:
        return QImage()
    try:
        if pil_img.mode not in ("RGB", "RGBA"):
            # HEIC 10-bit, CMYK, P, LA: Qt's raw formats only take these.
            pil_img = pil_img.convert("RGB")
        if pil_img.mode == "RGBA":
            fmt = QImage.Format.Format_RGBA8888
            bpl = pil_img.width * 4
        else:
            fmt = QImage.Format.Format_RGB888
            bpl = pil_img.width * 3
        data = pil_img.tobytes("raw", pil_img.mode)
        # .copy() detaches from the bytes buffer, which dies here.
        return QImage(data, pil_img.width, pil_img.height, bpl, fmt).copy()
    except Exception as e:
        logger.warning(f"PIL->QImage conversion failed: {e}")
        return QImage()


def _decode_scale_size(width, height, target_px, mode, crop=None,
                       rotate=0):
    """Aspect-correct downscale for a decoder-level hint, or None.

    Returns (w, h) only when it actually saves work.  `stretch` is
    excluded because an exact-size hint would have to distort during
    decode, and one lossy resample is enough.

    The crop is accounted for: a 50% crop means the surviving region
    needs twice the pixels, so hinting on the full frame would decode
    the visible part far too small to fill the target box.
    """
    if target_px <= 0 or width <= 0 or height <= 0:
        return None
    if mode not in (RENDER_MODE_FIT, RENDER_MODE_FILL):
        return None
    region_w, region_h = float(width), float(height)
    if crop:
        try:
            crop_w, crop_h = float(crop[2]), float(crop[3])
        except (IndexError, TypeError, ValueError):
            crop_w = crop_h = 1.0
        if crop_w > 0.0 and crop_h > 0.0:
            rotate = int(rotate or 0) % 360
            if rotate in (90, 270):
                # The crop lives in the rotated frame, so swap the axes
                # back to the source orientation.
                region_w = crop_w * float(height)
                region_h = crop_h * float(width)
            else:
                region_w = crop_w * float(width)
                region_h = crop_h * float(height)
    if region_w <= 0.0 or region_h <= 0.0:
        return None
    if mode == RENDER_MODE_FIT:
        factor = float(target_px) / max(region_w, region_h)
    else:
        factor = float(target_px) / min(region_w, region_h)
    # 5% headroom: the crop/scale steps round to whole pixels, and
    # `fit` refuses to upscale afterwards.
    factor *= 1.05
    if factor >= 0.98:
        return None
    return (max(1, int(round(width * factor))),
            max(1, int(round(height * factor))))


def _rotate_qimage(img, rotate):
    """Clockwise rotation by the stored value; exact for 90/180/270."""
    if img is None or img.isNull():
        return QImage()
    try:
        step = int(rotate or 0) % 360
    except (TypeError, ValueError):
        step = 0
    step -= step % 90
    if not step:
        return img
    # QTransform().rotate() turns clockwise in screen coordinates
    # (y grows down), which is what the stored 0/90/180/270 means.
    # FastTransformation is lossless for right angles.
    return img.transformed(QTransform().rotate(float(step)),
                           Qt.TransformationMode.FastTransformation)


def _crop_qimage(img, crop):
    """Cut the normalized crop out of the post-rotation image."""
    if img is None or img.isNull() or not crop:
        return img
    try:
        x, y, w, h = (float(crop[0]), float(crop[1]),
                      float(crop[2]), float(crop[3]))
    except (IndexError, TypeError, ValueError):
        return img
    iw, ih = img.width(), img.height()
    if iw < 2 or ih < 2:
        return img
    left = int(round(_clamp(x, 0.0, 1.0) * iw))
    top = int(round(_clamp(y, 0.0, 1.0) * ih))
    width = int(round(max(w, 0.0) * iw))
    height = int(round(max(h, 0.0) * ih))
    # A sub-2px crop means a corrupt row, not a 1x1 result.
    if width < 2 or height < 2:
        return img
    left = int(_clamp(left, 0, iw - 2))
    top = int(_clamp(top, 0, ih - 2))
    width = min(width, iw - left)
    height = min(height, ih - top)
    out = img.copy(QRect(left, top, width, height))
    return out if not out.isNull() else img


def _apply_edits(img, rotate, crop, ignore_crop=False):
    """EXIF first (done by the decoders), then the DB edit state."""
    img = _rotate_qimage(img, rotate)
    if img.isNull():
        return img
    if ignore_crop:
        return img
    return _crop_qimage(img, crop)


def _scale_image(img, target_px, mode):
    if img is None or img.isNull() or target_px <= 0:
        return img
    iw, ih = img.width(), img.height()
    smooth = Qt.TransformationMode.SmoothTransformation
    if mode == RENDER_MODE_STRETCH:
        if iw == target_px and ih == target_px:
            return img
        return img.scaled(target_px, target_px,
                          Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
    if mode == RENDER_MODE_FILL:
        wide = img.scaled(target_px, target_px,
                          Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          smooth)
        if wide.isNull():
            return QImage()
        x = max(0, (wide.width() - target_px) // 2)
        y = max(0, (wide.height() - target_px) // 2)
        out = wide.copy(QRect(x, y,
                              min(target_px, wide.width() - x),
                              min(target_px, wide.height() - y)))
        return out if not out.isNull() else wide
    # fit: never upscale. A 120 px tile blown up to 400 px looks worse
    # than the small one and costs the same.
    if iw <= target_px and ih <= target_px:
        return img
    return img.scaled(target_px, target_px,
                      Qt.AspectRatioMode.KeepAspectRatio, smooth)


def _load_via_pillow(store, path, ext, target_px, mode, crop=None,
                     rotate=0):
    """Fallback decoder: HEIC/HEIF and anything Qt refuses."""
    try:
        with Image.open(path) as raw:
            pil = ImageOps.exif_transpose(raw)
            size = _decode_scale_size(pil.width, pil.height, target_px,
                                      mode, crop, rotate)
            if size is not None:
                pil = pil.resize(size, Image.Resampling.LANCZOS)
            return _pil_to_qimage(pil)
    except Exception as e:
        logger.debug(f"render: Pillow failed on {path}: {e}")
    if ext in (".heic", ".heif"):
        # Stock Pillow has no HEIF backend; the file is fine.
        _report_error(store, path, ERR_UNSUPPORTED)
    else:
        _report_error(store, path, ERR_UNREADABLE)
    return QImage()


def _load_source_image(store, path, target_px, mode, ext, crop=None,
                       rotate=0):
    """Decode with EXIF orientation applied exactly once."""
    img = QImage()
    hint = None
    # Qt ships no HEIF plugin on stock Windows/macOS; skipping the
    # reader saves a guaranteed warning + 10-30 ms per file.
    if ext not in (".heic", ".heif"):
        try:
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            try:
                hint = _decode_scale_size(reader.size().width(),
                                          reader.size().height(),
                                          target_px, mode, crop, rotate)
            except Exception:
                hint = None
            if hint is not None:
                reader.setScaledSize(QSize(hint[0], hint[1]))
            img = reader.read()
        except Exception as e:
            logger.debug(f"render: Qt reader failed on {path}: {e}")
            img = QImage()
        if img.isNull() and hint is not None:
            # Some plugins reject setScaledSize; retry at native size.
            try:
                reader = QImageReader(str(path))
                reader.setAutoTransform(True)
                img = reader.read()
            except Exception:
                img = QImage()
    if not img.isNull():
        return img
    return _load_via_pillow(store, path, ext, target_px, mode, crop,
                            rotate)


def render_image(store, path, target_px, mode=RENDER_MODE_FIT,
                 use_cache=True, ignore_crop=False, use_adjustments=True):
    """The one decode path. Returns QImage(); never raises.

    Order of operations is fixed and matters: EXIF orientation (inside
    the decoder), stored rotation, stored crop in the post-rotation
    frame, colour adjustments, then the scale.
    """
    try:
        if not path:
            return QImage()
        mode = _normalize_mode(mode)
        try:
            target = max(0, int(target_px or 0))
        except (TypeError, ValueError):
            target = 0
        rotate, crop, rev, adjust_sig = edit_state(store, path)
        if ignore_crop:
            crop = None
        if not use_adjustments:
            adjust_sig = ""
        key = _cache_key_from(path, target, mode, rotate, crop, rev,
                              adjust_sig, ignore_crop)
        if use_cache and RENDER_CACHE is not None:
            cached = RENDER_CACHE.get(key)
            if cached is not None and not cached.isNull():
                return cached
        ext = os.path.splitext(str(path))[1].lower()
        if not os.path.exists(path):
            # Missing files belong to the scanner (err_missing); a render
            # just declines and lets the caller draw a placeholder.
            logger.debug(f"render_image: missing {path}")
            return QImage()
        if ext in VIDEO_EXTS:
            frame = _extract_video_frame(path)
            if frame is None:
                _report_error(store, path, ERR_THUMB)
                return QImage()
            img = _pil_to_qimage(frame)
        elif ext in VALID_EXTS:
            img = _load_source_image(store, path, target, mode, ext,
                                     crop, rotate)
        else:
            _report_error(store, path, ERR_UNSUPPORTED)
            return QImage()
        if img.isNull():
            return QImage()
        img = _apply_edits(img, rotate, crop, ignore_crop=ignore_crop)
        if img.isNull():
            _report_error(store, path, ERR_THUMB)
            return QImage()
        if use_adjustments and adjust_sig:
            try:
                meta = store.get_file_meta(path) if store is not None else None
                profile = adjustments_from_row(meta)
                img = apply_adjustments_qimage(img, profile)
            except Exception as e:
                logger.debug(f"adjustments failed for {path}: {e}")
        img = _scale_image(img, target, mode)
        if img.isNull():
            _report_error(store, path, ERR_THUMB)
            return QImage()
        if use_cache and RENDER_CACHE is not None:
            RENDER_CACHE.put(key, img)
            if target and target <= 512 and mode != RENDER_MODE_STRETCH:
                _write_disk_thumb(key, img)
        return img
    except Exception as e:
        logger.warning(f"render_image failed for {path}: {e}")
        return QImage()


# ============================================================
#                   SHARED IMAGE CACHE
# ============================================================
class ImageCacheLRU:
    """Decoded images shared by every surface, bounded two ways.

    Thread safety: the dict is guarded by an RLock, so `get`/`put` may
    be called from any thread.  The QImage values themselves are
    implicitly shared and safe to hand across threads, but a QImage
    must never be painted except on the GUI thread, and callers must
    not keep using an image they did not `get` themselves.
    """

    def __init__(self, max_entries=600, max_bytes=192 * 1024 * 1024):
        self._lock = threading.RLock()
        self._max_entries = max(2, int(max_entries))
        self._max_bytes = max(1, int(max_bytes))
        # Plain dict rather than OrderedDict: insertion order gives
        # recency, and pop+reinsert is the "move to end" primitive.
        self._data = {}
        self._bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @staticmethod
    def _image_bytes(image):
        try:
            return int(image.sizeInBytes())
        except (AttributeError, TypeError, RuntimeError):
            return 0

    def get(self, key):
        if not key:
            return None
        with self._lock:
            image = self._data.pop(key, None)
            if image is None:
                self._misses += 1
                return None
            self._data[key] = image          # back of the queue
            self._hits += 1
            return image

    def put(self, key, image):
        if not key or image is None:
            return 0
        try:
            if image.isNull():
                return 0
        except (AttributeError, RuntimeError):
            return 0
        size = self._image_bytes(image)
        with self._lock:
            old = self._data.pop(key, None)
            if old is not None:
                self._bytes -= self._image_bytes(old)
            self._data[key] = image
            self._bytes += size
            return self._evict_locked()

    def _evict_locked(self):
        evicted = 0
        while (len(self._data) > self._max_entries
               or self._bytes > self._max_bytes):
            # Never drop the two most recently used entries: the paint
            # that just asked for them may still be running.
            if len(self._data) <= 2:
                break
            oldest = next(iter(self._data))
            image = self._data.pop(oldest)
            self._bytes -= self._image_bytes(image)
            evicted += 1
        if self._bytes < 0:
            self._bytes = 0
        self._evictions += evicted
        return evicted

    def clear(self):
        """Drop every image; counters stay cumulative for stats()."""
        with self._lock:
            self._data.clear()
            self._bytes = 0
            return True

    def stats(self):
        with self._lock:
            return {"hits": self._hits, "misses": self._misses,
                    "entries": len(self._data), "bytes": self._bytes}

    def keys(self):
        with self._lock:
            return tuple(self._data.keys())

    def __len__(self):
        with self._lock:
            return len(self._data)


RENDER_CACHE = ImageCacheLRU()


def get_render_cache():
    return RENDER_CACHE


# ------------------------------------------------------------ disk cache
# Without this every restart decodes the whole visible page again: the LRU
# only lives in RAM. Files are keyed by the same sha1 the memory cache uses,
# so a crop/adjust/rotate edit naturally produces a different file.
_THUMB_CACHE_DIR = None
_THUMB_DISK_LOCK = threading.Lock()


def configure_thumb_cache(cache_dir):
    """Point the persistent thumbnail cache at `cache_dir` (or disable it)."""
    global _THUMB_CACHE_DIR
    try:
        if not cache_dir:
            _THUMB_CACHE_DIR = None
            return None
        path = Path(str(cache_dir))
        if not path.is_absolute() or path.parent == path:
            _THUMB_CACHE_DIR = None
            return None
        path.mkdir(parents=True, exist_ok=True)
        _THUMB_CACHE_DIR = path
        return path
    except Exception as e:
        logger.debug(f"configure_thumb_cache failed: {e}")
        _THUMB_CACHE_DIR = None
        return None


def _thumb_cache_file(key):
    base = _THUMB_CACHE_DIR
    if base is None or not key:
        return None
    try:
        return base / f"{key}.jpg"
    except Exception:
        return None


def _read_disk_thumb(key):
    target = _thumb_cache_file(key)
    if target is None:
        return None
    try:
        if not target.exists():
            return None
        image = QImage(str(target))
        if image.isNull():
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            return None
        return image
    except Exception:
        return None


def _write_disk_thumb(key, image):
    target = _thumb_cache_file(key)
    if target is None or image is None or image.isNull():
        return False
    try:
        with _THUMB_DISK_LOCK:
            return bool(image.save(str(target), "JPEG", 82))
    except Exception as e:
        logger.debug(f"thumb cache write failed: {e}")
        return False


# ============================================================
#                   RENDER POOL
# ============================================================
_RENDER_POOL = None
_RENDER_POOL_LOCK = threading.Lock()
RENDER_POOL_THREADS = 4
RENDER_POOL_EXPIRY_MS = 20000

# key -> _InflightRender. Its presence IS the in-flight dedupe set.
_INFLIGHT = {}
_INFLIGHT_LOCK = threading.Lock()

# Queued deliveries need their sender alive until the receiver's event
# loop picks the signal up; nobody else holds these.
_DELIVERY_KEEPALIVE = []
_KEEPALIVE_MAX = 32


def get_render_pool():
    """One QThreadPool for every decode in the process.

    Separate from QThreadPool.globalInstance() so a burst of thumbnail
    work cannot starve the scan/backup helpers that use the global one.
    """
    global _RENDER_POOL
    with _RENDER_POOL_LOCK:
        if _RENDER_POOL is None:
            pool = QThreadPool()
            pool.setMaxThreadCount(RENDER_POOL_THREADS)
            pool.setExpiryTimeout(RENDER_POOL_EXPIRY_MS)
            _RENDER_POOL = pool
        return _RENDER_POOL


class TaskSignals(QObject):
    """Cross-thread channel for render results (QImage payloads only)."""

    done = Signal(str, QImage, str)
    failed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)


class ThumbnailTask(QRunnable):
    """Renders one image off the GUI thread and announces the result.

    Emits `failed` with the error flag name so the caller can show the
    same state the store records.
    """

    def __init__(self, store, path, target_px, mode=RENDER_MODE_FIT,
                 key=None, use_cache=True, signals=None):
        super().__init__()
        self.store = store
        self.path = path
        self.target_px = target_px
        self.mode = _normalize_mode(mode)
        self.key = key or ""
        self.use_cache = use_cache
        self.signals = signals if signals is not None else TaskSignals()
        # The pool must not free the wrapper while Python still owns it.
        self.setAutoDelete(False)

    @Slot()
    def run(self):
        image = QImage()
        try:
            image = render_image(self.store, self.path, self.target_px,
                                 self.mode, use_cache=self.use_cache)
        except Exception as e:
            logger.warning(f"render task crashed on {self.path}: {e}")
            image = QImage()
        try:
            if image is None or image.isNull():
                self.signals.failed.emit(str(self.path), ERR_UNREADABLE)
            else:
                self.signals.done.emit(str(self.path), image, self.key)
        except RuntimeError:
            # Receiver already gone (window closed mid-scroll).
            pass


class _InflightRender:
    """One running task plus every slot waiting for its key."""

    def __init__(self, key, path):
        self.key = key
        self.path = path
        self.signals = TaskSignals()
        self.task = None
        self.cleanup = None

    def connect_cleanup(self):
        """Drop the in-flight entry as soon as the task settles."""
        key = self.key

        def _done(path, image, done_key):
            with _INFLIGHT_LOCK:
                _INFLIGHT.pop(key, None)

        def _failed(path, reason):
            with _INFLIGHT_LOCK:
                _INFLIGHT.pop(key, None)

        self.signals.done.connect(_done)
        self.signals.failed.connect(_failed)
        # Qt keeps the connections alive, but holding the closures here
        # makes the lifetime explicit instead of relying on that.
        self.cleanup = (_done, _failed)


def _deliver_cached(slot, path, image, key):
    """Hand a cache hit to `slot` without blocking the caller's thread."""
    if slot is None:
        return False
    signals = TaskSignals()
    _DELIVERY_KEEPALIVE.append(signals)
    while len(_DELIVERY_KEEPALIVE) > _KEEPALIVE_MAX:
        _DELIVERY_KEEPALIVE.pop(0)
    try:
        signals.done.connect(slot)
        signals.done.emit(str(path), image, key)
        return True
    except (RuntimeError, TypeError) as e:
        logger.debug(f"cached delivery failed for {path}: {e}")
        return False


def request_thumbnail(store, path, target_px, mode=RENDER_MODE_FIT,
                      receiver=None, slot=None):
    """Render `path` at most once per key, then call `slot(path, img, key)`.

    A cache hit calls back immediately.  A miss queues a `ThumbnailTask`
    on the shared pool; further requests for the same key attach to the
    running task instead of queuing a duplicate decode (scrolling the
    same tile repeatedly must never fan out).  `slot` should be a bound
    method of a QObject living on the GUI thread: PySide6 then routes
    the delivery through the receiver's event loop, which is what makes
    this safe to call from any thread.
    """
    try:
        if not path:
            return False
        mode = _normalize_mode(mode)
        try:
            target = max(0, int(target_px or 0))
        except (TypeError, ValueError):
            target = 0
        key = _cache_key(store, path, target, mode)
        if not key:
            return False
        cached = RENDER_CACHE.get(key)
        if cached is not None and not cached.isNull():
            return _deliver_cached(slot, path, cached, key)
        disk = _read_disk_thumb(key)
        if disk is not None:
            RENDER_CACHE.put(key, disk)
            return _deliver_cached(slot, path, disk, key)
        started = False
        with _INFLIGHT_LOCK:
            entry = _INFLIGHT.get(key)
            if entry is None:
                entry = _InflightRender(key, path)
                entry.connect_cleanup()
                _INFLIGHT[key] = entry
                started = True
        if slot is not None and not started:
            try:
                entry.signals.done.connect(slot)
            except (RuntimeError, TypeError) as e:
                logger.debug(f"dedupe attach failed for {path}: {e}")
        if started:
            if slot is not None:
                try:
                    entry.signals.done.connect(slot)
                except (RuntimeError, TypeError) as e:
                    logger.debug(f"thumbnail slot connect failed: {e}")
            task = ThumbnailTask(store, path, target, mode, key=key,
                                 use_cache=True, signals=entry.signals)
            entry.task = task
            get_render_pool().start(task)
        return True
    except Exception as e:
        logger.warning(f"request_thumbnail failed for {path}: {e}")
        return False


def inflight_render_count():
    """Diagnostics: how many distinct decodes the pool is holding."""
    with _INFLIGHT_LOCK:
        return len(_INFLIGHT)


# ============================================================
#                   CROP ASPECT PRESETS
# ============================================================
CROP_MIN = 0.02                  # 2% of the image, both axes
_CROP_HANDLE_PX = 8
_CROP_ASPECT_NAMES = ("free", "original", "1:1", "4:3", "3:2", "4:5",
                      "16:9", "9:16", "custom")
_CROP_ASPECT_RATIOS = {"1:1": 1.0, "4:3": 4.0 / 3.0, "3:2": 1.5,
                       "4:5": 0.8, "16:9": 16.0 / 9.0,
                       "9:16": 9.0 / 16.0}


class CropAspect:
    """Preset table shared by the crop overlay and any future menu.

    Ratios are W:H in PIXEL space.  The overlay converts them to
    normalized space, which depends on the image dimensions.
    """

    NAMES = _CROP_ASPECT_NAMES
    RATIOS = _CROP_ASPECT_RATIOS

    @classmethod
    def names(cls):
        return tuple(cls.NAMES)

    @classmethod
    def label(cls, name):
        if name == "free":
            return t("crop_aspect_free")
        if name == "original":
            return t("crop_aspect_original")
        if name == "custom":
            return t("crop_aspect_custom")
        return str(name)

    @classmethod
    def pair_label(cls, ratio):
        """Format a raw float ratio back as W:H when it is exact."""
        try:
            value = float(ratio)
        except (TypeError, ValueError):
            return ""
        if value <= 0:
            return ""
        for name, known in cls.RATIOS.items():
            if abs(known - value) < 1e-6:
                return name
        return "%g:%g" % (round(value, 3), 1.0)

    @classmethod
    def parse(cls, text):
        """"5:4" / "5/4" / "1.25" -> 1.25; None when unreadable."""
        try:
            raw = str(text or "").strip().replace(",", ".")
        except Exception:
            return None
        if not raw:
            return None
        try:
            if ":" in raw or "/" in raw:
                sep = ":" if ":" in raw else "/"
                left, right = raw.split(sep, 1)
                width = float(left.strip())
                height = float(right.strip())
                if width <= 0 or height <= 0:
                    return None
                return width / height
            value = float(raw)
            return value if value > 0 else None
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    @classmethod
    def ratio(cls, name, image_size=None):
        """Pixel aspect for a preset name; None means unconstrained."""
        if not name or name == "free":
            return None
        if name == "original":
            try:
                width = int(image_size.width())
                height = int(image_size.height())
            except (AttributeError, TypeError, ValueError):
                return None
            if width > 0 and height > 0:
                return float(width) / float(height)
            return None
        if name in cls.RATIOS:
            return cls.RATIOS[name]
        return cls.parse(name)


# ============================================================
#                   CROP OVERLAY
# ============================================================
class CropEditorOverlay(QWidget):
    """Transparent crop surface drawn over the image being edited.

    The image is letterboxed inside the widget (same rule as
    `render_image(mode="fit")`), and the crop rect is stored NORMALIZED
    to the image, so a letterboxed display never skews the values.

    Keyboard: arrows nudge by one image pixel (Shift = ten), Enter
    accepts, Esc cancels, R resets to the largest allowed rect.
    """

    cropChanged = Signal(tuple)
    cropAccepted = Signal(tuple)
    cropCancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._image = QImage()
        self._crop = QRectF(0.0, 0.0, 1.0, 1.0)
        self._aspect = "original"
        self._ratio = None          # pixel w/h, None = free
        self._custom_text = ""
        self._drag = None
        self._cursors = {
            "nw": Qt.CursorShape.SizeFDiagCursor,
            "se": Qt.CursorShape.SizeFDiagCursor,
            "ne": Qt.CursorShape.SizeBDiagCursor,
            "sw": Qt.CursorShape.SizeBDiagCursor,
            "n": Qt.CursorShape.SizeVerCursor,
            "s": Qt.CursorShape.SizeVerCursor,
            "e": Qt.CursorShape.SizeHorCursor,
            "w": Qt.CursorShape.SizeHorCursor,
            "move": Qt.CursorShape.SizeAllCursor,
            None: Qt.CursorShape.ArrowCursor,
        }

    # ---- data -----------------------------------------------------
    def image(self):
        return self._image

    def aspect(self):
        return self._aspect

    def aspect_ratio(self):
        return self._ratio

    def set_image(self, image):
        """Swap the displayed image; keeps the crop unless it must shrink."""
        try:
            self._image = QImage(image) if image is not None else QImage()
        except (TypeError, RuntimeError):
            self._image = QImage()
        self._refresh_ratio()
        # _fit_crop_to_ratio clamps too, and knows how to keep a locked
        # aspect intact while doing it.
        self._fit_crop_to_ratio()
        return not self._image.isNull()

    def set_crop(self, x, y, w, h):
        """Load a stored crop. Values are clamped, never re-shaped."""
        try:
            rect = QRectF(float(x), float(y), float(w), float(h))
        except (TypeError, ValueError):
            return False
        self._apply_crop(rect)
        return True

    def current_crop(self):
        return (round(self._crop.x(), 6), round(self._crop.y(), 6),
                round(self._crop.width(), 6), round(self._crop.height(), 6))

    def set_aspect(self, spec):
        """spec: a preset name, or a (w, h) tuple for a custom ratio."""
        name = "free"
        ratio = None
        if isinstance(spec, (tuple, list)) and len(spec) == 2:
            try:
                width = float(spec[0])
                height = float(spec[1])
            except (TypeError, ValueError):
                return False
            if width <= 0 or height <= 0:
                return False
            name, ratio = "custom", width / height
        else:
            name = str(spec or "free").strip()
            if name == "custom":
                ratio = self._ask_custom_ratio()
                if ratio is None:
                    return False        # cancelled: keep the old preset
                name = "custom"
            else:
                ratio = CropAspect.ratio(name, self._image.size()
                                         if not self._image.isNull()
                                         else None)
                if ratio is None and name not in ("free", "original"):
                    name, ratio = "free", None
        self._aspect = name
        self._ratio = ratio
        self._fit_crop_to_ratio()
        self._emit_changed()
        self.update()
        return True

    def reset(self):
        """Largest rect that still honours the active aspect."""
        rect = self._ratio_rect()
        self._apply_crop(rect)
        self._emit_changed()
        self.update()

    # ---- geometry -------------------------------------------------
    def _refresh_ratio(self):
        if self._aspect == "original":
            self._ratio = CropAspect.ratio(
                "original", self._image.size()
                if not self._image.isNull() else None)

    def _norm_ratio(self):
        """Active ratio expressed in NORMALIZED units (w/h)."""
        if not self._ratio:
            return None
        width = self._image.width()
        height = self._image.height()
        if width <= 0 or height <= 0:
            return None
        # pixel_ratio = (w_n * iw) / (h_n * ih)  ->  w_n/h_n = r * ih/iw
        return float(self._ratio) * float(height) / float(width)

    def _ratio_rect(self):
        """Rect of the active ratio filling the image as much as possible."""
        ratio = self._norm_ratio()
        if not ratio:
            return QRectF(0.0, 0.0, 1.0, 1.0)
        if ratio >= 1.0:
            width = 1.0
            height = width / ratio
        else:
            height = 1.0
            width = height * ratio
        width = _clamp(width, CROP_MIN, 1.0)
        height = _clamp(height, CROP_MIN, 1.0)
        return QRectF((1.0 - width) / 2.0, (1.0 - height) / 2.0,
                      width, height)

    def _fit_crop_to_ratio(self):
        """Squeeze the crop into the active ratio, around its centre."""
        ratio = self._norm_ratio()
        if not ratio:
            self._apply_crop(self._crop)
            return
        if self._crop.width() <= 0 or self._crop.height() <= 0:
            self._crop = self._ratio_rect()
            return
        centre = self._crop.center()
        width = self._crop.width()
        height = self._crop.height()
        if width / height > ratio:
            width = height * ratio
        else:
            height = width / ratio
        if min(width, height) < CROP_MIN:
            # Below the usable minimum: grow along the longer axis and
            # derive the other one, so the ratio survives. Clamping both
            # axes to CROP_MIN would silently break the aspect.
            if width >= height:
                width = max(width, CROP_MIN)
                height = width / ratio
            else:
                height = max(height, CROP_MIN)
                width = height * ratio
        if width > 1.0:
            width, height = 1.0, 1.0 / ratio
        if height > 1.0:
            width, height = ratio, 1.0
        if width > 1.0 or height > 1.0:
            # A ratio no rect can satisfy inside the image (only possible
            # with an extreme custom value); fall back to full frame.
            self._crop = self._ratio_rect()
            return
        x = _clamp(centre.x() - width / 2.0, 0.0, 1.0 - width)
        y = _clamp(centre.y() - height / 2.0, 0.0, 1.0 - height)
        self._crop = QRectF(x, y, width, height)

    def _apply_crop(self, rect):
        """Clamp into the image and enforce the minimum size."""
        width = _clamp(rect.width(), CROP_MIN, 1.0)
        height = _clamp(rect.height(), CROP_MIN, 1.0)
        x = _clamp(rect.x(), 0.0, 1.0 - width)
        y = _clamp(rect.y(), 0.0, 1.0 - height)
        self._crop = QRectF(x, y, width, height)

    def _image_rect(self):
        """Letterboxed widget rect the image is painted into."""
        area = self.rect()
        width = self._image.width()
        height = self._image.height()
        if width <= 0 or height <= 0:
            return QRectF(area)
        if area.width() <= 0 or area.height() <= 0:
            return QRectF(area)
        scale = min(area.width() / float(width),
                    area.height() / float(height))
        draw_w = width * scale
        draw_h = height * scale
        return QRectF(area.x() + (area.width() - draw_w) / 2.0,
                      area.y() + (area.height() - draw_h) / 2.0,
                      draw_w, draw_h)

    def crop_rect(self):
        """Crop rect in widget pixels (useful for tests and parents)."""
        area = self._image_rect()
        return QRectF(area.x() + self._crop.x() * area.width(),
                      area.y() + self._crop.y() * area.height(),
                      self._crop.width() * area.width(),
                      self._crop.height() * area.height())

    def _to_norm(self, pos):
        area = self._image_rect()
        if area.width() <= 0 or area.height() <= 0:
            return (0.0, 0.0)
        return ((pos.x() - area.x()) / area.width(),
                (pos.y() - area.y()) / area.height())

    def _handle_at(self, pos):
        rect = self.crop_rect()
        edge = float(_CROP_HANDLE_PX)
        near_left = abs(pos.x() - rect.left()) <= edge
        near_right = abs(pos.x() - rect.right()) <= edge
        near_top = abs(pos.y() - rect.top()) <= edge
        near_bottom = abs(pos.y() - rect.bottom()) <= edge
        in_x = rect.left() - edge <= pos.x() <= rect.right() + edge
        in_y = rect.top() - edge <= pos.y() <= rect.bottom() + edge
        if near_left and near_top:
            return "nw"
        if near_right and near_top:
            return "ne"
        if near_left and near_bottom:
            return "sw"
        if near_right and near_bottom:
            return "se"
        if near_left and in_y:
            return "w"
        if near_right and in_y:
            return "e"
        if near_top and in_x:
            return "n"
        if near_bottom and in_x:
            return "s"
        if rect.contains(pos):
            return "move"
        return None

    # ---- editing --------------------------------------------------
    def _emit_changed(self):
        try:
            self.cropChanged.emit(self.current_crop())
        except RuntimeError:
            pass

    def _ask_custom_ratio(self):
        text, ok = QInputDialog.getText(
            self, t("crop_aspect_title"), t("crop_aspect_prompt"),
            QLineEdit.EchoMode.Normal, self._custom_text)
        if not ok:
            return None
        ratio = CropAspect.parse(text)
        if ratio is None:
            msg_warning(self, t("crop_aspect_title"),
                        t("crop_aspect_invalid", text=text))
            return None
        self._custom_text = str(text).strip()
        return ratio

    def _nudge(self, dx, dy):
        rect = self._crop
        width = rect.width()
        height = rect.height()
        x = _clamp(rect.x() + dx, 0.0, 1.0 - width)
        y = _clamp(rect.y() + dy, 0.0, 1.0 - height)
        if x == rect.x() and y == rect.y():
            return
        self._crop = QRectF(x, y, width, height)
        self._emit_changed()
        self.update()

    def _resize_rect(self, handle, base, nx, ny):
        left = base.x()
        top = base.y()
        right = base.x() + base.width()
        bottom = base.y() + base.height()
        if "w" in handle:
            left = min(nx, right - CROP_MIN)
        if "e" in handle:
            right = max(nx, left + CROP_MIN)
        if "n" in handle:
            top = min(ny, bottom - CROP_MIN)
        if "s" in handle:
            bottom = max(ny, top + CROP_MIN)
        left = _clamp(left, 0.0, 1.0)
        right = _clamp(right, 0.0, 1.0)
        top = _clamp(top, 0.0, 1.0)
        bottom = _clamp(bottom, 0.0, 1.0)
        width = max(right - left, CROP_MIN)
        height = max(bottom - top, CROP_MIN)
        ratio = self._norm_ratio()
        if ratio:
            # Keep the ratio by growing the dragged axis, then pin the
            # edges the user is NOT dragging.
            if width / height > ratio:
                height = width / ratio
            else:
                width = height * ratio
            if "w" in handle:
                left = right - width
            elif "e" in handle:
                right = left + width
            else:
                centre = (left + right) / 2.0
                left, right = centre - width / 2.0, centre + width / 2.0
            if "n" in handle:
                top = bottom - height
            elif "s" in handle:
                bottom = top + height
            else:
                centre = (top + bottom) / 2.0
                top, bottom = centre - height / 2.0, centre + height / 2.0
            width = right - left
            height = bottom - top
            if width > 1.0:
                width, height = 1.0, 1.0 / ratio
            if height > 1.0:
                width, height = 1.0 * ratio, 1.0
            width = _clamp(width, CROP_MIN, 1.0)
            height = _clamp(height, CROP_MIN, 1.0)
            left = _clamp(left, 0.0, 1.0 - width)
            top = _clamp(top, 0.0, 1.0 - height)
        return QRectF(left, top, width, height)

    def _rect_from_anchor(self, ax, ay, nx, ny):
        width = abs(nx - ax)
        height = abs(ny - ay)
        ratio = self._norm_ratio()
        if ratio:
            if width / max(height, 1e-9) > ratio:
                height = width / ratio
            else:
                width = height * ratio
        width = _clamp(width, CROP_MIN, 1.0)
        height = _clamp(height, CROP_MIN, 1.0)
        x = ax if nx >= ax else ax - width
        y = ay if ny >= ay else ay - height
        return QRectF(_clamp(x, 0.0, 1.0 - width),
                      _clamp(y, 0.0, 1.0 - height), width, height)

    # ---- events ---------------------------------------------------
    def mousePressEvent(self, event):
        if self._image.isNull() or \
                event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = event.position()
        target = self._handle_at(pos)
        if target == "move":
            self._drag = {"mode": "move", "rect": QRectF(self._crop),
                          "start": self._to_norm(pos)}
        elif target:
            self._drag = {"mode": "resize", "handle": target,
                          "rect": QRectF(self._crop)}
        else:
            nx, ny = self._to_norm(pos)
            nx = _clamp(nx, 0.0, 1.0)
            ny = _clamp(ny, 0.0, 1.0)
            self._drag = {"mode": "new", "anchor": (nx, ny)}
            self._apply_crop(QRectF(nx, ny, CROP_MIN, CROP_MIN))
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            handle = self._handle_at(event.position())
            self.setCursor(self._cursors.get(handle,
                                             Qt.CursorShape.ArrowCursor))
            super().mouseMoveEvent(event)
            return
        nx, ny = self._to_norm(event.position())
        mode = self._drag.get("mode")
        if mode == "move":
            start = self._drag["start"]
            base = self._drag["rect"]
            x = _clamp(base.x() + (nx - start[0]), 0.0,
                       1.0 - base.width())
            y = _clamp(base.y() + (ny - start[1]), 0.0,
                       1.0 - base.height())
            self._apply_crop(QRectF(x, y, base.width(), base.height()))
        elif mode == "resize":
            self._apply_crop(self._resize_rect(self._drag["handle"],
                                               self._drag["rect"], nx, ny))
        else:
            ax, ay = self._drag["anchor"]
            self._apply_crop(self._rect_from_anchor(
                ax, ay, _clamp(nx, 0.0, 1.0), _clamp(ny, 0.0, 1.0)))
        self._emit_changed()
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if self._image.isNull():
            super().keyPressEvent(event)
            return
        key = event.key()
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        step = 10.0 if shift else 1.0
        width = max(1, self._image.width())
        height = max(1, self._image.height())
        dx = step / float(width)
        dy = step / float(height)
        if key == Qt.Key.Key_Left:
            self._nudge(-dx, 0.0)
        elif key == Qt.Key.Key_Right:
            self._nudge(dx, 0.0)
        elif key == Qt.Key.Key_Up:
            self._nudge(0.0, -dy)
        elif key == Qt.Key.Key_Down:
            self._nudge(0.0, dy)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.cropAccepted.emit(self.current_crop())
        elif key == Qt.Key.Key_Escape:
            self.cropCancelled.emit()
        elif key == Qt.Key.Key_R:
            self.reset()
        else:
            super().keyPressEvent(event)

    # ---- painting -------------------------------------------------
    def paintEvent(self, event):
        if self._image.isNull():
            return
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            area = self._image_rect()
            painter.drawImage(area, self._image,
                              QRectF(0.0, 0.0, float(self._image.width()),
                                     float(self._image.height())))
            rect = self.crop_rect()
            shade = QColor(0, 0, 0, 150)
            # Four bands instead of a composition mode: cheaper and it
            # never touches pixels inside the crop.
            self._band(painter, area.x(), area.y(), area.width(),
                       rect.y() - area.y(), shade)
            self._band(painter, area.x(), rect.bottom(), area.width(),
                       area.bottom() - rect.bottom(), shade)
            self._band(painter, area.x(), rect.y(),
                       rect.x() - area.x(), rect.height(), shade)
            self._band(painter, rect.right(), rect.y(),
                       area.right() - rect.right(), rect.height(), shade)
            grid_pen = QPen(QColor(255, 255, 255, 110))
            grid_pen.setWidth(1)
            painter.setPen(grid_pen)
            for i in (1, 2):
                fx = rect.left() + rect.width() * i / 3.0
                painter.drawLine(QPointF(fx, rect.top()),
                                 QPointF(fx, rect.bottom()))
                fy = rect.top() + rect.height() * i / 3.0
                painter.drawLine(QPointF(rect.left(), fy),
                                 QPointF(rect.right(), fy))
            border = QPen(QColor(255, 255, 255, 235))
            border.setWidth(2)
            painter.setPen(border)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect)
            half = _CROP_HANDLE_PX / 2.0
            painter.setPen(QPen(QColor(0, 0, 0, 170)))
            painter.setBrush(QColor(255, 255, 255, 240))
            for point in (rect.topLeft(),
                          QPointF(rect.center().x(), rect.top()),
                          rect.topRight(),
                          QPointF(rect.right(), rect.center().y()),
                          rect.bottomRight(),
                          QPointF(rect.center().x(), rect.bottom()),
                          rect.bottomLeft(),
                          QPointF(rect.left(), rect.center().y())):
                painter.drawRect(QRectF(point.x() - half, point.y() - half,
                                        float(_CROP_HANDLE_PX),
                                        float(_CROP_HANDLE_PX)))
        except Exception as e:
            logger.debug(f"crop overlay paint failed: {e}")
        finally:
            painter.end()

    @staticmethod
    def _band(painter, x, y, width, height, color):
        if width <= 0 or height <= 0:
            return
        painter.fillRect(QRectF(x, y, width, height), color)


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
