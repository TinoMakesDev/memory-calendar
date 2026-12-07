"""paths, logging, domain constants and hotkey tables.

Part of Memory Calendar. See ARCHITECTURE.md for the layer order.
Generated from the v2 monolith; keep changes inside this layer's responsibility.
"""
"""Memory Calendar - a desktop photo/calendar manager."""
import sys, os, re, io, json, datetime, shutil, hashlib, logging, platform
import sqlite3  # [V2-STORAGE]
import zlib  # [V2]
import math  # [V2]
import base64  # [V2] stdlib, ships with CPython on every target OS
import subprocess, time, copy, contextlib, stat, tempfile, threading, functools
from pathlib import Path
from logging.handlers import RotatingFileHandler

# [PATCH-1.1-FIX6-01]
import faulthandler
try:
    if sys.stderr is not None:
        faulthandler.enable()
except Exception:
    pass

try:
    import cv2  # optional: video preview; photos work without it
except ImportError:
    cv2 = None
from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIF_SUPPORT = True
except ImportError:
    HEIF_SUPPORT = False

# xxhash removed 

# unused imports removed 
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QGraphicsView, QGraphicsScene, QGraphicsTextItem, QGraphicsItem,
    QListWidget, QListWidgetItem, QFileDialog, QMessageBox, QLabel,
    QAbstractItemView, QAbstractSpinBox, QProgressBar, QStackedWidget, QMenu,
    QTextBrowser, QTextEdit, QPlainTextEdit,
    QDialog, QComboBox, QInputDialog, QFrame,
    QTabWidget, QCheckBox, QSpinBox, QLineEdit, QDialogButtonBox,
    QKeySequenceEdit,
    # [PATCH-1.1-FIX7-01]
    QScrollArea, QGridLayout,
    QRubberBand,
    QProgressDialog,
    # [V2] model/view gallery, crop editor, map and album export
    QListView, QStyledItemDelegate, QStyle, QTableView, QHeaderView,
    QSplitter,
)
from PySide6.QtCore import (
    Qt, QThread, Signal, QMimeData, QUrl, QSize, QThreadPool, QRunnable, Slot,
    QObject, QPoint, QPointF, QRectF, QTimer, QRect, QEventLoop,
    QCoreApplication,
    # [V2]
    QEvent, QAbstractListModel, QModelIndex, QAbstractTableModel,
)
from PySide6.QtGui import (
    QImageReader, QDrag, QPainter, QColor, QPixmap, QWheelEvent,
    QDesktopServices, QImage, QIcon, QShortcut, QKeySequence, QFont, QPen,
    QMouseEvent, QPainterPath, QPolygonF, QAction,
    # [V2]
    QTransform, QFontMetrics, QPdfWriter, QPageSize, QPageLayout,
)


# ============================================================
#                       UTILITIES
# ============================================================
# suppress_stderr is called from concurrent video workers (up to 4
# simultaneously - _VIDEO_SEMAPHORE(4) does not serialize stderr dance).
# attempted "lock only the dup2 dance, not the yield" but implemented
# per-worker save/restore, which is broken under concurrency:
#   A: orig_A = dup(2) [real]; dup2(devnull, 2)
#   B: orig_B = dup(2) [devnull!]; dup2(devnull, 2)  -> dup of devnull
#   A exits: dup2(orig_A, 2) -> stderr=real
#   B exits: dup2(orig_B, 2) -> stderr=devnull FOREVER
# Effect: logging.StreamHandler dies for the rest of the session. Only
# visible when running from source (GUI builds with --noconsole have
# sys.stderr=None, early-return). Reproducible on first video-gallery
# scroll. Fix: refcount - first entrant saves the real fd, last exiter
# restores it. Lock still held only during fd dance, not across yield.
_STDERR_LOCK = threading.Lock()
_STDERR_COUNT = 0
_STDERR_ORIGINAL = None


@contextlib.contextmanager
def suppress_stderr():
    global _STDERR_COUNT, _STDERR_ORIGINAL
    # guard sys.stderr None (--noconsole) and non-fileno stderr.
    if sys.stderr is None:
        yield
        return
    try:
        stderr_fileno = sys.stderr.fileno()
    except (OSError, ValueError, AttributeError, io.UnsupportedOperation):
        yield
        return
    # refcounted suppression. Only the first entrant saves the real
    # fd and opens devnull; only the last exiter restores it. This is
    # what 's comment promised but did not implement.
    suppressed_ok = False
    with _STDERR_LOCK:
        if _STDERR_COUNT == 0:
            try:
                _STDERR_ORIGINAL = os.dup(stderr_fileno)
                devnull = os.open(os.devnull, os.O_WRONLY)
                try:
                    os.dup2(devnull, stderr_fileno)
                finally:
                    try:
                        os.close(devnull)
                    except OSError:
                        pass
                suppressed_ok = True
            except OSError:
                # Roll back: close any partially-created fds.
                if _STDERR_ORIGINAL is not None:
                    try:
                        os.close(_STDERR_ORIGINAL)
                    except OSError:
                        pass
                    _STDERR_ORIGINAL = None
                suppressed_ok = False
        else:
            # Already suppressed by an earlier worker - just bump refcount.
            suppressed_ok = True
        if suppressed_ok:
            _STDERR_COUNT += 1
    if not suppressed_ok:
        yield
        return
    try:
        yield
    finally:
        with _STDERR_LOCK:
            _STDERR_COUNT -= 1
            if _STDERR_COUNT == 0 and _STDERR_ORIGINAL is not None:
                try:
                    os.dup2(_STDERR_ORIGINAL, stderr_fileno)
                except OSError:
                    pass
                try:
                    os.close(_STDERR_ORIGINAL)
                except OSError:
                    pass
                _STDERR_ORIGINAL = None


def _get_data_dir() -> Path:
    try:
        home = Path.home()
        system = platform.system()
        if system == "Windows":
            base = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        elif system == "Darwin":
            base = home / "Library" / "Application Support"
        else:
            _xdg = os.environ.get("XDG_DATA_HOME")
            if _xdg:
                try:
                    _xp = Path(_xdg)
                    if not _xp.is_absolute():
                        _xdg = None
                except Exception:
                    _xdg = None
            base = Path(_xdg) if _xdg else (home / ".local" / "share")
        d = base / "MemoryCalendar"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except Exception:
        d = Path(tempfile.gettempdir()) / "MemoryCalendar"
        d.mkdir(parents=True, exist_ok=True)
        return d


DATA_DIR = _get_data_dir()
CONFIG_FILE = DATA_DIR / "config.json"
DEFAULT_CACHE_DIR = DATA_DIR / "thumb_cache"
TRASH_DIR = DATA_DIR / "trash"
TRASH_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR = DATA_DIR / "calendar_backups"  # 
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_KEEP = 20  # retention
LOG_DIR = DATA_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

