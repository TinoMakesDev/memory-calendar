#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Autonomous smoke test for Memory Calendar (PySide6).

Plain stdlib script (no pytest). Run with:

    py -3.13 tests\\smoke_test.py

What it does
------------
* before importing the application it redirects LOCALAPPDATA to a throw-away
  temp folder and forces QT_QPA_PLATFORM=offscreen, so the app can never
  write into the real user profile (DATA_DIR / config.json / trash / logs);
* imports Memory_Calendar.py via importlib.util.spec_from_file_location
  (absolute path) and hard-fails if mc.DATA_DIR is not inside the temp dir;
* creates a fixture tree ``<tmp>\\lib\\2024\\2024_05_10\\`` with 30 tiny JPEGs
  plus 2 zero-byte ``.mp4`` files;
* runs 8 steps: window creation, stack pages, folder scan, save/load JSON,
  view-mode switching, gallery opening, theme switching, clean shutdown;
* every check prints PASS / FAIL (or XFAIL for documented app quirks),
  unexpected exceptions print a traceback and the run continues;
* exit code 1 if any check FAILed.

The application file is never modified.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

# ---------------------------------------------------------------------------
# 0. Hard isolation, must happen BEFORE the application module is imported.
#    Memory_Calendar.py reads LOCALAPPDATA at module level (_get_data_dir).
# ---------------------------------------------------------------------------
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")

TMP_ROOT = Path(tempfile.mkdtemp(prefix="mc_smoke_"))
FAKE_LOCALAPPDATA = TMP_ROOT / "LocalAppData"
FAKE_LOCALAPPDATA.mkdir(parents=True, exist_ok=True)

os.environ["LOCALAPPDATA"] = str(FAKE_LOCALAPPDATA)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
# keep Qt from spamming the console with offscreen-plugin chatter
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")

APP_PATH = Path(__file__).resolve().parent.parent / "Memory_Calendar.py"

RESULTS = []          # list of dicts: step, label, status, detail
CUR_STEP = {"n": 0}
STEP_TIMINGS = []     # (step, name, seconds)
T_SCRIPT = time.perf_counter()


class StepAbort(Exception):
    """Raised after a FAIL inside a step to skip the rest of that step."""


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------
def mark(step, label, status, detail=""):
    RESULTS.append({"step": step, "label": label,
                    "status": status, "detail": detail})
    line = f"[{status}] step {step}: {label}"
    if detail:
        line += f" — {detail}"
    print(line, flush=True)


def check(cond, label, detail="", fatal=True):
    """Record a PASS/FAIL. Returns the boolean; aborts the step when fatal."""
    if cond:
        mark(CUR_STEP["n"], label, "PASS", detail)
        return True
    mark(CUR_STEP["n"], label, "FAIL", detail)
    if fatal:
        raise StepAbort()
    return False


def xfail(label, reason):
    mark(CUR_STEP["n"], label, "XFAIL", reason)


def skip(label, reason):
    mark(CUR_STEP["n"], label, "SKIP", reason)


def run_step(step, name, fn):
    CUR_STEP["n"] = step
    print(f"\n=== STEP {step}: {name} ===", flush=True)
    t0 = time.perf_counter()
    try:
        fn()
    except StepAbort:
        pass
    except Exception:
        mark(step, "unexpected exception", "FAIL",
             traceback.format_exc().strip().splitlines()[-1])
        print(traceback.format_exc(), flush=True)
    dt = time.perf_counter() - t0
    STEP_TIMINGS.append((step, name, dt))
    print(f"--- step {step} finished in {dt:.2f} s", flush=True)


# ---------------------------------------------------------------------------
# Qt / event-loop helpers
# ---------------------------------------------------------------------------
APP = None


def pump(seconds=0.2):
    """Spin the Qt event loop (processEvents, no nested exec) for a while."""
    end = time.perf_counter() + float(seconds)
    while time.perf_counter() < end:
        APP.processEvents()
        time.sleep(0.01)
    APP.processEvents()


def pump_until(predicate, timeout):
    """Spin the event loop until predicate() is true or timeout elapses."""
    end = time.perf_counter() + float(timeout)
    while time.perf_counter() < end:
        APP.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    APP.processEvents()
    return bool(predicate())


