"""text dispatch and re-entrancy decorators.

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
from .calendar import *  # noqa: F401,F403
from .gallery_ui import *  # noqa: F401,F403
from .viewer import *  # noqa: F401,F403
from .onboarding import *  # noqa: F401,F403
from .map import *  # noqa: F401,F403
from .dialogs import *  # noqa: F401,F403
from .settings_ui import *  # noqa: F401,F403



# ============================================================
#                     MAIN WINDOW
# ============================================================
def _dispatch_forward_text(op):
    """(U1): forward copy/cut/select_all/delete to a
    focused text widget, if any.

    QAction with ApplicationShortcut context swallows Ctrl+C/X/A
    and Del before they reach the focused QLineEdit / QTextEdit.
    Our dispatchers must therefore re-emit the intent to the
    widget, otherwise text editing in dialogs / Settings / Help
    stops working. Returns True if the operation was forwarded
    (caller must not run file-operation logic).
    """
    fw = QApplication.focusWidget()
    if fw is None:
        return False
    # [PATCH-1.1-FIX16-C1] QKeySequenceEdit is not a text widget, but
    # ApplicationShortcut QActions swallow Ctrl+C/X/V/Del before they
    # reach it. Return True to prevent file operations.
    if isinstance(fw, QKeySequenceEdit):
        return True
    if op == "copy" and isinstance(
            fw, (QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser)):
        try:
            fw.copy()
        except Exception:
            pass
        return True
    if op == "cut" and isinstance(
            fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
        try:
            fw.cut()
        except Exception:
            pass
        return True
    if op == "select_all" and isinstance(
            fw, (QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser)):
        try:
            fw.selectAll()
        except Exception:
            pass
        return True
    if op == "delete" and isinstance(
            fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
        # QTextEdit / QPlainTextEdit have no direct del_() method.
        # Post a synthetic key event back to the widget -- Qt will
        # deliver it after our handler returns, so the character
        # is deleted normally by the widget.
        try:
            from PySide6.QtGui import QKeyEvent
            from PySide6.QtCore import QEvent
            # NB-118: resolve the actual hotkey from config instead
            # of hardcoding per-platform. On macOS with a
            # platform_defaults override, or a user-rebound delete
            # to Backspace on Windows, the physically-pressed key
            # matches what we forward.
            # [PATCH-1.1-FIX15-B5] init _seq before try; used below
            # in the "ctrl" check. If activeWindow() is a modal (no
            # .config) or None, previously NameError was silently
            # caught by the outer try/except.
            _seq = ""
            _key = None
            try:
                _aw = QApplication.activeWindow()
                if _aw is not None and hasattr(_aw, "config"):
                    _seq = _resolved_hotkey(_aw.config, "delete")
                    if _seq and "backspace" in _seq.lower():
                        _key = Qt.Key.Key_Backspace
                    elif _seq:
                        _key = Qt.Key.Key_Delete
            except Exception:
                pass
            if _key is None:
                _key = (Qt.Key.Key_Backspace
                        if platform.system() == "Darwin"
                        else Qt.Key.Key_Delete)
            _mods = Qt.KeyboardModifier.NoModifier
            try:
                if _seq:
                    _mods = QKeySequence(_seq).keyboardModifiers()
            except Exception:
                pass
            _ev = QKeyEvent(
                QEvent.Type.KeyPress, _key, _mods)
            QApplication.postEvent(fw, _ev)
        except Exception:
            pass
        return True
    return False


def _busy_guard(method):
    """block concurrent destructive operations via self._busy flag."""
    @functools.wraps(method)  # preserves __name__
    def wrapper(self, *args, **kwargs):
        if getattr(self, "_busy", False):
            try:
                self.statusBar().showMessage(t("status_busy"), 2000)
            except Exception:
                pass
            return None
        # enforce invariant "_busy never True during scan"
        # BEFORE setting _busy. Without this, calling a @_busy_guard
        # method during a scan briefly sets _busy=True - scan_finished
        # sees it and defers via QTimer.singleShot(200) (the very
        # pattern architecturally eliminated). In practice the
        # method returns immediately via its own _guard_scan, but the
        # micro-window exists. Checking here closes it.
        if getattr(self, "_scan_in_progress", False):
            try:
                self.statusBar().showMessage(t("status_wait_scan"), 2000)
            except Exception:
                pass
            return None
        self._busy = True
        try:
            return method(self, *args, **kwargs)
        finally:
            self._busy = False
    return wrapper


def _busy_guard_text_aware(method):
    """NB-79: like _busy_guard but bypasses the guard when a text
    widget has focus. undo/redo/paste_files have their own
    forward-to-widget logic for QLineEdit/QTextEdit and must not be
    blocked during scans - text editing is unrelated to file ops.
    """
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser)):
            return method(self, *args, **kwargs)
        if getattr(self, "_busy", False):
            try:
                self.statusBar().showMessage(t("status_busy"), 2000)
            except Exception:
                pass
            return None
        if getattr(self, "_scan_in_progress", False):
            try:
                self.statusBar().showMessage(t("status_wait_scan"), 2000)
            except Exception:
                pass
            return None
        self._busy = True
        try:
            return method(self, *args, **kwargs)
        finally:
            self._busy = False
    return wrapper




# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
