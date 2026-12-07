#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Functional regression test for the latest Memory Calendar build (v5).

    py -3.13 tests\\v5_functional.py

Harness copied from tests/v4_functional.py: temp LOCALAPPDATA before import,
offscreen Qt, hard DATA_DIR gate, modal dialog neutralisation, and a child
process so this host's PySide6 shutdown abort cannot corrupt the exit code.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

REAL_LOCALAPPDATA = (os.environ.get("MC_V5_REAL_LOCALAPPDATA")
                     or os.environ.get("LOCALAPPDATA", ""))
TMP_ROOT = Path(tempfile.mkdtemp(prefix="mc_v5_func_"))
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
        print("FATAL: DATA_DIR escaped temp folder", mc.DATA_DIR, flush=True)
        mark(0, "DATA_DIR isolated", "FAIL", str(mc.DATA_DIR))
        raise SystemExit(1)
    return root


def patch_modals(mc):
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

    yes = QMessageBox.StandardButton.Yes
    ok = QMessageBox.StandardButton.Ok

    def _q(*a, **k):
        return yes

    def _ok(*a, **k):
        return ok

    for cls in (QMessageBox, getattr(mc, "QMessageBox", None),
                getattr(mc, "_RealQMessageBox", None)):
        if cls is None:
            continue
        for n, f in (("question", _q), ("information", _ok),
                     ("warning", _ok), ("critical", _ok),
                     ("about", lambda *a, **k: None)):
            try:
                setattr(cls, n, staticmethod(f))
            except Exception:
                pass

    for cls in (QInputDialog, getattr(mc, "QInputDialog", None)):
        if cls is None:
            continue
        for n, r in (("getText", ("", True)), ("getMultiLineText", ("", True)),
                     ("getInt", (0, True)), ("getDouble", (0.0, True)),
                     ("getItem", ("", True))):
            try:
                setattr(cls, n, staticmethod(lambda *a, _r=r, **k: _r))
            except Exception:
                pass

    for cls in (QFileDialog, getattr(mc, "QFileDialog", None)):
        if cls is None:
            continue
        for n, r in (("getExistingDirectory", ""),
                     ("getOpenFileName", ("", "")),
                     ("getSaveFileName", ("", ""))):
            try:
                setattr(cls, n, staticmethod(lambda *a, _r=r, **k: _r))
            except Exception:
                pass

    try:
        from memory_calendar import bridge
        mods = list(bridge.MODULES) + [mc]
    except Exception:
        mods = [mc]
    for module in mods:
        for n in ("msg_info", "msg_warning", "msg_error"):
            if hasattr(module, n):
                try:
                    setattr(module, n, lambda *a, **k: None)
                except Exception:
                    pass


def neutralize_background(mc):
    for n in ("maybe_show_welcome", "check_auto_clean",
              "_check_startup_missing"):
        if hasattr(mc.MainWindow, n):
            setattr(mc.MainWindow, n, lambda self, *a, **k: None)


def patch_suppress(mc):
    try:
        from memory_calendar import render
        import contextlib
        render.suppress_stderr = lambda *a, **k: contextlib.nullcontext()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def make_fixtures():
    from PIL import Image

    fx = TMP_ROOT / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    out = {}

    def jpg(key, name, size, rgb):
        p = fx / name
        Image.new("RGB", size, rgb).save(p, "JPEG", quality=88)
        out[key] = str(p)

    jpg("p1", "p1.jpg", (120, 90), (90, 110, 130))
    jpg("p2", "p2.jpg", (120, 90), (130, 100, 70))
    jpg("p3", "p3.jpg", (120, 90), (60, 150, 90))
    jpg("p4", "p4.jpg", (120, 90), (150, 60, 140))
    jpg("portrait", "portrait.jpg", (90, 130), (70, 120, 150))
    jpg("p800", "wide_800x600.jpg", (800, 600), (70, 90, 120))
    clip = fx / "clip.mp4"
    clip.write_bytes(b"\x00" * 16)
    out["clip"] = str(clip)

    mass = []
    for i in range(10):
        p = fx / f"mass_{i:02d}.jpg"
        Image.new("RGB", (64, 64), ((i * 21) % 256, (i * 37) % 256,
                                    (i * 61) % 256)).save(p, "JPEG", quality=80)
        mass.append(str(p))
    out["mass"] = mass

    dup_dir = fx / "dup"
    dup_dir.mkdir(parents=True, exist_ok=True)
    for i in range(2):
        p = dup_dir / f"dup_{i}.jpg"
        Image.new("RGB", (80, 60), (40 + i * 100, 80, 150)).save(
            p, "JPEG", quality=85)
    out["dup_dir"] = str(dup_dir)
    return out