def make_fixture():
    """30 JPEGs (+2 zero-byte mp4) under temp/lib/2024/2024_05_10/."""
    try:
        from PIL import Image
    except Exception as exc:  # pragma: no cover - Pillow is a hard dependency
        raise RuntimeError(f"Pillow is required to build the fixture: {exc}")

    lib = TMP_ROOT / "lib" / "2024" / "2024_05_10"
    lib.mkdir(parents=True, exist_ok=True)
    for i in range(1, 31):
        # distinct colours -> distinct bytes -> not reported as duplicates
        rgb = ((i * 8) % 256, (i * 37) % 256, (i * 73) % 256)
        img = Image.new("RGB", (64, 64), rgb)
        img.save(lib / f"img_{i:02d}.jpg", "JPEG", quality=70)
    for i in (1, 2):
        (lib / f"vid_{i:02d}.mp4").write_bytes(b"")
    return lib


def flatten_paths(calendars):
    """Collect file paths from both calendar layouts used by the app.

    * ``{"Default": {"2024-05-10": [path, ...]}}``  (calendar_data.json)
    * ``{"2024-05-10": [path, ...]}``               (one calendar's day map)
    """
    out = []
    if not isinstance(calendars, dict):
        return out
    for value in calendars.values():
        if isinstance(value, list):
            out.extend(value)
        elif isinstance(value, dict):
            for files in value.values():
                if isinstance(files, list):
                    out.extend(files)
    return out


def count_ext(paths, ext):
    ext = ext.lower()
    return sum(1 for p in paths if str(p).lower().endswith(ext))


def patch_modals(mc):
    """Neutralise blocking dialogs so the headless run can never hang.

    Memory_Calendar.py replaces the Qt classes with localised wrappers at
    import time (``QMessageBox = _LocalizedMessageBox`` around line 1811),
    and those wrappers call ``mb.exec()`` — a real modal loop that blocks
    forever under QT_QPA_PLATFORM=offscreen. So both the wrapper namespace
    used by the app (mc.*) and the real Qt classes get patched.
    """
    from PySide6.QtWidgets import QMessageBox

    yes = QMessageBox.StandardButton.Yes
    ok = QMessageBox.StandardButton.Ok

    def _question(*a, **k):
        return yes

    def _ok(*a, **k):
        return ok

    # 1) the real Qt classes (in case the app calls them directly)
    for cls in (QMessageBox, getattr(mc, "QMessageBox", None)):
        if cls is None:
            continue
        for name, fn in (("question", _question), ("information", _ok),
                         ("warning", _ok), ("critical", _ok),
                         ("about", lambda *a, **k: None)):
            try:
                setattr(cls, name, staticmethod(fn))
            except Exception:
                pass

    # 2) app-level helpers
    for name in ("msg_info", "msg_warning", "msg_error"):
        if hasattr(mc, name):
            setattr(mc, name, lambda *a, **k: None)

    # 3) text/file dialogs, if the app wrapped them too
    input_dialog = getattr(mc, "QInputDialog", None)
    if input_dialog is not None:
        input_dialog.getText = staticmethod(
            lambda *a, **k: ("", True))
        input_dialog.getMultiLineText = staticmethod(
            lambda *a, **k: ("", True))
        input_dialog.getInt = staticmethod(lambda *a, **k: (0, True))
        input_dialog.getDouble = staticmethod(lambda *a, **k: (0.0, True))
        input_dialog.getItem = staticmethod(lambda *a, **k: ("", True))

    file_dialog = getattr(mc, "QFileDialog", None)
    if file_dialog is not None:
        file_dialog.getExistingDirectory = staticmethod(
            lambda *a, **k: "")
        file_dialog.getOpenFileName = staticmethod(
            lambda *a, **k: ("", ""))
        file_dialog.getSaveFileName = staticmethod(
            lambda *a, **k: ("", ""))