_log_file = LOG_DIR / "app.log"
_fh = RotatingFileHandler(_log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
_fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
# stderr guard - PyInstaller --noconsole has None stderr
_log_handlers = [_fh]
if sys.stderr is not None:
    _log_handlers.insert(0, logging.StreamHandler())
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=_log_handlers)
logger = logging.getLogger("memory_calendar")


def _notify_bridge(which):
    """Re-publish replaced module globals after a runtime change."""
    import sys

    bridge_module = sys.modules.get("memory_calendar.bridge")
    if bridge_module is not None and getattr(bridge_module, "MODULES", None):
        bridge_module.sync_from(which)


def _notify_bridge(which):
    """Re-publish replaced module globals after a runtime change.

    Theme colours, the trash folder and the UI font are reassigned rather
    than mutated, so every layer must be told; without this a module keeps
    the value it imported at start-up.
    """
    import sys

    bridge_module = sys.modules.get("memory_calendar.bridge")
    if bridge_module is not None and getattr(bridge_module, "MODULES", None):
        bridge_module.sync_from(which)


def set_trash_dir(new_path):
    """switch the trash folder at runtime.

    Returns True on success. On failure (bad path, permissions,
    disk error) TRASH_DIR is left unchanged and False is returned --
    the caller must keep the old value and report via status bar.
    """
    global TRASH_DIR
    try:
        # NB-31: reject empty/dot/root/non-absolute paths.
        # Empty string -> Path(".") -> clean_trash() would iterdir()
        # in CWD and could unlink unrelated *.jpg. Root path
        # ("/", "C:\\") -> mkdir(exist_ok=True) passes, but
        # move_to_trash then fails on every file (PermissionError),
        # and clean_trash would iterdir() over the whole drive.
        # Non-absolute -> depends on CWD, unpredictable.
        # Real foot-gun demonstrated by user test: setting trash
        # to DATA_DIR root (C:\\...\\MemoryCalendar) or Documents
        # would let clean_trash purge unrelated files by retention.
        if new_path is None:
            logger.warning("set_trash_dir: None rejected")
            return False
        _s = str(new_path).strip()
        if not _s or _s in (".", ".."):
            logger.warning(
                f"set_trash_dir: empty/dot rejected: {new_path!r}")
            return False
        p = Path(_s)
        if not p.is_absolute():
            logger.warning(
                f"set_trash_dir: non-absolute rejected: {new_path!r}")
            return False
        # (P1): resolve() to catch .. and symlink-to-root
        try:
            p = p.resolve()
        except Exception:
            pass
        if p.parent == p:
            logger.warning(
                f"set_trash_dir: root path rejected: {new_path!r}")
            return False
        p.mkdir(parents=True, exist_ok=True)
        TRASH_DIR = p
        logger.info(f"trash_dir set to {p}")
        _notify_bridge("core")
        return True
    except Exception as e:
        logger.warning(f"set_trash_dir failed ({new_path}): {e}")
        return False


PRIO_FOLDER = "folder"
PRIO_EXIF = "exif"
PRIO_CTIME = "ctime"
PRIO_MTIME = "mtime"
# [PATCH-1.1-FIX2-01]
DEFAULT_PRIORITY = [PRIO_FOLDER, PRIO_MTIME, PRIO_EXIF, PRIO_CTIME]
_VALID_PRIO_ITEMS = frozenset((PRIO_FOLDER, PRIO_EXIF, PRIO_CTIME, PRIO_MTIME))


def _sanitize_priority_list(plist):
    """(NB-28): validate priority elements, not just list-ness.

    A corrupted JSON like "priority": [1, 2, 3] or [null, null] would
    pass isinstance(list) but make get_file_date iterate non-matching
    items -> scan returns 0 files ("library vanished" appearance; files
    on disk are intact). This helper:
      - keeps only whitelisted tokens + custom:* strings
      - falls back to DEFAULT_PRIORITY when nothing valid remains
    """
    if not isinstance(plist, list):
        return list(DEFAULT_PRIORITY)
    valid = [p for p in plist
             if isinstance(p, str)
             and (p in _VALID_PRIO_ITEMS or p.startswith("custom:"))]
    return valid if valid else list(DEFAULT_PRIORITY)
VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".webm")
VALID_EXTS = frozenset((".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".bmp", ".tiff")) | frozenset(VIDEO_EXTS)
VALID_EXTS_TUPLE = tuple(VALID_EXTS)
# MONTHS/WEEKDAYS removed - use month_name()/weekday_name()
SKIP_DIRS = {"$recycle.bin", "system volume information", ".thumbnails",
             "@eadir", "__macosx", ".cache", ".local", "node_modules"}

# platform detection + hotkey registry (skeleton).
# Used by hotkey editor. Defined now so module-level helpers
# (default_hotkey, resolved_hotkey) can compile and be imported
# for without another refactor.
BETA_PLATFORM = platform.system() in ("Darwin", "Linux")

# [PATCH-1.1-FIX11-NB138] File-menu shortcuts not rebindable
RESERVED_SHORTCUTS = {"Ctrl+O", "Ctrl+Q", "Ctrl+,"}

HOTKEY_ACTIONS = {
    # app context - MainWindow, ApplicationShortcut
    "undo":         {"label": "hk_undo",         "default": "Ctrl+Z",       "ctx": "app"},
    "redo":         {"label": "hk_redo",         "default": "Ctrl+Shift+Z", "ctx": "app"},
    "redo_alt":     {"label": "hk_redo_alt",     "default": "Ctrl+Y",
                     "platform_defaults": {"darwin": ""}, "ctx": "app"},
    "copy":         {"label": "hk_copy",         "default": "Ctrl+C",       "ctx": "app"},
    "cut":          {"label": "hk_cut",          "default": "Ctrl+X",       "ctx": "app"},
    "paste":        {"label": "hk_paste",        "default": "Ctrl+V",       "ctx": "app"},
    "delete":       {"label": "hk_delete",       "default": "Del",
                     "platform_defaults": {"darwin": "Backspace"}, "ctx": "app"},
    "select_all":   {"label": "hk_select_all",   "default": "Ctrl+A",       "ctx": "app"},
    "remove_event": {"label": "hk_remove",       "default": "Ctrl+R",       "ctx": "app"},
    # ratings: 1-5 assign, 0 clears. Bound per-candidate because some
    # keyboard layouts need the plain digit while others want it combined.
    "rating_1":     {"label": "hk_rating_1",     "default": "1",            "ctx": "app"},
    "rating_2":     {"label": "hk_rating_2",     "default": "2",            "ctx": "app"},
    "rating_3":     {"label": "hk_rating_3",     "default": "3",            "ctx": "app"},
    "rating_4":     {"label": "hk_rating_4",     "default": "4",            "ctx": "app"},
    "rating_5":     {"label": "hk_rating_5",     "default": "5",            "ctx": "app"},
    "rating_0":     {"label": "hk_rating_0",     "default": "0",            "ctx": "app"},
    "assign_event": {"label": "hk_assign",       "default": "Ctrl+E",       "ctx": "app"},
    # widget context - ImageViewer, WidgetWithChildrenShortcut
    "prev_image":   {"label": "hk_prev",         "default": "Left",         "ctx": "widget"},
    "next_image":   {"label": "hk_next",         "default": "Right",        "ctx": "widget"},
    "close_viewer": {"label": "hk_close",        "default": "Esc",          "ctx": "widget"},
}


def _platform_key():
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("win"):
        return "windows"
    return "linux"


def _default_hotkey(action_id, profile=None):
    spec = HOTKEY_ACTIONS[action_id]
    plat = profile if profile in ("windows", "darwin", "linux") else _platform_key()
    return spec.get("platform_defaults", {}).get(plat, spec["default"])


def _resolved_hotkey(config, action_id):
    # (C1+C3): defensive guard for corrupted config.
    # Callers include SettingsWidget.__init__ / setup_shortcuts,
    # both run before any user interaction -- crash here means
    # the app never opens.
    overrides = config.get("hotkeys")
    if not isinstance(overrides, dict):
        overrides = {}
    _v = overrides.get(action_id)
    if isinstance(_v, str):
        return _v
    profile = config.get("hotkey_profile", "auto")
    if profile == "auto":
        profile = None
    return _default_hotkey(action_id, profile)


def _system_font_family():
    """native font per platform. Empty string = Qt system default."""
    if platform.system() == "Windows":
        return "Segoe UI"
    if platform.system() == "Darwin":
        return ".AppleSystemUIFont"
    # [PATCH-1.1-FIX11-NB111] Linux: real system font
    try:
        from PySide6.QtGui import QFontDatabase, QFont
        _fam = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()
        if _fam:
            return _fam
    except Exception:
        pass
    try:
        return QFont().family() or ""
    except Exception:
        return ""

FONT_FAMILY = _system_font_family()  # per-platform system font

# video semaphore - cap concurrent cv2.VideoCapture threads
_VIDEO_SEMAPHORE = threading.Semaphore(4)

ROLE_FILEPATH = Qt.ItemDataRole.UserRole
ROLE_LOADED = Qt.ItemDataRole.UserRole + 1

# NB-115: module-level cache-filename patterns. Previously every
# call site recompiled them (Python caches by pattern string, but
# explicit module constants are cleaner and easier to grep).
_CACHE_FILENAME_RE = re.compile(r"^(q_)?[0-9a-f]{40}[.]jpg$")
_QUAD_CACHE_FILENAME_RE = re.compile(r"^q_[0-9a-f]{40}[.]jpg$")

# NB-110: minimum on-disk file count for the auto-backup drop
# threshold. Tiny drop (5 -> 4) is 20% but only 1 file; do not
# bother with a backup. Same for cal / cat split counters.
_MIN_BACKUP_THRESHOLD = 20


# ============================================================
#                     i18n SYSTEM
# ============================================================
DEFAULT_LANGUAGE = {
    "app_title": "Memory Calendar",
    "brand": "Memory Calendar",
    "nav_calendar": "Calendar",
    "nav_all_media": "All Media",
    "nav_organize": "Organize",
    "nav_manage": "Manage",
    "nav_settings": "Settings",
    "nav_help": "Help",
    "nav_about": "About",
    "support_telegram": "Telegram",
    "support_telegram_tip": "Join the community",
    "support_lava": "Lava.top",
    "support_lava_tip": "Subscriptions and commercial licenses",
    "support_donate": "Donate",
    "support_donate_tip": "Support the project - optional, never required",
    "toolbar_add_folder": "Add folder",
    "toolbar_view_days": "View: Days",
    "toolbar_view_months": "View: Months",
    "toolbar_view_years": "View: Years",
    "toolbar_view_events": "View: Events",
    "toolbar_view_duplicates": "View: Duplicates",
    "toolbar_rescan": "Find duplicates again",
    "toolbar_paste": "Paste",
    "toolbar_cancel": "Cancel",
    "btn_back": "Back",
    "btn_close": "Close",
    "btn_undo": "Undo",
    "btn_redo": "Redo",
    "btn_cut": "Cut",
    "btn_copy": "Copy",
    # [PATCH-1.1-07a]
    "btn_delete": "Delete",
    "btn_export_media": "Export Media",
    "btn_delete_dups": "Delete duplicates",
    "btn_rotate_left": "Left",
    "btn_rotate_right": "Right",
    "btn_event": "Event",
    "sort_label": "Sort:",
    "sort_name": "By name",
    "sort_date": "By date",
    "sort_photos_first": "Photos first",
    "sort_videos_first": "Videos first",
    "scroll_top": "Top",
    "scroll_bottom": "Bottom",
    "gallery_title": "Gallery",
    "gallery_duplicates_title": "Duplicates - {n} groups",
    "status_ready": "Ready",
    "status_scanning": "Scanning... {cur} of {total}",
    "status_found": "Done. Files: {total} (duplicates: {dups})",
    "status_nothing_undo": "Nothing to undo",
    "status_nothing_redo": "Nothing to redo",
    "status_undo_done": "Action undone",
    "status_redo_done": "Action redone",
    "status_copied": "Copied: {n}",
    "status_cut": "Cut: {n}",
    "status_no_selection": "No file selected",
    "status_analyzing": "Analyzing files for duplicates...",
    "status_files_added": "Files added to event: {name}",
    "status_removed_from_event": "Removed from event: {n}",
    "menu_open": "Open",
    "menu_show_in_folder": "Show in folder",
    "menu_assign_event": "Assign event",
    "menu_assign_event_many": "Assign event to {n} photo(s)...",
    "menu_remove_event_many": "Remove from event ({n})",
    "menu_copy": "Copy (Ctrl+C)",
    "menu_cut": "Cut (Ctrl+X)",
    "menu_delete": "Delete (Del)",
    "menu_rotate_left": "Rotate left",
    "menu_rotate_right": "Rotate right",
    "menu_assign_event_sc": "Assign event (Ctrl+E)",
    "menu_remove_from_event": "Remove from event",
    "confirm_delete": "Delete",
    "confirm_delete_file": "Delete this file? (Ctrl+Z to undo)",
    "confirm_delete_files": "Delete {n} file(s)? (Ctrl+Z to undo)",
    "confirm_delete_files_event": "This deletes {n} file(s) PHYSICALLY (to Trash) and removes them from the event.\n\nTo only remove files from this event without deleting them, cancel and use Ctrl+R or the context menu item \"Remove from event\".\n\nContinue with deleting the files?",
    "confirm_delete_dups": "Delete {n} extra copies?\nExactly one file per group will remain.",
    "confirm_delete_dups_partial": "Delete {n} selected file(s)? (Ctrl+Z to undo)",
    "confirm_overwrite": "Overwrite?",
    "confirm_overwrite_body": "{name} already exists.\nReplace?",
    "confirm_clear_cal": "Clear the CURRENT calendar?",
    "confirm_delete_cal": "Delete calendar '{name}'? (Files remain)",
    "confirm_delete_event": "Delete event '{name}'? (Files remain)",
    "confirm_exit": "Are you sure you want to quit?",
    "error_title": "Error",
    "error_rotate": "Could not rotate: {err}",
    "error_delete": "Could not delete: {err}\nFile may be open in another program.",
    "error_partial_delete": "Failed to delete {n} files. They may be open in another program.",
    "error_paste": "Could not paste {path}: {err}",
    "error_load": "Could not load: {err}",
    "error_no_dups_group": "No extra copies in this group.",
    "error_calendar_empty": "Calendar is empty - nothing to export.",
    "error_invalid_format": "Format must contain at least one of Y, M, D.",
    "info_dups_none": "No duplicates found.",
    "info_dups_found": "{n} duplicate group(s) found",
    "info_dups_all_gone": "All duplicates deleted!",
    "info_no_more_dups": "No more duplicates.",
    "info_cache_cleared": "Cache files removed: {n}",
    "info_done": "Done",
    "warn_scan_running": "Scanning is already running.",
    "title_scan_running": "Please wait",
    "title_assign_event": "Assign event",
    "label_existing_events": "Existing events:",
    "label_new_event": "Or enter a new name:",
    "placeholder_new_event": "New event name",
    "hint_assign_event": "If the field above is filled, a new event will be created.\nIf empty, the selected one is used.",
    "title_new_calendar": "New calendar",
    "title_rename_calendar": "Rename calendar",
    "title_import_calendar": "Import",
    "label_calendar_name": "Enter name:",
    "label_rename_calendar": "New name for \"{old}\":",
    "label_import_calendar": "Calendar name:",
    "title_save_calendar": "Save calendar",
    "title_new_event": "New event",
    "title_rename_event": "Rename event",
    "label_event_name": "Name:",
    "label_event_new_name": "New name:",
    "title_new_format": "New format",
    "label_format_hint": "Format tokens: YYYY, YY, MM, M, DD, D.\nExamples: YYYY.MM.DD or YY_MM_DD",
    "title_language": "Language",
    "settings_title": "Settings",
    "settings_priority_desc": "Drag priorities up/down - the first source with a valid date wins.",
    "settings_add_format": "Add custom folder format",
    # [PATCH-1.1-FIX2-08a]
    "settings_remove_format": "Remove selected format",
    # [PATCH-1.1-FIX3-A]
    "btn_force_resort": "Re-sort dates from priority",
    "btn_force_resort_tip": "Recompute each photo date using the date priority (EXIF, file date, folder name) and move it to the matching day",
    "toolbar_rescan_tip": "Scan the current calendar again for files with identical content and rebuild duplicate groups",
    "settings_cache_box": "<b>Preview cache</b>",
    "settings_cache_path": "Path:",
    "settings_cache_change": "Change folder",
    "settings_cache_auto": "Auto-clean cache every",
    "settings_cache_days": " days",
    "settings_cache_size": "Used: {size:.1f} MB",
    "settings_cache_clear": "Clear cache now",
    "settings_display_box": "<b>Display & behavior</b>",
    "settings_dups_per_row": "Duplicate groups per row:",
    "settings_undo_limit": "Undo history depth (Ctrl+Z):",
    "settings_safe_delete": "Safe delete: default 'No' above",
    "settings_safe_files": " file(s)",
    "settings_trash_box": "<b>Trash (deleted files)</b>",
    "settings_trash_path": "Folder:",
    "settings_trash_change": "Change folder",
    "settings_trash_retention": "Keep deleted files for",
    "settings_safe_media_add": "Safe media add: block UI above",
    "settings_safe_media_files": " media file(s)",
    "settings_bg_previews": "Generate previews in background",
    "settings_ask_relink": "When opening a calendar: check for missing files and offer to relink",
    "settings_export_events": "Export events (JSON)",
    "settings_import_events": "Import events (JSON)",
    "btn_apply_priority": "Applying priority",
    "btn_apply_priority_msg": "Please wait while files are re-sorted...",
    "status_bg_previews": "Background previews: {done} / {total}",
    "status_bg_complete": "Background preview generation complete.",
    "status_bg_generated": "Background previews: {n} generated",
    "status_counting_previews": "Counting previews...",
    "status_export_media": "Exported {n} file(s).",
    "status_import_events": "Imported {n} file(s) into events.",
    "status_no_matching_files": "No matching files found in the selected folder.",
    "info_import_events_none": "No new events to import.",
    "title_missing_detected": "Missing files detected",
    "confirm_missing_detected": "Some files in calendar '{name}' are missing.\n\nDo you want to find the folder with the missing files and relink, or remove them?",
    "dialog_scanning_title": "Adding media files",
    "dialog_scanning_body": "Please wait while media files are being added to the calendar...",
    "status_wait_scan": "Please wait - scan in progress",
    "status_scan_cancelled": "Scan cancelled",
    "settings_trash_hint": "Deleted files are moved here instead of being permanently removed (Ctrl+Z restores them). Do NOT point this inside your photo library - trashed files may be re-scanned as if they were originals.",
    "title_trash_warning": "Trash folder",
    "warn_trash_folder": "Use this folder for trash?\n\nAuto-cleanup removes ONLY files created by Memory Calendar (name pattern: mc_<timestamp>_<filename>.<ext>) that are older than the retention period. Any other files in this folder will be left untouched.\n\nRecommendation: do NOT select a folder containing important or irreplaceable files. Use a dedicated empty folder.\n\nContinue with this folder?",
    "settings_theme": "Theme:",
    "settings_theme_light": "Light",
    "settings_theme_dark": "Dark gray",
    "settings_lang_box": "<b>Language</b>",
    "settings_lang_load": "Load language (JSON)",
    "settings_lang_export": "Export language template",
    "settings_lang_reset": "Reset to English",
    "settings_lang_current": "Current language: {name}",
    "settings_share_box": "<b>Share calendar</b>",
    "settings_share_hint": "Export the current calendar to JSON. Share it together with your photos so others can import without rescanning.",
    "settings_share_export": "Export current calendar (JSON)",
    "settings_share_import": "Import calendar (JSON)",
    "settings_data_box": "<b>Data safety</b>",
    # [PATCH-1.1-05b]
"settings_data_hint": "If external drives are disconnected, calendar entries become 'missing'. Do not auto-remove them - reconnect the drive first. \"Remove missing entries\" purges calendar entries whose files are gone; it does NOT relink to a new folder.",
    # [PATCH-1.1-05a]
"settings_find_missing": "Remove missing entries",
    "settings_restore_backup": "Restore from backup",
    "info_no_missing_files": "No missing files found.",
    "title_clean_missing": "Clean missing files",
    "confirm_clean_missing": "{total} file(s) in calendar(s) no longer exist on disk.\nRemove these entries? (Files on disk are not touched.)",
    # [PATCH-1.1-FIX2-04a]
    "status_cleaned_missing": "Removed {n} missing entries",
    "title_relink": "Relink missing files",
    "confirm_relink": "Do you want to find the folder with the missing files?\n\nOtherwise, the missing entries will be removed from the calendar.",
    "relink_select_folder": "Select the NEW folder where the files are now located:",
    "relink_success": "Relinked {n} file(s).",
    "status_finding_missing": "Finding missing files...",
    "relink_ambiguous": "{n} file(s) skipped - multiple files with the same name were found in the selected folder. Rename duplicates or relink them manually.",
    "status_applying_language": "Applying language\u2026",
    "status_rebuilding_settings": "Rebuilding Settings\u2026",
    "status_rebuilding_manager": "Rebuilding Manager\u2026",
    "status_finalizing": "Finalizing\u2026",
    "info_no_backups": "No backups available.",
    "title_restore_backup": "Restore from backup",
    "label_restore_backup": "Select backup to restore:",
    "confirm_restore_body": "Restore '{name}'? Current calendars will be replaced.",
    "info_restore_done": "Backup restored.",
    "backup_item_v2": "{name} - library, {files} files, {calendars} calendars",
    "backup_item_v1": "{name} - v1 JSON, {files} files",
    "error_restore_invalid": "This backup is damaged or has an unsupported format.",
    "migration_failed_title": "Library could not be converted",
    "migration_failed_body": "Memory Calendar could not convert the old calendar_data.json into the new library database.\n\n{error}\n\nYour original file was left untouched, and a copy was saved next to it. The app will start with an empty library. Please report this with logs/app.log.",
    "migration_done": "Library converted: {n} files. Your old calendar_data.json is kept as a backup.",
    "empty_state_title": "Your calendar is ready.",
    "empty_state_body": "Add a folder or drop photos here to get started.",
    "all_media_title": "All Media - {n} files",
    "all_media_empty": "No media in the library yet.",
    "event_title": "{name} - {n} files",
    "event_empty": "Event '{name}' has no files yet.",
    "group_undated": "Undated",
    "btn_crop": "Crop",
    "btn_crop_tip": "Crop without changing the file — reversible",
    "btn_reset_edits": "Reset edits",
    "btn_reset_edits_tip": "Remove rotation and crop for this file",
    "btn_slideshow": "Slideshow",
    "btn_slideshow_tip": "Play photos fullscreen (Space)",
    "rating_label": "Rating (0-5, 0 clears)",
    "crop_title": "Crop - {name}",
    "crop_aspect_label": "Aspect ratio:",
    "crop_apply_aspect": "Apply Aspect Ratio",
    "crop_reset": "Reset",
    "crop_apply": "Apply",
    "crop_hint": "Drag the handles, arrows nudge, Enter applies, Esc cancels",
    "status_rotated": "Rotated (not saved to the file): {name}",
    "status_edits_reset": "Edits reset: {name}",
    "status_crop_applied": "Crop applied (not saved to the file): {name}",
    "status_rating_set": "Rating {rating} set for {n} file(s)",
    "status_rating_cleared": "Rating cleared for {n} file(s)",
    "hk_rating_1": "Rating 1",
    "hk_rating_2": "Rating 2",
    "hk_rating_3": "Rating 3",
    "hk_rating_4": "Rating 4",
    "hk_rating_5": "Rating 5",
    "hk_rating_0": "Clear rating",
    "btn_album": "Export photos",
    "btn_album_tip": "Export these photos as a themed HTML page or a PDF",
    "btn_cancel": "Cancel",
    "menu_copy_path": "Copy path",
    "menu_reset_crop": "Reset crop (keep rotation and colour)",
    "status_crop_reset": "Crop reset for {n} photo(s)",
    "album_include_crop": "Export with crop and rotation",
    "album_include_crop_tip": "Apply the crop and rotation stored in the library",
    "album_include_adjustments": "Export with colour adjustments",
    "album_include_adjustments_tip": "Apply brightness, contrast, colour temperature and the other adjustments",
    "menu_rating": "Rating",
    "menu_rating_clear": "Clear rating",
    "menu_rating_n": "{n} star(s)",
    "slideshow_need_selection": "Select a photo first, then press Space to play",
    "album_dialog_title": "Export album",
    "album_dialog_count": "{n} photos will be exported",
    "album_field_format": "Format",
    "album_format_html": "Web page (HTML)",
    "album_format_pdf": "PDF document",
    "album_field_theme": "Theme",
    "album_field_title": "Album title",
    "album_field_columns": "Columns",
    "album_field_folder": "Destination folder",
    "album_include_dates": "Show capture dates",
    "album_include_names": "Show file names",
    "album_include_ratings": "Show star ratings",
    "album_include_gps": "Show GPS coordinates",
    "album_gps_tip": "Coordinates can reveal where the photos were taken",
    "album_rendered": "Export with my edits",
    "album_rendered_tip": "Off = copy the original files unchanged",
    "album_browse": "Choose folder...",
    "album_export": "Export",
    "album_started": "Exporting album...",
    "album_done": "Album exported.",
    "album_done_body": "Saved to:\n{path}",
    "nav_map": "Map",
    "map_page_title": "Photo map",
    "map_refresh": "Refresh map",
    "map_status": "{n} places, {cities} cities",
    "settings_show_tutorial": "Show the guided tour",
    "menu_fullscreen": "Fullscreen",
    "settings_empty_placeholders": "Show placeholders for days without photos",
    "settings_dnd_crop": "When dragging photos out: apply crop and rotation",
    "settings_dnd_crop_tip": "Creates a temporary rendered copy for the drag; the library file is untouched",
    "settings_dnd_adjustments": "When dragging photos out: apply colour adjustments",
    "settings_dnd_adjustments_tip": "Temporary rendered copy only; the original file is never modified",
    "settings_map_collage": "Photos in the map preview collage",
    "settings_map_collage_tip": "From 1 to 12 photos; the cluster list still opens in the viewer",
    "map_prev_page": "Prev 4",
    "map_next_page": "Next 4",
    "settings_map_max_zoom": "Max zoom",
    "settings_map_max_zoom_tip": "Upper zoom limit for the offline map (128–4096)",
    "placeholder_empty": "No photos",
    "filter_calendar_all": "All calendars",
    "filter_date_from": "From",
    "filter_date_to": "To",
    "filter_date_tip": "Filter by capture date (yyyy-mm-dd)",
    "map_loading": "Building the map...",
    "map_gps_scan": "Reading GPS data: {done}/{total}",
    "map_gps_found": "GPS coordinates found for {n} photos",
    "scan_progress_count": "{cur} of {total} files",
    "scan_progress_scanning": "Scanning...",
    "btn_edit_photo": "Adjust",
    "btn_edit_photo_tip": "Brightness, contrast, colour and sharpness",
    "edit_dialog_title": "Adjust photo",
    "edit_preset_label": "Preset",
    "edit_preset_custom": "Custom",
    "edit_save_preset": "Save preset",
    "edit_preset_name": "Preset name:",
    "edit_reset": "Reset",
    "edit_apply": "Apply",
    "edit_apply_to_selection": "Apply to all {n} selected photos",
    "edit_hint": "Adjustments are stored in the library. The original file is never modified.",
    "edit_preview_failed": "Preview is not available for this file.",
    "edit_field_brightness": "Brightness",
    "edit_field_contrast": "Contrast",
    "edit_field_saturation": "Saturation",
    "edit_field_temperature": "Temperature",
    "edit_field_tint": "Tint",
    "edit_field_highlights": "Highlights",
    "edit_field_shadows": "Shadows",
    "edit_field_whites": "Whites",
    "edit_field_sharpness": "Sharpness",
    "settings_slideshow_interval": "Slideshow interval:",
    "settings_default_crop": "Default crop ratio:",
    "menu_tutorial": "Show tutorial",
    "menu_view": "View",
    "search_focus": "Search",
    "empty_state_hint": "Supported: JPG, PNG, HEIC, WEBP, TIFF, MP4, MOV, AVI",
    "tutorial_step_of": "Step {cur} of {total}",
    "tutorial_next": "Next",
    "tutorial_back": "Back",
    "tutorial_skip": "Skip",
    "tutorial_finish": "OK",
    "tutorial_dont_show": "Don't show this again",
    "welcome_title": "Welcome to Memory Calendar",
    "welcome_body": "Your photos stay on this computer - nothing is uploaded.",
    "welcome_body2": "A 60-second tour shows where everything lives. You can start it later from Help.",
    "welcome_start": "Show me around",
    "welcome_later": "I'll explore on my own",
    "tutorial_s1_title": "1. Add your photos",
    "tutorial_s1_body": "Click Add folder to scan a folder and all of its subfolders, or just drag a folder onto the window. Ctrl+O does the same.",
    "tutorial_s2_title": "2. All Media",
    "tutorial_s2_body": "Every file in the library, newest first. This is where search, filters and sorting live.",
    "tutorial_s3_title": "3. Find things fast",
    "tutorial_s3_body": "Search by name, narrow to photos or videos, hide files with problems, or filter by rating. Filters apply to whatever you are looking at.",
    "tutorial_s4_title": "4. Your photo map",
    "tutorial_s4_body": "If your camera recorded GPS coordinates, the photos appear on an offline world map - no internet needed.",
    "tutorial_s5_title": "5. Make it yours",
    "tutorial_s5_body": "Settings has themes, keyboard shortcuts, the trash folder and backups. Nothing here is permanent: deletes go to the trash first.",
    "tutorial_s6_title": "6. Back to the calendar",
    "tutorial_s6_body": "The calendar is home. Click any day to open its photos; press 1-5 to rate them, Space to play them fullscreen.",
    "map_tab": "Map",
    "map_n_photos": "{n} photos",
    "map_city_unknown": "Unknown place",
    "map_hint": "Drag to pan, wheel to zoom, double-click to zoom in, Home to reset",
    "map_no_points": "No photos with GPS coordinates yet",
    "map_show_cities": "City names",
    "map_reset_view": "Reset view",
    "map_search_cities": "Search city or country...",
    "map_col_city": "City",
    "map_col_country": "Country",
    "map_col_photos": "Photos",
    "map_col_first": "First date",
    "map_col_last": "Last date",
    "map_no_matches": "Nothing matches the search",
    "slideshow_play": "Play",
    "slideshow_pause": "Pause",
    "slideshow_prev": "Previous photo",
    "slideshow_next": "Next photo",
    "slideshow_exit": "Exit slideshow",
    "slideshow_counter": "{cur} of {total}",
    "slideshow_interval": "Interval",
    "slideshow_interval_item": "{n} s",
    "slideshow_interval_custom": "Custom",
    "slideshow_custom_title": "Slide interval",
    "slideshow_custom_label": "Seconds per photo:",
    "album_title_default": "Memory Album",
    "album_cover_count": "{n} photos",
    "album_generated_by": "Made with Memory Calendar v2.0",
    "album_page_of": "Page {cur} of {total}",
    "album_stage_render": "Rendering images",
    "album_stage_write": "Writing HTML",
    "album_stage_pdf": "Building PDF",
    "album_stage_cover": "Cover page",
    "album_error_no_images": "There are no photos to export.",
    "album_error_no_dir": "Choose a destination folder first.",
    "album_error_busy": "An album export is already running.",
    "album_error_dir": "Could not create the export folder: {err}",
    "search_placeholder": "Search files...",
    "search_clear_tip": "Clear the search box (Ctrl+F focuses it)",
    "filter_photos_only": "Photos",
    "filter_photos_only_tip": "Show photos only",
    "filter_videos_only": "Videos",
    "filter_videos_only_tip": "Show videos only",
    "filter_has_errors": "Errors",
    "filter_has_errors_tip": "Show only files with recorded problems",
    "filter_rating_any": "Any rating",
    "filter_rating_tip": "Minimum star rating",
    "filter_sort_tip": "Sort order",
    "filter_event_all": "All events",
    "filter_event_tip": "Restrict the gallery to one event",
    "results_count": "{n} of {total}",
    "results_count_tip": "Files shown / files matching the current scope",
    "filter_summary_all": "All media",
    "filter_summary_calendar": "Calendar: {name}",
    "filter_summary_event": "Event: {name}",
    "filter_summary_duplicates": "Duplicates",
    "filter_summary_text": "text}”",
    "filter_summary_rating": "{n} and up",
    "filter_summary_errors": "with errors",
    "filter_summary_rated_only": "rated only",
    "filter_summary_dates": "{a} – {b}",
    "sort_date_desc": "Newest first",
    "sort_date_asc": "Oldest first",
    "sort_name_asc": "Name A–Z",
    "sort_name_desc": "Name Z–A",
    "sort_rating_desc": "Best rated",
    "sort_rating_asc": "Worst rated",
    "gallery_err_missing": "Missing",
    "gallery_err_unreadable": "Unreadable",
    "gallery_err_unsupported": "Unsupported",
    "gallery_err_thumb": "Thumbnail failed",
    "gallery_err_meta": "Metadata failed",
    "gallery_tile_unrated": "Unrated",
    "crop_aspect_free": "Free",
    "crop_aspect_original": "Original",
    "crop_aspect_custom": "Custom",
    "crop_aspect_title": "Custom aspect ratio",
    "crop_aspect_prompt": "Enter an aspect ratio as W:H (for example 5:4):",
    "crop_aspect_invalid": "Could not read \"{text}\", use the form W:H.",
    "duplicates_badge": "duplicates: {n}",
    "manager_title": "Manage",
    "manager_tab_cal": "Calendars",
    "manager_tab_ev": "Events",
    "manager_active_cal": "Active calendar:",
    "manager_new": "New",
    "manager_rename": "Rename",
    "manager_load": "Load",
    "manager_save": "Save",
    "manager_clear": "Clear",
    "manager_delete_cal": "Delete calendar",
    "manager_events_list": "Events list:",
    "manager_add": "Add",
    "manager_rename_ev": "Rename",
    "manager_delete": "Delete",
    "help_title": "Guide",
    "help_import": "Import",
    # [PATCH-1.1-FIX2-09]
    "help_import_body": "Click 'Add folder' or drag a folder from your file manager into the window.<br/><br/><b>Supported formats:</b><br/>Photos: JPG, JPEG, PNG, HEIC, HEIF, WEBP, BMP, TIFF<br/>Videos: MP4, MOV, AVI, MKV, WEBM",
    "help_views": "Calendar views",
    "help_views_body": "Days, Months, Years, Events, Duplicates. Navigation: <b>Ctrl + wheel</b> to zoom.",
    "help_gallery": "Gallery",
    "help_gallery_body": "{modifier}+C/X/V/{delete}, right-click menu, double-click to open, Page Up/Down to scroll.",
    "help_viewer": "Viewer",
    "help_viewer_body": "Wheel - zoom, left drag - pan, Left/Right - prev/next, Esc - close.<br/><b>{delete} - delete, {modifier}+C - copy, {modifier}+E - event</b>.<br/>The rotate buttons turn the view left/right.",
    # [PATCH-1.1-FIX2-09b]
    "help_events": "Events",
    "help_events_body": "Events are global virtual albums. You can add the same file to multiple events.<br/>They are independent of the active calendar (Calendar A and Calendar B can both have photos in 'Vacation 2024').<br/><br/>Open <b>View: Events</b> to see your events. Inside an event, you can export media files to a physical folder or export the event list to JSON.",
    "help_dups": "Duplicates",
    "help_dups_body": "The 'Duplicates' view opens groups as cards. Click a card to open its files.<br/>'Delete duplicates' removes extra copies, keeping exactly one file per group.<br/>Groups per row is configurable (1-4).",
    "help_undo": "Undo",
    "help_undo_body": "{modifier}+Z - undo (files restored from trash).<br/>{modifier}+Shift+Z or {modifier}+Y - redo.<br/>History depth is configurable in Settings.<br/><b>Note:</b> cut+paste done <i>outside</i> the app (via Windows Explorer) cannot be undone by {modifier}+Z - use {modifier}+V inside the app to keep undo history.",
    "help_themes": "Themes",
    "help_themes_body": "Settings provides 2 themes: Light and Dark gray.<br/>You can also load a custom translation from Settings.",
    "dialog_yes": "Yes",
    "dialog_no": "No",
    "dialog_ok": "OK",
    "dialog_cancel": "Cancel",
    "dialog_save": "Save",
    "dialog_discard": "Discard",
    "prio_folder": "Folder name (YYYY_MM_DD)",
    "prio_exif": "EXIF (capture date)",
    "prio_ctime": "File creation date (OS)",
    "prio_mtime": "File modification date (OS)",
    "prio_custom": "Custom folder format: {fmt}",
    "empty_state": "Nothing here yet.\nClick 'Add folder' or drag a folder with photos into the window.",
    "no_preview": "No\npreview",
    "loading": "Loading...",
    "heic_unavailable": "HEIC: support unavailable",
    # [PATCH-1.1-FIX15] rotate statuses + localized refusals
    "status_rotating_check": "Checking image\u2026",
    "status_rotating_save": "Saving rotated image\u2026",
    "error_rotate_multiframe": "Cannot rotate multi-frame {ext} ({n} frames) safely.\n\nMulti-frame files are refused to prevent data loss \u2014 only the first frame would survive the rotation.\n\nUse an external tool (Apple Photos, Lightroom) to rotate this file.",
    "error_rotate_symlink": "Cannot rotate a symlink. Rotate the target file instead.",
    "cannot_load": "Could not load: {name}",
    "file_unavailable": "File unavailable",
    "trash_restore_error": "File already exists",
    "title_duplicates": "Duplicates",
    "title_exit": "Exit",
    "data_cleanup_title": "Data cleanup",
    "data_cleanup_body": "Removed {n} invalid entries from calendar data.\nIf you lost files, please re-add the folder.",
    "undo_restore_failed": "Could not restore {n} file(s). They may already exist on disk.",
    "import_pick_calendar": "This file contains multiple calendars. Pick one:",
    "import_invalid_format": "Invalid calendar file: expected {date: [files]} object.",
    "import_no_valid_dates": "No valid dates found in this file.\nSkipped {n} invalid entries.",
    "import_partial_success": "Imported, but skipped {n} invalid entries",
    "month_1": "January",
    "month_2": "February",
    "month_3": "March",
    "month_4": "April",
    "month_5": "May",
    "month_6": "June",
    "month_7": "July",
    "month_8": "August",
    "month_9": "September",
    "month_10": "October",
    "month_11": "November",
    "month_12": "December",
    "weekday_1": "Mon",
    "weekday_2": "Tue",
    "weekday_3": "Wed",
    "weekday_4": "Thu",
    "weekday_5": "Fri",
    "weekday_6": "Sat",
    "weekday_7": "Sun",
    "status_counting_files": "Counting files...",
    "status_stopping_scan": "Stopping scan...",
    "status_closing": "Closing...",
    "status_paste_gallery_only": "Paste is only available in Gallery view",
    "error_name_exists": "Name already exists: {name}",
    "status_nothing_to_paste": "Nothing to paste - files are already in place",
    "status_busy": "Another operation is in progress",
    "status_redo_conflicts": "Redo: {n} file(s) skipped (target busy)",
    "status_redo_skipped_overwrite": "Redo skipped: paste-with-overwrite cannot be replayed safely (disk state would desync). Use Ctrl+Z again, or paste again manually.",
    "error_cant_delete_last_cal": "Cannot delete the last calendar",
    "status_paste_dups_forbidden": "Paste is not available in Duplicates view",
    "status_cut_partial": "{moved} moved externally, {left} still in clipboard",
    "status_purge_skipped": "Skipped cleanup: {n} of {total} files missing (disk offline?)",
    "warn_backup_failed": "Backup failed - saving anyway. Check disk space/permissions.",
    "backup_fail_title": "Backup failed",
    "backup_fail_body": "Could not back up the current calendar data (disk full or permission issue?).\n\nSaving now will overwrite the previous state without a backup. Continue?",
    "backup_fail_cancelled": "Save cancelled - backup failed. Free disk space or fix permissions, then try again.",
    "error_save_failed": "Could not save data to disk.",
    "confirm_exit_anyway": "Save failed. Close anyway and risk losing unsaved changes?",
    "status_cut_done": "Cut done - {n} file(s) moved externally. Ctrl+Z cannot undo external moves.",
    "status_move_done": "Moved - {n} file(s) transferred externally. Ctrl+Z cannot undo external moves.",
    "status_paste_partial": "{n} pasted, {left} kept in clipboard",
    "title_cache_warning": "Preview cache folder",
    "warn_cache_folder": "This folder contains {n} .jpg file(s) not created by Memory Calendar. Auto-cleanup only removes its own cache files (name pattern: 40-hex-char.jpg or q_40-hex-char.jpg), but pointing cache at a photo folder is a bad idea. Continue anyway?",
    "status_paste_empty_event": "Cannot paste into empty event (no target folder)",
    "dups_rescan_needed": "Duplicates view cleared by undo/redo. Press \u00abRescan\u00bb to refresh.",
    # hotkey labels (used from hotkey editor)
    "hk_undo": "Undo", "hk_redo": "Redo", "hk_redo_alt": "Redo (alternative)",
    "hk_copy": "Copy", "hk_cut": "Cut", "hk_paste": "Paste",
    "hk_delete": "Delete", "hk_select_all": "Select all",
    "hk_remove": "Remove from event", "hk_assign": "Assign event",
    "hk_prev": "Previous image", "hk_next": "Next image",
    "hk_close": "Close viewer",
    "hk_section_title": "Keyboard shortcuts",
    "hk_section_hint": "Click a shortcut field and press the new combination. Empty = disabled.",
    "hk_reset_all": "Reset to platform defaults",
    "hk_disable": "Disable",
    "hk_conflict": "'{a}' conflicts with '{b}'. Assign anyway?",
    "hk_profile_label": "Platform profile:",
    "hk_profile_auto": "Auto (detected: {os})",
    "hk_btn_global": "Global", "hk_btn_gallery": "In gallery / viewer",
    "modifier_key": "Ctrl", "delete_key": "Del",
    # menubar labels
    "menu_file": "&File", "menu_edit": "&Edit",
    "menu_settings": "&Settings", "menu_help": "&Help",
    "menu_quit": "&Quit", "menu_preferences": "&Preferences...",
    "menu_about": "&About",
    "about_text": "Memory Calendar v{version}\n\n{details}",
    # beta platform marker
    "beta_title_suffix": "[BETA]",
    "beta_status_msg": "BETA build - only Windows is tested. Please report issues.",
    "beta_about_note": "NOTE: This build is BETA on macOS/Linux. Only Windows is tested by the maintainer.",
}


# ============================================================
#                   STORAGE (v2 - SQLite backend)
# ============================================================
# v1.x kept the entire library in one JSON document (13 MB in a real
# library) and rewrote the whole document on every single change. And
# the document had no per-file records at all: a file existed only as
# a path string inside a date bucket, so rating / crop / rotation /
# GPS / error flags had nowhere to live.
#
# v2 stores the library in SQLite (stdlib - no new dependency) and
# keeps calendar_data.json untouched on disk as an import/export
# format. Deleting library.db therefore downgrades the user back to
# v1.x; the migration never modifies or destroys the source JSON.
#
# Identity rules:
#   * a file is identified by its normalized absolute path;
#   * calendar membership (with its capture date) is a separate table,
#     so one file may legitimately belong to several calendars;
#   * event membership and duplicate membership are path-keyed as in
#     v1.x - deleting a calendar must not erase event assignments.
DB_SCHEMA_VERSION = 3
DB_FILE = DATA_DIR / "library.db"
DB_BACKUP_PREFIX = "library_"
_DB_BACKUP_RE = re.compile(r"^library_\d{8}_\d{6}_\d{6}\.db$")

# Name of the calendar created on a first run. A real (empty) calendar is
# better than a demo one: it never points at files that do not exist.
DEFAULT_CALENDAR_NAME = "My Calendar"

KIND_PHOTO = "photo"
KIND_VIDEO = "video"

ERROR_FLAGS = ("err_missing", "err_unreadable", "err_unsupported",
               "err_thumb", "err_meta")

_DB_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS calendars (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    position   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS files (
    path            TEXT PRIMARY KEY,
    kind            TEXT,
    ext             TEXT,
    size            INTEGER,
    mtime_ns        INTEGER,
    capture_date    TEXT,
    rating          INTEGER NOT NULL DEFAULT 0,
    edit_rev        INTEGER NOT NULL DEFAULT 1,
    rotate          INTEGER NOT NULL DEFAULT 0,
    crop_x          REAL,
    crop_y          REAL,
    crop_w          REAL,
    crop_h          REAL,
    gps_lat         REAL,
    gps_lon         REAL,
    gps_alt         REAL,
    err_missing     INTEGER NOT NULL DEFAULT 0,
    err_unreadable  INTEGER NOT NULL DEFAULT 0,
    err_unsupported INTEGER NOT NULL DEFAULT 0,
    err_thumb       INTEGER NOT NULL DEFAULT 0,
    err_meta        INTEGER NOT NULL DEFAULT 0,
    adjustments     TEXT,
    added_at        TEXT,
    updated_at      TEXT
);
CREATE TABLE IF NOT EXISTS calendar_files (
    calendar_id    INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    path           TEXT NOT NULL,
    capture_date   TEXT,
    capture_source TEXT,
    PRIMARY KEY (calendar_id, path)
);
CREATE TABLE IF NOT EXISTS events (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS event_files (
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    path     TEXT NOT NULL,
    PRIMARY KEY (event_id, path)
);
CREATE TABLE IF NOT EXISTS dup_files (
    calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    PRIMARY KEY (calendar_id, path)
);
CREATE TABLE IF NOT EXISTS trash_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    original_path TEXT NOT NULL,
    trash_path    TEXT NOT NULL,
    deleted_at    TEXT,
    calendar_id   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_cf_cal_date ON calendar_files(calendar_id, capture_date);
CREATE INDEX IF NOT EXISTS idx_cf_path     ON calendar_files(path);
CREATE INDEX IF NOT EXISTS idx_cf_date     ON calendar_files(capture_date);
CREATE INDEX IF NOT EXISTS idx_files_date   ON files(capture_date);
CREATE INDEX IF NOT EXISTS idx_files_rating ON files(rating);
CREATE INDEX IF NOT EXISTS idx_files_kind   ON files(kind);
CREATE INDEX IF NOT EXISTS idx_files_gps    ON files(gps_lat, gps_lon);
CREATE INDEX IF NOT EXISTS idx_ef_path      ON event_files(path);
CREATE INDEX IF NOT EXISTS idx_df_path      ON dup_files(path);
"""




# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