# ---------------------------------------------------------------------------
# Window / state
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
    ok = window.store.sync_state(state, reason="v5-test")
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
    from PySide6.QtCore import QItemSelectionModel
    view = window.gallery_view.view
    idx = model.index(int(row), 0)
    view.setCurrentIndex(idx)
    sel = view.selectionModel()
    if sel is not None:
        sel.select(idx, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    pump(0.05)
    return idx


def open_all(window):
    window.open_all_media()
    pump(0.3)
    return window.gallery_view.model


def open_all_bool(window, value):
    window.open_all_media(value)
    pump(0.3)


# ---------------------------------------------------------------------------
# Step 1 — All Media button signal passes bool
# ---------------------------------------------------------------------------
def step_1_open_all_bool(mc, ctx):
    window = ctx["window"]
    p1, p2 = ctx["p1"], ctx["p2"]
    set_state(window, {"A": {"2024-05-10": [p1]},
                       "B": {"2024-06-11": [p2]}}, current="A")
    open_all_bool(window, False)
    check(window.current_gallery_context == "ALL_MEDIA",
          "open_all_media(False) sets ALL_MEDIA", repr(window.current_gallery_context))
    model = window.gallery_view.model
    check(model is not None and model.rowCount() > 0,
          "open_all_media(False) shows rows",
          f"rowCount={model.rowCount() if model else None}")

    open_all_bool(window, True)
    check(window.current_gallery_context == "ALL_MEDIA",
          "open_all_media(True) still sets ALL_MEDIA",
          repr(window.current_gallery_context))
    check(window.current_gallery_context != "EVENT:True",
          "bool True is not treated as an event name",
          repr(window.current_gallery_context))
    ctx["model"] = model


# ---------------------------------------------------------------------------
# Step 2 — Esc / navigation
# ---------------------------------------------------------------------------
def step_2_navigation(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = ctx["window"]
    p1 = ctx["p1"]
    set_state(window, {"A": {"2024-05-10": [p1]}}, current="A")

    open_all(window)
    gallery = window.gallery_view
    sig = getattr(gallery, "backRequested", None)
    if sig is None:
        sig = gallery.view.backRequested
    sig.emit()
    pump(0.15)
    check(window.stack.currentIndex() == 0,
          "backRequested returns to the calendar", f"stack={window.stack.currentIndex()}")
    check(window.current_gallery_context is None,
          "backRequested clears current_gallery_context",
          repr(window.current_gallery_context))

    open_all(window)
    QTest.keyClick(window.gallery_view.view, Qt.Key.Key_Escape)
    pump(0.15)
    check(window.stack.currentIndex() == 0,
          "Esc returns to the calendar", f"stack={window.stack.currentIndex()}")

    open_all(window)
    window.switch_tab(3)
    pump(0.1)
    window.switch_tab(0)
    pump(0.15)
    # Правки8: All Media is its own destination, never the "last calendar
    # page", so Calendar returns to the calendar and not to an empty gallery.
    check(window.stack.currentIndex() == 0,
          "All Media -> Help -> Calendar lands on the calendar",
          f"stack={window.stack.currentIndex()}")

    # A real calendar gallery IS remembered, including its scroll position.
    window.open_gallery(list(window.calendars)[0], "months")
    pump(0.15)
    context = window.current_gallery_context
    window.switch_tab(2)
    pump(0.1)
    window.switch_tab(0)
    pump(0.2)
    check(window.stack.currentIndex() == 4
          and window.current_gallery_context == context,
          "Calendar gallery is restored after visiting Settings",
          f"stack={window.stack.currentIndex()} ctx={window.current_gallery_context}")

    window.show_calendar_home()
    pump(0.1)
    check(window.stack.currentIndex() == 0,
          "show_calendar_home always returns to Days",
          f"stack={window.stack.currentIndex()}")

    # Правки9: a Calendar view mode survives a trip through All Media or Map.
    window.change_view_mode(2)  # years
    pump(0.1)
    for dest, nav in (("All Media", window.open_all_media),
                      ("Map", window.open_map)):
        nav()
        pump(0.2)
        window.switch_tab(0)
        pump(0.2)
        check(window.stack.currentIndex() == 0
              and window.combo_view_mode.currentIndex() == 2,
              "Calendar years mode survives a trip via " + dest,
              f"stack={window.stack.currentIndex()} mode={window.combo_view_mode.currentIndex()}")
        window.change_view_mode(2)
        pump(0.1)
    window.show_calendar_home()
    pump(0.1)

    open_all(window)
    window.switch_tab(3)
    pump(0.1)
    window.btn_nav_cal.click()
    pump(0.15)
    check(window.stack.currentIndex() == 0,
          "All Media -> Help -> nav Calendar lands on the calendar",
          f"stack={window.stack.currentIndex()}")


# ---------------------------------------------------------------------------
# Step 3 — rating real-time + reset
# ---------------------------------------------------------------------------
def step_3_rating(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    window = ctx["window"]
    p1, p2 = ctx["p1"], ctx["p2"]
    set_state(window, {"A": {"2024-05-10": [p1, p2]}}, current="A")
    model = open_all(window)
    view = window.gallery_view.view
    rows = file_rows(model)
    check(len(rows) >= 2, "gallery has two files for rating", f"rows={len(rows)}")
    if len(rows) < 2:
        raise StepAbort()

    changed = []
    model.dataChanged.connect(lambda top, bottom, roles: changed.append(1))
    select_row(window, model, rows[0])
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_1)
    pump(0.15)
    row = model.row_at(rows[0]) or {}
    check((window.store.get_file_meta(p1) or {}).get("rating") == 1,
          "key 1 stores rating 1 in SQLite", repr((window.store.get_file_meta(p1) or {}).get("rating")))
    check(row.get("rating") == 1, "key 1 updates model row payload immediately",
          f"payload={row.get('rating')!r}")
    check(bool(changed), "key 1 emits model.dataChanged", f"signals={len(changed)}")

    QTest.keyClick(view, Qt.Key.Key_0)
    pump(0.15)
    row = model.row_at(rows[0]) or {}
    check((window.store.get_file_meta(p1) or {}).get("rating") == 0,
          "key 0 clears rating in SQLite", repr((window.store.get_file_meta(p1) or {}).get("rating")))
    check(row.get("rating") == 0, "key 0 updates model row payload",
          f"payload={row.get('rating')!r}")

    # second file: rate 3, change sort, rate 2
    select_row(window, model, rows[1])
    QTest.keyClick(view, Qt.Key.Key_3)
    pump(0.1)
    bar = window.gallery_view.filter_bar
    bar.combo_sort.setCurrentIndex(1)   # date_asc
    pump(0.2)
    model = window.gallery_view.model
    rows2 = file_rows(model)
    row2 = model.row_of_path(p2)
    if row2 < 0 and rows2:
        row2 = rows2[0]
    select_row(window, model, row2)
    view.setFocus()
    QTest.keyClick(view, Qt.Key.Key_2)
    pump(0.15)
    check((window.store.get_file_meta(p1) or {}).get("rating") == 0,
          "other file keeps its own rating after sort",
          repr((window.store.get_file_meta(p1) or {}).get("rating")))
    check((window.store.get_file_meta(p2) or {}).get("rating") == 2,
          "second file rating is 2 after sort",
          repr((window.store.get_file_meta(p2) or {}).get("rating")))

    # typing 4 into search must not rate
    before = (window.store.get_file_meta(p2) or {}).get("rating")
    edit = bar.edit_search
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_4)
    pump(0.15)
    after = (window.store.get_file_meta(p2) or {}).get("rating")
    check(after == before, "typing 4 in the search box does not change ratings",
          f"{before!r} -> {after!r}")
    edit.clear()
    bar.reset()

    has_rating4 = "rating_4" in mc.HOTKEY_ACTIONS
    check(has_rating4, "rating_4 is in HOTKEY_ACTIONS",
          "ok" if has_rating4 else "missing")
    act = window._actions.get("rating_4")
    check(act is not None and act is not None,
          "rating_4 action exists", repr(act))
    if act is not None:
        old = act.shortcut().toString()
        window.config.setdefault("hotkeys", {})["rating_4"] = "Ctrl+Alt+4"
        window.rebind_hotkeys()
        new = act.shortcut().toString()
        check("4" in new and new != old,
              "rating_4 rebinds to Ctrl+Alt+4", f"{old!r} -> {new!r}")


# ---------------------------------------------------------------------------
# Step 4 — Ctrl+E assignment from gallery and viewer
# ---------------------------------------------------------------------------
def step_4_assign(mc, ctx):
    import memory_calendar.main_window as mw
    from PySide6.QtWidgets import QDialog

    window = ctx["window"]
    p1 = ctx["p1"]
    set_state(window, {"A": {"2024-05-10": [p1]}}, current="A",
              categories={"Trip": []})
    model = open_all(window)
    rows = file_rows(model)
    if not rows:
        check(False, "gallery has a file for assignment", "no rows")
        raise StepAbort()
    select_row(window, model, rows[0])

    class FakeAssignDialog:
        def __init__(self, *a, **k):
            pass
        def exec(self):
            return QDialog.DialogCode.Accepted
        def get_name(self):
            return "Trip"

    old = getattr(mw, "AssignEventDialog", None)
    mw.AssignEventDialog = FakeAssignDialog
    try:
        window.assign_event_current()
        pump(0.1)
    finally:
        if old is not None:
            mw.AssignEventDialog = old
    check(p1 in window.categories.get("Trip", []),
          "gallery Ctrl+E adds selected file to Trip",
          f"trip={window.categories.get('Trip')}")

    window.categories = {"Trip": []}
    window.open_full_image(p1, [p1])
    pump(0.1)
    old = getattr(mw, "AssignEventDialog", None)
    mw.AssignEventDialog = FakeAssignDialog
    try:
        window.assign_event_current()
        pump(0.1)
    finally:
        if old is not None:
            mw.AssignEventDialog = old
    check(p1 in window.categories.get("Trip", []),
          "viewer Ctrl+E adds current file to Trip",
          f"trip={window.categories.get('Trip')}")
    if window.stack.currentIndex() == 5:
        window._on_viewer_back()

    spec = mc.HOTKEY_ACTIONS.get("assign_event", {})
    check(spec.get("ctx") == "app",
          "assign_event hotkey context is app", repr(spec.get("ctx")))
    check(spec.get("default") == "Ctrl+E",
          "assign_event default is Ctrl+E", repr(spec.get("default")))
    check("assign_event" in window._actions,
          "assign_event action exists", repr(window._actions.get("assign_event")))


# ---------------------------------------------------------------------------
# Step 5 — duplicate identity
# ---------------------------------------------------------------------------
def step_5_duplicates(mc, ctx):
    import memory_calendar.media as media

    window = ctx["window"]
    p1 = ctx["p1"]
    alt_fwd = p1.replace("\\", "/")
    alt_case = p1.upper()
    variants = [p1, alt_fwd, alt_case]
    check(len({mc.path_identity(x) for x in variants}) == 1,
          "path_identity folds separators and case", str([mc.path_identity(x) for x in variants]))

    window.calendars = {"A": {"2024-05-10": list(variants)}}
    window.current_cal_name = "A"
    window.duplicates = {"A": set()}
    removed = window._sanitize_calendars()
    left = window.calendars["A"].get("2024-05-10", [])
    check(len(left) == 1, "_sanitize_calendars leaves one spelling",
          f"left={left}, removed={removed}")

    done = []
    thread = media.DuplicateScanThread(variants)
    thread.scan_done.connect(lambda d: done.append(d))
    thread.start()
    ok = pump_until(lambda: bool(done), 15.0)
    try:
        thread.wait(5000)
    except Exception:
        pass
    check(ok, "DuplicateScanThread finished", f"done={done}")
    if done:
        dups = done[0] or {}
        bad = [v for v in dups.values()
               if len({mc.path_identity(x) for x in v}) < 2]
        check(not bad, "duplicate scan has no same-identity group", f"bad={bad}")
    else:
        check(False, "duplicate scan has no same-identity group", "no result")

    window.current_cal_name = "A"
    window.categories = {}
    window.on_duplicates_found({"hash": [p1, alt_fwd, alt_case]})
    pump(0.05)
    groups = window.last_dups or {}
    bad2 = [v for v in groups.values()
            if len({mc.path_identity(x) for x in v}) < 2]
    check(not bad2, "on_duplicates_found drops same-identity groups",
          f"last_dups={groups}")


# ---------------------------------------------------------------------------
# Step 6 — album dialog -> HTML + PDF end-to-end
# ---------------------------------------------------------------------------
def _first_asset(out):
    from PIL import Image
    assets = Path(out) / "assets"
    files = sorted(p for p in assets.glob("*")
                   if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"))
    if not files:
        return None
    with Image.open(files[0]) as im:
        im = im.convert("RGB")
        mean = sum(sum(px) / 3.0 for px in im.getdata()) / (im.width * im.height)
        return {"path": str(files[0]), "size": im.size, "mean": mean,
                "names": [f.name for f in files]}


def step_6_album_ui(mc, ctx):
    import memory_calendar.showcase as show
    from PIL import Image

    window = ctx["window"]
    store = window.store
    p800, clip = ctx["p800"], ctx["clip"]
    store.set_file_stats(p800, size=os.path.getsize(p800),
                         mtime_ns=int(os.stat(p800).st_mtime_ns))
    store.set_edit(p800, crop=(0.25, 0.25, 0.5, 0.5))
    store.set_adjustments([p800], {"brightness": 100})
    with Image.open(p800) as im:
        im = im.convert("RGB")
        base_mean = sum(sum(px) / 3.0 for px in im.getdata()) / (im.width * im.height)

    dlg = mc.AlbumExportDialog([p800], "Album")
    try:
        check(dlg.chk_crop.isChecked(), "album dialog crop checked by default",
              f"checked={dlg.chk_crop.isChecked()}")
        check(dlg.chk_adjust.isChecked(),
              "album dialog adjustments checked by default",
              f"checked={dlg.chk_adjust.isChecked()}")
        out = TMP_ROOT / "album_ui"
        out.mkdir(parents=True, exist_ok=True)
        dlg.edit_dir.setText(str(out))
        opts = dlg.build_options()
        check(opts is not None and opts.include_videos is False,
              "album options include_videos is False", repr(opts))
        if opts is None:
            raise StepAbort()
        w = show.AlbumExportWorker(store=store)
        idx = w.run_html([p800, clip], opts)
        check(bool(idx) and (out / "index.html").is_file(),
              "album HTML output written", repr(idx))
        html = (out / "index.html").read_text(encoding="utf-8", errors="replace")
        no_video = "clip.mp4" not in html
        check(no_video, "album HTML excludes video",
              "ok" if no_video else "found clip.mp4")
        info = _first_asset(out)
        check(info is not None and info["size"] == (400, 300),
              "album HTML asset is cropped when crop is enabled",
              f"info={info}")
        if info:
            check(info["mean"] > base_mean + 8.0,
                  "album HTML asset is brightened when adjustments are enabled",
                  f"{base_mean:.1f} -> {info['mean']:.1f}")
            check(not any(n.lower().endswith((".mp4", ".mov", ".avi")) for n in info["names"]),
                  "album assets contain no video file", f"names={info['names']}")

        pdf = w.run_pdf([p800], opts)
        check(bool(pdf) and Path(pdf).is_file(),
              "album PDF was created", repr(pdf))
        if pdf and Path(pdf).is_file():
            check(Path(pdf).stat().st_size > 5 * 1024,
                  "album PDF is larger than 5 KB",
                  f"size={Path(pdf).stat().st_size}")

        # both component flags off -> original dimensions / colour
        dlg.chk_crop.setChecked(False)
        dlg.chk_adjust.setChecked(False)
        opts_off = dlg.build_options()
        out_off = TMP_ROOT / "album_off"
        out_off.mkdir(parents=True, exist_ok=True)
        opts_off.source_dir = str(out_off)
        w2 = show.AlbumExportWorker(store=store)
        w2.run_html([p800], opts_off)
        info_off = _first_asset(out_off)
        check(info_off is not None and info_off["size"] == (800, 600),
              "album without crop keeps original 800x600",
              f"info={info_off}")
        if info_off:
            check(abs(info_off["mean"] - base_mean) < 25.0,
                  "album without adjustments keeps original colour",
                  f"{base_mean:.1f} vs {info_off['mean']:.1f}")
            check(opts_off.wants_render() is False,
                  "album both-off options report wants_render False",
                  f"wants_render={opts_off.wants_render()}")
    finally:
        try:
            dlg.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Step 7 — calendar headings / placeholders
# ---------------------------------------------------------------------------
def step_7_headings(mc, ctx):
    from PySide6.QtWidgets import QGraphicsLineItem, QGraphicsTextItem

    window = ctx["window"]
    p1 = ctx["p1"]
    cv = window.calendar_view
    cache_dir = window.config["cache_dir"]
    for mode in ("days", "months"):
        cv.invalidate_data_cache()
        cv.update_data({"2024-05-10": [p1]}, {}, mode, cache_dir)
        pump(0.05)
        lines = [i for i in cv.scene_.items() if isinstance(i, QGraphicsLineItem)]
        check(not lines, f"{mode} view has no underline line item",
              f"lines={len(lines)}")
        bad_text = []
        for item in cv.scene_.items():
            if isinstance(item, QGraphicsTextItem):
                txt = (item.toPlainText() or "").strip()
                if "No photos" in txt or "no photos" in txt.lower():
                    bad_text.append(txt)
        check(not bad_text, f"{mode} view has no 'No photos' text item",
              f"found={bad_text}")
        if mode == "days":
            check(len(cv.items) >= 31,
                  "days view renders placeholder cards for the whole month",
                  f"items={len(cv.items)}")


# ---------------------------------------------------------------------------
# Step 8 — date popup styling
# ---------------------------------------------------------------------------
def step_8_date_popup(mc, ctx):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QDateEdit

    window = ctx["window"]
    bar = window.gallery_view.filter_bar
    danger = QColor(mc.COLOR_DANGER).name()
    for label, edit in (("date_from", bar.date_from), ("date_to", bar.date_to)):
        check(isinstance(edit, QDateEdit), f"{label} is a QDateEdit",
              type(edit).__name__)
        cal = edit.calendarWidget()
        check(cal is not None, f"{label} has a calendarWidget", repr(cal))
        if cal is None:
            continue
        check(cal.isGridVisible() is False,
              f"{label} calendar grid is invisible",
              f"grid={cal.isGridVisible()}")
        sat = cal.weekdayTextFormat(Qt.DayOfWeek.Saturday).foreground().color().name()
        sun = cal.weekdayTextFormat(Qt.DayOfWeek.Sunday).foreground().color().name()
        check(sat.lower() == danger.lower() and sun.lower() == danger.lower(),
              f"{label} Saturday/Sunday use COLOR_DANGER",
              f"sat={sat}, sun={sun}, danger={danger}")
    has_cal_qss = "QCalendarWidget" in window.styleSheet()
    check(has_cal_qss, "stylesheet contains QCalendarWidget rules",
          "ok" if has_cal_qss else "missing")


# ---------------------------------------------------------------------------
# Step 9 — map zoom / hit testing / collage / graticule
# ---------------------------------------------------------------------------
def step_9_map(mc, ctx):
    from PySide6.QtGui import QImage

    window = ctx["window"]
    p1, p2, p3 = ctx["p1"], ctx["p2"], ctx["p3"]
    mass = ctx["mass"]
    window.config["map_collage_count"] = 8
    page = window.map_view
    window.stack.setCurrentIndex(6)
    page.show()
    pump(0.2)

    check(page.map.MAX_ZOOM >= 256,
          "map MAX_ZOOM >= 256", f"MAX_ZOOM={page.map.MAX_ZOOM}")

    page.map.set_points([{"lat": 48.0, "lon": 2.0, "count": 1,
                          "paths": [p1]}])
    page.map._rebuild_clusters()
    if page.map._clusters:
        cx = page.map._clusters[0]
        hit = page.map._hit_test(cx["x"] + 20, cx["y"])
        check(hit >= 0, "_hit_test reaches a marker 20px away", f"hit={hit}")
    else:
        check(False, "_hit_test reaches a marker 20px away", "no cluster")

    paths8 = [p1, p2, p3] + mass[:5]
    page.show_preview(paths8)
    pump(0.25)
    check(len(page.preview.current_paths) <= 8,
          "preview shows at most map_collage_count images",
          f"paths={len(page.preview.current_paths)}")
    check(len(page.preview.current_paths) > 4,
          "preview keeps more than the old four-cell maximum",
          f"paths={len(page.preview.current_paths)}")

    canvas = page.preview.overlay._card.canvas
    imgs = []
    for _ in range(6):
        im = QImage(20, 20, QImage.Format.Format_RGB32)
        im.fill(0xFF336699)
        imgs.append(im)
    canvas.set_content([p1, p2, p3] + mass[:3], imgs)
    cells = canvas._cells()
    rects = [c[1] for c in cells]
    check(len(cells) == 6, "6-photo collage has 6 cells", f"cells={len(cells)}")
    sig = {(round(r.x(), 2), round(r.y(), 2), round(r.width(), 2),
            round(r.height(), 2)) for r in rects}
    check(len(sig) == 6, "6-photo collage cells have distinct rects",
          f"unique={len(sig)}")

    page.map.set_city_labels(True)
    page.map.center_on(0.0, 0.0, 4.0)
    check(page.map._show_cities and page.map.zoom() >= 4.0,
          "city labels are enabled at zoom >= 4",
          f"show={page.map._show_cities}, zoom={page.map.zoom()}")
    check(callable(getattr(page.map, "_paint_graticule", None)),
          "graticule painter exists and is callable",
          repr(getattr(page.map, "_paint_graticule", None)))
    try:
        page.preview.collapse()
        pump(0.2)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Step 10 — tint / temperature order
# ---------------------------------------------------------------------------
def step_10_tint(mc, ctx):
    from PIL import Image
    from memory_calendar.features import adjustments as adj
    from memory_calendar.features.photo_edit import PhotoEditDialog

    fields = tuple(adj.ADJUSTMENT_FIELDS)
    check(fields[:2] == ("temperature", "tint"),
          "ADJUSTMENT_FIELDS starts with temperature, tint",
          f"start={fields[:3]}", fatal=False)
    check(tuple(PhotoEditDialog.FIELDS_ORDER[:2]) == ("temperature", "tint"),
          "PhotoEditDialog.FIELDS_ORDER starts with temperature, tint",
          f"start={PhotoEditDialog.FIELDS_ORDER[:3]}")

    base = Image.new("RGB", (12, 12), (100, 100, 100))
    pos = adj.apply_adjustments(base, {"tint": 100})
    neg = adj.apply_adjustments(base, {"tint": -100})

    def means(im):
        px = list(im.getdata())
        g = sum(p[1] for p in px) / len(px)
        rb = sum((p[0] + p[2]) / 2.0 for p in px) / len(px)
        return g, rb

    gp, rbp = means(pos)
    gn, rbn = means(neg)
    check(gp < gn and rbp > rbn,
          "tint+ moves green down and magenta/red-blue up vs tint-",
          f"tint+: g={gp:.1f}, rb={rbp:.1f}; tint-: g={gn:.1f}, rb={rbn:.1f}")

    old = adj.clamp_adjustments({"brightness": 15, "contrast": 5})
    check(old.get("tint") == 0.0,
          "old adjustment profile without tint clamps tint to 0",
          f"tint={old.get('tint')!r}")


# ---------------------------------------------------------------------------
# Step 11 — tutorial navigation / new callbacks
# ---------------------------------------------------------------------------
def step_11_tutorial(mc, ctx):
    window = ctx["window"]
    window.switch_tab(3)
    pump(0.1)
    window.help_view.btn_replay.click()
    pump(0.2)
    check(getattr(window, "_tour", None) is not None,
          "tutorial starts from Help", repr(getattr(window, "_tour", None)))
    if getattr(window, "_tour", None) is not None:
        window._tour.dismiss()
        pump(0.05)

    window.switch_tab(3)
    steps = mc.build_tour_steps(window)
    check(len(steps) >= 3, "build_tour_steps returns at least 3 steps",
          f"steps={len(steps)}")
    calls = []
    orig_show = steps[2].get("show")
    steps[2]["show"] = lambda: (calls.append(1), orig_show() if callable(orig_show) else None)

    overlay = mc.OnboardingOverlay(window, steps)
    pump(0.1)
    check(window.stack.currentIndex() == 0,
          "first tutorial step switches to stack 0",
          f"stack={window.stack.currentIndex()}")
    overlay.index = 2
    overlay._apply_step()
    pump(0.2)
    check(window.stack.currentIndex() == 4,
          "step 3 switches to All Media (stack 4)",
          f"stack={window.stack.currentIndex()}")
    check(len(calls) == 1, "step 3 show callback ran once", f"calls={len(calls)}")
    overlay._apply_step()
    overlay.resize(max(100, overlay.width() - 12),
                   max(100, overlay.height() - 12))
    pump(0.1)
    check(len(calls) == 1,
          "_shown_index prevents re-running show on resize",
          f"calls={len(calls)}")

    overlay.index = len(steps) - 1
    overlay._apply_step()
    check(overlay.btn_next.text() == "OK",
          "final tutorial button text is OK", repr(overlay.btn_next.text()))
    try:
        overlay.dismiss()
        pump(0.05)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Step 12 — renamed duplicate buttons
# ---------------------------------------------------------------------------
def step_12_buttons(mc, ctx):
    window = ctx["window"]
    resort = window.btn_force_resort.text()
    rescan = window.btn_rescan_dups.text()
    check(("date" in resort.lower() and "priority" in resort.lower()),
          "btn_force_resort mentions date/priority", repr(resort))
    check("duplicate" in rescan.lower(),
          "btn_rescan_dups mentions duplicates", repr(rescan))
    check(bool(window.btn_force_resort.toolTip().strip()),
          "btn_force_resort has an explanatory tooltip",
          repr(window.btn_force_resort.toolTip()))
    check(bool(window.btn_rescan_dups.toolTip().strip()),
          "btn_rescan_dups has an explanatory tooltip",
          repr(window.btn_rescan_dups.toolTip()))


# ---------------------------------------------------------------------------
# Step 13 — version
# ---------------------------------------------------------------------------
def step_13_version(mc, ctx):
    import memory_calendar.app as app_mod
    window = ctx["window"]
    check(app_mod.APP_VERSION == "2.0",
          "APP_VERSION remains 2.0", repr(app_mod.APP_VERSION))
    check("v2.0" in window.windowTitle(),
          "window title contains v2.0", repr(window.windowTitle()))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    global APP
    from PySide6.QtWidgets import QApplication

    print("=" * 78)
    print("Memory Calendar — v5 functional test (offscreen)")
    print("=" * 78, flush=True)
    APP = QApplication(["test"])
    APP.setQuitOnLastWindowClosed(False)

    ctx = {}
    mc = None
    try:
        ctx.update(make_fixtures())
        print(f"temp root : {TMP_ROOT}", flush=True)
        spec = importlib.util.spec_from_file_location(
            "memory_calendar_v5_under_test", str(APP_PATH))
        check(spec is not None and spec.loader is not None,
              "importlib spec created", str(APP_PATH))
        mc = importlib.util.module_from_spec(spec)
        sys.modules["memory_calendar_v5_under_test"] = mc
        t0 = time.perf_counter()
        spec.loader.exec_module(mc)
        print(f"    module import time: {time.perf_counter() - t0:.2f} s",
              flush=True)
        check(hasattr(mc, "MainWindow"), "launcher exposes MainWindow")
        patch_modals(mc)
        patch_suppress(mc)
        neutralize_background(mc)
        ctx["mc"] = mc
        data_dir = str(getattr(mc, "DATA_DIR", ""))
        check(os.path.normcase(data_dir).startswith(
            os.path.normcase(str(TMP_ROOT))),
              "DATA_DIR isolated inside temp folder", data_dir)
        ctx["window"] = build_window(mc, ctx)
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        print(tb, flush=True)
        mark(0, "test harness", "FAIL", tb.strip().splitlines()[-1], trace=tb)

    mc = ctx.get("mc")
    if mc is not None and "window" in ctx:
        run_step(1, "All Media bool signal", lambda: step_1_open_all_bool(mc, ctx))
        run_step(2, "Esc / navigation", lambda: step_2_navigation(mc, ctx))
        run_step(3, "rating real-time + reset", lambda: step_3_rating(mc, ctx))
        run_step(4, "Ctrl+E assignment", lambda: step_4_assign(mc, ctx))
        run_step(5, "duplicate identity", lambda: step_5_duplicates(mc, ctx))
        run_step(6, "album UI HTML + PDF", lambda: step_6_album_ui(mc, ctx))
        run_step(7, "calendar headings / placeholders", lambda: step_7_headings(mc, ctx))
        run_step(8, "date popup styling", lambda: step_8_date_popup(mc, ctx))
        run_step(9, "map zoom / hit / collage / graticule", lambda: step_9_map(mc, ctx))
        run_step(10, "tint / temperature order", lambda: step_10_tint(mc, ctx))
        run_step(11, "tutorial navigation", lambda: step_11_tutorial(mc, ctx))
        run_step(12, "renamed duplicate buttons", lambda: step_12_buttons(mc, ctx))
        run_step(13, "version remains 2.0", lambda: step_13_version(mc, ctx))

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
    verdict = "V5 FUNCTIONAL TEST PASSED" if counts.get("FAIL", 0) == 0 \
        else "V5 FUNCTIONAL TEST FAILED"
    print(f"RESULT: {verdict}")
    print("=" * 78, flush=True)

    try:
        from memory_calendar import render as _render
        _render.get_render_pool().clear()
        _render.get_render_pool().waitForDone(5000)
    except Exception:
        pass
    shutil.rmtree(TMP_ROOT, ignore_errors=True)
    return 0 if counts.get("FAIL", 0) == 0 else 1


def _run_child_and_report():
    env = dict(os.environ)
    env["MC_V5_CHILD"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["MC_V5_REAL_LOCALAPPDATA"] = REAL_LOCALAPPDATA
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
        out += "\n[TIMEOUT] v5 functional test exceeded 900 s\n"
    idx = out.find("RESULT: V5 FUNCTIONAL TEST")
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
    shutil.rmtree(TMP_ROOT, ignore_errors=True)
    return 0 if "RESULT: V5 FUNCTIONAL TEST PASSED" in out else 1


if __name__ == "__main__":
    if os.environ.get("MC_V5_CHILD") != "1":
        sys.exit(_run_child_and_report())
    _code = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(_code)
