#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Functional test for the Memory Calendar v3 modular build (PySide6).

    py -3.13 tests\\v3_functional.py

Harness pattern is copied from tests/v2_functional.py:
* LOCALAPPDATA -> temp dir and QT_QPA_PLATFORM=offscreen BEFORE import;
* the launcher Memory_Calendar.py is imported by path (it adds the project
  root to sys.path and re-exports the package);
* hard gate: mc.DATA_DIR must be under the temp root, otherwise exit 1;
* every modal helper (localized QMessageBox / QInputDialog / QFileDialog and
  the msg_* wrappers in every package module) is neutralised so no dialog can
  block the headless run.

The application/package is never modified.  A failing step is reported with
expected vs observed and the full traceback, and the run continues.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import tokenize
import traceback
import zipfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 0. Hard isolation, before importing the application.
# ---------------------------------------------------------------------------
REAL_LOCALAPPDATA = (os.environ.get("MC_V3_REAL_LOCALAPPDATA")
                     or os.environ.get("LOCALAPPDATA", ""))
TMP_ROOT = Path(tempfile.mkdtemp(prefix="mc_v3_func_"))
FAKE_LOCALAPPDATA = TMP_ROOT / "LocalAppData"
FAKE_LOCALAPPDATA.mkdir(parents=True, exist_ok=True)

os.environ["LOCALAPPDATA"] = str(FAKE_LOCALAPPDATA)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")

ROOT = Path(__file__).resolve().parent.parent
APP_PATH = ROOT / "Memory_Calendar.py"
PKG_DIR = ROOT / "memory_calendar"

RESULTS = []
CUR_STEP = {"n": 0}
STEP_TIMINGS = []
T_SCRIPT = time.perf_counter()


class StepAbort(Exception):
    pass


def mark(step, label, status, detail="", trace=None):
    row = {"step": step, "label": label, "status": status, "detail": detail}
    if trace:
        row["trace"] = trace
    RESULTS.append(row)
    line = f"[{status}] step {step}: {label}"
    if detail:
        line += f" — {detail}"
    print(line, flush=True)


def check(cond, label, detail="", fatal=True):
    if cond:
        mark(CUR_STEP["n"], label, "PASS", detail)
        return True
    mark(CUR_STEP["n"], label, "FAIL", detail)
    if fatal:
        raise StepAbort()
    return False


def xfail(label, reason):
    mark(CUR_STEP["n"], label, "XFAIL", reason)


def run_step(step, name, fn):
    CUR_STEP["n"] = step
    print(f"\n=== STEP {step}: {name} ===", flush=True)
    t0 = time.perf_counter()
    try:
        fn()
    except StepAbort:
        pass
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        mark(step, "unexpected exception", "FAIL",
             tb.strip().splitlines()[-1], trace=tb)
        print(tb, flush=True)
    dt = time.perf_counter() - t0
    STEP_TIMINGS.append((step, name, dt))
    print(f"--- step {step} finished in {dt:.2f} s", flush=True)


# ---------------------------------------------------------------------------
# Qt helpers
# ---------------------------------------------------------------------------
APP = None


def pump(seconds=0.15):
    end = time.perf_counter() + float(seconds)
    while time.perf_counter() < end:
        APP.processEvents()
        time.sleep(0.01)
    APP.processEvents()


def pump_until(predicate, timeout=6.0):
    end = time.perf_counter() + float(timeout)
    while time.perf_counter() < end:
        APP.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    APP.processEvents()
    return bool(predicate())


