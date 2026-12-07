# 📸 Memory Calendar

A privacy-focused desktop photo and video organizer for Windows, Linux and macOS. Arranges local media libraries into calendar views by capture date — Days, Months, Years, Events, and Duplicates.

Built with **PySide6** (Qt 6), **Pillow** and **OpenCV**. The implementation is a modular Python package (`memory_calendar/`) behind a thin `Memory_Calendar.py` launcher, and can be packaged into a standalone executable — **no installer, no cloud, no telemetry**. Your photos stay 100% on your local disk.

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![PySide6](https://img.shields.io/badge/PySide6-6.0%2B-41cd52.svg)](https://pypi.org/project/PySide6/)
[![License: BSL 1.1](https://img.shields.io/badge/License-BSL%201.1-lightgrey.svg)](LICENSE)

> [**⬇️ Download latest release**](https://github.com/TinoMakesDev/memory-calendar/releases)

> Status: **Memory Calendar v2.0 (Windows) / v2.0 BETA (macOS, Linux)**
> See [Platform Support](#platform-support) and [Status](#status) for details.

---

## Why Memory Calendar?

- **Privacy First:** No cloud sync, no accounts, no tracking. A local desktop app that respects your data.
- **Smart Organization:** Automatically sorts your photos into a calendar based on EXIF data, file creation time, or folder names.
- **Duplicate Cleaner:** Finds identical photos and videos using SHA-256 (videos) and smart sampling (large photos) to help you free up disk space safely.
- **Format Support:** Handles JPG, PNG, HEIC/HEIF, WEBP, TIFF, and popular video formats (MP4, MOV, AVI).
- **Built-in Safety:** Deleted files go to an app-managed trash first. Edits — rotation, crop and colour adjustments — are stored in the library database, never written into your files. Undo/redo with configurable history depth, a transactional SQLite library, and automatic `VACUUM INTO` backups.

---

## What's new in v2.0

Full engineering details are in **[CHANGELOG_v3.0.md](CHANGELOG_v3.0.md)** (internal development log). Highlights:

- **SQLite library** — `library.db` (WAL) is the live store. The old `calendar_data.json` is imported once on first start and kept only as an import/export and downgrade file.
- **All Media + filters** — a paged gallery over the whole library with filename search, date range, kind, rating, error filters and a calendar dropdown.
- **Ratings and non-destructive edits** — 1–5 stars, rotation, crop and a nine-field colour profile (temperature, tint, brightness, contrast, saturation, highlights, shadows, whites, sharpness) stored in the database. Originals are never rewritten.
- **Offline map with animated previews** — public-domain world outline, clustered markers, city table, deep zoom (512x default, adjustable 128–4096x), and an animated 1–12 photo collage that pages through large clusters.
- **Album export** — self-contained HTML (four themes) or PDF, with independent “crop and rotation” and “colour adjustments” switches, both on by default.
- **Fullscreen slideshow** — photos only, 2/3/5/10 s or a custom interval, with fade controls and next-photo preview.
- **Disk thumbnail cache** — rendered previews are cached on disk within a bounded store, so returning to a calendar does not re-decode everything.
- **Per-tab memory** — Calendar returns to the same view, gallery, open photo and scroll position after visiting Organize, Settings, Help, All Media or Map.
- **Assign event / Reset crop** — quick context-menu actions for the clicked selection.
- **Modular package and builds** — 17 core modules plus `features/`, `ui/`; `tools/build_exe.py` (one folder or `--onefile`) and `tools/build_zipapp.py`.

---

## Project layout

~~~
Memory_Calendar.py — launcher and compatibility façade
memory_calendar/ — implementation (17 core modules)
  core.py          paths, constants, hotkeys, schema text, English strings
  storage.py       MediaStore: SQLite schema, queries, edits, GPS, backups
  render.py        single decode pipeline, shared LRU cache, disk thumb cache
  gallery_model.py filters, paged model, tile delegate, gallery view
  gallery_ui.py    gallery host, duplicates, compatibility shim
  showcase.py      slideshow transport, album export
  geo.py           EXIF GPS, world outline, map widget, city table
  i18n.py          translator, message boxes, theme colours
  media.py         trash, hashing, dates, disk cache, scan threads
  calendar.py      calendar scene and cards
  viewer.py        fullscreen viewer, transport
  onboarding.py    guided tour
  map.py           Map page loading and actions
  dialogs.py       crop and album dialogs
  settings_ui.py   Settings, Help, Organize, import overlay
  guards.py        re-entrancy decorators
  main_window.py   MainWindow controller (~6k lines)
  features/        adjustments.py, photo_edit.py, map_overlay.py
  ui/icons.py      painted vector icons
  bridge.py        live-global synchronisation (transitional)
  app.py           QApplication, fonts, entry point
tools/             build_exe.py, build_zipapp.py
~~~

`ARCHITECTURE.md` documents the layers, dependency direction, data flow,
invariants, threading rules, extension guide and the bridge migration path.

---

## Features

### Calendar by capture date

Five modes over one library: **Days**, **Months**, **Years**, **Events** and **Duplicates**. Capture dates come from a configurable priority chain — folder name, EXIF, file modification time, file creation time — and can be re-sorted from Settings. Month and year headings are plain labels without decorative underlines.

![Years view](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/years.png)

![Months view](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/month.png)

### All Media, search and filters

A paged gallery over the whole library: filename search with a 250 ms debounce, photo/video/errors filters, minimum rating, six sort orders, a From/To date range and a calendar dropdown. 200 rows per page; grouping headers span the full width; selection is a tinted plate with a 3 px ring and a check badge.

![All Media view](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/all_media.png)

### Gallery and fullscreen viewer

Square tiles, Ctrl+wheel zoom 100–400 px, Esc returns to the calendar, and the viewer fits every frame to the window. Ratings use `1`–`5` (`0` clears) and update in place.

![Gallery and viewer](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/crop.png)

### Adjust photo

Nine non-destructive sliders — temperature, tint, brightness, contrast, saturation, highlights, shadows, whites, sharpness — with named presets, batch apply, live preview and a reset to the original. All values live in `library.db`.

![Adjust photo](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/adjust.png)

### Duplicate finder and safe delete

Full SHA-256 for videos, three-point sampling for photos over 6 MB, full hash below. Paths compare by a normalised identity, so importing the same folder twice does not invent duplicate groups. Removing duplicates goes to the app trash; one remaining copy is protected.

![Duplicates view](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/duplicates.png)

### Offline map

A bundled Natural Earth 110m outline with clustered markers, a searchable city table, city labels and a lat/lon graticule at depth. Zoom defaults to 512x and is adjustable from 128x to 4096x. Clicking a marker opens an animated collage (1–12 photos, configurable) that pages through large clusters; “View in viewer” opens the full-screen viewer. No network, no tiles.

![Map view](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/map.png)

### Organize

Calendars and events in one place: create, rename, clear, delete, export and import. Events are global virtual albums — no files are copied.

![Organize view](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/manage.png)

### Settings and Help

Settings covers date priorities, cache and trash, undo depth, safe media add, themes, hotkeys, language, slideshow interval, default crop ratio, placeholders, drag-and-drop render options and map options. Help contains the documentation and the guided tour.

![Settings](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/settings.png)

![Help](https://raw.githubusercontent.com/TinoMakesDev/memory-calendar/main/version%202/screenshots/help.png)

### Safe file operations

Every delete goes to app-managed trash first; retention is prefix-scoped (`mc_<timestamp>_<name>`), so foreign files in a user-chosen trash folder are never touched. SQLite backups use `VACUUM INTO` and keep 20 snapshots.

---

## Platform Support

| OS | Status | Notes |
|---|---|---|
| **Windows 10/11** | ✅ **Stable** | Primary target. Exhaustively tested by the maintainer. |
| **macOS 12+** | ⚠️ **BETA** | Code compiles and is ported, but **not tested on real hardware**. |
| **Linux** (Ubuntu 22.04+) | ⚠️ **BETA** | Code compiles and is ported, but **not tested on real hardware**. |

**Important Note for macOS/Linux Users:**
While the application architecture is fully cross-platform (Qt 6, Pillow, OpenCV), the maintainer does not have access to macOS or Linux environments to perform end-to-end testing. The code includes platform-specific guards (e.g., hiding unsupported file creation dates on Linux, using `dbus` for file manager integration, mapping `Ctrl` to `Cmd` and `Del` to `Backspace`), but edge cases may remain. The packaged executable is built and tested on Windows only.
Please treat macOS and Linux builds as BETA. If you encounter issues, please submit a bug report with your OS version and `logs/app.log`.

---

## Safety model (read this before trusting it with a library)

- **Edits never touch your files.** Rotation, crop and colour adjustments are
  stored as numbers in `library.db` and applied when an image is rendered.
  The original JPEG/PNG/HEIC bytes are never rewritten, so an edit is always
  reversible (the viewer can reset edits per file).
- **Nothing is deleted from disk immediately.** Delete → trash folder
  (default `DATA_DIR/trash/`, configurable in Settings), auto-cleaned
  after a configurable retention period (7–365 days, default 7).
  Ctrl+Z restores. **Auto-cleanup is prefix-scoped:** only files
  matching the `mc_<timestamp>_<filename>.<ext>` pattern (created by
  Memory Calendar itself) are ever removed by retention. Any other
  file in the trash folder is user-owned and left alone.
- **Undo snapshot** is taken before every destructive operation (delete,
  paste, dedup, event assignment). Configurable depth (1–200, default 30).
- **The library is a transactional SQLite database** (`library.db`, WAL).
  Snapshots are written with `VACUUM INTO` into `calendar_backups/`
  automatically when the file count drops sharply, and once right after
  the v1 import.
- **The render cache key includes the edit state** (rotation, crop,
  adjustment signature, `edit_rev`), so an edited file can never show stale
  pixels.
- **Cut + paste done outside the app** (via Explorer / Finder) cannot be
  undone inside the app — see `KNOWN_LIMITATIONS.txt` A1.
- **Do not point it at a folder you don't have a separate backup of.**
  The app is a gallery, not a backup tool.

See **[KNOWN_LIMITATIONS.txt](KNOWN_LIMITATIONS.txt)** for the full honest list of behaviours that
look like bugs but are by design.

---

## Requirements

- **Python ≥ 3.9**
- **PySide6 ≥ 6.0**
- **Pillow ≥ 9.1** (≥ 9.2 strongly recommended — older versions can drop
  EXIF sub-IFD on rotate; 9.1 added `Image.Resampling` which thumbnails
  depend on)
- **opencv-python ≥ 4.5**
- **sqlite3** — bundled with Python's standard library; no extra install.
- *(optional)* **pillow-heif** — enables HEIC/HEIF preview and thumbnail
  support. Without it, HEIC files are visible in the gallery but some
  operations are limited (the app refuses rather than corrupts).
- *(optional)* **pyinstaller** — only needed to build the standalone
  executable (`tools/build_exe.py`).

Tested on Windows 10 x64 (Python 3.11, PySide6 6.5). macOS and Linux
are **BETA** (see Platform Support table above).

---

## Install

~~~bash
py -m pip install PySide6 Pillow opencv-python
# optional, for HEIC support:
py -m pip install pillow-heif
~~~

## Run

~~~bash
py Memory_Calendar.py
# or run the package directly:
py -m memory_calendar
~~~

### Build a standalone executable (optional)

~~~bash
py -m pip install pyinstaller
py tools/build_exe.py            # one folder (starts faster)
py tools/build_exe.py --onefile  # single executable
~~~

`tools/build_exe.py` selects the platform icon (`.ico` / `.icns` / `.png`),
passes `--windowed`, and adds the icon files as data so the app finds them
both from source and in a frozen build.

### Build a portable zipapp (optional)

~~~bash
py tools/build_zipapp.py   # -> dist/MemoryCalendar.pyz
py dist/MemoryCalendar.pyz
~~~

A zipapp is one file but **not an executable**: it needs an installed
Python 3.9+ with the dependencies above.

---

## Where your data lives

| OS | Path |
|---|---|
| Windows | `%LOCALAPPDATA%\MemoryCalendar\` |
| macOS | `~/Library/Application Support/MemoryCalendar/` |
| Linux | `$XDG_DATA_HOME/MemoryCalendar/` (default `~/.local/share/...`) |

Inside:

~~~
config.json — settings
library.db — the live library (SQLite, WAL; includes the
 files.adjustments column)
calendar_data.json — v1 import/export only; NOT written
 by the current app
calendar_data.json.pre-v2.bak — copy made on the first
 start when a v1 JSON exists, kept for downgrading
calendar_backups/ — SQLite snapshots (library_<ts>.db,
 keep = 20)
trash/ — deleted files, auto-cleaned after 7–365 days
 (configurable in Settings; only prefix-matched
 files are removed by retention)
thumb_cache/ — generated thumbnails (bounded disk cache)
logs/app.log — rotating log (2 MB × 4)
~~~

Back up that directory to snapshot your calendar. That now includes
`library.db`, which is the source of truth. Because SQLite runs in WAL
mode, it is safest to back up with the app closed, or simply keep the
`calendar_backups/library_*.db` snapshots the app writes for you
(restorable from Settings → Restore from backup). Your **photos**
themselves are never moved or modified by an edit.

---

## Upgrading from v1.x / v2.x

If a v1 `calendar_data.json` is present and `library.db` does not exist yet,
the first start:

1. Copies the JSON next to it as `calendar_data.json.pre-v2.bak`.
2. Imports it into `library.db`: calendars, dates, paths, events,
   duplicates, the sort priority and the current calendar.
3. Accepts the import only when the resulting row counts match the source.
   On a mismatch the app starts with an empty library and shows an error
   instead of a silently truncated one.
4. Writes a `library_*.db` snapshot right after the import.

Upgrading an existing `library.db` requires no action: schema changes are
additive, and existing ratings, rotations, crops and GPS values are preserved.

The original `calendar_data.json` is left untouched and is never written
by the current app. That means **going back to a v1 build still works**: the
old build reads the retained `calendar_data.json` (or the `.pre-v2.bak` copy)
and runs as before. A v1 build started after v2 will not see files, ratings
or edits created later — see `KNOWN_LIMITATIONS.txt` L7.

---

## Documentation

- **`ARCHITECTURE.md`** — layers, dependency direction, data flow,
  invariants, threading rules, extension guide.
- **[KNOWN_LIMITATIONS.txt](KNOWN_LIMITATIONS.txt)** — behaviours that
  look like bugs but are intentional, cosmetic, or accepted trade-offs.
  Many entries with rationale. Read this before filing an issue.
- **[CHANGELOG_v3.0.md](CHANGELOG_v3.0.md)** — internal development log.
- **`tests/`** — headless suites that isolate the user profile to a temp
  folder: smoke plus v2–v5 functional runs.

**Project policy:** patches are accepted only when they prevent data
loss, file corruption, or an application crash.

---

## Status

| | |
|---|---|
| Code state | v2.0 (Windows stable, macOS/Linux BETA) |
| Tested OS | Windows (Stable), macOS/Linux (BETA) |
| Data-loss bugs open | **0** |
| Data-loss-adjacent bugs open | **0** |
| UX-critical bugs open | **0** |
| Cosmetic / hardening | 0 critical; minor issues tracked internally |

---

## Contributing

1. **Before you file a bug**, grep `KNOWN_LIMITATIONS.txt` for your scenario. Most likely it's already
 tracked.
2. Bug reports should include:
 - OS + Python + PySide6 + Pillow versions
 - repro steps
 - `logs/app.log` excerpt
 - whether files were lost / corrupted / the app crashed
3. Pull requests: **one fix, one topic**. Cosmetic changes are welcome
 only if they don't touch working code paths. Data-safety changes
 require a repro of the underlying defect first.
4. If you're proposing a **new** limitation rather than a bug, add it to
 `KNOWN_LIMITATIONS.txt`. Never patch behaviour silently.

---

## License

This project is licensed under the **Business Source License 1.1 (BSL 1.1)**.

**What this means in plain English:**

- ✅ **Source code is fully available.** You can read, fork, modify,
 and redistribute it.
- ✅ **Free for personal use** and for **organizations with 10 or fewer
 employees** (including affiliates and contractors) — no payment
 required, no registration.
- 💼 **Commercial license required** for organizations with **more than
 10 employees**.
- ⏳ **No automatic open-source conversion** is scheduled. This is a
 **source-available** project, not an OSI-approved open-source project.

### Commercial license tiers

Priced **per company**, not per seat. Annual subscription. One
subscription covers **all current and future applications** published
by TinoMakesDev.

| Tier | Company size |
|---|---|
| **Free** | 10 or fewer employees |
| **Starter** | 11–30 employees |
| **Team** | 31–50 employees |
| **Business** | 51–100 employees |
| **Enterprise** | More than 100 employees (custom quote) |

**Current pricing and purchase:** see the subscription page on
[lava.top](https://app.lava.top/tinomakesdev?tabId=subscriptions).

### Full license text

See [`LICENSE`](LICENSE) for the complete BSL 1.1 text with parameters.

---

## Support

The app includes three optional support buttons in the navigation bar
(Telegram, Lava.top, Donate). These are **optional** — the app is fully functional without them.

- ☕ [Buy me a coffee](https://app.lava.top/products/c3372120-4da5-4016-9cf8-37872efcfd7d)
- 🐈 [Feed my cat](https://app.lava.top/products/ae4d67de-490a-4c41-a52e-971f431a0ead)
- 🚀 [Support the author](https://app.lava.top/products/a9db29ed-7abf-46cb-a69d-0239b6b16aa5)
- ✈️ [Telegram](https://t.me/+lgzAbsvkPi9lYjIy)
- 🌋 [Lava.top](https://app.lava.top/tinomakesdev?tabId=subscriptions)

---

## Acknowledgements

- Qt for Python (PySide6) — the GUI framework
- Pillow — image I/O and EXIF handling
- OpenCV — video frame extraction
- pillow-heif — HEIC support (optional)
- Natural Earth — the public-domain 110m world outline bundled in the map
