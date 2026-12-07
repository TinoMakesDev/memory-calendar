## What's new in v3.0

Highlights:

- **Modular package** — the single-file monolith is split into 17 core modules plus `features/`, `ui/`, `bridge.py` and `app.py`. `Memory_Calendar.py` stays as the launcher and compatibility façade. See `ARCHITECTURE.md`.
- **Adjust photo** — brightness, contrast, saturation, temperature, highlights, shadows and sharpness, with named presets, batch apply, live preview and non-destructive storage.
- **Vector icons** — 27 painted icons replace font/emoji glyphs across the nav bar, gallery, viewer, map and slideshow.
- **Responsive startup** — minimum size is clamped to the screen, the app starts maximized, F11 is true fullscreen.
- **Navigation** — `Calendar | Organize | All Media | Map | Settings | Help | About`.
- **Map** — 64x zoom, trackpad panning, async thumbnails, cluster member lists, double-click playlists, exact viewport restore on Esc.
- **Import overlay** — translucent, non-modal progress card; scan results are flushed to SQLite before views refresh.
- **Packaging** — `tools/build_exe.py` (one folder or `--onefile`) and `tools/build_zipapp.py`.

**Added:**

- **Modular implementation** — `memory_calendar/core.py`, `storage.py`, `render.py`, `gallery_model.py`, `showcase.py`, `geo.py`, `i18n.py`, `media.py`, `calendar.py`, `gallery_ui.py`, `viewer.py`, `onboarding.py`, `map.py`, `dialogs.py`, `settings_ui.py`, `guards.py`, `main_window.py`, plus `features/adjustments.py`, `features/photo_edit.py`, `ui/icons.py`, `bridge.py`, `app.py` and the `Memory_Calendar.py` façade.
- **Adjust photo dialog** (`PhotoEditDialog`) — sliders for brightness, contrast, saturation, temperature, highlights, shadows and sharpness; named presets; "apply to selection" batch mode; live preview; values stored in `files.adjustments`.
- **Colour adjustment engine** (`features/adjustments.py`) — clamped profiles, presets load/save, PIL and QImage application; neutral profiles are treated as "no adjustment".
- **Painted vector icon set** (`ui/icons.py`) — 27 icon branches (calendar, organize, all media/photo, map, settings, help, info, folder, refresh, paste/copy, close, cut, delete, event/tag, search, video, error, slideshow, crop, rotate, pause, play, next, previous, undo, redo, back).
- **All Media calendar dropdown** — `FilterBar` can restrict All Media to one calendar while keeping the shared filter bar.
- **Optional placeholder cards** — "Show placeholders for days without photos" setting; days/months draw an empty card for dates without files.
- **Settings additions** — Show the guided tour, slideshow interval, default crop ratio, placeholder toggle.
- **Help additions** — Replay tutorial button.
- **Map additions** — 64x zoom, trackpad `pixelDelta` panning, adaptive thumbnails for single markers, cluster member path lists, cluster click zooms until the cluster splits and then opens the photos, double-click opens the viewer playlist, Map Back, and viewer Esc restores the exact map zoom/center.
- **Slideshow additions** — vector transport buttons, painted progress strip, next-photo thumbnail preview, Settings interval live-sync.
- **Assign Event** now preselects and persists the last used event (`config["last_event"]`).
- **Packaging tools** — `tools/build_exe.py` (one-folder by default, `--onefile`, `--clean`, platform icon selection, windowed) and `tools/build_zipapp.py` (portable `.pyz` with an installed Python).

**Changed:**

- **Entry points** — `py Memory_Calendar.py` and `py -m memory_calendar` both work; the façade re-exports the package namespace and exposes `configure_data_root`.
- **Navigation order** — `Calendar | Organize | All Media | Map | Settings | Help | About` (Organize now sits next to Calendar).
- **All Media** — uses the shared gallery model/view with the search and filter bar; the flat query excludes event-only paths that are not in any calendar, so All Media cannot show phantom files.
- **Apply Priority and Resort** — visible only in Duplicates mode.
- **Import progress** — `ScanProgressDialog` is now a translucent, non-modal, centred `QWidget` overlay with a determinate counter/progress and Cancel (was a modal dialog).
- **Crop semantics** — the crop dialog renders the rotated original with the existing crop ignored (`ignore_crop=True`), so re-cropping is always against the original framing; a full-frame crop calls `clear_crop=True`, which clears only crop and preserves rotation and adjustments.
- **Edit model** — rotation, crop and colour adjustments are database state; the cache key includes the adjustment signature and `ignore_crop`; any edit bumps `edit_rev`.
- **Duplicate staleness** — a non-destructive rotate no longer marks files as duplicate-stale, because the bytes are unchanged.
- **Gallery Esc** — Esc leaves the Gallery through a widget-scoped key handler instead of relying on a menu shortcut shared with the viewer.
- **Gallery double click** — emitted explicitly from the view, and the tile delegate no longer decodes during `paint()`, so the second click of a double click is not swallowed by a synchronous decode.
- **Window** — `MainWindow` clamps its minimum size to `availableGeometry`; `app.py` calls `showMaximized()`; F11 toggles true fullscreen; the onboarding overlay follows parent resizes.
- **Text** — comments, docstrings and user-visible strings are English; the UI no longer depends on emoji fonts for its main controls. A recursive sweep reports zero Cyrillic-range characters in comments/docstrings and no emoji/icon glyphs in the package's UI strings.