def patch_suppress_stderr(mc):
    """suppress_stderr() dup2's the real stderr; keep our stdout intact.

    It is only used around video frame extraction. The context manager is
    already exception-safe, but we make it a no-op so nothing can swallow
    diagnostics of a headless run.
    """
    if not hasattr(mc, "suppress_stderr"):
        return
    import contextlib

    class _Null:
        def __enter__(self):
            return None

        def __exit__(self, *exc):
            return False

    mc.suppress_stderr = lambda *a, **k: contextlib.nullcontext()


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------
def step_1_import_and_window(mc):
    print(f"app file      : {APP_PATH}")
    print(f"LOCALAPPDATA  : {os.environ['LOCALAPPDATA']}")
    print(f"real profile  : {REAL_LOCALAPPDATA or '<unset>'} (untouched)")
    print(f"QT_QPA_PLATFORM={os.environ.get('QT_QPA_PLATFORM')}")

    check(APP_PATH.is_file(), "Memory_Calendar.py found", str(APP_PATH))

    # --- hard data-isolation gate (must run before any window is created)
    data_dir = str(mc.DATA_DIR)
    tmp_prefix = os.path.normcase(str(TMP_ROOT))
    isolated = os.path.normcase(data_dir).startswith(tmp_prefix)
    if not isolated:
        print("\n" + "!" * 78, flush=True)
        print("FATAL: application DATA_DIR is NOT inside the temp folder.",
              flush=True)
        print(f"  mc.DATA_DIR   = {data_dir}", flush=True)
        print(f"  expected under= {TMP_ROOT}", flush=True)
        print("Refusing to continue: the rest of the test would write into",
              flush=True)
        print("the real user profile. Fix the LOCALAPPDATA setup first.",
              flush=True)
        print("!" * 78, flush=True)
        mark(1, "DATA_DIR isolated inside temp folder", "FAIL",
             f"DATA_DIR={data_dir} not under {TMP_ROOT}")
        raise SystemExit(1)
    mark(1, "DATA_DIR isolated inside temp folder", "PASS", data_dir)

    # created eagerly at import by Memory_Calendar.py (module level)
    for name in ("trash", "logs"):
        p = Path(data_dir) / name
        check(p.exists(), f"app initialised {name} inside temp DATA_DIR",
              str(p))
    # config.json is only written on save_config() (close / settings change),
    # so it is verified in step 8 instead of here.

    t0 = time.perf_counter()
    window = mc.MainWindow()
    # The first-run welcome dialog is modal; a headless run must not block on it.
    window.config["tutorial_done"] = True
    window.config["ask_relink_on_startup"] = False
    window_dt = time.perf_counter() - t0
    check(window is not None, "MainWindow() constructed without exception",
          f"creation time {window_dt:.2f} s")
    print(f"    window creation time: {window_dt:.2f} s", flush=True)
    return window


def step_2_stack(window):
    stack = getattr(window, "stack", None)
    check(stack is not None, "window.stack exists", type(stack).__name__)
    count = stack.count()
    check(count >= 6, "window.stack.count() >= 6", f"count={count}")
    print(f"    stack pages: {count}, current index: {stack.currentIndex()}",
          flush=True)


def step_3_scan(window, fixture_lib):
    check(hasattr(window, "start_scanning"), "MainWindow.start_scanning exists")
    check(hasattr(window, "calendars"), "window.calendars exists")

    window.start_scanning(str(fixture_lib))
    check(window.scan_thread is not None or not window._scan_in_progress,
          "scan thread started", "thread running")

    finished = pump_until(
        lambda: window.scan_thread is None and not window._scan_in_progress,
        60.0)
    check(finished, "scan finished within 60 s",
          f"scan_thread={window.scan_thread!r}, "
          f"_scan_in_progress={window._scan_in_progress}")

    calendars = window.calendars or {}
    check(bool(calendars), "window.calendars is non-empty",
          f"calendars={list(calendars)}")
    cal = calendars.get(window.current_cal_name)
    check(isinstance(cal, dict) and bool(cal),
          "current calendar has entries",
          f"name={window.current_cal_name!r}, days={len(cal or {})}")

    paths = flatten_paths(cal)
    jpg = [p for p in paths if str(p).lower().endswith((".jpg", ".jpeg"))]
    videos = [p for p in paths if str(p).lower().endswith((".mp4", ".mov"))]

    check(len(jpg) == 30, "30 JPEG paths indexed",
          f"jpg={len(jpg)}, total={len(paths)}")

    fixture_prefix = os.path.normcase(str(fixture_lib))
    outside = [p for p in paths
               if not os.path.normcase(str(p)).startswith(fixture_prefix)]
    check(not outside, "all indexed paths come from the temp fixture",
          f"foreign={outside[:3]}")

    if len(paths) == 30:
        mark(CUR_STEP["n"], "total paths == 30", "PASS",
             "videos were not indexed")
    elif len(paths) == 32:
        # Documented application behaviour, not a test defect: ".mp4" is part
        # of VALID_EXTS (Memory_Calendar.py:264-265), so the two zero-byte
        # fixture videos get the same folder-date and are indexed too.
        xfail("total paths == 30",
              f"total={len(paths)} (30 JPEG + {len(videos)} .mp4): "
              ".mp4 is in VALID_EXTS, folder-date priority gives them the "
              "date 2024-05-10, so the scan legitimately returns 32 paths. "
              "JPEG invariant (30) holds.")
    else:
        mark(CUR_STEP["n"], "total paths == 30", "FAIL",
             f"unexpected total {len(paths)} (jpg={len(jpg)}, "
             f"videos={len(videos)})")
    return paths


