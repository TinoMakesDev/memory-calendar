"""Package bridge and live-global synchronization.

The v2 code shared a single flat namespace. During the split, the modules keep
that contract at their boundaries so a symbol can be used where it always was
used, but the implementation lives in exactly one layer. `LIVE_NAMES` lists
the few module globals whose values are replaced at runtime (theme colours,
trash folder, font) and must be re-published to every layer after a change.
"""
import importlib
import sys

# Static imports are intentional. PyInstaller cannot follow a list of names
# passed to importlib.import_module, so without these the frozen build starts
# and then fails on the first dynamically imported layer.
from . import core, storage, render, gallery_model, showcase, geo, i18n
from . import media, calendar, gallery_ui, viewer, onboarding, map, dialogs
from . import settings_ui, guards, main_window

MODULE_ORDER = [
    "core", "storage", "render", "gallery_model", "showcase", "geo", "i18n",
    "media", "calendar", "gallery_ui", "viewer", "onboarding", "map",
    "dialogs", "settings_ui", "guards", "main_window",
]

MODULES = []
EXPORTS = {}

# Names replaced (rather than mutated) at runtime. The source module is the
# authority; `sync_from` re-publishes its current values to all layers.
LIVE_NAMES = {
    "core": [
        "DATA_DIR", "CONFIG_FILE", "DEFAULT_CACHE_DIR", "TRASH_DIR",
        "BACKUP_DIR", "LOG_DIR", "FONT_FAMILY", "VIDEO_EXTS", "VALID_EXTS",
        "DEFAULT_PRIORITY", "HOTKEY_ACTIONS", "HEIF_SUPPORT", "BETA_PLATFORM",
    ],
    "i18n": [
        "CURRENT_THEME", "COLOR_BG", "COLOR_SURFACE", "COLOR_PRIMARY",
        "COLOR_PRIMARY_DK", "COLOR_PRIMARY_LT", "COLOR_TEXT", "COLOR_MUTED",
        "COLOR_BORDER", "COLOR_HOVER", "COLOR_DANGER", "COLOR_DANGER_DK",
        "COLOR_SCROLL_HANDLE", "COLOR_SCROLL_HANDLE_HOVER",
        "COLOR_TOOLTIP_TEXT", "COLOR_PROGRESS_TEXT", "COLOR_PROGRESS_CHUNK",
        "tr", "QMessageBox", "_RealQMessageBox", "DEFAULT_LANGUAGE",
    ],
}


def load_modules():
    global MODULES, EXPORTS
    if MODULES:
        return MODULES
    for name in MODULE_ORDER:
        module = importlib.import_module("memory_calendar." + name)
        MODULES.append(module)
    # Explicit names win over wildcard-import copies. Later layers have more
    # specific values (for example the localized QMessageBox shim).
    for module in MODULES:
        for key, value in vars(module).items():
            if not key.startswith("__"):
                EXPORTS[key] = value
    for module in MODULES:
        for key, value in EXPORTS.items():
            module.__dict__.setdefault(key, value)
    return MODULES


def sync_from(source_name):
    """Publish replaced globals from one authority module to every layer."""
    source = sys.modules.get("memory_calendar." + str(source_name))
    if source is None:
        return
    for name in LIVE_NAMES.get(source_name, ()):
        if not hasattr(source, name):
            continue
        value = getattr(source, name)
        EXPORTS[name] = value
        for module in MODULES:
            module.__dict__[name] = value


def on_runtime_change(source_name):
    """Compatibility hook called by core/i18n after replacing a global."""
    sync_from(source_name)


def configure_data_root(root):
    """Re-point every data path at `root` (tests, portable profiles).

    The paths are owned by core (and DB_FILE by storage), so both modules are
    updated and then re-published instead of writing look-alike copies into
    each layer.
    """
    from pathlib import Path

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    core = sys.modules["memory_calendar.core"]
    storage = sys.modules["memory_calendar.storage"]
    core.DATA_DIR = root
    core.CONFIG_FILE = root / "config.json"
    core.DEFAULT_CACHE_DIR = root / "thumb_cache"
    core.TRASH_DIR = root / "trash"
    core.BACKUP_DIR = root / "calendar_backups"
    core.LOG_DIR = root / "logs"
    storage.DB_FILE = root / "library.db"
    for folder in (core.DEFAULT_CACHE_DIR, core.TRASH_DIR,
                   core.BACKUP_DIR, core.LOG_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    sync_from("core")
    for name in ("DATA_DIR", "CONFIG_FILE", "DEFAULT_CACHE_DIR", "TRASH_DIR",
                 "BACKUP_DIR", "LOG_DIR"):
        EXPORTS[name] = getattr(core, name)
        for module in MODULES:
            module.__dict__[name] = getattr(core, name)
    EXPORTS["DB_FILE"] = storage.DB_FILE
    for module in MODULES:
        module.__dict__["DB_FILE"] = storage.DB_FILE
    return root
