#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Functional test for the latest Memory Calendar build (v4).

    py -3.13 tests\\v4_functional.py

Harness follows tests/v3_functional.py:
* LOCALAPPDATA -> temp dir and QT_QPA_PLATFORM=offscreen BEFORE import;
* launcher imported by path; hard gate: mc.DATA_DIR must be under TMP_ROOT;
* modal dialogs / msg_* helpers neutralised;
* Qt body runs in a child process and the parent maps the printed RESULT line
  to the exit code (this host's PySide aborts in QThreadStorage teardown).

The application source is never modified.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize
import traceback
from pathlib import Path

# The app contains a few box-drawing characters in headings; a cp1251 console
# must not turn a passing run into an encoding traceback.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Isolation before import
# ---------------------------------------------------------------------------
REAL_LOCALAPPDATA = (os.environ.get("MC_V4_REAL_LOCALAPPDATA")
                     or os.environ.get("LOCALAPPDATA", ""))
TMP_ROOT = Path(tempfile.mkdtemp(prefix="mc_v4_func_"))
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


def check(cond, label, detail="", fatal=True, trace=None):
    if cond:
        mark(CUR_STEP["n"], label, "PASS", detail)
        return True
    mark(CUR_STEP["n"], label, "FAIL", detail, trace=trace)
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


def pump_until(predicate, timeout=8.0):
    end = time.perf_counter() + float(timeout)
    while time.perf_counter() < end:
        APP.processEvents()
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(0.02)
    APP.processEvents()
    try:
        return bool(predicate())
    except Exception:
        return False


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

    for cls in (QMessageBox, getattr(mc, "QMessageBox", None),
                getattr(mc, "_RealQMessageBox", None)):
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
        import contextlib
        render.suppress_stderr = lambda *a, **k: contextlib.nullcontext()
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
    paths = {}

    def img(key, name, size, rgb):
        p = fx / name
        Image.new("RGB", size, rgb).save(p, "JPEG", quality=88)
        paths[key] = str(p)
        return p

    img("p1", "p1.jpg", (120, 90), (90, 110, 130))
    img("p2", "p2.jpg", (120, 90), (130, 100, 70))
    img("p3", "p3.jpg", (120, 90), (60, 150, 90))
    img("p4", "p4.jpg", (120, 90), (150, 60, 140))
    img("portrait", "portrait.jpg", (90, 130), (70, 120, 150))
    img("p800", "wide_800x600.jpg", (800, 600), (70, 90, 120))
    clip = fx / "clip.mp4"
    clip.write_bytes(b"\x00" * 16)
    paths["clip"] = str(clip)

    mass_dir = fx / "mass"
    mass_dir.mkdir(parents=True, exist_ok=True)
    mass = []
    for i in range(24):
        p = mass_dir / f"mass_{i:02d}.jpg"
        Image.new("RGB", (64, 64), ((i * 9) % 256, (i * 31) % 256,
                                    (i * 61) % 256)).save(p, "JPEG", quality=80)
        mass.append(str(p))
    paths["mass"] = mass

    dup_dir = fx / "dup"
    dup_dir.mkdir(parents=True, exist_ok=True)
    dupf = []
    for i in range(2):
        p = dup_dir / f"dup_{i}.jpg"
        Image.new("RGB", (80, 60), (30 + i * 100, 80, 150)).save(
            p, "JPEG", quality=85)
        dupf.append(str(p))
    paths["dup"] = dupf
    paths["dup_dir"] = str(dup_dir)
    return paths


# ---------------------------------------------------------------------------
# Common window / state helpers
# ---------------------------------------------------------------------------
def build_window(mc, ctx):
    root = use_data_root(mc, TMP_ROOT / "data_main")
    window = mc.MainWindow()
    window.resize(1200, 820)
    window.show()
    pump(0.3)
    ctx["window"] = window
    ctx["root"] = root
    return window


def set_state(window, calendars, categories=None, current=None):
    state = {
        "calendars": calendars,
        "duplicates": {},
        "categories": categories or {},
        "priority": list(getattr(window, "priority", None) or
                         ["folder", "mtime", "exif", "ctime"]),
        "current_cal": current or next(iter(calendars)),
    }
    ok = window.store.sync_state(state, reason="v4-test")
    window._reload_from_store()
    if current:
        window.current_cal_name = current
    return ok


def file_rows(model):
    try:
        return model.file_rows()
    except Exception:
        return []


def select_row(window, model, row):
    view = window.gallery_view.view
    idx = model.index(int(row), 0)
    view.setCurrentIndex(idx)
    sel = view.selectionModel()
    if sel is not None:
        from PySide6.QtCore import QItemSelectionModel
        sel.select(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    pump(0.05)
    return idx


def make_gallery(window):
    window.open_all_media()
    pump(0.25)
    return window.gallery_view.model


# ---------------------------------------------------------------------------
# Step 1 — full-width header rows
# ---------------------------------------------------------------------------
def step_1_headers(mc, ctx):
    window = ctx["window"]
    p1, p2 = ctx["p1"], ctx["p2"]
    set_state(window, {"A": {"2024-05-10": [p1], "2024-06-11": [p2]}},
              current="A")
    model = make_gallery(window)
    view = window.gallery_view.view
    view.doItemsLayout()
    pump(0.15)

    header_rows = [r for r in range(model.rowCount())
                   if model.data(model.index(r, 0), mc.ROLE_G_HEADER)]
    check(len(header_rows) == 2,
          "two months produce two header rows", f"header rows={header_rows}")
    check(view.uniformItemSizes() is False,
          "GalleryView.uniformItemSizes() is False",
          f"uniform={view.uniformItemSizes()}")

    if not header_rows:
        raise StepAbort()
    hdr = model.index(header_rows[0], 0)
    hsz = view.sizeHintForIndex(hdr)
    tile = view.tile_size()
    check(hsz.width() > 3 * tile,
          "header sizeHint spans more than 3 tile widths",
          f"header={hsz.width()}x{hsz.height()}, tile={tile}")
    flags = model.flags(hdr)
    from PySide6.QtCore import Qt
    check(not (flags & Qt.ItemFlag.ItemIsSelectable),
          "header is not selectable", f"flags={flags}")
    check(not (flags & Qt.ItemFlag.ItemIsDragEnabled),
          "header is not draggable", f"flags={flags}")
    ctx["model"] = model
    ctx["header_rows"] = header_rows


# ---------------------------------------------------------------------------
# Step 2 — selection strength
# ---------------------------------------------------------------------------
def step_2_selection(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

    window = ctx["window"]
    model = ctx.get("model") or make_gallery(window)
    rows = file_rows(model)
    check(bool(rows), "gallery has file rows", f"rows={len(rows)}")
    if not rows:
        raise StepAbort()
    idx = select_row(window, model, rows[0])
    sel = window.gallery_view.view.selected_paths()
    check(bool(sel), "selected tile yields selected_paths()", f"paths={sel}")

    view = window.gallery_view.view
    rect = view.visualRect(idx)
    pm = QPixmap(max(4, rect.width()), max(4, rect.height()))
    pm.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pm)
    opt = QStyleOptionViewItem()
    opt.rect = rect
    opt.state = (QStyle.StateFlag.State_Enabled
                 | QStyle.StateFlag.State_Selected)
    err = None
    try:
        view._delegate.paint(painter, opt, idx)
    except Exception:
        err = traceback.format_exc()
    finally:
        painter.end()
    check(err is None, "painting a selected tile does not raise",
          (err or "").strip().splitlines()[-1] if err else "ok",
          trace=err)
    check(window.gallery_view.view.selected_paths() == sel,
          "selection survives selected-tile painting", f"now={window.gallery_view.view.selected_paths()}")
    # hover repaint
    view.viewport().update()
    pump(0.1)
    check(window.gallery_view.view.selected_paths() == sel,
          "selection survives a hover/repaint pass",
          f"now={window.gallery_view.view.selected_paths()}")


# ---------------------------------------------------------------------------
# Step 3 — date range filter survives the Photos toggle
# ---------------------------------------------------------------------------
def step_3_date_filter(mc, ctx):
    from PySide6.QtCore import QDate
    window = ctx["window"]
    p1, p2 = ctx["p1"], ctx["p2"]
    set_state(window, {"A": {"2024-05-10": [p1]},
                       "B": {"2024-06-11": [p2]}}, current="A")
    model = make_gallery(window)
    bar = window.gallery_view.filter_bar
    bar.date_from.setDate(QDate(2024, 5, 10))
    bar.date_to.setDate(QDate(2024, 5, 10))
    bar._emit()
    pump(0.1)
    got = [norm(p) for p in model.loaded_paths()]
    check(got == [norm(p1)], "date range narrows the model to the range",
          f"loaded={[os.path.basename(x) for x in got]}")
    st = bar.state()
    check(st.date_from == "2024-05-10" and st.date_to == "2024-05-10",
          "FilterBar.state() carries the date range",
          f"from={st.date_from}, to={st.date_to}")

    bar.chk_photos.setChecked(True)
    pump(0.1)
    got2 = [norm(p) for p in model.loaded_paths()]
    st2 = bar.state()
    check(got2 == [norm(p1)],
          "Photos filter keeps the date range applied",
          f"loaded={[os.path.basename(x) for x in got2]}, "
          f"dates={st2.date_from}..{st2.date_to}")
    check(st2.date_from == "2024-05-10",
          "date_from is still set after Photos toggle",
          f"date_from={st2.date_from}")
    bar.reset()
    pump(0.05)


# ---------------------------------------------------------------------------
# Step 4 — delete / undo / redo in All Media + delete anchor
# ---------------------------------------------------------------------------
def step_4_delete_undo(mc, ctx):
    from PySide6.QtCore import QPoint
    window = ctx["window"]
    p1, p2 = ctx["p1"], ctx["p2"]
    mass = ctx["mass"]
    buckets = {"2024-05-10": [p1]}
    for i, p in enumerate(mass):
        day = (i % 28) + 1
        buckets.setdefault(f"2024-07-{day:02d}", []).append(p)
    set_state(window, {"A": buckets, "B": {"2024-06-11": [p2]}},
              current="A")
    model = make_gallery(window)
    view = window.gallery_view.view
    rows = file_rows(model)
    check(len(rows) >= 2, "gallery has enough rows for delete", f"rows={len(rows)}")

    # scroll down to a real file row, then check the anchor is a file row
    from PySide6.QtWidgets import QAbstractItemView
    mid_index = model.index(rows[len(rows) // 2], 0)
    view.scrollTo(mid_index, QAbstractItemView.ScrollHint.PositionAtTop)
    pump(0.2)
    anchor = window.gallery_view.delete_anchor()
    a_path, a_val = anchor
    _x0 = view.indexAt(QPoint(0, 12))
    _x10 = view.indexAt(QPoint(10, 12))
    check(bool(a_path) and model.row_of_path(a_path) >= 0,
          "delete_anchor returns a real top path (not a header)",
          f"anchor={a_path!r}, scroll={a_val}; "
          f"indexAt(0,12).valid={_x0.isValid()}, "
          f"indexAt(10,12).valid={_x10.isValid()}", fatal=False)
    target_idx = rows[0]
    target_path = model.path_at(target_idx)
    before_rows = model.rowCount()
    select_row(window, model, target_idx)

    window.delete_selected_files()
    pump(0.15)
    after_rows = model.rowCount()
    check(after_rows == before_rows - 1,
          "delete removes exactly one model row immediately",
          f"{before_rows} -> {after_rows}")
    check(norm(target_path) not in [norm(p) for p in model.loaded_paths()],
          "deleted path is absent from loaded_paths",
          f"deleted={os.path.basename(target_path)}")
    con = window.store._con()
    cnt = con.execute("SELECT COUNT(*) FROM calendar_files WHERE path=?",
                      (target_path,)).fetchone()[0]
    check(cnt == 0, "SQLite membership no longer contains the deleted path",
          f"rows={cnt}")
    check(not os.path.exists(target_path), "deleted physical file is gone",
          f"exists={os.path.exists(target_path)}")

    window.undo()
    pump(0.2)
    window.open_all_media()
    pump(0.15)
    model = window.gallery_view.model
    check(norm(target_path) in [norm(p) for p in model.loaded_paths()],
          "undo restores the row in All Media",
          f"loaded contains={norm(target_path) in [norm(p) for p in model.loaded_paths()]}")
    check(os.path.exists(target_path),
          "undo restores the physical file from trash",
          f"exists={os.path.exists(target_path)}")

    window.redo()
    pump(0.2)
    window.open_all_media()
    pump(0.15)
    model = window.gallery_view.model
    check(norm(target_path) not in [norm(p) for p in model.loaded_paths()],
          "redo removes the row again",
          f"loaded={[os.path.basename(p) for p in model.loaded_paths()][:5]}...")
    check(not os.path.exists(target_path),
          "redo removes the physical file again",
          f"exists={os.path.exists(target_path)}")

    # restore_delete_anchor itself: verify it scrolls a supplied file path to
    # the top (the delete_anchor discovery failure above is reported separately).
    view = window.gallery_view.view
    surv = file_rows(model)
    if surv:
        manual_path = model.path_at(surv[min(5, len(surv) - 1)])
        window.gallery_view.restore_delete_anchor((manual_path, 0))
        pump(0.2)
        top = view.indexAt(QPoint(10, 20))
        top_path = model.path_at(top.row()) if top.isValid() else None
        check(top_path is not None and norm(top_path) == norm(manual_path),
              "restore_delete_anchor scrolls the supplied path to the top",
              f"anchor={os.path.basename(manual_path)}, "
              f"top={top_path and os.path.basename(top_path)}")
    else:
        check(False, "restore_delete_anchor scrolls the supplied path to the top",
              "no surviving rows")


# ---------------------------------------------------------------------------
# Step 5 — rating keys and rebindable hotkey
# ---------------------------------------------------------------------------
def step_5_rating_keys(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = ctx["window"]
    p1 = ctx["p1"]
    set_state(window, {"A": {"2024-05-10": [p1]}}, current="A")
    model = make_gallery(window)
    view = window.gallery_view.view
    rows = file_rows(model)
    check(bool(rows), "gallery has a file for rating", f"rows={len(rows)}")
    if not rows:
        raise StepAbort()
    select_row(window, model, rows[0])
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_4)
    pump(0.12)
    rating = (window.store.get_file_meta(p1) or {}).get("rating")
    check(rating == 4, "QTest key 4 sets rating 4 via the gallery view",
          f"rating={rating!r}")

    QTest.keyClick(view, Qt.Key.Key_0)
    pump(0.12)
    rating = (window.store.get_file_meta(p1) or {}).get("rating")
    check(rating == 0, "QTest key 0 clears the rating", f"rating={rating!r}")

    window.open_full_image(p1, [p1])
    pump(0.1)
    viewer = window.image_viewer
    viewer.view.setFocus()
    QTest.keyClick(viewer.view, Qt.Key.Key_5)
    pump(0.15)
    rating = (window.store.get_file_meta(p1) or {}).get("rating")
    check(rating == 5, "QTest key 5 in the viewer sets rating 5",
          f"rating={rating!r}")
    if window.stack.currentIndex() == 5:
        window._on_viewer_back()
        pump(0.1)

    check("rating_4" in mc.HOTKEY_ACTIONS,
          "rating_4 exists in the hotkey action registry",
          f"keys={list(mc.HOTKEY_ACTIONS)[:5]}...")
    act = window._actions.get("rating_4")
    check(act is not None, "window._actions has rating_4", repr(act))
    if act is not None:
        old = act.shortcut().toString()
        window.config.setdefault("hotkeys", {})["rating_4"] = "Ctrl+Shift+4"
        window.rebind_hotkeys()
        new = act.shortcut().toString()
        check("4" in new and old != new,
              "rebinding rating_4 changes its shortcut",
              f"{old!r} -> {new!r}")
        window.config["hotkeys"].pop("rating_4", None)
        window.rebind_hotkeys()


# ---------------------------------------------------------------------------
# Step 6 — assign / remove event signals
# ---------------------------------------------------------------------------
def step_6_event_signals(mc, ctx):
    import memory_calendar.main_window as mw
    from PySide6.QtWidgets import QDialog

    window = ctx["window"]
    p1 = ctx["p1"]
    gallery = window.gallery_view
    check(hasattr(gallery, "assign_category"),
          "gallery has assign_category signal", type(gallery).__name__)
    check(hasattr(gallery, "remove_from_event"),
          "gallery has remove_from_event signal", type(gallery).__name__)

    seen_assign = []
    seen_remove = []
    gallery.assign_category.connect(lambda files: seen_assign.append(list(files)))
    gallery.remove_from_event.connect(lambda files: seen_remove.append(list(files)))

    class FakeAssignDialog:
        def __init__(self, *a, **k):
            pass
        def exec(self):
            return QDialog.DialogCode.Accepted
        def get_name(self):
            return "Trip"

    old_dialog = getattr(mw, "AssignEventDialog", None)
    mw.AssignEventDialog = FakeAssignDialog
    try:
        window.categories = {"Trip": [], "Other": []}
        gallery.assign_category.emit([p1])
        pump(0.1)
    finally:
        if old_dialog is not None:
            mw.AssignEventDialog = old_dialog
    check(seen_assign == [[p1]], "assign_category signal reaches the window",
          f"seen={seen_assign}")
    check(p1 in window.categories.get("Trip", []),
          "assign_category_dialog added the file to the event",
          f"trip={window.categories.get('Trip')}")

    window.categories = {"Trip": [p1], "Other": [p1]}
    window.stack.setCurrentIndex(4)
    window.combo_view_mode.setCurrentIndex(0)
    gallery.remove_from_event.emit([p1])
    pump(0.1)
    check(seen_remove == [[p1]], "remove_from_event signal reaches the window",
          f"seen={seen_remove}")
    check(p1 not in window.categories.get("Trip", [])
          and p1 not in window.categories.get("Other", []),
          "remove_from_event removed the file from all events",
          f"categories={window.categories}")


# ---------------------------------------------------------------------------
# Step 7 / 8 — album crop+adjust component flags
# ---------------------------------------------------------------------------
def _asset_info(out_dir):
    from PIL import Image
    assets = Path(out_dir) / "assets"
    files = sorted(p for p in assets.glob("*") if p.suffix.lower() in
                   (".jpg", ".jpeg", ".png", ".webp"))
    if not files:
        return None
    p = files[0]
    with Image.open(p) as im:
        im = im.convert("RGB")
        mean = sum(sum(px) / 3.0 for px in im.getdata()) / (im.width * im.height)
        return {"path": str(p), "size": im.size, "mean": mean,
                "all": [x.name for x in files]}


def step_7_album_components(mc, ctx):
    from memory_calendar.showcase import AlbumExportWorker, AlbumExportOptions
    from PIL import Image

    window = ctx["window"]
    store = window.store
    p800 = ctx["p800"]
    clip = ctx["clip"]
    store.set_file_stats(p800, size=os.path.getsize(p800),
                         mtime_ns=int(os.stat(p800).st_mtime_ns))
    store.set_edit(p800, crop=(0.25, 0.25, 0.5, 0.5))
    store.set_adjustments([p800], {"brightness": 100})
    base_mean = None
    with Image.open(p800) as im:
        im = im.convert("RGB")
        base_mean = sum(sum(px) / 3.0 for px in im.getdata()) / (im.width * im.height)

    results = {}
    for tag, crop, adjust in (("TT", True, True), ("TF", True, False),
                              ("FT", False, True), ("FF", False, False)):
        out = TMP_ROOT / f"album_{tag}"
        out.mkdir(parents=True, exist_ok=True)
        worker = AlbumExportWorker(store=store)
        opts = AlbumExportOptions(source_dir=str(out), title="Album " + tag,
                                  theme="light", rendered=True,
                                  include_crop=crop,
                                  include_adjustments=adjust,
                                  max_edge=1600)
        html = worker.run_html([p800, clip], opts)
        index = out / "index.html"
        check(bool(html) and index.is_file(), f"album {tag}: index.html written",
              f"run_html -> {html!r}")
        txt = index.read_text(encoding="utf-8", errors="replace") if index.is_file() else ""
        video_ok = "clip.mp4" not in txt
        check(video_ok, f"album {tag}: video excluded from HTML",
              "ok" if video_ok else "clip.mp4 found")
        info = _asset_info(out)
        check(info is not None, f"album {tag}: asset image exists",
              f"assets={out / 'assets'}")
        if info is not None:
            check(not any(str(n).lower().endswith((".mp4", ".mov", ".avi",
                                                   ".mkv", ".webm"))
                          for n in info["all"]),
                  f"album {tag}: no video asset written",
                  f"assets={info['all']}")
        results[tag] = info

    if all(results.get(t) for t in ("TT", "TF", "FT", "FF")):
        tt, tf, ft, ff = (results["TT"], results["TF"], results["FT"], results["FF"])
        check(tt["size"] == (400, 300),
              "TT album asset is the cropped 400x300 size", f"size={tt['size']}")
        check(tf["size"] == (400, 300),
              "TF album asset is the cropped 400x300 size", f"size={tf['size']}")
        check(ft["size"] == (800, 600),
              "FT album asset is the original 800x600 size", f"size={ft['size']}")
        check(ff["size"] == (800, 600),
              "FF album asset is the original 800x600 size", f"size={ff['size']}")
        check(tt["mean"] > tf["mean"] + 8.0,
              "TT album asset is brighter than TF", f"{tt['mean']:.1f} vs {tf['mean']:.1f}")
        check(ft["mean"] > ff["mean"] + 8.0,
              "FT album asset is brighter than FF", f"{ft['mean']:.1f} vs {ff['mean']:.1f}")
        check(abs(tf["mean"] - ff["mean"]) < 25.0,
              "TF and FF keep the original colour (no adjustment)",
              f"{tf['mean']:.1f} vs {ff['mean']:.1f}")

    # dialog defaults + options
    dlg = mc.AlbumExportDialog([p800], "T")
    try:
        check(dlg.chk_crop.isChecked(), "AlbumExportDialog crop default checked",
              f"checked={dlg.chk_crop.isChecked()}")
        check(dlg.chk_adjust.isChecked(),
              "AlbumExportDialog adjustments default checked",
              f"checked={dlg.chk_adjust.isChecked()}")
        dlg.edit_dir.setText(str(TMP_ROOT / "album_dialog"))
        opts = dlg.build_options()
        check(opts is not None and opts.include_videos is False,
              "AlbumExportDialog options have include_videos=False",
              f"opts={opts}")
        check(opts is not None and opts.wants_render() is True,
              "AlbumExportDialog default options request rendering",
              f"wants_render={opts.wants_render() if opts else None}")
    finally:
        dlg.close()


def step_8_options_logic(mc, ctx):
    from memory_calendar.showcase import AlbumExportOptions
    combos = [("TT", True, True, True), ("TF", True, False, True),
              ("FT", False, True, True), ("FF", False, False, False)]
    for tag, crop, adjust, want in combos:
        opts = AlbumExportOptions(rendered=True, include_crop=crop,
                                  include_adjustments=adjust)
        check(opts.wants_render() is want,
              f"options {tag}: wants_render() == {want}",
              f"got {opts.wants_render()}")
        check(opts.rendered is want,
              f"options {tag}: rendered == {want}", f"got {opts.rendered}")


# ---------------------------------------------------------------------------
# Step 9 — drag-and-drop render settings
# ---------------------------------------------------------------------------
def step_9_drag(mc, ctx):
    import memory_calendar.gallery_model as gm
    from PIL import Image

    window = ctx["window"]
    store = window.store
    p800 = ctx["p800"]
    sha = sha256_of(p800)

    orig, rendered = gm.prepare_drag_paths(store, [p800], {})
    check(orig == [p800] and rendered is False,
          "dnd off returns the original path and rendered=False",
          f"paths={orig}, rendered={rendered}")

    crop_paths, crop_rendered = gm.prepare_drag_paths(
        store, [p800], {"dnd_apply_crop": True})
    check(crop_rendered is True and len(crop_paths) == 1,
          "dnd crop returns one rendered temp file",
          f"paths={crop_paths}, rendered={crop_rendered}")
    if crop_paths and crop_paths[0] != p800:
        with Image.open(crop_paths[0]) as im:
            size = im.size
        check(size == (400, 300), "drag crop temp image is 400x300",
              f"size={size}")
        sha_ok = sha256_of(p800) == sha
        check(sha_ok, "drag crop leaves original sha unchanged",
              "ok" if sha_ok else "sha changed")

    adjust_paths, adjust_rendered = gm.prepare_drag_paths(
        store, [p800], {"dnd_apply_adjustments": True})
    check(adjust_rendered is True and adjust_paths and adjust_paths[0] != p800,
          "dnd adjustments returns a rendered temp file",
          f"paths={adjust_paths}, rendered={adjust_rendered}")
    if adjust_paths and adjust_paths[0] != p800:
        with Image.open(adjust_paths[0]) as im:
            im = im.convert("RGB")
            m_adj = sum(sum(px) / 3.0 for px in im.getdata()) / (im.width * im.height)
        with Image.open(p800) as im:
            im = im.convert("RGB")
            m_orig = sum(sum(px) / 3.0 for px in im.getdata()) / (im.width * im.height)
        check(m_adj > m_orig + 8.0, "drag adjustment temp image is brighter",
              f"{m_orig:.1f} -> {m_adj:.1f}")
        sha_ok = sha256_of(p800) == sha
        check(sha_ok, "drag adjustments leave original sha unchanged",
              "ok" if sha_ok else "sha changed")

    both_paths, both_rendered = gm.prepare_drag_paths(
        store, [p800], {"dnd_apply_crop": True,
                        "dnd_apply_adjustments": True})
    check(both_rendered is True and both_paths and both_paths[0] != p800,
          "dnd crop+adjustments returns rendered=True",
          f"paths={both_paths}, rendered={both_rendered}")


# ---------------------------------------------------------------------------
# Step 10 — camera-style map preview overlay
# ---------------------------------------------------------------------------
def step_10_map_overlay(mc, ctx):
    from memory_calendar.map import MapPage

    window = ctx["window"]
    store = window.store
    p1, p2, p3 = ctx["p1"], ctx["p2"], ctx["p3"]
    seeded = store.set_gps_many([(p1, 48.85, 2.35), (p2, 35.68, 139.69),
                                 (p3, -33.86, 151.21)])
    check(seeded == 3, "seeded three GPS rows for map preview",
          f"returned {seeded}")

    page = MapPage(store)
    page.resize(900, 620)
    page.show()
    pump(0.2)
    try:
        page.show_preview([p1, p2, p3])
        pump(0.2)
        overlay = page.preview.overlay
        check(overlay.is_open is True,
              "show_preview opens the overlay", f"open={overlay.is_open}")
        check(len(page.preview.current_paths) == 3,
              "preview current_paths has 3 photos",
              f"paths={page.preview.current_paths}")

        closed = []
        page.preview.closed.connect(lambda: closed.append(1))
        page.preview.collapse()
        pump_until(lambda: (not overlay.is_open) and closed, 3.0)
        check(bool(closed), "collapse emits the closed signal", f"closed={closed}")

        page.map.pointActivated.emit(p1)
        pump(0.15)
        check(overlay.is_open is True and page.preview.current_paths == [p1],
              "pointActivated opens a one-photo preview",
              f"open={overlay.is_open}, paths={page.preview.current_paths}")
        page.preview.collapse()
        pump_until(lambda: not overlay.is_open, 3.0)

        page.map.clusterActivated.emit(10.0, 20.0, 2, [p1, p2])
        pump(0.15)
        check(overlay.is_open is True
              and page.preview.current_paths == [p1, p2],
              "clusterActivated opens a two-photo preview",
              f"open={overlay.is_open}, paths={page.preview.current_paths}")

        requests = []
        page.preview.viewerRequested.connect(
            lambda paths, first: requests.append((list(paths), first)))
        page.preview.overlay._emit_all()
        pump(0.05)
        check(bool(requests) and requests[-1][0] == [p1, p2]
              and requests[-1][1] == p1,
              "preview viewerRequested emits (paths, first)",
              f"requests={requests[-1:]}")
        check(page.map.MAX_ZOOM >= 100,
              "map MAX_ZOOM >= 100", f"MAX_ZOOM={page.map.MAX_ZOOM}")
    finally:
        try:
            page.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Step 11 — version / tour / UI text
# ---------------------------------------------------------------------------
def _default_language(mc):
    try:
        return dict(mc.DEFAULT_LANGUAGE)
    except Exception:
        return {}


def _missing_t_keys(mc):
    keys = set(_default_language(mc).keys())
    missing = []
    for path in sorted(p for p in PKG_DIR.rglob("*.py")
                       if "__pycache__" not in p.parts):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "t"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                key = node.args[0].value
                if key not in keys:
                    missing.append((str(path.relative_to(ROOT)),
                                    node.lineno, key))
    return missing


def step_11_version_tour(mc, ctx):
    import memory_calendar.app as app_mod

    window = ctx["window"]
    check(app_mod.APP_VERSION == "2.0",
          "APP_VERSION == '2.0'", f"got {app_mod.APP_VERSION!r}")
    check("v2.0" in window.windowTitle(),
          "window title contains 'v2.0'", f"title={window.windowTitle()!r}")

    window.switch_tab(3)
    pump(0.1)
    check(window.stack.currentIndex() == 3,
          "Help tab is shown", f"stack={window.stack.currentIndex()}")
    window._last_non_tab_stack = 0
    fired = []
    window.help_view.replay_tutorial.connect(lambda: fired.append(1))
    window.help_view.btn_replay.click()
    pump(0.2)
    check(bool(fired) and window.stack.currentIndex() == 0,
          "Help replay switches to Calendar and fires the signal",
          f"fired={fired}, stack={window.stack.currentIndex()}")
    check(getattr(window, "_tour", None) is not None,
          "start_tutorial from Help creates the overlay",
          repr(getattr(window, "_tour", None)))
    if getattr(window, "_tour", None) is not None:
        try:
            window._tour.dismiss()
            pump(0.05)
        except Exception:
            pass

    missing = _missing_t_keys(mc)
    check(not missing, "no literal t() keys missing from DEFAULT_LANGUAGE",
          f"{len(missing)} missing: {missing[:5]}", fatal=False)

    qss = window.styleSheet()
    qss_ok = ("QToolTip" in qss and mc.COLOR_TEXT in qss
              and mc.COLOR_SURFACE in qss)
    check(qss_ok, "tooltip QSS uses QToolTip with COLOR_TEXT/COLOR_SURFACE",
          "ok" if qss_ok else "QToolTip/COLOR_TEXT/COLOR_SURFACE not all present")


# ---------------------------------------------------------------------------
# Step 12 — calendar preview memory cache
# ---------------------------------------------------------------------------
def step_12_calendar_cache(mc, ctx):
    import memory_calendar.calendar as cal_mod
    from PySide6.QtGui import QColor, QPixmap

    window = ctx["window"]
    p1 = ctx["p1"]
    cv = window.calendar_view
    cache_dir = window.config["cache_dir"]
    cal_mod.clear_calendar_pixmap_cache()

    data = {"2024-05-10": [p1]}
    cv.update_data(data, {}, "days", cache_dir)
    pump(0.05)
    first = cv.items.get("2024-05-10")
    check(first is not None, "calendar draw created a day card",
          f"items={list(cv.items)}")
    if first is None:
        raise StepAbort()
    cv.update_data(data, {}, "days", cache_dir)
    same_item = cv.items.get("2024-05-10") is first
    check(same_item, "same calendar data does not rebuild the scene",
          "ok" if same_item else "item identity changed")

    pix = QPixmap(180, 180)
    pix.fill(QColor(12, 34, 56))
    key_hash = cv._key_hash_for([p1])
    cal_mod._cal_cache_put(key_hash, 180, pix)
    cv.update_data({"2024-08-01": [p1]}, {}, "days", cache_dir)
    item2 = cv.items.get("2024-08-01")
    check(item2 is not None, "different data rebuilt a new card",
          f"items={list(cv.items)}")
    if item2 is not None:
        cv._load_visible()
        check(item2.pixmap is pix,
              "prepopulated _CAL_PIX_CACHE is reused synchronously",
              f"pixmap_is_cached={item2.pixmap is pix}")


# ---------------------------------------------------------------------------
# Step 13 — viewer fit on next/prev with different aspects
# ---------------------------------------------------------------------------
def step_13_viewer_fit(mc, ctx):
    window = ctx["window"]
    p1, portrait = ctx["p1"], ctx["portrait"]
    window.open_full_image(p1, [p1, portrait])
    pump(0.15)
    viewer = window.image_viewer
    check(not viewer.view._is_fitted or viewer.pixmap_item is not None,
          "viewer loaded the first fixture", repr(viewer.pixmap_item))
    viewer.next_image()
    pump(0.15)
    check(viewer._saved_transform is None,
          "next_image clears the saved transform", repr(viewer._saved_transform))
    check(viewer.view._is_fitted is True,
          "next_image refits the new aspect", f"_is_fitted={viewer.view._is_fitted}")
    tf = viewer.view.transform()
    check(abs(tf.m11()) > 0.0,
          "viewer transform has a positive scale", f"m11={tf.m11()}")
    viewer.prev_image()
    pump(0.15)
    check(viewer._saved_transform is None and viewer.view._is_fitted is True,
          "prev_image also refits cleanly",
          f"saved={viewer._saved_transform}, fitted={viewer.view._is_fitted}")
    if window.stack.currentIndex() == 5:
        window._on_viewer_back()
        pump(0.1)


# ---------------------------------------------------------------------------
# Step 14 — calendar headings (no text underline item)
# ---------------------------------------------------------------------------
def step_14_headings(mc, ctx):
    from PySide6.QtWidgets import QGraphicsTextItem

    window = ctx["window"]
    p1 = ctx["p1"]
    cv = window.calendar_view
    cache_dir = window.config["cache_dir"]
    for mode in ("days", "months"):
        cv.invalidate_data_cache()
        cv.update_data({"2024-05-10": [p1]}, {}, mode, cache_dir)
        pump(0.05)
        bad = []
        for item in cv.scene_.items():
            if isinstance(item, QGraphicsTextItem):
                text = (item.toPlainText() or "").strip()
                if text and set(text) <= {"▔"}:
                    bad.append(text)
        check(not bad,
              f"{mode} view has no all-▔ underline text item",
              f"found={bad}")


# ---------------------------------------------------------------------------
# Step 15 — background previews default
# ---------------------------------------------------------------------------
def step_15_bg_default(mc, ctx):
    window = ctx["window"]
    check(window.config.get("bg_thumb_gen") is True,
          "fresh config bg_thumb_gen is True",
          f"value={window.config.get('bg_thumb_gen')!r}")
    chk = getattr(window.settings_view, "chk_bg_thumbs", None)
    check(chk is not None and chk.isChecked(),
          "Settings background-previews checkbox is checked",
          f"checked={chk.isChecked() if chk is not None else None}")
    try:
        window.change_view_mode(0)
        pump(0.1)
        no_crash = True
        err = ""
    except Exception:
        no_crash = False
        err = traceback.format_exc()
    check(no_crash, "first calendar draw does not crash",
          (err or "").strip().splitlines()[-1] if err else "ok")


# ---------------------------------------------------------------------------
# Step 16 — buttons / labels / translations
# ---------------------------------------------------------------------------
def step_16_labels(mc, ctx):
    window = ctx["window"]
    check(window.gallery_view.btn_album.text() == "Export photos",
          "btn_album text is 'Export photos'",
          f"text={window.gallery_view.btn_album.text()!r}")
    check(mc.t("btn_cancel") == "Cancel",
          "btn_cancel resolves to 'Cancel'", f"got={mc.t('btn_cancel')!r}")
    check(mc.t("menu_copy_path") == "Copy path",
          "menu_copy_path resolves to 'Copy path'",
          f"got={mc.t('menu_copy_path')!r}")
    check(mc.t("support_telegram_tip") == "Join the community",
          "support Telegram tooltip is 'Join the community'",
          f"got={mc.t('support_telegram_tip')!r}")
    check(window.btn_paste.isHidden(),
          "paste button is hidden on the calendar toolbar",
          f"hidden={window.btn_paste.isHidden()}")
    missing = _missing_t_keys(mc)
    check(not missing, "labels: no literal t() keys missing",
          f"{len(missing)} missing: {missing[:5]}", fatal=False)


# ---------------------------------------------------------------------------
# Step 17 — duplicate import (same folder twice)
# ---------------------------------------------------------------------------
def step_17_duplicate_import(mc, ctx):
    window = ctx["window"]
    dup_dir = ctx["dup_dir"]

    window.calendars["Dup"] = {}
    window.current_cal_name = "Dup"
    window.stack.setCurrentIndex(0)
    pump(0.1)

    def do_scan():
        window.start_scanning(dup_dir)
        ok = pump_until(
            lambda: (window.scan_thread is None
                     and not getattr(window, "_scan_in_progress", False)),
            40.0)
        return ok

    ok1 = do_scan()
    pump(0.2)
    count1 = sum(len(v) for v in window.calendars.get("Dup", {}).values())
    paths1 = [p for v in window.calendars.get("Dup", {}).values() for p in v]
    check(ok1 and count1 >= 2, "first scan imported the folder",
          f"ok={ok1}, count={count1}")

    ok2 = do_scan()
    pump(0.2)
    count2 = sum(len(v) for v in window.calendars.get("Dup", {}).values())
    paths2 = [p for v in window.calendars.get("Dup", {}).values() for p in v]
    check(ok2 and count2 == count1,
          "second scan of the same folder keeps the path count",
          f"{count1} -> {count2}")
    check(len(paths2) == len(set(norm(p) for p in paths2)),
          "calendar has one entry per path after rescan",
          f"paths={len(paths2)}, unique={len(set(norm(p) for p in paths2))}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    global APP
    from PySide6.QtWidgets import QApplication

    print("=" * 78)
    print("Memory Calendar — v4 functional test (offscreen)")
    print("=" * 78, flush=True)
    APP = QApplication(["test"])
    APP.setQuitOnLastWindowClosed(False)

    ctx = {}
    mc = None
    try:
        ctx.update(make_fixtures())
        print(f"temp root : {TMP_ROOT}", flush=True)

        def _prep():
            nonlocal mc
            spec = importlib.util.spec_from_file_location(
                "memory_calendar_v4_under_test", str(APP_PATH))
            check(spec is not None and spec.loader is not None,
                  "importlib spec created for launcher", str(APP_PATH))
            mc = importlib.util.module_from_spec(spec)
            sys.modules["memory_calendar_v4_under_test"] = mc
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
                mark(0, "DATA_DIR isolated inside temp folder", "FAIL",
                     f"{data_dir} not under {TMP_ROOT}")
                raise SystemExit(1)
            check(True, "DATA_DIR isolated inside temp folder", data_dir, fatal=False)
            ctx["window"] = build_window(mc, ctx)

        # Import/window setup is a prerequisite; keep it outside numbered steps.
        try:
            _prep()
        except SystemExit:
            raise
        except Exception:
            tb = traceback.format_exc()
            print(tb, flush=True)
            mark(0, "test harness", "FAIL",
                 tb.strip().splitlines()[-1], trace=tb)

        mc = ctx.get("mc")
        if mc is not None and "window" in ctx:
            run_step(1, "full-width header rows",
                     lambda: step_1_headers(mc, ctx))
            run_step(2, "selection strength",
                     lambda: step_2_selection(mc, ctx))
            run_step(3, "date range filter survives Photos toggle",
                     lambda: step_3_date_filter(mc, ctx))
            run_step(4, "delete / undo / redo + delete anchor",
                     lambda: step_4_delete_undo(mc, ctx))
            run_step(5, "rating keys + hotkey rebinding",
                     lambda: step_5_rating_keys(mc, ctx))
            run_step(6, "assign / remove event signals",
                     lambda: step_6_event_signals(mc, ctx))
            run_step(7, "album crop/adjust component flags",
                     lambda: step_7_album_components(mc, ctx))
            run_step(8, "album options wants_render logic",
                     lambda: step_8_options_logic(mc, ctx))
            run_step(9, "drag-and-drop render settings",
                     lambda: step_9_drag(mc, ctx))
            run_step(10, "camera-style map preview overlay",
                     lambda: step_10_map_overlay(mc, ctx))
            run_step(11, "version / tour / UI text",
                     lambda: step_11_version_tour(mc, ctx))
            run_step(12, "calendar preview memory cache",
                     lambda: step_12_calendar_cache(mc, ctx))
            run_step(13, "viewer fit on next/prev",
                     lambda: step_13_viewer_fit(mc, ctx))
            run_step(14, "calendar headings have no text underline",
                     lambda: step_14_headings(mc, ctx))
            run_step(15, "background previews default on",
                     lambda: step_15_bg_default(mc, ctx))
            run_step(16, "buttons / labels / translations",
                     lambda: step_16_labels(mc, ctx))
            run_step(17, "duplicate import is idempotent",
                     lambda: step_17_duplicate_import(mc, ctx))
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
        try:
            from memory_calendar import render as _render_mod
            _render_mod.get_render_pool().clear()
            _render_mod.get_render_pool().waitForDone(5000)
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
    verdict = "V4 FUNCTIONAL TEST PASSED" if counts.get("FAIL", 0) == 0 \
        else "V4 FUNCTIONAL TEST FAILED"
    print(f"RESULT: {verdict}")
    print("=" * 78, flush=True)
    return 0 if counts.get("FAIL", 0) == 0 else 1


def _run_child_and_report():
    env = dict(os.environ)
    env["MC_V4_CHILD"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["MC_V4_REAL_LOCALAPPDATA"] = REAL_LOCALAPPDATA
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
        out += "\n[TIMEOUT] v4 functional test exceeded 900 s\n"

    idx = out.find("RESULT: V4 FUNCTIONAL TEST")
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
    try:
        shutil.rmtree(TMP_ROOT, ignore_errors=True)
    except Exception:
        pass
    return 0 if "RESULT: V4 FUNCTIONAL TEST PASSED" in out else 1


if __name__ == "__main__":
    if os.environ.get("MC_V4_CHILD") != "1":
        sys.exit(_run_child_and_report())
    _code = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(_code)