def norm(p):
    try:
        return os.path.normcase(os.path.normpath(str(p)))
    except Exception:
        return str(p)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def use_data_root(mc, root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    mc.configure_data_root(root)
    if not os.path.normcase(str(mc.DATA_DIR)).startswith(
            os.path.normcase(str(TMP_ROOT))):
        print("\n" + "!" * 78 + "\nFATAL: DATA_DIR escaped the temp folder.\n"
              f"  mc.DATA_DIR = {mc.DATA_DIR}\n  temp root   = {TMP_ROOT}\n"
              + "!" * 78, flush=True)
        mark(CUR_STEP["n"], "DATA_DIR isolated inside temp folder", "FAIL",
             f"{mc.DATA_DIR} not under {TMP_ROOT}")
        raise SystemExit(1)
    return root


def patch_modals(mc):
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

    yes = QMessageBox.StandardButton.Yes
    ok = QMessageBox.StandardButton.Ok

    def _question(*a, **k):
        return yes

    def _ok(*a, **k):
        return ok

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

    for cls in (QInputDialog, getattr(mc, "QInputDialog", None)):
        if cls is None:
            continue
        for name, ret in (("getText", ("", True)),
                          ("getMultiLineText", ("", True)),
                          ("getInt", (0, True)),
                          ("getDouble", (0.0, True)),
                          ("getItem", ("", True))):
            try:
                setattr(cls, name, staticmethod(lambda *a, _r=ret, **k: _r))
            except Exception:
                pass

    for cls in (QFileDialog, getattr(mc, "QFileDialog", None)):
        if cls is None:
            continue
        for name, ret in (("getExistingDirectory", ""),
                          ("getOpenFileName", ("", "")),
                          ("getSaveFileName", ("", ""))):
            try:
                setattr(cls, name, staticmethod(lambda *a, _r=ret, **k: _r))
            except Exception:
                pass

    # msg_info / msg_warning / msg_error use a real QMessageBox instance and
    # exec(), so replacing the class statics is not enough: replace the
    # function objects in every package module that imported them.
    mods = []
    try:
        from memory_calendar import bridge
        mods = list(bridge.MODULES) + [mc]
    except Exception:
        mods = [mc]
    for module in mods:
        for name in ("msg_info", "msg_warning", "msg_error"):
            if hasattr(module, name):
                try:
                    setattr(module, name, lambda *a, **k: None)
                except Exception:
                    pass


def patch_suppress_stderr(mc):
    try:
        from memory_calendar import render
        render.suppress_stderr = lambda *a, **k: __import__("contextlib").nullcontext()
    except Exception:
        pass


def neutralize_background(mc):
    for name in ("maybe_show_welcome", "check_auto_clean",
                 "_check_startup_missing"):
        if hasattr(mc.MainWindow, name):
            setattr(mc.MainWindow, name, lambda self, *a, **k: None)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def make_fixtures():
    from PIL import Image

    fx = TMP_ROOT / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    p1 = fx / "alpha.jpg"
    p2 = fx / "beta.jpg"
    p3 = fx / "gamma.jpg"
    p4 = fx / "delta.jpg"
    p800 = fx / "wide_800x600.jpg"
    Image.new("RGB", (120, 90), (90, 110, 130)).save(p1, "JPEG", quality=85)
    Image.new("RGB", (120, 90), (130, 100, 70)).save(p2, "JPEG", quality=85)
    Image.new("RGB", (120, 90), (60, 150, 90)).save(p3, "JPEG", quality=85)
    Image.new("RGB", (120, 90), (150, 60, 140)).save(p4, "JPEG", quality=85)
    Image.new("RGB", (800, 600), (70, 90, 120)).save(p800, "JPEG", quality=85)
    for f in (p1, p2, p3, p4, p800):
        if not f.is_file() or f.stat().st_size == 0:
            raise RuntimeError(f"fixture not created: {f}")
    return {k: str(v) for k, v in dict(p1=p1, p2=p2, p3=p3, p4=p4,
                                       p800=p800).items()}


# ---------------------------------------------------------------------------
# Step 1 — package / layers
# ---------------------------------------------------------------------------
def step_1_layout(mc, ctx):
    check(APP_PATH.is_file(), "launcher Memory_Calendar.py exists",
          str(APP_PATH))
    check((ROOT / "ARCHITECTURE.md").is_file(), "ARCHITECTURE.md exists",
          str(ROOT / "ARCHITECTURE.md"))
    check((ROOT / "tools" / "build_exe.py").is_file(),
          "tools/build_exe.py exists")
    check((ROOT / "tools" / "build_zipapp.py").is_file(),
          "tools/build_zipapp.py exists")

    mods = [p for p in PKG_DIR.rglob("*.py")
            if "__pycache__" not in p.parts]
    check(len(mods) >= 17, "memory_calendar package has >= 17 .py modules",
          f"found {len(mods)}")

    mw_mod = getattr(getattr(mc, "MainWindow", None), "__module__", "")
    check(mw_mod == "memory_calendar.main_window",
          "mc.MainWindow comes from memory_calendar.main_window",
          f"__module__={mw_mod!r}")
    check(callable(getattr(mc, "render_image", None)),
          "mc.render_image exists and is callable",
          repr(getattr(mc, "render_image", None)))
    check(callable(getattr(mc, "configure_data_root", None)),
          "facade exposes configure_data_root",
          repr(getattr(mc, "configure_data_root", None)))
    check(getattr(mc, "DB_SCHEMA_VERSION", None) == 3,
          "DB_SCHEMA_VERSION == 3",
          f"got {getattr(mc, 'DB_SCHEMA_VERSION', None)!r}")


# ---------------------------------------------------------------------------
# Step 2 — schema v3 additive upgrade
# ---------------------------------------------------------------------------
V2_FILES_SQL = """
CREATE TABLE files (
    path TEXT PRIMARY KEY, kind TEXT, ext TEXT, size INTEGER,
    mtime_ns INTEGER, capture_date TEXT,
    rating INTEGER NOT NULL DEFAULT 0,
    edit_rev INTEGER NOT NULL DEFAULT 1,
    rotate INTEGER NOT NULL DEFAULT 0,
    crop_x REAL, crop_y REAL, crop_w REAL, crop_h REAL,
    gps_lat REAL, gps_lon REAL, gps_alt REAL,
    err_missing INTEGER NOT NULL DEFAULT 0,
    err_unreadable INTEGER NOT NULL DEFAULT 0,
    err_unsupported INTEGER NOT NULL DEFAULT 0,
    err_thumb INTEGER NOT NULL DEFAULT 0,
    err_meta INTEGER NOT NULL DEFAULT 0,
    added_at TEXT, updated_at TEXT
);
"""


def step_2_schema_v3(mc, ctx):
    p1 = ctx["p1"]
    db = TMP_ROOT / "schema_v2.db"
    if db.exists():
        db.unlink()
    con = sqlite3.connect(str(db))
    try:
        con.executescript(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);"
            "CREATE TABLE calendars (id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " name TEXT NOT NULL UNIQUE, position INTEGER NOT NULL DEFAULT 0,"
            " created_at TEXT);"
            + V2_FILES_SQL
            + "CREATE TABLE calendar_files (calendar_id INTEGER NOT NULL,"
            " path TEXT NOT NULL, capture_date TEXT, capture_source TEXT,"
            " PRIMARY KEY (calendar_id, path));")
        con.execute("INSERT INTO meta(key, value) VALUES('schema_version','2')")
        con.execute("INSERT INTO calendars(id, name, position)"
                    " VALUES(1, 'OldCal', 0)")
        con.execute(
            "INSERT INTO files(path, kind, ext, rating, edit_rev, rotate)"
            " VALUES(?, 'photo', '.jpg', 5, 7, 90)", (p1,))
        con.execute("INSERT INTO calendar_files(calendar_id, path,"
                    " capture_date) VALUES(1, ?, '2024-05-10')", (p1,))
        con.commit()
        cols_before = {r[1] for r in con.execute("PRAGMA table_info(files)")}
    finally:
        con.close()
    check("adjustments" not in cols_before,
          "v2 fixture files table has no adjustments column",
          f"cols={sorted(cols_before)[-4:]}")

    store = mc.MediaStore(str(db))
    try:
        ok = store.ensure_schema()
        check(ok is True, "MediaStore.ensure_schema() returned True", repr(ok))
        cols = {r[1] for r in store._con().execute("PRAGMA table_info(files)")}
        check("adjustments" in cols,
              "PRAGMA table_info(files) now contains adjustments",
              "ok" if "adjustments" in cols
              else f"missing; cols={sorted(cols)[-5:]}")
        check(store.schema_version() == 3, "schema_version upgraded to 3",
              f"got {store.schema_version()}")
        meta = store.get_file_meta(p1) or {}
        check(norm(meta.get("path")) == norm(p1),
              "pre-existing file row is still readable",
              f"row={meta.get('path')!r}")
        check(meta.get("rating") == 5 and meta.get("rotate") == 90,
              "old row values preserved (rating=5, rotate=90)",
              f"rating={meta.get('rating')!r}, rotate={meta.get('rotate')!r}")
        adj = store.get_adjustments(p1)
        check(isinstance(adj, dict) and not any(abs(v) > 0.01
                                                for v in adj.values()),
              "migrated row has a neutral adjustment profile",
              f"adj={adj}")
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Step 3 — All Media membership + calendar dropdown
# ---------------------------------------------------------------------------
def build_window(mc, ctx):
    root = use_data_root(mc, TMP_ROOT / "data_main")
    window = mc.MainWindow()
    window.resize(1200, 820)
    window.show()
    pump(0.25)
    ctx["window"] = window
    ctx["root"] = root
    return window


def seed_state(window, p1, p2, extra_event=None):
    state = {
        "calendars": {"A": {"2024-05-10": [p1]},
                      "B": {"2024-05-11": [p2]}},
        "duplicates": {},
        "categories": {},
        "priority": list(mc_priority(window)),
        "current_cal": "A",
    }
    if extra_event:
        state["categories"][extra_event] = [p1]
    ok = window.store.sync_state(state, reason="v3-test")
    window._reload_from_store()
    window.current_cal_name = "A"
    return ok


def mc_priority(window):
    return getattr(window, "priority", None) or ["folder", "mtime", "exif",
                                                 "ctime"]


