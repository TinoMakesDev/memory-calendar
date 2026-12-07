"""Application entry point for the modular build."""
import ctypes
import os
import platform
import sys

from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from . import bridge

bridge.load_modules()
# Every layer must see the same objects: the modules were extracted from one
# flat namespace, so resolve the public names through the bridge.
globals().update(bridge.EXPORTS)

APP_VERSION = "2.0"


def _asset_base():
    """Directory that holds the shipped icons, for source and frozen builds."""
    if hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS
    here = os.path.dirname(os.path.abspath(__file__))
    # Icons live next to the launcher, one level above the package.
    for candidate in (os.path.dirname(here), here):
        if any(os.path.exists(os.path.join(candidate, n))
               for n in ("iconDone.ico", "iconDone.icns", "iconDone_512.png")):
            return candidate
    return os.path.dirname(here)


def _load_window_icon(app):
    sysname = platform.system()
    names = (("iconDone.icns", "iconDone_512.png", "iconDone.ico")
             if sysname == "Darwin"
             else ("iconDone.ico", "iconDone_512.png"))
    base = _asset_base()
    for name in names:
        path = os.path.join(base, name)
        if os.path.exists(path):
            app.setWindowIcon(QIcon(path))
            return


def main():
    """Create the QApplication and run the main window."""
    if platform.system() == "Windows":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "TinoMakesDev.MemoryCalendar")
        except Exception:
            pass

    app = QApplication(sys.argv)
    if platform.system() != "Darwin":
        app.setStyle("Fusion")
    _load_window_icon(app)
    app.setApplicationName("Memory Calendar")
    app.setApplicationDisplayName("Memory Calendar")
    app.setOrganizationName("MemoryCalendar")
    app.setApplicationVersion(APP_VERSION)

    if platform.system() == "Darwin":
        tr._current["modifier_key"] = "Cmd"
        tr._current["delete_key"] = "Backspace"
    else:
        tr._current["modifier_key"] = "Ctrl"
        tr._current["delete_key"] = "Del"

    try:
        font = QFont.systemFont()
        font.setPointSize(10)
    except Exception:
        font = QFont()
    app.setFont(font)

    # Font metrics are only reliable once a QApplication exists, so the
    # module-level guess made at import time is replaced here.
    try:
        from . import core
        new_family = _system_font_family()
        if new_family:
            core.FONT_FAMILY = new_family
            bridge.sync_from("core")
    except Exception:
        pass

    window = MainWindow()
    window.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