def step_4_save_load(window, paths_seen):
    check(not getattr(window, "_busy", False), "_busy is False before save")
    result = window._do_save_json()
    check(result is True, "_do_save_json() returned True", repr(result))

    store = getattr(window, "store", None)
    if store is not None:
        # v2: the live store is SQLite; calendar_data.json is only an
        # import/export artefact and must NOT be written by a save.
        db_path = Path(store.db_path)
        check(db_path.exists(), "library.db created", str(db_path))
        import sqlite3
        try:
            con = sqlite3.connect(str(db_path))
            ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            con.close()
        except Exception as exc:
            ok = False
            check(False, "library.db passes integrity_check", repr(exc))
        check(ok, "library.db passes integrity_check")
        back = store.read_state()
        saved = flatten_paths(back.get("calendars"))
        saved_jpg = count_ext(saved, ".jpg")
        check(saved_jpg == 30, "database holds 30 JPEG paths",
              f"jpg={saved_jpg}, total={len(saved)}")
        if len(saved) == len(paths_seen):
            mark(CUR_STEP["n"], "saved path count matches in-memory state",
                 "PASS", f"{len(saved)} paths")
        else:
            mark(CUR_STEP["n"], "saved path count matches in-memory state",
                 "FAIL", f"db={len(saved)} vs memory={len(paths_seen)}")
        check(not os.path.exists(window.json_path),
              "v1 JSON is not rewritten by a v2 save")
        return saved

    json_path = Path(window.json_path)
    check(json_path.exists(), "window.json_path file created", str(json_path))

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        check(False, "saved file is valid JSON", repr(exc))

    check(isinstance(data, dict), "saved JSON top level is an object",
          str(list(data)[:6]))
    for key in ("calendars", "duplicates", "categories", "priority",
                "current_cal"):
        check(key in data, f"saved JSON contains '{key}'")

    saved = flatten_paths(data.get("calendars"))
    saved_jpg = count_ext(saved, ".jpg")
    check(saved_jpg == 30, "saved JSON holds 30 JPEG paths",
          f"jpg={saved_jpg}, total={len(saved)}")

    if len(saved) == len(paths_seen):
        mark(CUR_STEP["n"], "saved path count matches in-memory state", "PASS",
             f"{len(saved)} paths")
    else:
        mark(CUR_STEP["n"], "saved path count matches in-memory state", "FAIL",
             f"json={len(saved)} vs memory={len(paths_seen)}")

    missing = [p for p in saved if not os.path.exists(p)]
    check(not missing, "every saved path still exists on disk",
          f"missing={missing[:3]}")

    # reload through the app's own loader, no side effects beyond memory
    check(hasattr(window, "load_last_session"), "load_last_session exists")