def step_3_all_media(mc, ctx):
    window = build_window(mc, ctx)
    p1, p2, p3 = ctx["p1"], ctx["p2"], ctx["p3"]
    ok = seed_state(window, p1, p2, extra_event="EventC")
    check(ok is True, "sync_state wrote A/B calendars + event-only file",
          repr(ok))

    # event-only membership for C: event_files but NOT calendar_files
    con = window.store._con()
    eid = con.execute("SELECT id FROM events WHERE name='EventC'").fetchone()
    if eid is not None:
        # remove p3 from any calendar row just in case, keep only event row
        con.execute("DELETE FROM calendar_files WHERE path=?", (p3,))
        con.execute("INSERT OR IGNORE INTO event_files(event_id, path)"
                    " VALUES(?, ?)", (eid[0], p3))
        con.execute("INSERT OR IGNORE INTO files(path, kind, ext, rating,"
                    " edit_rev) VALUES(?, 'photo', '.jpg', 0, 1)", (p3,))
        con.commit()
    else:
        con.execute("INSERT INTO events(name) VALUES('EventC')")
        eid = con.execute("SELECT id FROM events WHERE name='EventC'"
                          ).fetchone()
        con.execute("DELETE FROM calendar_files WHERE path=?", (p3,))
        con.execute("INSERT OR IGNORE INTO event_files(event_id, path)"
                    " VALUES(?, ?)", (eid[0], p3))
        con.execute("INSERT OR IGNORE INTO files(path, kind, ext, rating,"
                    " edit_rev) VALUES(?, 'photo', '.jpg', 0, 1)", (p3,))
        con.commit()
    window._reload_from_store()

    rows = window.store.query_files(limit=100)
    got = sorted(norm(r["path"]) for r in rows)
    want = sorted([norm(p1), norm(p2)])
    check(got == want, "query_files() default excludes event-only file C",
          f"got {[os.path.basename(x) for x in got]}")
    check(window.store.count_files() == 2, "count_files() == 2",
          f"got {window.store.count_files()}")

    window.open_all_media()
    pump(0.2)
    bar = window.gallery_view.filter_bar
    items = [bar.combo_calendar.itemText(i)
             for i in range(bar.combo_calendar.count())]
    check(items and items[0] == "All calendars",
          'combo_calendar first item is "All calendars"', f"items={items}")
    check("A" in items and "B" in items,
          "combo_calendar lists calendars A and B", f"items={items}")

    model = window.gallery_view.model
    check(model is not None, "gallery model exists after open_all_media",
          repr(model))
    if model is None:
        raise StepAbort()

    idx = bar.combo_calendar.findData("A")
    check(idx >= 0, "combo_calendar contains data entry for A", f"idx={idx}")
    bar.combo_calendar.setCurrentIndex(idx)
    pump(0.15)
    loaded = [norm(p) for p in model.loaded_paths()]
    check(loaded == [norm(p1)], "selecting calendar A narrows the model to A",
          f"loaded={[os.path.basename(x) for x in loaded]}")
    # leave the gallery unrestricted again
    bar.combo_calendar.setCurrentIndex(0)
    pump(0.1)
    ctx["all_media_loaded"] = [norm(p) for p in model.loaded_paths()]


# ---------------------------------------------------------------------------
# Step 4 — scan results are flushed before any view refresh
# ---------------------------------------------------------------------------
def step_4_scan_flush(mc, ctx):
    window = ctx["window"]
    p3, p4 = ctx["p3"], ctx["p4"]

    # direct scan-merge path (deterministic): feed scan_finished two files
    window.stack.setCurrentIndex(0)
    window.current_gallery_context = None
    window._scanned_files = {p3: "2024-06-01", p4: "2024-06-01"}
    window._scan_cal_name = "A"
    window._scan_cal_id = id(window.calendars.get("A"))
    window._scan_cancelled = False
    window.scan_thread = None
    window._scan_in_progress = False
    window._busy = False

    seq = []
    orig_save = window._do_save_json

    def _save(*a, **k):
        seq.append("save")
        return orig_save(*a, **k)

    orig_cvm = window.change_view_mode

    def _cvm(i):
        seq.append("refresh")
        return orig_cvm(i)

    window._do_save_json = _save
    window.change_view_mode = _cvm
    try:
        window.scan_finished(None)
        pump(0.1)
    finally:
        window._do_save_json = orig_save
        window.change_view_mode = orig_cvm

    check("save" in seq, "scan_finished calls _do_save_json (force save)",
          f"sequence={seq}")
    if "save" in seq and "refresh" in seq:
        check(seq.index("save") < seq.index("refresh"),
              "scan flush happens BEFORE the view refresh",
              f"sequence={seq}")
    else:
        check(False, "scan flush happens BEFORE the view refresh",
              f"sequence={seq}")

    check(not window._save_timer.isActive(),
          "debounced save timer is stopped after the scan flush",
          f"active={window._save_timer.isActive()}")

    # immediately open All Media: the new rows must already be visible
    window.open_all_media()
    pump(0.15)
    model = window.gallery_view.model
    loaded = [norm(p) for p in (model.loaded_paths() if model else [])]
    check(norm(p3) in loaded and norm(p4) in loaded,
          "newly scanned files are visible in All Media immediately",
          f"loaded={[os.path.basename(x) for x in loaded]}")


