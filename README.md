# 📸 Memory Calendar

A privacy-focused desktop photo and video organizer for Windows, Linux and macOS. Arranges local media libraries into calendar views by capture date — Days, Months, Years, Events, and Duplicates.

Built with **PySide6** (Qt 6), **Pillow** and **OpenCV**. The implementation is a modular Python package (`memory_calendar/`) behind a thin `Memory_Calendar.py` launcher, and can be packaged into a standalone executable — **no installer, no cloud, no telemetry**. Your photos stay 100% on your local disk.

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/downloads/)
[![PySide6](https://img.shields.io/badge/PySide6-6.0%2B-41cd52.svg)](https://pypi.org/project/PySide6/)
[![License: BSL 1.1](https://img.shields.io/badge/License-BSL%201.1-lightgrey.svg)](LICENSE)

> [**⬇️ Download latest release**](https://github.com/TinoMakesDev/memory-calendar/releases)

> Status: **Memory Calendar v2.0 (Windows) / v2.0 BETA (macOS, Linux)**
> The internal development log of this build is `CHANGELOG_v3.0.md`.
> See [Platform Support](#platform-support) and [Status](#status) for details.

---

## Why Memory Calendar?

- **Privacy First:** No cloud sync, no accounts, no tracking. A local desktop app that respects your data.
- **Smart Organization:** Automatically sorts your photos into a calendar based on EXIF data, file creation time, or folder names.
- **Duplicate Cleaner:** Finds identical photos and videos using SHA-256 (videos) and smart sampling (large photos) to help you free up disk space safely.
- **Format Support:** Handles JPG, PNG, HEIC/HEIF, WEBP, TIFF, and popular video formats (MP4, MOV, AVI).
- **Built-in Safety:** Deleted files go to an app-managed trash first. Edits — rotation, crop and colour adjustments — are stored in the library database, never written into your files. Undo/redo with configurable history depth, a transactional SQLite library, and automatic `VACUUM INTO` backups.

---

## What's new in v3.0

Full details in **[CHANGELOG_v3.0.md](CHANGELOG_v3.0.md)**. Highlights:

- **Modular package** — the former monolith is split into 17 core modules plus `features/`, `ui/` and a transitional bridge. `Memory_Calendar.py` remains the launcher and façade. See **[ARCHITECTURE.md](ARCHITECTURE.md)**.
- **Adjust photo** — temperature, tint, brightness, contrast, saturation, highlights, shadows, whites and sharpness with named presets, batch apply, live preview and non-destructive storage in the database (schema v3).
- **Vector icons** — 27 painted icons replace font/emoji glyphs across the nav bar, gallery, viewer, map and slideshow.
- **Responsive window** — minimum size is clamped to the screen, the app starts maximized, F11 is true fullscreen, and the tour overlay follows resizes.
- **Import overlay** — a translucent, non-modal progress card with a determinate count and Cancel; a completed scan now flushes SQLite before refreshing views.
- **Navigation** — `Calendar | Organize | All Media | Map | Settings | Help | About`; All Media keeps the shared gallery with its search/filter bar and a calendar dropdown.
- **Map** — 64x zoom, trackpad panning, async thumbnails, cluster member lists, double-click playlists and exact viewport restore on Esc.
- **Crop** — always re-crops against the rotated original; a full-frame crop clears only the crop.
- **Packaging** — `tools/build_exe.py` (one folder or `--onefile`) and `tools/build_zipapp.py`.

---

## Project layout

~~~
Memory_Calendar.py — launcher and compatibility façade
memory_calendar/ — implementation (17 core modules)
  core.py          paths, constants, hotkeys, schema text, English strings
  storage.py       MediaStore: SQLite schema v3, queries, edits, GPS, backups
  render.py        single decode pipeline, shared LRU cache and render pool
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
  features/        adjustments.py, photo_edit.py
  ui/icons.py      painted vector icons
  bridge.py        live-global synchronisation (transitional)
  app.py           QApplication, fonts, entry point
tools/             build_exe.py, build_zipapp.py
~~~

`ARCHITECTURE.md` documents the layers, dependency direction, data flow,
invariants, threading rules, extension guide and the bridge migration path.

---

## Features

- 📅 **Five calendar modes** — Days, Months, Years, Events, Duplicates
- 🗂 **All Media** — paged view of the whole library (200 rows per page) with SQL-backed search, filters and a calendar dropdown
- 🖼 **Gallery + fullscreen viewer** — square ACDSee-style tiles, Ctrl+wheel zoom (100–400 px), rotate, crop, safe delete; Esc returns to the calendar
- ✏️ **Non-destructive edits** — rotation, crop and colour adjustments are stored per file in the database; originals are never rewritten
- 🎨 **Adjust photo** — temperature, tint, brightness, contrast, saturation, highlights, shadows, whites, sharpness; named presets; batch apply; live preview
- ⭐ **Ratings** — 1–5 per file (0 clears), usable as a filter and in albums
- 🔍 **Duplicate detection** — full SHA-256 for videos, 3-point sampling for large photos
- 🎞 **Slideshow** — photos only, 2/3/5/10 s or a custom interval, painted transport bar, next-photo preview; Space (in the viewer) or Ctrl+L (anywhere)
- 🗺 **Offline map** — public-domain world outline, city labels and graticule at deep zoom, clustered markers with animated 1–12 photo previews (configurable), 256x zoom and trackpad panning; no network, no tiles
- 📚 **Album export** — self-contained HTML (four themes) or PDF; separate crop/rotation and colour-adjustment switches, both on by default; videos skipped by default
- ⬇️ **Drag & drop** — import from Explorer/Finder, cut / copy / paste inside the app, and optional rendered crop/adjustment copies when dragging photos out
- ↩️ **Undo / redo** — trash-backed recovery, configurable history depth
- 🌍 **Localization** — loadable JSON language files; template export
- ⌨️ **Customizable hotkeys** — rebind most actions (with conflict detection and platform profiles)
- 🎨 **Themes** — Light and Dark Gray
- 🧭 **Responsive startup** — minimum size clamped to the screen, starts maximized, F11 fullscreen
- 🧩 **Vector icons** — painted icons instead of emoji-font glyphs, consistent on every platform
- 🗄 **Safe file operations** — every delete goes to app-managed trash first; SQLite backups via `VACUUM INTO`; configurable trash folder and retention (7–365 days)
- 🛡 **Safe media add** — folder scans block destructive operations until merge finishes; large scans show a non-modal translucent progress overlay with Cancel
- 📦 **Runs from source or a build** — source package launcher, PyInstaller executable, or zipapp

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
  file in the trash folder is user-owned and left alone. This makes
  it safe to point trash at a folder with existing data if needed,
  though a dedicated empty folder is still recommended.
- **Undo snapshot** is taken before every destructive operation (delete,
  paste, dedup, event assignment). Configurable depth (1–200, default 30).
- **The library is a transactional SQLite database** (`library.db`, WAL,
  schema v3). Snapshots are written with `VACUUM INTO` into
  `calendar_backups/` automatically when the file count drops sharply, and
  once right after the v1 import. The old whole-document JSON rewrite is gone.
- **The render cache key includes the edit state** (rotation, crop,
  adjustment signature, `edit_rev`), so an edited file can never show stale
  pixels.
- **Cut + paste done outside the app** (via Explorer / Finder) cannot be
  undone inside the app — see `KNOWN_LIMITATIONS.txt` A1.
- **Do not point it at a folder you don't have a separate backup of.**
  The app is a gallery, not a backup tool.

See `KNOWN_LIMITATIONS.txt` for the full honest list of behaviours that
look like bugs but are by design — including the v2/v3 trade-offs around the
SQLite library, non-destructive edits, the offline map and album export.

---

## Requirements

- **Python ≥ 3.9**
- **PySide6 ≥ 6.0**
- **Pillow ≥ 9.1** (≥ 9.2 strongly recommended — older versions can drop
  EXIF sub-IFD on rotate; 9.1 added `Image.Resampling` which thumbnails
  depend on)
- **opencv-python ≥ 4.5**
- **sqlite3** — bundled with Python's standard library; no extra install.
  This is the library backend.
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

`--windowed` (a.k.a. `--noconsole`) is fine — the app handles
`sys.stderr is None` explicitly (Qt / OpenCV warnings from video
decoding are suppressed through a refcounted fd guard).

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
library.db — the live library (SQLite, WAL, schema v3;
 includes the files.adjustments column)
calendar_data.json — v1 import/export only; NOT written
 by v2+
calendar_data.json.pre-v2.bak — copy made on the first
 v2/v3 start when a v1 JSON exists,
 kept for downgrading
calendar_backups/ — SQLite snapshots (library_<ts>.db,
 keep = 20)
trash/ — deleted files, auto-cleaned after 7–365 days
 (configurable in Settings; folder can be
 changed). Only prefix-matched files
 (^mc_<ts>_) are removed by retention —
 foreign files in this folder are left alone
thumb_cache/ — generated thumbnails
logs/app.log — rotating log (2 MB × 4)
~~~

Back up that directory to snapshot your calendar. That now includes
`library.db`, which is the source of truth. Because SQLite runs in WAL
mode, it is safest to back up with the app closed, or simply keep the
`calendar_backups/library_*.db` snapshots the app writes for you
(restorable from Settings → Restore from backup). Your **photos**
themselves are never moved or modified by an edit: rotation, crop and
adjustments live in the database (see the Safety model above).

---

## Upgrading from v1.x / v2.x

If a v1 `calendar_data.json` is present and `library.db` does not exist yet,
the first v2/v3 start:

1. Copies the JSON next to it as `calendar_data.json.pre-v2.bak`.
2. Imports it into `library.db`: calendars, dates, paths, events,
   duplicates, the sort priority and the current calendar.
3. Accepts the import only when the resulting row counts match the source.
   On a mismatch the app starts with an empty library and shows an error
   instead of a silently truncated one.
4. Writes a `library_*.db` snapshot right after the import.

Upgrading **v2.x → v3.x requires no action**: schema v3 adds one nullable
`files.adjustments` column with an additive `ALTER TABLE` on first start.
Existing ratings, rotations, crops and GPS values are preserved.

The original `calendar_data.json` is left untouched and is never written
by v2+. That means **going back to a v1 build still works**: the old build
reads the retained `calendar_data.json` (or the `.pre-v2.bak` copy) and
runs as before. The flip side is documented: a v1 build started after v2
will not see files, ratings or edits created later — see
`KNOWN_LIMITATIONS.txt` L7.

---

## Documentation

- **[ARCHITECTURE.md](ARCHITECTURE.md)** — layers, dependency direction,
  data flow, invariants, threading rules, extension guide.
- **[KNOWN_LIMITATIONS.txt](KNOWN_LIMITATIONS.txt)** — behaviours that
  look like bugs but are intentional, cosmetic, or accepted trade-offs.
  Many entries with rationale. Read this before filing an issue.
- **tests/** — headless suites that isolate the user profile to a temp
  folder: `smoke_test.py` (42 checks), `v2_functional.py` (60),
  `v3_functional.py` (116), `v4_functional.py` (122),
  `v5_functional.py` (90). See `tests/README.md`.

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

## Screenshots

### Calendar views
| Days | Years |
|---|---|
| ![Days view](screenshots/days.png) | ![Years view](screenshots/years.png) |

### Gallery & Viewer
| Gallery | Viewer |
|---|---|
| ![Gallery view](screenshots/gallery.png) | ![Viewer](screenshots/viewer.png) |

### Duplicates & Settings
| Duplicates | Settings & Hotkeys |
|---|---|
| ![Duplicates view](screenshots/duplicates.png) | ![Settings & Hotkeys](screenshots/settings_and_hotkeys.png) |

### Manage
![Manage view](screenshots/manage.png)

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
 `KNOWN_LIMITATIONS.txt`. Never patch behaviour silently — every change to
 safety-relevant code must have a rationale in `KNOWN_LIMITATIONS.txt`.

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

BSL 1.1 is deliberately chosen over a pure open-source license: it keeps
the code readable, forkable, and modifiable for the community, while
ensuring that larger commercial users contribute back. Small teams and
individuals get the tool for free; larger organizations buy a license.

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
Prices may change for new subscribers over time; existing subscriptions
keep the price they were purchased at for the duration of that
subscription year.

### How to verify a commercial license

A valid commercial license is established by **both** of the following:

1. An **active annual subscription** purchased through lava.top, and
2. A **payment receipt / invoice** issued by lava.top.

The lava.top invoice is the primary financial document for accounting
and tax purposes. Each subscription year also unlocks a **license code
document** in the subscribers-only section of the lava.top page — a
supplementary confirmation document for internal reporting and audits.

### Supporting the project

The application includes optional donation buttons (Buy Me a Coffee,
Feed My Cat, Support the Author). These are entirely optional — the
application is fully functional without them. Donations do **not** grant
a commercial license; they are a voluntary thank-you.

### Full license text

See [`LICENSE`](LICENSE) for the complete BSL 1.1 text with parameters.

---

## Support

The app includes three optional support buttons in the navigation bar
(Telegram, Lava.top, Donate), and the donation links below are always
available. These are **optional** — the app is fully functional without them.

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