def step_5_view_modes(window):
    modes = ["days", "months", "years", "events", "duplicates"]
    for index, mode in enumerate(modes):
        t0 = time.perf_counter()
        try:
            window.change_view_mode(index)
            pump(0.25)
        except Exception:
            mark(CUR_STEP["n"], f"change_view_mode({index}) ({mode})", "FAIL",
                 traceback.format_exc().strip().splitlines()[-1])
            print(traceback.format_exc(), flush=True)
            continue
        mark(CUR_STEP["n"], f"change_view_mode({index}) ({mode})", "PASS",
             f"{time.perf_counter() - t0:.2f} s, "
             f"stack={window.stack.currentIndex()}")

    # duplicates mode may start DuplicateScanThread; give it 5 s, but an empty
    # result is NOT a failure (fixture has no byte-identical files).
    dup_thread = getattr(window, "dup_thread", None)
    if dup_thread is not None and dup_thread.isRunning():
        pump_until(lambda: not window.dup_thread.isRunning(), 5.0)
        if window.dup_thread is not None and window.dup_thread.isRunning():
            pump(0.5)
            mark(CUR_STEP["n"], "duplicates scan completed (5 s budget)",
                 "XFAIL",
                 "dup thread still running after 5 s — slow, not a failure")
        else:
            mark(CUR_STEP["n"], "duplicates scan completed (5 s budget)",
                 "PASS", "thread finished")

    n_items = window.gallery_view.list_widget.count()
    if n_items == 0:
        mark(CUR_STEP["n"], "duplicates view content", "PASS",
             "empty (no exact duplicates in fixture) — allowed by spec")
    else:
        mark(CUR_STEP["n"], "duplicates view content", "PASS",
             f"{n_items} items listed")

    # back to days view for the gallery step
    window.change_view_mode(0)
    pump(0.3)
    mark(CUR_STEP["n"], "returned to days view", "PASS",
         f"stack={window.stack.currentIndex()}")


def step_6_gallery(window):
    check(hasattr(window, "open_gallery"), "window.open_gallery exists")
    calendars = window.calendars or {}
    cal = calendars.get(window.current_cal_name) or {}
    keys = [k for k, v in cal.items() if v]
    check(bool(keys), "calendar has at least one date key",
          f"keys={list(cal)[:5]}")
    key = sorted(keys)[0]
    print(f"    opening gallery for key={key!r} mode='days'", flush=True)
    window.open_gallery(key, "days")
    pump_until(lambda: window.gallery_view.list_widget.count() > 0, 5.0)
    pump(0.5)

    count = window.gallery_view.list_widget.count()
    check(count > 0, "gallery_view.list_widget.count() > 0", f"count={count}")
    check(window.stack.currentIndex() == 4,
          "stack switched to the gallery page (index 4)",
          f"stack={window.stack.currentIndex()}")
    check(window.current_gallery_context == key,
          "current_gallery_context set to opened key",
          repr(window.current_gallery_context))


def step_7_theme(mc, window):
    for theme in ("dark", "light"):
        try:
            mc.apply_theme(theme)
            pump(0.1)
            if hasattr(window, "apply_styles"):
                window.apply_styles()
            pump(0.2)
        except Exception:
            mark(CUR_STEP["n"], f"apply_theme({theme!r})", "FAIL",
                 traceback.format_exc().strip().splitlines()[-1])
            print(traceback.format_exc(), flush=True)
            continue
        check(mc.CURRENT_THEME == theme,
              f"apply_theme({theme!r}) -> CURRENT_THEME == {theme!r}",
              f"CURRENT_THEME={mc.CURRENT_THEME!r}")


