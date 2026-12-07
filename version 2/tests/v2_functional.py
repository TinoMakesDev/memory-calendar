#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Functional test for the Memory Calendar v2 features (PySide6).

Plain stdlib script (no pytest). Run with:

    py -3.13 tests\\v2_functional.py

It reuses the isolation harness of tests/smoke_test.py:

* LOCALAPPDATA is redirected to a throw-away temp folder and
  QT_QPA_PLATFORM=offscreen is forced BEFORE the application module is
  imported, so the app can never touch the real user profile;
* Memory_Calendar.py is imported with importlib.util.spec_from_file_location
  and a hard gate aborts (exit 1) if mc.DATA_DIR is not under the temp root;
* the localized QMessageBox / QInputDialog / QFileDialog wrappers are patched
  so no modal dialog can ever block the headless run.

The application file is NEVER modified.  A failing step is reported with the
expected vs observed value and the full traceback; the run continues.

Steps (see the task spec):
   1. first run creates "My Calendar"
   2. one-shot migration from v1 calendar_data.json (source kept untouched)
   3. "All media" search / filter via MediaGalleryModel
   4. rating set/clear + undo restores rating
   5. non-destructive rotate (file bytes untouched)
   6. non-destructive crop via the render pipeline (file bytes untouched)
   7. slideshow skips videos and stops at the end
   8. album HTML export worker produces index.html + existing assets
   9. map page reload + decode_cities / decode_land_rings
  10. onboarding tour steps + OnboardingOverlay navigation
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from PySide6.QtWidgets import QApplication

# ---------------------------------------------------------------------------
# 0. Hard isolation, must happen BEFORE the application module is imported.
# ---------------------------------------------------------------------------
REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")

TMP_ROOT = Path(tempfile.mkdtemp(prefix="mc_v2_func_"))
FAKE_LOCALAPPDATA = TMP_ROOT / "LocalAppData"
FAKE_LOCALAPPDATA.mkdir(parents=True, exist_ok=True)

os.environ["LOCALAPPDATA"] = str(FAKE_LOCALAPPDATA)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")

APP_PATH = Path(__file__).resolve().parent.parent / "Memory_Calendar.py"

RESULTS = []          # {step, label, status, detail, trace?}
CUR_STEP = {"n": 0}
STEP_TIMINGS = []     # (step, name, seconds)
T_SCRIPT = time.perf_counter()


class StepAbort(Exception):
    """Raised after a FAIL inside a step to skip the rest of that step."""


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------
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
# Qt / event-loop helpers (identical pattern to smoke_test.py)
# ---------------------------------------------------------------------------
APP = None


def pump(seconds=0.2):
    end = time.perf_counter() + float(seconds)
    while time.perf_counter() < end:
        APP.processEvents()
        time.sleep(0.01)
    APP.processEvents()


def pump_until(predicate, timeout):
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


def patch_modals(mc):
    """Neutralise blocking dialogs (app rebinds QMessageBox to a localized
    non-QWidget shim, so patch both the real classes and mc.*)."""
    from PySide6.QtWidgets import QMessageBox

    yes = QMessageBox.StandardButton.Yes
    ok = QMessageBox.StandardButton.Ok

    def _question(*a, **k):
        return yes

    def _ok(*a, **k):
        return ok

    classes = [QMessageBox, getattr(mc, "QMessageBox", None)]
    for cls in classes:
        if cls is None:
            continue
        for name, fn in (("question", _question), ("information", _ok),
                         ("warning", _ok), ("critical", _ok),
                         ("about", lambda *a, **k: None)):
            try:
                setattr(cls, name, staticmethod(fn))
            except Exception:
                pass

    for name in ("msg_info", "msg_warning", "msg_error"):
        if hasattr(mc, name):
            setattr(mc, name, lambda *a, **k: None)

    input_dialog = getattr(mc, "QInputDialog", None)
    if input_dialog is not None:
        for name, ret in (("getText", ("", True)),
                          ("getMultiLineText", ("", True)),
                          ("getInt", (0, True)),
                          ("getDouble", (0.0, True)),
                          ("getItem", ("", True))):
            try:
                setattr(input_dialog, name, staticmethod(lambda *a, _r=ret, **k: _r))
            except Exception:
                pass

    file_dialog = getattr(mc, "QFileDialog", None)
    if file_dialog is not None:
        for name, ret in (("getExistingDirectory", ""),
                          ("getOpenFileName", ("", "")),
                          ("getSaveFileName", ("", ""))):
            try:
                setattr(file_dialog, name, staticmethod(lambda *a, _r=ret, **k: _r))
            except Exception:
                pass