**Performance:**

- **One shared render pool** — `get_render_pool()` now serves the calendar, gallery and duplicate galleries instead of each widget creating its own pool.
- **CalendarView data signature** — the scene is not rebuilt when the incoming data signature is unchanged (returning from the gallery keeps the loaded previews).
- **Async gallery paint** — the tile delegate only draws cached pixmaps and queues a decode; a cold tile shows a placeholder instead of blocking the GUI thread.
- **Map loading** — asynchronous and cached by `store.revision`; the query (`gps_points`) selects only GPS rows and does not sort the library.
- **GPS backfill** — starts only when the Map page is opened, and writes in transactions of 200 rows.
- **Nearest city** — resolved once per unique rounded coordinate, not once per photo.
- **Scan completion** — SQLite is flushed synchronously before any view refresh, so All Media and gallery pages do not read a stale database.

**Data & safety:**

- **Schema v3** — `DB_SCHEMA_VERSION = 3`; `MediaStore.ensure_schema` adds `files.adjustments TEXT` with an additive `ALTER TABLE` when the column is missing. Existing databases upgrade in place; ratings, rotations, crops and GPS are preserved.
- **Adjustments are non-destructive** — stored as JSON in the database; the original file is never rewritten.
- **Edit cache keys** — `sha1(path | mtime_ns | size | edit_rev | size_px | mode | rotate | crop | adjustment signature | ignore_crop)`, so edited pixels cannot be served from a stale cache.
- **Edit invalidation repaints** — after a rotate, crop or adjustment the gallery model/view and the calendar cache are refreshed.
- **Unchanged migration path** — `calendar_data.json` remains import/export only; the first v2/v3 start keeps `calendar_data.json.pre-v2.bak` when a v1 JSON exists.

**Fixed:**

- **All Media stale/dead after import** — the scan now commits to SQLite before the gallery and All Media views are rebuilt.
- **Double click lost to synchronous decode** — the delegate never decodes in `paint()`; the double click is emitted explicitly by the view.
- **Re-crop against an already-cropped image** — the crop dialog renders with the existing crop ignored, so the crop box always refers to the rotated original.
- **Placeholder days** — days/months can now show a card for dates without photos instead of silently skipping them.
- **Assign Event friction** — the last used event is preselected and persisted.
- **Map navigation dead ends** — Back works, cluster click zooms until split then opens the photos, double click opens the viewer playlist, and viewer Esc restores the map viewport.

**Packaging:**

- `tools/build_exe.py` produces `dist/MemoryCalendar/MemoryCalendar.exe` (one folder) or `dist/MemoryCalendar.exe` (`--onefile`); it passes `--windowed`, selects the platform icon and adds the icon files as data.
- `tools/build_zipapp.py` produces `dist/MemoryCalendar.pyz` — one file, but **not an executable**; it needs an installed Python 3.9+ with PySide6/Pillow/OpenCV.
- A Windows one-folder executable was built and smoke-launched with an isolated profile at `dist/MemoryCalendar.exe`.

**Architecture:**

- `ARCHITECTURE.md` defines the 17-layer table, acyclic dependency direction, runtime data flow (scan → SQLite → query → render → views), storage invariants, threading rules (GUI thread never decodes/queries for paint), the extension guide, the build/run commands and the temporary `bridge.py` migration path.

**Tests:**

- `py tests/smoke_test.py` — 42 PASS / 0 FAIL (one documented XFAIL).
- `py tests/v2_functional.py` — 60 PASS / 0 FAIL.
- `py tests/v3_functional.py` — 116 PASS / 0 FAIL: package layout, schema v3 upgrade, All Media membership + calendar dropdown, scan flush ordering, Esc, double-click, crop-vs-original, adjustments/presets/batch, async map + thumbnails + viewport restore, placeholders, import overlay, Help replay, last event, slideshow bar, nav/icons, clean strings, zipapp build.
- `py tests/v4_functional.py` — 122 PASS / 0 FAIL: full-width gallery headers, date-range preservation, delete/undo/redo and scroll anchor, rating keys/rebind, event actions, album component toggles and video exclusion, rendered drag copies, animated map preview, v2.0 title/tour, calendar pixmap cache, viewer fit and duplicate import idempotency.
- `py tests/v5_functional.py` — 90 PASS / 0 FAIL: All Media button signal, calendar/Esc navigation, live rating repaint/reset, Ctrl+E assignment, duplicate path identity and sanitize, album UI→HTML/PDF flags, tint/temperature order, styled date popups, map zoom/hit/collage count, tutorial navigation.