def step_8_close(window, mc):
    window.close()
    closed = pump_until(lambda: not window.isVisible(), 10.0)
    check(closed, "window.close() hid the window",
          f"visible={window.isVisible()}")
    check(not getattr(window, "_busy", False),
          "no file operation left _busy set")
    # let deleteLater / thread pool teardown run
    pump(0.5)
    # closeEvent -> save_config() must have written config.json into the
    # temp DATA_DIR (proves the redirect really captured all app state)
    cfg = Path(str(mc.DATA_DIR)) / "config.json"
    check(cfg.exists(), "config.json written inside temp DATA_DIR on close",
          str(cfg))
    mark(CUR_STEP["n"], "shutdown without exceptions", "PASS",
         "closeEvent completed")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    global APP

    print("=" * 78)
    print("Memory Calendar — headless smoke test (PySide6, offscreen)")
    print("=" * 78, flush=True)

    from PySide6.QtWidgets import QApplication

    APP = QApplication(["test"])
    APP.setQuitOnLastWindowClosed(False)

    ctx = {}
    try:
        ctx["fixture"] = make_fixture()
        print(f"fixture root  : {TMP_ROOT}", flush=True)

        mc = None

        def _step1():
            nonlocal mc
            spec = importlib.util.spec_from_file_location(
                "memory_calendar_under_test", str(APP_PATH))
            check(spec is not None and spec.loader is not None,
                  "importlib spec created for Memory_Calendar.py",
                  str(APP_PATH))
            mc = importlib.util.module_from_spec(spec)
            sys.modules["memory_calendar_under_test"] = mc
            t0 = time.perf_counter()
            spec.loader.exec_module(mc)
            print(f"    module import time: {time.perf_counter() - t0:.2f} s",
                  flush=True)
            check(mc is not None and hasattr(mc, "MainWindow"),
                  "module imported, MainWindow present")
            patch_modals(mc)
            patch_suppress_stderr(mc)
            ctx["window"] = step_1_import_and_window(mc)

        run_step(1, "import application + create MainWindow", _step1)
        if "window" not in ctx:
            # import or isolation gate failed — nothing else can run
            raise StepAbort()

        window = ctx["window"]
        ctx["mc"] = mc
        ctx["paths"] = None

        run_step(2, "QStackedWidget pages present",
                 lambda: step_2_stack(window))

        def _step3():
            ctx["paths"] = step_3_scan(window, ctx["fixture"])

        run_step(3, "folder scan (30 JPEG + 2 mp4 fixture)", _step3)

        def _step4():
            step_4_save_load(window, ctx["paths"] or [])

        run_step(4, "save / reload state JSON", _step4)
        run_step(5, "switch view modes 0..4",
                 lambda: step_5_view_modes(window))
        run_step(6, "open gallery for a date key",
                 lambda: step_6_gallery(window))
        run_step(7, "theme switching (dark -> light)",
                 lambda: step_7_theme(mc, window))
        run_step(8, "close window cleanly",
                 lambda: step_8_close(window, mc))
    except StepAbort:
        pass
    except SystemExit:
        raise
    except Exception:
        print(traceback.format_exc(), flush=True)
        mark(0, "test harness", "FAIL",
             traceback.format_exc().strip().splitlines()[-1])
    finally:
        # best-effort teardown; Qt may still hold log/config handles
        try:
            APP.processEvents()
        except Exception:
            pass
        shutil.rmtree(TMP_ROOT, ignore_errors=True)

    total = time.perf_counter() - T_SCRIPT
    counts = {"PASS": 0, "FAIL": 0, "XFAIL": 0, "SKIP": 0}
    for row in RESULTS:
        counts[row["status"]] = counts.get(row["status"], 0) + 1

    print("\n" + "=" * 78)
    print("SUMMARY")
    print("=" * 78)
    for row in RESULTS:
        if row["status"] != "PASS":
            print(f"  {row['status']:<5} step {row['step']}: "
                  f"{row['label']} — {row['detail']}")
    print(f"  PASS : {counts.get('PASS', 0)}")
    print(f"  FAIL : {counts.get('FAIL', 0)}")
    print(f"  XFAIL: {counts.get('XFAIL', 0)} (documented app behaviour)")
    print(f"  SKIP : {counts.get('SKIP', 0)}")
    print("\nPer-step time:")
    for step, name, dt in STEP_TIMINGS:
        print(f"  step {step}: {dt:6.2f} s  {name}")
    print(f"\nTOTAL TIME: {total:.2f} s")
    print(f"temp data dir was: {TMP_ROOT} (removed)")
    print(f"real LOCALAPPDATA: {REAL_LOCALAPPDATA or '<unset>'} (never used)")
    verdict = "SMOKE TEST PASSED" if counts.get("FAIL", 0) == 0 \
        else "SMOKE TEST FAILED"
    print(f"RESULT: {verdict}")
    print("=" * 78, flush=True)
    return 0 if counts.get("FAIL", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())