def patch_suppress_stderr(mc):
    if not hasattr(mc, "suppress_stderr"):
        return
    import contextlib

    class _Null:
        def __enter__(self):
            return None

        def __exit__(self, *exc):
            return False

    mc.suppress_stderr = lambda *a, **k: contextlib.nullcontext()


def neutralize_background(mc):
    """Stop first-run timers from opening real modal dialogs mid-test.

    maybe_show_welcome() builds ``QMessageBox(self)`` where QMessageBox is the
    localized non-QWidget shim -> it would raise inside a QTimer slot and can
    open a real modal ``exec()``.  The other two timers can pop relink/cleanup
    prompts.  They are unrelated to the v2 features under test.
    """
    for name in ("maybe_show_welcome", "check_auto_clean",
                 "_check_startup_missing"):
        if hasattr(mc.MainWindow, name):
            setattr(mc.MainWindow, name, lambda self, *a, **k: None)


def use_data_dir(mc, root):
    """Re-point every module-level path global at a fresh temp data dir.

    Memory_Calendar resolves DATA_DIR/DB_FILE/CONFIG_FILE/... at call time
    from module globals, so rebinding them before constructing a window gives
    each scenario a genuinely fresh library while staying under TMP_ROOT.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if hasattr(mc, "configure_data_root"):
        # Modular build: the paths are owned by their modules.
        mc.configure_data_root(root)
    else:
        mc.DATA_DIR = root
        mc.DB_FILE = root / "library.db"
        mc.CONFIG_FILE = root / "config.json"
        mc.DEFAULT_CACHE_DIR = root / "thumb_cache"
        mc.TRASH_DIR = root / "trash"
        mc.BACKUP_DIR = root / "calendar_backups"
        mc.LOG_DIR = root / "logs"
    for d in (mc.DEFAULT_CACHE_DIR, mc.TRASH_DIR, mc.BACKUP_DIR, mc.LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)

    tmp_prefix = os.path.normcase(str(TMP_ROOT))
    if not os.path.normcase(str(mc.DATA_DIR)).startswith(tmp_prefix):
        print("\n" + "!" * 78 + "\nFATAL: DATA_DIR escaped the temp folder.\n"
              f"  mc.DATA_DIR = {mc.DATA_DIR}\n  temp root   = {TMP_ROOT}\n"
              + "!" * 78, flush=True)
        mark(CUR_STEP["n"], "DATA_DIR isolated inside temp folder", "FAIL",
             f"{mc.DATA_DIR} not under {TMP_ROOT}")
        raise SystemExit(1)
    return root


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def make_fixtures():
    from PIL import Image

    fx = TMP_ROOT / "fixtures"
    fx.mkdir(parents=True, exist_ok=True)
    p1 = fx / "alpha_shot.jpg"
    p2 = fx / "beta_shot.jpg"
    Image.new("RGB", (120, 90), (200, 40, 40)).save(p1, "JPEG", quality=80)
    Image.new("RGB", (120, 90), (40, 80, 200)).save(p2, "JPEG", quality=80)
    mp4 = fx / "clip.mp4"
    mp4.write_bytes(b"\x00" * 16)
    for f in (p1, p2):
        if not f.is_file() or f.stat().st_size == 0:
            raise RuntimeError(f"fixture JPEG not created: {f}")
    return str(p1), str(p2), str(mp4)


def write_v1_json(data_dir, p1, p2):
    doc = {
        "calendars": {"Trip": {"2024-05-10": [p1, p2]}},
        "duplicates": {},
        "categories": {"Wedding": [p1]},
        "priority": ["folder", "exif", "mtime", "ctime"],
        "current_cal": "Trip",
    }
    path = Path(data_dir) / "calendar_data.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------
def step_1_first_run(mc, ctx):
    print(f"app file      : {APP_PATH}")
    print(f"LOCALAPPDATA  : {os.environ['LOCALAPPDATA']}")
    print(f"real profile  : {REAL_LOCALAPPDATA or '<unset>'} (untouched)")

    check(APP_PATH.is_file(), "Memory_Calendar.py found", str(APP_PATH))

    # --- hard data-isolation gate (import-time DATA_DIR) ----------------
    data_dir = str(mc.DATA_DIR)
    if not os.path.normcase(data_dir).startswith(
            os.path.normcase(str(TMP_ROOT))):
        print("\n" + "!" * 78, flush=True)
        print("FATAL: application DATA_DIR is NOT inside the temp folder.",
              flush=True)
        print(f"  mc.DATA_DIR   = {data_dir}", flush=True)
        print(f"  expected under= {TMP_ROOT}", flush=True)
        print("!" * 78, flush=True)
        mark(1, "DATA_DIR isolated inside temp folder", "FAIL",
             f"DATA_DIR={data_dir} not under {TMP_ROOT}")
        raise SystemExit(1)
    mark(1, "DATA_DIR isolated inside temp folder", "PASS", data_dir)

    # --- fresh, empty data dir ------------------------------------------
    root = use_data_dir(mc, TMP_ROOT / "data_fresh")
    json_path = root / "calendar_data.json"
    db_path = root / "library.db"
    check(not json_path.exists(), "first run: no calendar_data.json yet",
          str(json_path))
    check(not db_path.exists(), "first run: no library.db yet", str(db_path))

    window = mc.MainWindow()
    check(window is not None, "MainWindow() constructed", "ok")
    keys = sorted((window.calendars or {}).keys())
    check(keys == ["My Calendar"],
          'first run calendars keys == ["My Calendar"]',
          f"got {keys}")

    ctx["window_a"] = window
    # close before rebinding globals so its config/save goes to its own dir
    try:
        window.close()
        pump_until(lambda: not window.isVisible(), 5.0)
    except Exception as exc:
        print(f"    (non-fatal) closing first window: {exc!r}", flush=True)
    pump(0.2)


def step_2_migration(mc, ctx):
    p1, p2 = ctx["p1"], ctx["p2"]
    root = use_data_dir(mc, TMP_ROOT / "data_main")
    json_path = write_v1_json(root, p1, p2)
    before_bytes = json_path.read_bytes()
    check(json_path.exists(), "v1 calendar_data.json written before window",
          str(json_path))

    window = mc.MainWindow()
    ctx["window"] = window

    cals = window.calendars or {}
    check("Trip" in cals, 'migrated calendar "Trip" present',
          f"keys={sorted(cals.keys())}")

    trip_paths = []
    for files in (cals.get("Trip") or {}).values():
        if isinstance(files, list):
            trip_paths.extend(files)
    trip_norm = sorted(norm(p) for p in trip_paths)
    want_norm = sorted([norm(p1), norm(p2)])
    check(len(trip_paths) == 2, 'calendar "Trip" holds 2 paths',
          f"got {len(trip_paths)}: {trip_paths}")
    check(trip_norm == want_norm, '"Trip" holds exactly p1 and p2',
          f"got {trip_norm}")

    wed = window.categories.get("Wedding")
    check(isinstance(wed, list) and [norm(x) for x in wed] == [norm(p1)],
          'categories["Wedding"] == [p1]', f"got {wed!r}")

    counts = window.store.counts()
    check(counts.get("paths") == 2, 'store.counts()["paths"] == 2',
          f"counts={counts}")

    check(json_path.exists(), "original v1 JSON still exists after migration",
          str(json_path))
    after_bytes = json_path.read_bytes() if json_path.exists() else b""
    check(after_bytes == before_bytes,
          "original v1 JSON was NOT rewritten/deleted",
          f"len before={len(before_bytes)} after={len(after_bytes)}")

    db_path = Path(window.store.db_path)
    check(os.path.normcase(str(db_path)).startswith(
              os.path.normcase(str(TMP_ROOT))),
          "library.db lives inside the temp data dir", str(db_path))


def step_3_search_filter(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]
    window.open_all_media()
    pump(0.2)
    model = getattr(window.gallery_view, "model", None)
    check(model is not None, "gallery_view.model created by open_all_media",
          repr(model))
    if model is None:
        raise StepAbort()

    before_rows = int(model.rowCount())
    before_loaded = list(model.loaded_paths())
    check(before_rows > 0, "unfiltered model has rows", f"rowCount={before_rows}")

    state = mc.MediaFilterState(scope="all", text="alpha")
    model.set_filter_state(state)
    pump(0.1)
    after_rows = int(model.rowCount())
    after_loaded = [str(p) for p in model.loaded_paths()]

    check(after_rows < before_rows, "text filter shrinks model rowCount",
          f"before={before_rows} after={after_rows}")
    check(len(after_loaded) == 1, "filtered loaded_paths() has 1 match",
          f"got {after_loaded}")
    only = after_loaded[0] if after_loaded else ""
    check("alpha" in os.path.basename(only).lower(),
          "filtered loaded_paths() contains only the matching file",
          f"got {after_loaded}")

    model.set_filter_state(mc.MediaFilterState())
    pump(0.1)
    cleared_rows = int(model.rowCount())
    cleared_loaded = [str(p) for p in model.loaded_paths()]
    check(cleared_rows == before_rows,
          "clearing the text filter restores the rows",
          f"before={before_rows} cleared={cleared_rows}")
    check(len(cleared_loaded) == len(before_loaded),
          "clearing the text filter restores loaded_paths()",
          f"before={len(before_loaded)} cleared={len(cleared_loaded)}")


def step_4_rating_undo(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]

    window.apply_rating(4, [p1])
    meta = window.store.get_file_meta(p1) or {}
    check(meta.get("rating") == 4, "apply_rating(4) stored rating == 4",
          f'got meta.rating={meta.get("rating")!r}')

    window.apply_rating(0, [p1])
    meta = window.store.get_file_meta(p1) or {}
    check(meta.get("rating") == 0, "apply_rating(0) stored rating == 0",
          f'got meta.rating={meta.get("rating")!r}')

    # undo the last rating change (4 -> 0) restores the previous rating (4)
    hist_before = len(getattr(window, "history", []) or [])
    window.undo()
    pump(0.1)
    meta = window.store.get_file_meta(p1) or {}
    check(meta.get("rating") == 4,
          "undo() rolled the rating back to the previous value (4)",
          f'got meta.rating={meta.get("rating")!r}, '
          f"history before undo={hist_before}")


def step_5_rotate(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]
    store = window.store

    window.open_full_image(p1, [p1])
    pump(0.1)

    sha_before = sha256_of(p1)
    size_before = os.path.getsize(p1)
    meta_before = store.get_file_meta(p1) or {}
    rotate_before = int(meta_before.get("rotate") or 0)
    rev_before = int(meta_before.get("edit_rev") or 0)

    window.image_viewer.rotate_image(90)
    window.image_viewer.rotate_image(90)
    pump(0.05)

    sha_after = sha256_of(p1)
    size_after = os.path.getsize(p1)
    meta_after = store.get_file_meta(p1) or {}
    rotate_after = int(meta_after.get("rotate") or 0)
    rev_after = int(meta_after.get("edit_rev") or 0)
    expected = (rotate_before - 180) % 360

    check(sha_after == sha_before and size_after == size_before,
          "rotate leaves the FILE BYTES untouched",
          f"sha {'same' if sha_after == sha_before else 'CHANGED'}, "
          f"size {size_before}->{size_after}")
    check(rotate_after == expected and rotate_after != rotate_before,
          "stored rotate changed (two quarter turns)",
          f"rotate {rotate_before}->{rotate_after} (expected {expected})")
    check(rev_after > rev_before, "edit_rev incremented by rotation",
          f"edit_rev {rev_before}->{rev_after}")

    window.image_viewer.reset_edits()
    pump(0.05)
    meta_reset = store.get_file_meta(p1) or {}
    check(int(meta_reset.get("rotate") or 0) == 0,
          "reset_edits() rotates back to 0",
          f'rotate={meta_reset.get("rotate")!r}')
    check(meta_reset.get("crop_w") in (None, 0, 0.0),
          "reset_edits() clears the crop",
          f'crop_w={meta_reset.get("crop_w")!r}')


def step_6_crop_render(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]
    store = window.store
    sha_before = sha256_of(p1)

    # un-cropped baseline
    store.set_edit(p1, clear=True)
    base = mc.render_image(store, p1, 200, "fit")
    check(base is not None and not base.isNull(),
          "un-cropped render produced an image", "QImage is null" if (
              base is None or base.isNull()) else "ok")
    if base is None or base.isNull():
        raise StepAbort()
    w0, h0 = base.width(), base.height()

    # 50% linear crop
    store.set_edit(p1, crop=(0.25, 0.25, 0.5, 0.5))
    cropped = mc.render_image(store, p1, 200, "fit")
    check(cropped is not None and not cropped.isNull(),
          "cropped render produced an image", "QImage is null" if (
              cropped is None or cropped.isNull()) else "ok")
    if cropped is None or cropped.isNull():
        raise StepAbort()
    w1, h1 = cropped.width(), cropped.height()

    half_w = w0 / 2.0
    half_h = h0 / 2.0
    ok_w = abs(w1 - half_w) <= 2
    ok_h = abs(h1 - half_h) <= 2
    check(ok_w and ok_h,
          "crop render is about half the linear size of the full render",
          f"full={w0}x{h0} cropped={w1}x{h1} (expected ~{half_w:.0f}x{half_h:.0f})")

    sha_after = sha256_of(p1)
    check(sha_after == sha_before,
          "crop via store leaves the FILE BYTES untouched",
          "sha same" if sha_after == sha_before else "sha CHANGED")


def step_7_slideshow(mc, ctx):
    p1, p2, mp4 = ctx["p1"], ctx["p2"], ctx["mp4"]
    ctrl = mc.SlideshowController()
    shown = []
    finished = []
    try:
        ctrl.showRequested.connect(lambda p: shown.append(str(p)))
        ctrl.finished.connect(lambda: finished.append(True))
    except Exception:
        pass

    n = ctrl.set_files([p1, p2, mp4])
    files = list(ctrl.files)
    check(n == 2 and len(files) == 2, "videos are skipped from the slideshow",
          f"set_files returned {n}, files={[os.path.basename(f) for f in files]}")
    check(all(not str(f).lower().endswith((".mp4", ".mov", ".avi", ".mkv",
                                           ".webm")) for f in files),
          "no video path survives set_files()",
          f"files={files}")

    started = ctrl.start(0)
    check(bool(started) and ctrl.is_playing, "slideshow start() begins playing",
          f"started={started}, playing={ctrl.is_playing}")

    ctrl.next()
    ctrl.next()

    check(not ctrl.is_playing, "slideshow stops at the end after 2x next()",
          f"playing={ctrl.is_playing}, index={ctrl.index}")
    check(len(finished) == 1, "finished signal emitted at the end",
          f"finished={len(finished)}")
    shown_names = [os.path.basename(s) for s in shown]
    check(not any(str(s).lower().endswith((".mp4", ".mov", ".avi", ".mkv",
                                           ".webm")) for s in shown),
          "the video was never shown",
          f"shown={shown_names}")
    check([norm(s) for s in shown] == [norm(p1), norm(p2)],
          "shown sequence is exactly p1 then p2",
          f"shown={shown_names}")
    try:
        ctrl.stop()
    except Exception:
        pass


def step_8_album(mc, ctx):
    window = ctx["window"]
    p1, p2 = ctx["p1"], ctx["p2"]
    out = TMP_ROOT / "album_out"
    out.mkdir(parents=True, exist_ok=True)

    worker = mc.AlbumExportWorker(store=window.store)
    opts = mc.AlbumExportOptions(source_dir=str(out), title="Test Album",
                                 theme="light", rendered=True)
    html_path = worker.run_html([p1, p2], opts)
    index = out / "index.html"
    check(bool(html_path) and index.is_file(), "album index.html was written",
          f"run_html -> {html_path!r}, exists={index.is_file()}")
    if not index.is_file():
        raise StepAbort()

    text = index.read_text(encoding="utf-8", errors="replace")
    has_title = "Test Album" in text
    check(has_title, 'index.html contains the title "Test Album"',
          "ok" if has_title else "title not found")

    refs = re.findall(r'src="([^"]+)"', text)
    image_refs = [r for r in refs
                  if r.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
    existing = [r for r in image_refs if (out / r).is_file()]
    check(bool(image_refs), "index.html references at least one image file",
          f"refs={image_refs}")
    check(bool(existing),
          "referenced image file exists on disk",
          f"existing={existing[:3]} (of {len(image_refs)})")


def step_9_map(mc, ctx):
    window = ctx["window"]
    p1 = ctx["p1"]

    try:
        window.open_map()
        open_ok = True
        open_err = ""
    except Exception as exc:
        open_ok = False
        open_err = traceback.format_exc()
    check(open_ok, "window.open_map() did not raise", open_err.strip()
          .splitlines()[-1] if open_err else "ok")
    if not open_ok:
        raise StepAbort()

    map_view = getattr(window, "map_view", None)
    check(map_view is not None, "window.map_view exists",
          type(map_view).__name__)
    if map_view is None:
        raise StepAbort()

    try:
        map_view.reload_points()
        reload_ok = True
        reload_err = ""
    except Exception:
        reload_ok = False
        reload_err = traceback.format_exc()
    check(reload_ok, "reload_points() with no-GPS fixtures did not raise",
          reload_err.strip().splitlines()[-1] if reload_err else "ok")

    widget = getattr(map_view, "map", None)
    pts0 = len(getattr(widget, "_points", []) or []) if widget else -1
    check(pts0 == 0, "map shows 0 places when nothing has GPS",
          f"points={pts0}")

    window.store.set_gps(p1, 52.52, 13.40)
    map_view.reload_points()
    # The map loads in a worker now (the old synchronous query froze the UI),
    # so wait for its completion signal before reading the widget.
    deadline = time.time() + 8.0
    while time.time() < deadline:
        QApplication.processEvents()
        if not getattr(map_view, "_loading", False):
            break
        time.sleep(0.02)
    QApplication.processEvents()
    pts1 = len(getattr(widget, "_points", []) or []) if widget else -1
    check(pts1 == 1, "map shows 1 place after seeding one GPS row",
          f"points={pts1}")

    cities = mc.decode_cities()
    check(isinstance(cities, list) and len(cities) > 100,
          "decode_cities() returns > 100 cities",
          f"got {len(cities) if hasattr(cities, '__len__') else '?'}")
    rings = mc.decode_land_rings()
    check(isinstance(rings, list) and len(rings) > 50,
          "decode_land_rings() returns > 50 rings",
          f"got {len(rings) if hasattr(rings, '__len__') else '?'}")


def step_10_tutorial(mc, ctx):
    window = ctx["window"]
    steps = mc.build_tour_steps(window)
    check(isinstance(steps, list) and len(steps) >= 5,
          "build_tour_steps() returns >= 5 steps",
          f"got {len(steps) if hasattr(steps, '__len__') else steps!r}")
    titles = [str(s.get("title") or "") for s in (steps or [])]
    check(bool(titles) and all(t.strip() for t in titles),
          "every tour step has a non-empty title",
          f"titles={titles}")

    overlay = mc.OnboardingOverlay(window, steps)
    check(overlay is not None, "OnboardingOverlay constructed", "ok")
    try:
        overlay._next()
        overlay._next()
        nav_ok = True
        nav_err = ""
    except Exception:
        nav_ok = False
        nav_err = traceback.format_exc()
    check(nav_ok, "overlay._next() twice did not raise",
          nav_err.strip().splitlines()[-1] if nav_err else "ok")

    try:
        overlay.dismiss()
        dismissed = True
        dismiss_err = ""
    except Exception:
        dismissed = False
        dismiss_err = traceback.format_exc()
    check(dismissed, "overlay.dismiss() did not raise",
          dismiss_err.strip().splitlines()[-1] if dismiss_err else "ok")
    check(not overlay.isVisible(), "overlay widget is hidden after dismiss()",
          f"visible={overlay.isVisible()}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main():
    global APP

    print("=" * 78)
    print("Memory Calendar — v2 functional test (PySide6, offscreen)")
    print("=" * 78, flush=True)

    from PySide6.QtWidgets import QApplication

    APP = QApplication(["test"])
    APP.setQuitOnLastWindowClosed(False)

    ctx = {"mc": None}
    try:
        ctx["p1"], ctx["p2"], ctx["mp4"] = make_fixtures()
        print(f"temp root : {TMP_ROOT}", flush=True)
        print(f"fixtures  : {ctx['p1']}, {ctx['p2']}, {ctx['mp4']}",
              flush=True)

        mc = None

        def _step1():
            nonlocal mc
            spec = importlib.util.spec_from_file_location(
                "memory_calendar_v2_under_test", str(APP_PATH))
            check(spec is not None and spec.loader is not None,
                  "importlib spec created", str(APP_PATH))
            mc = importlib.util.module_from_spec(spec)
            sys.modules["memory_calendar_v2_under_test"] = mc
            t0 = time.perf_counter()
            spec.loader.exec_module(mc)
            print(f"    module import time: {time.perf_counter() - t0:.2f} s",
                  flush=True)
            check(hasattr(mc, "MainWindow"), "module imported, MainWindow present")
            patch_modals(mc)
            patch_suppress_stderr(mc)
            neutralize_background(mc)
            ctx["mc"] = mc
            step_1_first_run(mc, ctx)

        run_step(1, "first run creates 'My Calendar'", _step1)

        mc = ctx.get("mc")
        if mc is None or "window_a" not in ctx:
            print("\nSTEP 1 could not finish — aborting remaining steps.",
                  flush=True)
        else:
            run_step(2, "migration from v1 calendar_data.json",
                     lambda: step_2_migration(mc, ctx))

            if "window" not in ctx:
                print("\nSTEP 2 could not create the window — aborting.",
                      flush=True)
            else:
                run_step(3, "all-media search + filter",
                         lambda: step_3_search_filter(mc, ctx))
                run_step(4, "rating set/clear + undo",
                         lambda: step_4_rating_undo(mc, ctx))
                run_step(5, "non-destructive rotate",
                         lambda: step_5_rotate(mc, ctx))
                run_step(6, "non-destructive crop + render",
                         lambda: step_6_crop_render(mc, ctx))
                run_step(7, "slideshow skips videos / stops at end",
                         lambda: step_7_slideshow(mc, ctx))
                run_step(8, "album HTML export",
                         lambda: step_8_album(mc, ctx))
                run_step(9, "map page + geo data",
                         lambda: step_9_map(mc, ctx))
                run_step(10, "onboarding tour",
                         lambda: step_10_tutorial(mc, ctx))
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
    verdict = "V2 FUNCTIONAL TEST PASSED" if counts.get("FAIL", 0) == 0 \
        else "V2 FUNCTIONAL TEST FAILED"
    print(f"RESULT: {verdict}")
    print("=" * 78, flush=True)
    return 0 if counts.get("FAIL", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