# ---------------------------------------------------------------------------
# Step 5 — Esc leaves the gallery
# ---------------------------------------------------------------------------
def step_5_esc(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = ctx["window"]
    window.open_all_media()
    pump(0.15)
    check(window.stack.currentIndex() == 4, "All Media opened (stack 4)",
          f"stack={window.stack.currentIndex()}")

    view = window.gallery_view.view
    backs = []
    window.gallery_view.go_back.connect(lambda: backs.append(1))
    view.setFocus()
    pump(0.05)
    QTest.keyClick(view, Qt.Key.Key_Escape)
    pump(0.15)
    check(window.stack.currentIndex() != 4,
          "Esc changed the stack away from the gallery",
          f"stack={window.stack.currentIndex()}")
    check(len(backs) == 1, "gallery go_back emitted exactly once",
          f"count={len(backs)}")


# ---------------------------------------------------------------------------
# Step 6 — double click opens exactly once
# ---------------------------------------------------------------------------
def step_6_double_click(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = ctx["window"]
    window.open_all_media()
    pump(0.1)
    window.stack.setCurrentIndex(4)
    window.show()
    pump(0.25)
    model = window.gallery_view.model
    view = window.gallery_view.view
    check(model is not None, "gallery model present", repr(model))
    if model is None:
        raise StepAbort()

    rows = model.file_rows()
    check(bool(rows), "gallery has file rows", f"rows={len(rows)}")
    if not rows:
        raise StepAbort()
    view.doItemsLayout()
    pump(0.05)
    target = None
    for row in rows:
        rect = view.visualRect(model.index(row, 0))
        if rect.isValid() and rect.width() > 4 and rect.height() > 4:
            target = rect
            break
    check(target is not None, "a file tile has a usable visualRect",
          f"first rows={rows[:5]}")
    if target is None:
        raise StepAbort()

    opened = []
    window.gallery_view.open_image.connect(
        lambda path, files: opened.append((path, list(files))))
    QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton,
                      pos=target.center())
    pump(0.2)
    check(len(opened) == 1, "double click fired open_image exactly once",
          f"count={len(opened)}")
    check(window.stack.currentIndex() == 5,
          "double click switched to the viewer (stack 5)",
          f"stack={window.stack.currentIndex()}")
    if window.stack.currentIndex() == 5:
        window._on_viewer_back()
        pump(0.1)


# ---------------------------------------------------------------------------
# Step 7 — crop is relative to the original, dialog shows the full frame
# ---------------------------------------------------------------------------
def step_7_crop_original(mc, ctx):
    window = ctx["window"]
    store = window.store
    p800 = ctx["p800"]
    store.set_file_stats(p800, size=os.path.getsize(p800),
                         mtime_ns=int(os.stat(p800).st_mtime_ns))

    store.set_edit(p800, clear=True)
    full = mc.render_image(store, p800, 800, "fit", use_cache=False)
    check(not full.isNull(), "full render of 800x600 fixture",
          "ok" if not full.isNull() else "null")
    w0, h0 = full.width(), full.height()
    check((w0, h0) == (800, 600), "full render is 800x600", f"{w0}x{h0}")

    store.set_edit(p800, crop=(0.25, 0.25, 0.5, 0.5))
    cropped = mc.render_image(store, p800, 800, "fit", use_cache=False)
    w1, h1 = cropped.width(), cropped.height()
    check((w1, h1) == (400, 300), "cropped render is 400x300 native",
          f"{w1}x{h1}")

    ignored = mc.render_image(store, p800, 800, "fit", use_cache=False,
                              ignore_crop=True)
    w2, h2 = ignored.width(), ignored.height()
    check((w2, h2) == (800, 600), "ignore_crop=True renders the full 800x600",
          f"{w2}x{h2}")

    dlg = mc.CropDialog(p800, store)
    try:
        overlay_img = dlg.overlay.image()
        check(not overlay_img.isNull(), "CropDialog overlay loaded an image",
              "ok" if not overlay_img.isNull() else "null")
        check((overlay_img.width(), overlay_img.height()) == (800, 600),
              "CropDialog overlay shows the FULL image, not the crop",
              f"{overlay_img.width()}x{overlay_img.height()} (want 800x600)")
    finally:
        dlg.close()
        store.set_edit(p800, clear=True)


# ---------------------------------------------------------------------------
# Step 8 — colour adjustments invalidate the render, never touch the file
# ---------------------------------------------------------------------------
def _mean_rgb(qimage, samples=6):
    if qimage is None or qimage.isNull():
        return 0.0
    w, h = qimage.width(), qimage.height()
    total = 0.0
    n = 0
    for i in range(samples):
        for j in range(samples):
            x = max(0, min(w - 1, int((i + 0.5) * w / samples)))
            y = max(0, min(h - 1, int((j + 0.5) * h / samples)))
            c = qimage.pixelColor(x, y)
            total += (c.red() + c.green() + c.blue()) / 3.0
            n += 1
    return total / max(1, n)


def step_8_adjustments(mc, ctx):
    window = ctx["window"]
    store = window.store
    p1, p2 = ctx["p1"], ctx["p2"]

    store.reset_edits([p1])
    base = mc.render_image(store, p1, 200, "fit", use_cache=False)
    base_mean = _mean_rgb(base)
    sha_before = sha256_of(p1)

    n = store.set_adjustments([p1], {"brightness": 100})
    check(n == 1, "set_adjustments() accepted one path", f"returned {n}")
    bright = mc.render_image(store, p1, 200, "fit", use_cache=False)
    bright_mean = _mean_rgb(bright)
    check(bright_mean > base_mean + 8.0,
          "brightness=100 makes the rendered tile brighter",
          f"mean {base_mean:.1f} -> {bright_mean:.1f}")
    check(sha256_of(p1) == sha_before,
          "colour adjustments leave the FILE BYTES untouched",
          "sha same" if sha256_of(p1) == sha_before else "sha CHANGED")

    rev1 = int((store.get_file_meta(p1) or {}).get("edit_rev") or 0)
    rev2 = int((store.get_file_meta(p2) or {}).get("edit_rev") or 0)
    preset = {"brightness": 20, "contrast": 15, "saturation": 10}
    m = store.set_adjustments([p1, p2], preset)
    check(m == 2, "batch set_adjustments() accepted two paths", f"returned {m}")
    row1 = store.get_file_meta(p1) or {}
    row2 = store.get_file_meta(p2) or {}
    ok_json = True
    for row in (row1, row2):
        raw = row.get("adjustments")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {}
        ok_json = ok_json and abs(float(parsed.get("brightness", 0)) - 20) < 0.01
    check(ok_json, "both rows carry the JSON adjustment profile",
          f"p1={row1.get('adjustments')!r} p2={row2.get('adjustments')!r}")
    check(int(row1.get("edit_rev") or 0) > rev1
          and int(row2.get("edit_rev") or 0) > rev2,
          "edit_rev incremented for both batch targets",
          f"rev {rev1}->{row1.get('edit_rev')}, {rev2}->{row2.get('edit_rev')}")

    reset = store.reset_edits([p1, p2])
    check(reset == 2, "reset_edits() accepted two paths", f"returned {reset}")
    cleared = True
    for p in (p1, p2):
        row = store.get_file_meta(p) or {}
        adj = store.get_adjustments(p)
        cleared = cleared and row.get("adjustments") is None and \
            not any(abs(v) > 0.01 for v in adj.values())
    check(cleared, "reset_edits() clears the adjustment profiles",
          "ok" if cleared else "one row still has a profile")


# ---------------------------------------------------------------------------
# Step 9 — PhotoEditDialog batch apply
# ---------------------------------------------------------------------------
def step_9_photo_edit(mc, ctx):
    from memory_calendar.features.photo_edit import PhotoEditDialog

    window = ctx["window"]
    store = window.store
    p1, p2 = ctx["p1"], ctx["p2"]
    dlg = PhotoEditDialog(store, [p1, p2])
    try:
        dlg._set_values({"brightness": 33, "contrast": 11})
        check(abs(float(dlg.values.get("brightness", 0)) - 33) < 0.01,
              "PhotoEditDialog._set_values updated dialog.values",
              f"values={ {k: dlg.values.get(k) for k in ('brightness','contrast')} }")
        check(dlg.chk_batch.isChecked(),
              "batch checkbox checked for a 2-file selection",
              f"checked={dlg.chk_batch.isChecked()}")

        dlg._apply()
        pump(0.05)
        changed = []
        for p in (p1, p2):
            row = store.get_file_meta(p) or {}
            raw = row.get("adjustments")
            try:
                parsed = json.loads(raw) if raw else {}
            except Exception:
                parsed = {}
            changed.append(abs(float(parsed.get("brightness", 0)) - 33) < 0.01)
        check(all(changed), "PhotoEditDialog batch apply changed both files",
              f"changed={changed}")
    finally:
        try:
            dlg.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Step 10 — named presets persist
# ---------------------------------------------------------------------------
def step_10_presets(mc, ctx):
    from memory_calendar.features import adjustments as adj

    store = ctx["window"].store
    values = {"brightness": 12, "contrast": 7, "saturation": -4}
    ok = adj.save_preset(store, "V3 Test Look", values)
    check(ok is True, "save_preset() returned True", repr(ok))
    loaded = adj.load_presets(store)
    got = loaded.get("V3 Test Look")
    check(isinstance(got, dict), "load_presets() returns the saved preset",
          f"keys={sorted(loaded)[:6]}...")
    if isinstance(got, dict):
        check(abs(float(got.get("brightness", 0)) - 12) < 0.01
              and abs(float(got.get("contrast", 0)) - 7) < 0.01,
              "saved preset values survived a reload",
              f"got brightness={got.get('brightness')}, contrast={got.get('contrast')}")


# ---------------------------------------------------------------------------
# Step 11 — map async load, thumbnails, signal signatures
# ---------------------------------------------------------------------------
def step_11_map_async(mc, ctx):
    window = ctx["window"]
    store = window.store
    p1, p2 = ctx["p1"], ctx["p2"]

    # GPS is already seeded through the store; do not start the EXIF backfill.
    window._start_gps_backfill = lambda *a, **k: None
    n = store.set_gps_many([(p1, 48.85, 2.35), (p2, 35.68, 139.69)])
    check(n == 2, "set_gps_many() stored two coordinates", f"returned {n}")
    check(len(store.gps_points()) == 2, "gps_points() returns two rows",
          f"got {len(store.gps_points())}")

    window.open_map()
    ok = pump_until(
        lambda: (not window.map_view._loading
                 and len(window.map_view._points) == 2),
        10.0)
    check(ok, "MapPage finished its async load with 2 points",
          f"loading={window.map_view._loading}, "
          f"points={len(window.map_view._points)}")
    mw = window.map_view.map
    check(mw is not None, "MapPage has a WorldMapWidget", repr(mw))
    check(len(getattr(mw, "_points", [])) == 2,
          "world map widget holds 2 points", f"got {len(mw._points)}")
    check(callable(getattr(mw, "_thumb_provider", None)),
          "map thumbnail provider is callable",
          repr(getattr(mw, "_thumb_provider", None)))

    # force a paint at zoom 4: the provider requests a thumbnail for markers
    mw.resize(820, 520)
    mw.set_points([
        {"lat": 48.85, "lon": 2.35, "count": 1, "paths": [p1]},
        {"lat": 35.68, "lon": 139.69, "count": 1, "paths": [p2]},
    ])
    mw.center_on(48.85, 2.35, 4.0)
    pump(0.05)
    try:
        mw.grab()
    except Exception:
        pass
    got_thumb = pump_until(lambda: len(window.map_view._thumbs) >= 1, 8.0)
    check(got_thumb, "at least one map thumbnail callback populated _thumbs",
          f"thumbs={len(window.map_view._thumbs)}")

    # Paint the cluster layer directly: this is where a populated thumbnail is
    # actually drawn.  QWidget.paintEvent exceptions are swallowed by Qt, so a
    # direct QPainter call is the only way to surface a real paint failure.
    from PySide6.QtGui import QColor, QPainter, QPixmap
    canvas = QPixmap(max(20, mw.width()), max(20, mw.height()))
    canvas.fill(QColor(0, 0, 0, 0))
    painter = QPainter(canvas)
    paint_err = None
    try:
        mw._paint_clusters(painter, mw._palette())
    except Exception:
        paint_err = traceback.format_exc()
    finally:
        painter.end()
    if paint_err:
        _lines = paint_err.strip().splitlines()
        _msg = next((ln for ln in reversed(_lines)
                     if ln.startswith(("TypeError", "ValueError", "RuntimeError",
                                       "AttributeError", "NameError"))),
                    _lines[-1] if _lines else "paint failed")
        mark(CUR_STEP["n"], "painting map clusters with a thumbnail does not raise",
             "FAIL", _msg, trace=paint_err)
    else:
        mark(CUR_STEP["n"], "painting map clusters with a thumbnail does not raise",
             "PASS", "ok")
    # Drain the thumbnail cache so later repaints do not spam the same Qt error.
    window.map_view._thumbs.clear()

    # clusterActivated carries (lat, lon, count, paths)
    clusters = []

    def _on_cluster_slot(lat, lon, count, paths):
        clusters.append((lat, lon, count, list(paths)))

    try:
        mw.clusterActivated.connect(_on_cluster_slot)
        connected = True
    except Exception as exc:
        connected = False
        check(False, "clusterActivated accepts a 4-argument slot", repr(exc))
    if connected:
        mw.clusterActivated.emit(1.0, 2.0, 3, [p1])
        check(len(clusters) == 1 and clusters[0][0] == 1.0
              and clusters[0][1] == 2.0 and clusters[0][2] == 3
              and list(clusters[0][3]) == [p1],
              "clusterActivated delivered (lat, lon, count, paths)",
              f"got {clusters}")

    # photos_activated(list, str) is wired to open_photos_from_map
    window.stack.setCurrentIndex(6)
    window.open_photos_from_map([p1, p2], p1)
    pump(0.1)
    check(window.stack.currentIndex() == 5,
          "open_photos_from_map(list) opened the viewer",
          f"stack={window.stack.currentIndex()}")
    viewer_files = [norm(p) for p in (window.image_viewer.files or [])]
    check(set(viewer_files) == {norm(p1), norm(p2)},
          "viewer playlist is the whole cluster list",
          f"files={[os.path.basename(x) for x in viewer_files]}")
    if window.stack.currentIndex() == 5:
        window._on_viewer_back()
        pump(0.1)


# ---------------------------------------------------------------------------
# Step 12 — returning from the viewer restores the map viewport
# ---------------------------------------------------------------------------
def step_12_map_viewport(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]
    window.stack.setCurrentIndex(6)
    mw = window.map_view.map
    mw.center_on(48.85, 2.35, 8.0)
    pump(0.05)
    before = window.map_view.viewport_state()

    window.open_photo_from_map(p1)
    pump(0.1)
    check(window.stack.currentIndex() == 5,
          "open_photo_from_map opened the viewer", 
          f"stack={window.stack.currentIndex()}")
    window._on_viewer_back()
    pump(0.15)
    check(window.stack.currentIndex() == 6,
          "viewer back returned to the map (stack 6)",
          f"stack={window.stack.currentIndex()}")
    after = window.map_view.viewport_state()
    dz = abs(float(after.get("zoom", 0)) - float(before.get("zoom", 0)))
    c0 = before.get("center", (0, 0))
    c1 = after.get("center", (0, 0))
    dc = max(abs(float(c1[0]) - float(c0[0])), abs(float(c1[1]) - float(c0[1])))
    check(dz < 0.01 and dc < 0.5,
          "map zoom/center restored after returning from the viewer",
          f"zoom {before.get('zoom')}->{after.get('zoom')}, "
          f"center delta {dc:.3f}")


# ---------------------------------------------------------------------------
# Step 13 — empty month/day placeholders
# ---------------------------------------------------------------------------
def step_13_placeholders(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]
    window.calendars["OnlyMay"] = {"2024-05-10": [p1]}
    window.categories.setdefault("OnlyMayEvent", [])
    window.current_cal_name = "OnlyMay"
    cv = window.calendar_view

    window.config["show_empty_placeholders"] = True
    cv.invalidate_data_cache()
    window.change_view_mode(0)
    pump(0.1)
    may = [k for k in cv.items if isinstance(k, str) and k.startswith("2024-05-")]
    check(len(may) == 31,
          "with placeholders ON the May grid has all 31 day cards",
          f"got {len(may)} day keys (items={len(cv.items)})")
    check("2024-05-01" in cv.items and "2024-05-31" in cv.items,
          "empty May days 01 and 31 are present", f"may={sorted(may)[:3]}...")

    window.config["show_empty_placeholders"] = False
    cv.invalidate_data_cache()
    window.change_view_mode(0)
    pump(0.1)
    keys = sorted(k for k in cv.items if isinstance(k, str))
    check(keys == ["2024-05-10"],
          "with placeholders OFF only the present day remains",
          f"items={keys}")


# ---------------------------------------------------------------------------
# Step 14 — the import overlay is a non-modal QWidget
# ---------------------------------------------------------------------------
def step_14_import_overlay(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog

    window = ctx["window"]
    window.resize(1200, 820)
    pump(0.05)
    dlg = mc.ScanProgressDialog(window)
    try:
        check(isinstance(dlg, __import__("PySide6.QtWidgets", fromlist=["QWidget"]).QWidget),
              "ScanProgressDialog is a QWidget", type(dlg).__name__)
        check(not isinstance(dlg, QDialog),
              "ScanProgressDialog is NOT a QDialog", type(dlg).__name__)
        check(dlg.windowModality() == Qt.WindowModality.NonModal,
              "ScanProgressDialog is non-modal",
              f"modality={dlg.windowModality()}")
        dlg.show()
        pump(0.1)
        dlg.set_progress(5, 10)
        check(dlg.bar.value() == 5, "progress bar shows value 5",
              f"value={dlg.bar.value()}")
        count_text = dlg.lbl_count.text()
        check("5" in count_text and "10" in count_text,
              "lbl_count shows 5 and 10", f"text={count_text!r}")
        check(dlg.width() == window.rect().width()
              and dlg.height() == window.rect().height(),
              "overlay geometry covers the window",
              f"overlay={dlg.width()}x{dlg.height()}, "
              f"window={window.rect().width()}x{window.rect().height()}")
    finally:
        dlg.close()


# ---------------------------------------------------------------------------
# Step 15 — Help replays the tutorial; overlay follows the window
# ---------------------------------------------------------------------------
def step_15_help_replay(mc, ctx):
    window = ctx["window"]
    help_view = window.help_view
    check(hasattr(help_view, "replay_tutorial"),
          "HelpWidget has a replay_tutorial signal", type(help_view).__name__)
    fired = []
    help_view.replay_tutorial.connect(lambda: fired.append(1))
    help_view.btn_replay.click()
    pump(0.2)
    check(len(fired) == 1, "clicking replay emits replay_tutorial once",
          f"count={len(fired)}")
    check(getattr(window, "_tour", None) is not None,
          "start_tutorial created the OnboardingOverlay (via the signal)",
          repr(getattr(window, "_tour", None)))

    window.resize(1180, 760)
    pump(0.15)
    tour = getattr(window, "_tour", None)
    check(tour is not None, "tour overlay still exists after resize",
          repr(tour))
    if tour is not None:
        g, r = tour.geometry(), window.rect()
        check(g.width() == r.width() and g.height() == r.height(),
              "tour overlay geometry matches the resized window",
              f"overlay={g.width()}x{g.height()}, window={r.width()}x{r.height()}")
        try:
            tour.dismiss()
            pump(0.1)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Step 16 — AssignEventDialog remembers the last event
# ---------------------------------------------------------------------------
def step_16_last_event(mc, ctx):
    window = ctx["window"]
    window.categories.setdefault("Trip", [])
    window.categories.setdefault("Other", [])
    window.config["last_event"] = "Trip"
    window.save_config()
    cfg_path = Path(str(mc.CONFIG_FILE))
    persisted = False
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            # save_config writes {"cache": <config>, "undo_limit": ...}
            persisted = data.get("cache", {}).get("last_event") == "Trip"
        except Exception:
            persisted = False
    check(persisted, "config.json persists config['last_event']=='Trip'",
          f"path={cfg_path}")

    dlg = mc.AssignEventDialog(["Trip", "Other"],
                               default_name=window.config.get("last_event"))
    try:
        check(dlg.combo.currentText() == "Trip",
              "AssignEventDialog preselects default_name='Trip'",
              f"current={dlg.combo.currentText()!r}")
    finally:
        dlg.close()


# ---------------------------------------------------------------------------
# Step 17 — slideshow transport bar
# ---------------------------------------------------------------------------
def step_17_slideshow_controls(mc, ctx):
    from PySide6.QtGui import QColor, QImage

    controls = mc.SlideshowControls()
    controls.show()
    pump(0.1)
    try:
        controls.set_state(True)
        pump(0.02)
        check(controls.btn_play.toolTip() == "Pause",
              "set_state(True) switches the play button to Pause",
              f"tooltip={controls.btn_play.toolTip()!r}")
        check(not controls.btn_play.icon().isNull(),
              "play button has a non-null icon",
              "ok" if not controls.btn_play.icon().isNull() else "icon is null")
        controls.set_state(False)
        check(controls.btn_play.toolTip() == "Play",
              "set_state(False) switches back to Play",
              f"tooltip={controls.btn_play.toolTip()!r}")

        controls.set_counter(1, 3)
        check(controls.lbl_counter.text() == "2 of 3",
              "set_counter(1, 3) shows '2 of 3'",
              f"text={controls.lbl_counter.text()!r}")

        img = QImage(100, 80, QImage.Format.Format_RGB32)
        img.fill(QColor(180, 40, 40))
        controls.set_next_preview(path=ctx["p1"], image=img)
        pump(0.05)
        pm = controls.lbl_next.pixmap()
        check(controls.lbl_next.isVisible(), "next-preview label is visible",
              f"visible={controls.lbl_next.isVisible()}")
        check(pm is not None and not pm.isNull(),
              "next-preview pixmap is non-null",
              f"pixmap={pm!r}")

        seconds = []
        controls.intervalChanged.connect(lambda s: seconds.append(int(s)))
        controls._on_interval_activated(1)   # preset index 1 -> 3 seconds
        check(seconds == [3], "interval preset change emits 3 seconds",
              f"emitted={seconds}")
    finally:
        controls.close()


# ---------------------------------------------------------------------------
# Step 18 — navigation order / icons, force-resort visibility
# ---------------------------------------------------------------------------
def step_18_nav(mc, ctx):
    window = ctx["window"]
    buttons = [
        ("cal", window.btn_nav_cal), ("mgr", window.btn_nav_mgr),
        ("all", window.btn_nav_all), ("map", window.btn_nav_map),
        ("set", window.btn_nav_set), ("help", window.btn_nav_help),
        ("about", window.btn_nav_about),
    ]
    for name, btn in buttons:
        check(btn is not None, f"nav button '{name}' exists", repr(btn))
    nav_bar = window.btn_nav_cal.parentWidget()
    lay = nav_bar.layout() if nav_bar is not None else None
    order = []
    if lay is not None:
        members = {id(b): n for n, b in buttons}
        for i in range(lay.count()):
            item = lay.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None and id(w) in members:
                order.append(members[id(w)])
    check(order == [n for n, _ in buttons],
          "nav layout order is cal..about",
          f"order={order}")

    missing = [n for n, b in buttons if b is not None and b.icon().isNull()]
    check(not missing, "every nav button has a non-null icon",
          f"null icons={missing}")

    # force-resort is a duplicates-only action
    window.change_view_mode(0)
    pump(0.05)
    check(window.btn_force_resort.isVisible() is False,
          "btn_force_resort hidden in Days view",
          f"visible={window.btn_force_resort.isVisible()}")
    window.last_dups = {"g1": [ctx["p1"], ctx["p2"]]}
    window.change_view_mode(4)
    pump(0.15)
    check(window.btn_force_resort.isVisible() is False,
          "btn_force_resort hidden in Duplicates view",
          f"visible={window.btn_force_resort.isVisible()}")
    window.change_view_mode(0)
    pump(0.05)

    app_src = (PKG_DIR / "app.py").read_text(encoding="utf-8")
    has_max = "showMaximized()" in app_src
    check(has_max, "app.main() calls window.showMaximized()",
          "ok" if has_max else "not found in app.py")


# ---------------------------------------------------------------------------
# Step 19 — comments / strings are clean (Cyrillic, mojibake, emoji)
# ---------------------------------------------------------------------------
CYRILLIC = set(range(0x0400, 0x0500)) | set(range(0x0500, 0x0530))
MOJIBAKE = ("рџ", "вЊ", "вЂ", "В«")


def _has_cyrillic(text):
    return any(ord(ch) in CYRILLIC for ch in text)


def _emojiish(ch):
    o = ord(ch)
    return (0x1F000 <= o <= 0x1FAFF) or (0x2600 <= o <= 0x27BF) \
        or o in (0xFE0F, 0x200D, 0x20E3)


def _docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                yield doc


def step_19_clean_text(mc, ctx):
    py_files = sorted(p for p in PKG_DIR.rglob("*.py")
                      if "__pycache__" not in p.parts)
    cyr = []
    markers = []
    for path in py_files:
        try:
            src = path.read_text(encoding="utf-8")
        except Exception as exc:
            print(f"    (skip {path.name}: {exc!r})", flush=True)
            continue
        # comments
        try:
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.COMMENT and _has_cyrillic(tok.string):
                    cyr.append((str(path.relative_to(ROOT)), tok.start[0],
                                tok.string.strip()[:80]))
        except Exception:
            pass
        # docstrings
        try:
            tree = ast.parse(src)
        except Exception:
            tree = None
        if tree is not None:
            for doc in _docstrings(tree):
                if _has_cyrillic(doc):
                    line = doc.strip().splitlines()[0][:80]
                    cyr.append((str(path.relative_to(ROOT)), 0, line))
        # string literals: mojibake markers
        try:
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.STRING:
                    for m in MOJIBAKE:
                        if m in tok.string:
                            markers.append((str(path.relative_to(ROOT)),
                                            tok.start[0], m))
        except Exception:
            pass

    check(not cyr, "no Cyrillic in package comments/docstrings (expect 0)",
          f"{len(cyr)} occurrence(s): {cyr[:4]}", fatal=False)
    check(not markers, "no mojibake markers in package string literals",
          f"{len(markers)} occurrence(s): {markers[:4]}", fatal=False)

    dl = getattr(mc, "DEFAULT_LANGUAGE", {}) or {}
    bad = []
    for key, value in dl.items():
        if not isinstance(value, str):
            continue
        if any(_emojiish(ch) for ch in value):
            bad.append(key)
        for m in MOJIBAKE:
            if m in value:
                bad.append(key + ":" + m)
    check(not bad, "DEFAULT_LANGUAGE contains no emoji/mojibake",
          f"keys={bad[:6]}")


# ---------------------------------------------------------------------------
# Step 20 — zipapp build
# ---------------------------------------------------------------------------
def step_20_zipapp(mc, ctx):
    target = ROOT / "dist" / "MemoryCalendar.pyz"
    build = ROOT / "tools" / "build_zipapp.py"
    proc = subprocess.run([sys.executable, str(build)], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=180)
    check(proc.returncode == 0, "tools/build_zipapp.py exited 0",
          f"rc={proc.returncode}, stderr={proc.stderr.strip()[-300:]}")
    check(target.is_file(), "dist/MemoryCalendar.pyz exists", str(target))
    if not target.is_file():
        raise StepAbort()
    is_zip = zipfile.is_zipfile(str(target))
    check(is_zip, "MemoryCalendar.pyz is a valid zip",
          "ok" if is_zip else "not a zip")
    if not is_zip:
        raise StepAbort()
    with zipfile.ZipFile(str(target)) as zf:
        names = zf.namelist()
    check("memory_calendar/app.py" in names,
          "archive contains memory_calendar/app.py",
          f"sample={names[:12]}")
    check(any(n.endswith("__main__.py") for n in names),
          "archive contains a __main__.py entry point",
          f"sample={names[:12]}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    global APP

    print("=" * 78)
    print("Memory Calendar — v3 functional test (modular build, offscreen)")
    print("=" * 78, flush=True)

    from PySide6.QtWidgets import QApplication

    APP = QApplication(["test"])
    APP.setQuitOnLastWindowClosed(False)

    ctx = {}
    mc = None
    try:
        ctx.update(make_fixtures())
        print(f"temp root : {TMP_ROOT}", flush=True)
        print(f"fixtures  : {ctx['p1']}, {ctx['p2']}, {ctx['p3']}, "
              f"{ctx['p4']}, {ctx['p800']}", flush=True)

        def _step1():
            nonlocal mc
            spec = importlib.util.spec_from_file_location(
                "memory_calendar_v3_under_test", str(APP_PATH))
            check(spec is not None and spec.loader is not None,
                  "importlib spec created for launcher", str(APP_PATH))
            mc = importlib.util.module_from_spec(spec)
            sys.modules["memory_calendar_v3_under_test"] = mc
            t0 = time.perf_counter()
            spec.loader.exec_module(mc)
            print(f"    module import time: {time.perf_counter() - t0:.2f} s",
                  flush=True)
            check(hasattr(mc, "MainWindow"), "launcher exposes MainWindow")
            patch_modals(mc)
            patch_suppress_stderr(mc)
            neutralize_background(mc)
            ctx["mc"] = mc

            data_dir = str(getattr(mc, "DATA_DIR", ""))
            if not os.path.normcase(data_dir).startswith(
                    os.path.normcase(str(TMP_ROOT))):
                print("\n" + "!" * 78 + "\nFATAL: DATA_DIR not inside temp.\n"
                      f"  mc.DATA_DIR = {data_dir}\n  temp root   = {TMP_ROOT}\n"
                      + "!" * 78, flush=True)
                mark(1, "DATA_DIR isolated inside temp folder", "FAIL",
                     f"{data_dir} not under {TMP_ROOT}")
                raise SystemExit(1)
            mark(1, "DATA_DIR isolated inside temp folder", "PASS", data_dir)
            step_1_layout(mc, ctx)

        run_step(1, "package layout / module split", _step1)

        mc = ctx.get("mc")
        if mc is None:
            print("\nImport failed — aborting remaining steps.", flush=True)
        else:
            run_step(2, "schema v3 additive upgrade",
                     lambda: step_2_schema_v3(mc, ctx))
            run_step(3, "All Media membership + calendar dropdown",
                     lambda: step_3_all_media(mc, ctx))
            if "window" not in ctx:
                print("\nWindow creation failed — aborting remaining steps.",
                      flush=True)
            else:
                run_step(4, "scan flush before view refresh",
                         lambda: step_4_scan_flush(mc, ctx))
                run_step(5, "Esc leaves the gallery",
                         lambda: step_5_esc(mc, ctx))
                run_step(6, "double click opens exactly once",
                         lambda: step_6_double_click(mc, ctx))
                run_step(7, "crop relative to the original image",
                         lambda: step_7_crop_original(mc, ctx))
                run_step(8, "colour adjustments invalidate renders",
                         lambda: step_8_adjustments(mc, ctx))
                run_step(9, "PhotoEditDialog batch apply",
                         lambda: step_9_photo_edit(mc, ctx))
                run_step(10, "named presets persist",
                         lambda: step_10_presets(mc, ctx))
                run_step(11, "map async load + thumbnails",
                         lambda: step_11_map_async(mc, ctx))
                run_step(12, "map viewport restored after viewer",
                         lambda: step_12_map_viewport(mc, ctx))
                run_step(13, "empty placeholders in the calendar",
                         lambda: step_13_placeholders(mc, ctx))
                run_step(14, "import overlay is non-modal",
                         lambda: step_14_import_overlay(mc, ctx))
                run_step(15, "Help replays the tutorial",
                         lambda: step_15_help_replay(mc, ctx))
                run_step(16, "AssignEventDialog last event",
                         lambda: step_16_last_event(mc, ctx))
                run_step(17, "slideshow transport bar",
                         lambda: step_17_slideshow_controls(mc, ctx))
                run_step(18, "nav order / icons / force-resort",
                         lambda: step_18_nav(mc, ctx))
                run_step(19, "comments and strings are clean",
                         lambda: step_19_clean_text(mc, ctx))
                run_step(20, "zipapp build",
                         lambda: step_20_zipapp(mc, ctx))
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        print(tb, flush=True)
        mark(0, "test harness", "FAIL", tb.strip().splitlines()[-1], trace=tb)
    finally:
        try:
            w = ctx.get("window")
            if w is not None:
                w.close()
                APP.processEvents()
        except Exception:
            pass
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
    print(f"  XFAIL: {counts.get('XFAIL', 0)}")
    print(f"  SKIP : {counts.get('SKIP', 0)}")

    fails = [r for r in RESULTS if r["status"] == "FAIL"]
    if fails:
        print("\n" + "-" * 78)
        print("FAILURE DETAIL (tracebacks)")
        print("-" * 78)
        for r in fails:
            print(f"\n[step {r['step']}] {r['label']}")
            print(f"  detail: {r['detail']}")
            if r.get("trace"):
                print(r["trace"].rstrip())

    print("\nPer-step time:")
    for step, name, dt in STEP_TIMINGS:
        print(f"  step {step:>2}: {dt:6.2f} s  {name}")
    print(f"\nTOTAL TIME: {total:.2f} s")
    print(f"temp data dir was: {TMP_ROOT} (removed)")
    print(f"real LOCALAPPDATA: {REAL_LOCALAPPDATA or '<unset>'} (never used)")
    verdict = "V3 FUNCTIONAL TEST PASSED" if counts.get("FAIL", 0) == 0 \
        else "V3 FUNCTIONAL TEST FAILED"
    print(f"RESULT: {verdict}")
    print("=" * 78, flush=True)

    # Drain the shared Qt pools before interpreter shutdown.  PySide6 aborts on
    # QThreadStorage teardown when worker threads are still alive, which would
    # turn a correct test run into a bogus 0xC0000005 exit code.
    try:
        from memory_calendar import render as _render_mod
        _pool = _render_mod.get_render_pool()
        _pool.clear()
        _pool.waitForDone(5000)
    except Exception:
        pass
    try:
        from PySide6.QtCore import QThreadPool
        _gp = QThreadPool.globalInstance()
        _gp.clear()
        _gp.waitForDone(3000)
    except Exception:
        pass

    return 0 if counts.get("FAIL", 0) == 0 else 1


def _run_child_and_report():
    """Run the Qt-heavy body in a child process.

    This host's PySide6 build aborts inside QThreadStorage teardown during
    interpreter finalisation.  The test result is already printed and flushed
    by then, so the parent runs the child, keeps the output up to the RESULT
    line, and maps that line to the process exit code.
    """
    env = dict(os.environ)
    env["MC_V3_CHILD"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["MC_V3_REAL_LOCALAPPDATA"] = REAL_LOCALAPPDATA
    try:
        proc = subprocess.run(
            [sys.executable, os.path.abspath(__file__)],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", timeout=900)
        out = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "")
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        out += "\n[TIMEOUT] v3 functional test exceeded 900 s\n"

    idx = out.find("RESULT: V3 FUNCTIONAL TEST")
    if idx >= 0:
        head = out[:idx]
        lines = out[idx:].splitlines(keepends=True)
        kept = []
        for ln in lines:
            kept.append(ln)
            if ln.strip() == "=" * 78:
                break
        sys.stdout.write(head + "".join(kept))
    else:
        sys.stdout.write(out)
    try:
        sys.stdout.flush()
    except Exception:
        pass

    # The parent created its own throw-away TMP_ROOT before deciding to fork
    # the Qt body; drop it so the wrapper leaves nothing behind.
    try:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)
    except Exception:
        pass

    if "RESULT: V3 FUNCTIONAL TEST PASSED" in out:
        return 0
    return 1


if __name__ == "__main__":
    if os.environ.get("MC_V3_CHILD") != "1":
        sys.exit(_run_child_and_report())
    _code = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    # Child: everything is flushed; skip finalisation where PySide6 aborts.
    os._exit(_code)
