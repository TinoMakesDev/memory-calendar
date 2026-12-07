"""MainWindow controller and all actions.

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
from .guards import *  # noqa: F401,F403
from .ui.icons import icon as ui_icon


class MainWindow(QMainWindow):
    # Emitted from background workers; Qt queues them onto the GUI thread.
    gps_backfill_progress = Signal(int, int)
    gps_backfill_finished = Signal(int)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(self._window_title())
        # Small laptops and 4K screens both get a usable window: the minimum
        # follows the available work area instead of assuming 1000x620.
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else QRect(0, 0, 1366, 768)
        self.setMinimumSize(min(1000, max(720, area.width() - 80)),
                            min(620, max(480, area.height() - 120)))
        self.resize(min(1300, area.width() - 60),
                    min(860, area.height() - 100))
        self.setAcceptDrops(True)
        self._is_fullscreen = False

        # [V2] A first run starts with one real, empty calendar instead of
        # a "Default" bucket, so the calendar view always has something to
        # select and the empty state can explain what to do next. v1.x
        # used "Default"; existing libraries keep whatever they have.
        self.calendars = {DEFAULT_CALENDAR_NAME: {}}
        self.current_cal_name = DEFAULT_CALENDAR_NAME
        self.duplicates = {DEFAULT_CALENDAR_NAME: set()}
        self.categories = {}
        self.last_dups = None
        self.last_dups_groups = []

        self.priority = list(DEFAULT_PRIORITY)
        self.json_path = str(DATA_DIR / "calendar_data.json")
        # [V2-STORAGE] SQLite is the live store. calendar_data.json above
        # stays as the import/export format and as the v1 downgrade path;
        # v2 never rewrites it.
        self.store = MediaStore()

        self.history = []
        self.undo_actions = []
        self.redo_stack = []
        self.redo_actions = []  # 
        self.undo_limit = 30
        self.config = {
            "cache_dir": str(DEFAULT_CACHE_DIR),
            "auto_clean_enabled": True,
            "auto_clean_days": 7,
            "dups_per_row": 2,
            "theme": "light",
            "undo_limit": 30,
            "safe_delete_enabled": True,    # 
            "safe_delete_threshold": 50,    # 
            "trash_dir": str(TRASH_DIR),    # 
            "trash_retention_days": 7,      # 
            # [PATCH-1.1-08a]
            "safe_media_add_enabled": True,     # 
            "safe_media_add_threshold": 50,     # 
            # [PATCH-1.1-FIX2-06a]
            # [PATCH-1.1-FIX4-01]
            "bg_thumb_gen": True,
            "dnd_apply_crop": False,
            "dnd_apply_adjustments": False,
            "map_collage_count": 4,
            "map_max_zoom": 512,
            "show_empty_placeholders": True,
            "ask_relink_on_startup": True,
        }
        self.clipboard_files = []
        self.clipboard_action = None
        self.current_gallery_context = None
        self.scan_thread = None
        self.dup_thread = None
        self._scanned_files = {}
        self._scan_cal_name = None
        self._scan_cancelled = False
        self._dup_cal_name = None
        self._closing_threads = []
        self._dups_stale = False  # tracks rotate-in-viewer
        self._busy = False  # reentrancy guard
        self._actions = {}  # QAction registry for hotkey rebind
        self._scan_in_progress = False   # block destructive ops
        self._scan_dialog = None         # ScanProgressDialog ref
        self._last_view_index = 0  # last successfully applied view
        self._gallery_needs_rebuild = False  # rebuild only after delete in viewer
        self._cut_watch_timer = QTimer(self)  # detect external cut+paste
        self._cut_watch_timer.setInterval(1500)
        self._cut_watch_timer.timeout.connect(self._watch_cut_files)
        self._cut_missing_streak = {}  # {filepath: N consecutive missing}
        self._cut_confirmation_ticks = 3  # 3 x 1.5s = 4.5s before purge
        self.was_in_dups = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self._do_save_json)
        # [PATCH-1.1-FIX16-C8] debounce save_config to avoid
        # freezing on network drives when spinbox ticks rapidly.
        self._save_config_timer = QTimer(self)
        self._save_config_timer.setSingleShot(True)
        self._save_config_timer.setInterval(500)
        self._save_config_timer.timeout.connect(self.save_config)
        self._last_saved_count = -1  # cached count for save backup check
        # split counters so calendar and category losses trigger
        # backup independently (regression: merging both into one
        # total diluted the calendar-only threshold).
        # [PATCH-1.1-FIX8-01]
        self._last_saved_cal_count = -1
        self._last_saved_cat_count = -1
        self._bg_total = 0
        self._bg_done = 0
        self._bg_owns_progress = False  # [PATCH-1.1-FIX9]
        self._bg_gen = 0  # [PATCH-1.1-FIX9b]

        self.load_config()
        self.config["undo_limit"] = self.undo_limit
        try:
            configure_thumb_cache(self.config.get("cache_dir"))
        except Exception as e:
            logger.warning(f"thumbnail cache setup failed: {e}")
        # apply the configured trash folder. On failure (folder
        # removed/renamed), silently fall back to the default; TRASH_DIR
        # stays as-is and the user sees a status message.
        _td = self.config.get("trash_dir")
        # [PATCH-1.1-FIX15-P2-8] sanitize None/empty/non-str - old
        # `if _td:` skipped them, leaving None/"" in config that
        # Settings then displayed and save_config persisted.
        _td_ok = (isinstance(_td, str)
                  and _td.strip() not in ("", ".")
                  and Path(_td).is_absolute())
        if not _td_ok:
            logger.warning(
                f"configured trash_dir invalid type/value: {_td!r}, "
                f"using default {TRASH_DIR}")
            self.config["trash_dir"] = str(TRASH_DIR)
        elif not set_trash_dir(_td):
            logger.warning(
                f"configured trash_dir invalid: {_td!r}, "
                f"falling back to {TRASH_DIR}")
            self.config["trash_dir"] = str(TRASH_DIR)
        # (C2): sanitize theme. Corrupted config
        # with "theme": [] or {} crashes apply_theme --
        # "name not in THEMES" on unhashable raises TypeError
        # at startup (apply_theme is called from __init__).
        _theme = self.config.get("theme", "light")
        if not isinstance(_theme, str) or _theme not in THEMES:
            self.config["theme"] = "light"
        apply_theme(self.config["theme"])

        self.setup_ui()
        self.apply_styles()
        self.setup_shortcuts()
        self._build_menubar()
        # [PATCH-1.1-FIX7-03]
        self.load_last_session()
        # Defensive: previous session may have crashed with _busy=True
        self._busy = False
        self._scan_in_progress = False
        # [PATCH-1.1-FIX2-07]
        QTimer.singleShot(2000, self.check_auto_clean)
        if self.config.get("ask_relink_on_startup", True):
            QTimer.singleShot(3000, self._check_startup_missing)
        # Offer the tour once the window is fully painted, and never while a
        # relink prompt could be on screen.
        QTimer.singleShot(1200, self.maybe_show_welcome)
        self._update_undo_buttons()
        # beta marker on non-Windows platforms
        if BETA_PLATFORM:
            logger.warning(
                "BETA platform: only Windows is tested by the maintainer "
                f"(detected {platform.system()})"
            )
            QTimer.singleShot(500, lambda: self.statusBar().showMessage(
                t("beta_status_msg"), 10000
            ))

    # ---- config
    def load_config(self):
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    logger.warning(
                        f"load_config: top-level JSON is "
                        f"{type(data).__name__}, resetting")
                    data = {}
                # (P1): "cache": null (or non-dict) previously
                # raised in self.config.update(None) -- outer except
                # swallowed it, all settings reset to defaults, and
                # next save_config overwrote the file. Retention 365
                # reverted to 7 (old trash could purge) + all user
                # prefs lost. Validate type first.
                _cache_cfg = data.get("cache", {})
                if not isinstance(_cache_cfg, dict):
                    logger.warning(
                        f"load_config: cache is "
                        f"{type(_cache_cfg).__name__}, resetting")
                    try:
                        _corrupt_path = CONFIG_FILE.with_suffix(".json.corrupt")
                        import shutil as _sh
                        _sh.copy2(str(CONFIG_FILE), str(_corrupt_path))
                        logger.warning(f"corrupt config saved: {_corrupt_path}")
                    except Exception:
                        pass
                    _cache_cfg = {}
                self.config.update(_cache_cfg)
                # (P0): cache_dir MUST be a non-empty absolute dir.
                # Empty string -> Path(".") -> _AutoCleanWorker would
                # glob("*.jpg") in CWD and unlink user photos. Same for
                # clear_cache / get_cache_path. Reject "." too (would
                # also hit CWD through Path("")).
                _cd = self.config.get("cache_dir")
                try:
                    _cd_ok = (
                        isinstance(_cd, str)
                        and _cd.strip() not in ("", ".")
                        and Path(_cd).is_absolute()
                    )
                    # (P0): also reject root; resolve()
                    if _cd_ok:
                        _cp = Path(_cd.strip())
                        try:
                            _cp = _cp.resolve()
                        except Exception:
                            pass
                        if _cp.parent == _cp:
                            _cd_ok = False
                        elif _cp.exists() and not _cp.is_dir():
                            _cd_ok = False
                except Exception:
                    _cd_ok = False
                if not _cd_ok:
                    logger.warning(
                        f"load_config: invalid cache_dir {_cd!r}, "
                        f"falling back to default")
                    self.config["cache_dir"] = str(DEFAULT_CACHE_DIR)
                # isolate undo_limit parse. Previously a bad value
                # (e.g. "abc") raised ValueError, jumped to outer except,
                # and SKIPPED the entire sanitize block below ->
                # dups_per_row="abc" stayed, then crashed in
                # open_duplicates_gallery with ValueError.
                try:
                    _ul = int(data.get("undo_limit",
                                       _cache_cfg.get("undo_limit", 30)))
                except (TypeError, ValueError):
                    _ul = 30
                self.undo_limit = max(1, min(200, _ul))  # clamp
                # (NB-32): sanitize numeric and bool config fields.
                # - numeric: corrupted values (e.g. dups_per_row="abc")
                #   would crash open_duplicates_gallery with ValueError.
                # - bool: JSON 0 / "0" / "false" was treated as ENABLED
                #   because `is not False` only catches Python False
                #   (0 is not False in Python). Only explicit false-y
                #   values disable; anything else -> True (safe default).
                def _clampi(key, default, lo, hi):
                    try:
                        _v = int(self.config.get(key, default))
                    except (TypeError, ValueError):
                        _v = default
                    self.config[key] = max(lo, min(hi, _v))
                _clampi("auto_clean_days", 7, 1, 365)
                _clampi("dups_per_row", 2, 1, 4)
                _clampi("safe_delete_threshold", 50, 1, 10000)
                _clampi("safe_media_add_threshold", 50, 10, 10000)
                _clampi("trash_retention_days", 7, 7, 365)
                # (C1+C3): sanitize hotkeys and
                # hotkey_profile. Corrupted config with
                # "hotkeys": null / [] / non-dict values would
                # crash at startup in _resolved_hotkey or in
                # QKeySequence(). Same class as //
                # cache_dir/trash_dir sanitize.
                _hk = self.config.get("hotkeys")
                if not isinstance(_hk, dict):
                    self.config["hotkeys"] = {}
                else:
                    # [PATCH-1.1-FIX15-P2-10] drop reserved shortcuts.
                    # _on_hk_changed blocks them at assignment time,
                    # but a hand-edited / legacy config.json could
                    # still have undo=Ctrl+O and cause ambiguity.
                    _filtered_hk = {}
                    for _k, _v in _hk.items():
                        if not isinstance(_k, str) or not isinstance(_v, str):
                            continue
                        if _v in RESERVED_SHORTCUTS:
                            logger.warning(
                                f"load_config: dropping reserved "
                                f"shortcut {_v!r} for {_k!r}")
                            continue
                        _filtered_hk[_k] = _v
                    self.config["hotkeys"] = _filtered_hk
                _hp = self.config.get("hotkey_profile", "auto")
                if _hp not in ("auto", "windows", "darwin", "linux"):
                    self.config["hotkey_profile"] = "auto"
                for _bk in ("safe_delete_enabled",
                            "safe_media_add_enabled",
                            "auto_clean_enabled",
                            "bg_thumb_gen",
                            "ask_relink_on_startup"):
                    _bv = self.config.get(_bk, True)
                    # NB-78: case-insensitive string check. "False" /
                    # "FALSE" / "No" / "Off" now correctly disable;
                    # previously only exact "false"/"False" matched.
                    if _bv is False:
                        self.config[_bk] = False
                    elif isinstance(_bv, str):
                        self.config[_bk] = _bv.strip().lower() not in (
                            "false", "0", "no", "off")
                    elif _bv == 0:
                        self.config[_bk] = False
                    else:
                        self.config[_bk] = True
            except Exception as e:
                logger.warning(f"load_config failed: {e}")

    def save_config(self):
        try:
            self.config["undo_limit"] = self.undo_limit
            _atomic_write_json(CONFIG_FILE,
                               {"cache": self.config, "undo_limit": self.undo_limit})
        except Exception:
            logger.exception("save_config failed")

    def check_auto_clean(self):
        # (NB-33): cache and trash cleanups are independent.
        # Before: auto_clean_enabled=False disabled BOTH - turning off
        # cache auto-clean silently stopped trash retention too,
        # contradicting D10 ("independent from cache retention").
        # Now: cache_days=0 tells worker to skip cache; trash_days is
        # always positive (7..365). Trash cleanup runs regardless.
        try:
            trash_days = int(self.config.get("trash_retention_days", 7))
        except (TypeError, ValueError):
            trash_days = 7
        trash_days = max(7, min(365, trash_days))
        if self.config.get("auto_clean_enabled", True):
            try:
                days = int(self.config.get("auto_clean_days", 7))
            except (TypeError, ValueError):
                days = 7
            days = max(1, min(365, days))
        else:
            days = 0  # signal _AutoCleanWorker: skip cache
        worker = _AutoCleanWorker(self.config["cache_dir"], days, trash_days)
        QThreadPool.globalInstance().start(worker)

    # ---- UI
    def setup_ui(self):
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_widget.setAcceptDrops(False)
        layout = QVBoxLayout(main_widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        nav_bar = QWidget()
        nav_bar.setObjectName("nav_bar")
        self.nav_bar = nav_bar
        nav_layout = QHBoxLayout(nav_bar)
        nav_layout.setContentsMargins(20, 12, 20, 12)
        nav_layout.setSpacing(6)
        self.brand = QLabel(t("brand"))
        self.btn_nav_cal = QPushButton(t("nav_calendar"))
        self.btn_nav_all = QPushButton(t("nav_all_media"))
        self.btn_nav_map = QPushButton(t("nav_map"))
        self.btn_nav_mgr = QPushButton(t("nav_organize"))
        self.btn_nav_set = QPushButton(t("nav_settings"))
        self.btn_nav_help = QPushButton(t("nav_help"))
        for b in (self.btn_nav_cal, self.btn_nav_all, self.btn_nav_map,
                  self.btn_nav_mgr, self.btn_nav_set, self.btn_nav_help):
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumWidth(104)
        self.btn_nav_cal.setChecked(True)
        self.btn_nav_cal.clicked.connect(lambda: self.switch_tab(0))
        self.btn_nav_all.clicked.connect(self.open_all_media)
        self.btn_nav_map.clicked.connect(self.open_map)
        self.btn_nav_mgr.clicked.connect(lambda: self.switch_tab(1))
        self.btn_nav_set.clicked.connect(lambda: self.switch_tab(2))
        self.btn_nav_help.clicked.connect(lambda: self.switch_tab(3))
        nav_layout.addWidget(self.brand)
        # Support and community links. Three labelled buttons replace the
        # five emoji chips of v1.x: an emoji alone gave no hint of what a
        # click would do, and five chips crowded the navigation.
        self.social_container = QWidget()
        social_layout = QHBoxLayout(self.social_container)
        social_layout.setContentsMargins(0, 0, 0, 0)
        social_layout.setSpacing(6)

        def _grad_btn(label, tooltip, url, c1, c2, tc="#ffffff"):
            b = QPushButton(label)
            b.setToolTip(tooltip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"""
                QPushButton {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                                stop:0 {c1}, stop:1 {c2});
                    color: {tc};
                    border: none;
                    border-radius: 8px;
                    padding: 4px 12px;
                    font-size: 11px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                                stop:0 {c2}, stop:1 {c1});
                }}
            """)
            b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
            return b

        _redir = ("https://tinomakesdev.github.io/redirect.html?dest={dest}"
                  "&source=memory_calendar&utm_medium=app"
                  "&utm_campaign={camp}&utm_content=button")
        btn_tg = _grad_btn(
            t("support_telegram"), t("support_telegram_tip"),
            _redir.format(dest="telegram", camp="telegram"),
            "#0088cc", "#00aced")
        btn_lava = _grad_btn(
            t("support_lava"), t("support_lava_tip"),
            _redir.format(dest="subscribe", camp="subscribe"),
            "#ff5e3a", "#ff2a68")
        btn_donate = _grad_btn(
            t("support_donate"), t("support_donate_tip"),
            _redir.format(dest="donate", camp="donate"),
            "#7c3aed", "#db2677")
        social_layout.addWidget(btn_tg)
        social_layout.addWidget(btn_lava)
        social_layout.addWidget(btn_donate)

        nav_layout.addWidget(self.social_container)
        nav_layout.addSpacing(10)
        # About lives in the nav bar because the Windows menubar sits inside
        # the window frame and is easy to miss. The Help menu keeps its own
        # entry as well.
        self.btn_nav_about = QPushButton(t("nav_about"))
        self.btn_nav_about.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_nav_about.setMinimumWidth(90)
        self.btn_nav_about.clicked.connect(self._show_about_dialog)
        nav_layout.addWidget(self.btn_nav_cal)
        nav_layout.addWidget(self.btn_nav_mgr)
        nav_layout.addWidget(self.btn_nav_all)
        nav_layout.addWidget(self.btn_nav_map)
        nav_layout.addWidget(self.btn_nav_set)
        nav_layout.addWidget(self.btn_nav_help)
        nav_layout.addWidget(self.btn_nav_about)
        nav_layout.addStretch()
        layout.addWidget(nav_bar)

        self.cal_toolbar_widget = QWidget()
        self.cal_toolbar_widget.setObjectName("cal_toolbar")
        cal_tb = QHBoxLayout(self.cal_toolbar_widget)
        cal_tb.setContentsMargins(20, 10, 20, 10)
        cal_tb.setSpacing(10)

        # [PATCH-1.1-10]
        self.btn_import = QPushButton(t("toolbar_add_folder"))
        self.btn_import.setObjectName("primary")
        self.btn_import.clicked.connect(self.import_folder)
        self.btn_import.setToolTip(
            "Scans all subfolders (unlimited depth).\n\n"
            "Supported formats:\n"
            "Photos: JPG, JPEG, PNG, HEIC, HEIF, WEBP, BMP, TIFF\n"
            "Videos: MP4, MOV, AVI, MKV, WEBM"
        )

        self.combo_view_mode = QComboBox()
        self.combo_view_mode.addItems([
            t("toolbar_view_days"), t("toolbar_view_months"),
            t("toolbar_view_years"), t("toolbar_view_events"),
            t("toolbar_view_duplicates"),
        ])
        # NB-49: default view = Years (index 2) on first run;
        # else restore config["last_view_mode"] if set to 0..3
        # (4 = Duplicates is never persisted - requires explicit scan).
        _initial_vm = self.config.get("last_view_mode", 2)
        if not isinstance(_initial_vm, int) or not (0 <= _initial_vm <= 3):
            _initial_vm = 2
        self.combo_view_mode.blockSignals(True)
        self.combo_view_mode.setCurrentIndex(_initial_vm)
        self.combo_view_mode.blockSignals(False)
        self._last_view_index = _initial_vm
        self.combo_view_mode.currentIndexChanged.connect(self.change_view_mode)

        # [PATCH-1.1-FIX2-08b]
        self.btn_force_resort = QPushButton(t("btn_force_resort"))
        self.btn_force_resort.setToolTip(t("btn_force_resort_tip"))
        self.btn_force_resort.clicked.connect(self.force_resort)
        self.btn_force_resort.hide()
        
        self.btn_rescan_dups = QPushButton(t("toolbar_rescan"))
        self.btn_rescan_dups.setToolTip(t("toolbar_rescan_tip"))
        self.btn_rescan_dups.clicked.connect(self.force_rescan_dups)
        self.btn_rescan_dups.hide()

        self.btn_cancel_scan = QPushButton(t("toolbar_cancel"))
        self.btn_cancel_scan.clicked.connect(self.cancel_scan)
        self.btn_cancel_scan.hide()

        self.btn_paste = QPushButton(t("toolbar_paste"))
        self.btn_paste.clicked.connect(self.paste_files)
        self.btn_paste.setEnabled(False)

        cal_tb.addWidget(self.btn_import)
        # [PATCH-1.1-FIX2-08c]
        cal_tb.addWidget(self.combo_view_mode)
        cal_tb.addWidget(self.btn_rescan_dups)
        cal_tb.addWidget(self.btn_cancel_scan)
        cal_tb.addStretch()
        # Paste lives in the gallery (Ctrl+V / context menu). A disabled
        # "Paste" chip on the calendar toolbar only raised questions.
        self.btn_paste.hide()
        layout.addWidget(self.cal_toolbar_widget)

        self.stack = QStackedWidget()

        self.calendar_view = CalendarView()
        self.calendar_view.item_selected.connect(self.open_gallery)

        self.manager_view = CalendarManagerWidget(self)

        self.settings_view = SettingsWidget(self.priority, self.config)
        self.settings_view.priorities_changed.connect(self.update_priority)
        self.settings_view.cache_settings_changed.connect(self.on_cache_settings_changed)
        self.settings_view.language_load_requested.connect(self.load_language_dialog)
        self.settings_view.language_export_requested.connect(self.export_language_dialog)
        self.settings_view.language_reset_requested.connect(self.reset_language)
        self.settings_view.calendar_export_requested.connect(self.export_calendar)
        # [PATCH-1.1-06c]
        self.settings_view.calendar_import_requested.connect(self.load_external_calendar)
        # [PATCH-1.1-FIX2-05c]
        self.settings_view.events_export_requested.connect(self.export_events_json)
        self.settings_view.events_import_requested.connect(self.import_events_json)
        self.settings_view.data_find_missing_requested.connect(self.find_missing_files)
        self.settings_view.data_restore_backup_requested.connect(self.restore_from_backup)
        self.settings_view.tutorial_requested.connect(self.start_tutorial)
        self.settings_view.resort_requested.connect(self.force_resort)
        # hotkey editor signals
        self.settings_view.hotkey_changed.connect(self.on_hotkey_changed)
        self.settings_view.hotkey_profile_changed.connect(
            self.on_hotkey_profile_changed)
        self.settings_view.hotkey_reset_requested.connect(
            self.on_hotkey_reset_requested)

        self.help_view = HelpWidget()
        self.help_view.replay_tutorial.connect(self.start_tutorial)

        self.gallery_view = GalleryWidget()
        self.gallery_view.set_store(self.store)
        self.gallery_view.set_events(list(self.categories.keys()))
        self.gallery_view.rating_requested.connect(self.apply_rating)
        self.gallery_view.album_requested.connect(self.export_album)
        self.gallery_view.edit_requested.connect(self.open_photo_editor)
        self.gallery_view.reset_crop_requested.connect(self.reset_crop_paths)
        self.gallery_view.go_back.connect(self.show_calendar_from_gallery)
        self.gallery_view.open_image.connect(self.open_full_image)
        self.gallery_view.assign_category.connect(self.assign_category_dialog)
        self.gallery_view.remove_from_event.connect(self.remove_from_event)
        self.gallery_view.delete_duplicates.connect(self.on_gallery_delete_dups)
        self.gallery_view.undo_requested.connect(self.undo)
        self.gallery_view.redo_requested.connect(self.redo)
        self.gallery_view.btn_delete.clicked.connect(self.delete_selected_files)
        self.gallery_view.btn_copy.clicked.connect(self.copy_selected_files)
        self.gallery_view.btn_cut.clicked.connect(self.cut_selected_files)
        # [PATCH-1.1-07f]
        self.gallery_view.export_media_requested.connect(self.export_event_media)
        self.gallery_view.files_moved_externally.connect(
            self._on_files_moved_externally)  # 

        self.image_viewer = ImageViewer()
        self.image_viewer.set_store(self.store)
        # Slideshow runs on the same list the viewer was handed, so
        # "play what I am looking at" needs no extra filter rules.
        self.slideshow = SlideshowController(self)
        self.slideshow.showRequested.connect(self.image_viewer.show_file)
        self.slideshow.preloadRequested.connect(self._on_slideshow_preload)
        self.slideshow.started.connect(lambda: self._set_slideshow_ui(True))
        self.slideshow.stopped.connect(lambda: self._set_slideshow_ui(False))
        self.slideshow.progressChanged.connect(self._on_slideshow_progress)
        self.slideshow.stateChanged.connect(
            self.image_viewer.slideshow_controls.set_state)
        self.image_viewer.btn_play.clicked.connect(self.toggle_slideshow)
        _sc = self.image_viewer.slideshow_controls
        _sc.playPauseClicked.connect(self.slideshow.toggle)
        _sc.nextClicked.connect(self.slideshow.next)
        _sc.previousClicked.connect(self.slideshow.previous)
        _sc.exitClicked.connect(self.stop_slideshow)
        _sc.intervalChanged.connect(self._on_slideshow_interval)
        self.image_viewer.go_back.connect(self._on_viewer_back)  # viewer back handler 
        self.image_viewer.file_deleted.connect(self.on_file_deleted_viewer)
        self.image_viewer.file_rotated.connect(self.on_file_rotated_viewer)
        self.image_viewer.assign_event.connect(lambda fp: self.assign_category_dialog([fp]))
        self.image_viewer.remove_from_event.connect(lambda fp: self.remove_from_event([fp]))
        self.image_viewer.copy_to_clipboard.connect(self._on_viewer_copy)
        self.image_viewer.undo_requested.connect(self.undo)
        self.image_viewer.redo_requested.connect(self.redo)
        self.image_viewer.ratingRequested.connect(
            lambda value: self.apply_rating(value, self._rating_targets()))

        self.stack.addWidget(self.calendar_view)   # 0
        self.stack.addWidget(self.manager_view)    # 1
        self.stack.addWidget(self.settings_view)   # 2
        self.stack.addWidget(self.help_view)       # 3
        self.stack.addWidget(self.gallery_view)    # 4
        self.stack.addWidget(self.image_viewer)    # 5
        self.map_view = MapPage(self.store, self)  # 6
        self.map_view.photo_activated.connect(self.open_photo_from_map)
        self.map_view.photos_activated.connect(self.open_photos_from_map)
        self.map_view.back_requested.connect(lambda: self.switch_tab(0))
        self.gps_backfill_progress.connect(
            lambda done, total: self.statusBar().showMessage(
                t("map_gps_scan", done=done, total=total), 2000))
        self.gps_backfill_finished.connect(self._on_gps_backfill_done)
        self._viewer_origin = None
        self._map_viewport = None
        self.stack.addWidget(self.map_view)        # 6
        layout.addWidget(self.stack)

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%v / %m")
        self.progress_bar.setFixedWidth(300)
        self.progress_bar.setMinimumHeight(18)
        self.progress_bar.setMaximumHeight(20)
        self.progress_bar.hide()
        self.statusBar().addPermanentWidget(self.progress_bar)
        self.statusBar().showMessage(t("status_ready"))
        if not HEIF_SUPPORT:
            self.statusBar().showMessage(t("heic_unavailable"), 10000)

        tr.language_changed.connect(self.retranslate_ui)
        self._apply_icons()

    def _apply_icons(self):
        """Give every primary control a vector icon (no emoji fonts)."""
        color = COLOR_MUTED
        pairs = (
            (getattr(self, "btn_nav_cal", None), "calendar"),
            (getattr(self, "btn_nav_mgr", None), "organize"),
            (getattr(self, "btn_nav_all", None), "gallery"),
            (getattr(self, "btn_nav_map", None), "map"),
            (getattr(self, "btn_nav_set", None), "settings"),
            (getattr(self, "btn_nav_help", None), "help"),
            (getattr(self, "btn_nav_about", None), "info"),
            (getattr(self, "btn_import", None), "add_folder"),
            (getattr(self, "btn_force_resort", None), "refresh"),
            (getattr(self, "btn_paste", None), "paste"),
        )
        for button, name in pairs:
            if button is None:
                continue
            try:
                button.setIcon(ui_icon(name, color, 18))
                button.setIconSize(QSize(18, 18))
            except Exception:
                pass

    def retranslate_ui(self):
        self.setWindowTitle(self._window_title())
        self.brand.setText(t("brand"))
        self.btn_nav_cal.setText(t("nav_calendar"))
        self.btn_nav_mgr.setText(t("nav_organize"))
        self.btn_nav_set.setText(t("nav_settings"))
        self.btn_nav_help.setText(t("nav_help"))
        if hasattr(self, "btn_nav_about"):
            self.btn_nav_about.setText(t("nav_about"))
        self.btn_import.setText(t("toolbar_add_folder"))
        self.btn_rescan_dups.setText(t("toolbar_rescan"))
        self.btn_rescan_dups.setToolTip(t("toolbar_rescan_tip"))
        self.btn_cancel_scan.setText(t("toolbar_cancel"))
        self.btn_paste.setText(t("toolbar_paste"))
        try:
            self.btn_force_resort.setText(t("btn_force_resort"))
            self.btn_force_resort.setToolTip(t("btn_force_resort_tip"))
            self.btn_import.setToolTip(
                "Scans all subfolders (unlimited depth).\n\n"
                "Supported formats:\n"
                "Photos: JPG, JPEG, PNG, HEIC, HEIF, WEBP, BMP, TIFF\n"
                "Videos: MP4, MOV, AVI, MKV, WEBM"
            )
        except Exception:
            pass
        idx = self.combo_view_mode.currentIndex()
        self.combo_view_mode.blockSignals(True)
        self.combo_view_mode.clear()
        self.combo_view_mode.addItems([
            t("toolbar_view_days"), t("toolbar_view_months"),
            t("toolbar_view_years"), t("toolbar_view_events"),
            t("toolbar_view_duplicates"),
        ])
        self.combo_view_mode.setCurrentIndex(idx)
        self.combo_view_mode.blockSignals(False)
        self._rebuild_translatable_widgets()
        self.help_view.update_theme()
        # retranslate image/gallery 
        self.gallery_view.retranslate()
        self.image_viewer.retranslate()
        # retranslate respects tab 
        cur = self.stack.currentIndex()
        if cur == 0:
            if idx != 4:
                self.change_view_mode(idx)
            elif self.last_dups is not None:
                # user was in Duplicates - keep them there. Previously
                # fell back to Days regardless. If last_dups is a dict we
                # can rebuild dups gallery; if None (never scanned) it
                # still shows Days safely.
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(4)
                self.combo_view_mode.blockSignals(False)
                self.change_view_mode(4)
            else:
                # no dup cache - cannot stay in Duplicates; fall back
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(False)
                self.change_view_mode(0)
        elif cur == 4:
            self.gallery_view.update_theme()
            if self.gallery_view.is_dups_mode and self.last_dups_groups:
                cols = int(self.config.get("dups_per_row", 2))
                self.gallery_view.dup_gallery.set_groups(
                    self.last_dups_groups, self.config["cache_dir"], cols)
            elif (self.current_gallery_context
                  and self.current_gallery_context != "ALL_DUPLICATES"):
                # rebuild gallery title
                mode = ["days", "months", "years", "events", "duplicates"][
                    self.combo_view_mode.currentIndex()]
                if mode != "duplicates":
                    self.open_gallery(self.current_gallery_context, mode)
        self._build_menubar()  # re-localize menubar

    # [PATCH-1.1-FIX15-H4] language-rebuild progress dialog helpers.
    # SettingsWidget + CalendarManagerWidget construction is
    # synchronous in the UI thread (~200-500ms); without a visual
    # indicator the window appears frozen after "load language".
    def _start_lang_progress(self):
        try:
            dlg = QProgressDialog(
                t("status_applying_language"), "", 0, 3, self)
            dlg.setWindowTitle(t("app_title"))
            dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
            dlg.setCancelButton(None)
            dlg.setMinimumDuration(0)
            dlg.setValue(0)
            dlg.setWindowFlags(
                dlg.windowFlags()
                & ~Qt.WindowType.WindowCloseButtonHint
                & ~Qt.WindowType.WindowContextHelpButtonHint)
            dlg.setFixedSize(480, 140)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            QApplication.processEvents(
                QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            return dlg
        except Exception:
            logger.exception("_start_lang_progress failed")
            return None

    def _update_lang_progress(self, dlg, value, msg=None):
        if dlg is None:
            return
        try:
            if msg:
                dlg.setLabelText(msg)
            dlg.setValue(value)
            QApplication.processEvents(
                QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        except Exception:
            pass

    def _end_lang_progress(self, dlg):
        if dlg is None:
            return
        try:
            dlg.setValue(dlg.maximum())
            QApplication.processEvents(
                QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        except Exception:
            pass
        try:
            dlg.close()
            dlg.deleteLater()
        except Exception:
            pass

    def _rebuild_translatable_widgets(self):
        """Recreate Settings and Manager widgets so all labels re-localize."""
        saved_idx = self.stack.currentIndex()
        # [PATCH-1.1-FIX15-B6] also capture widget - if the NB-27 insert
        # fallback shifts indices, setCurrentIndex would restore the
        # WRONG widget. Preferred path below: setCurrentWidget.
        saved_widget = self.stack.currentWidget()

        # [PATCH-1.1-FIX15-H4] show centered modal progress during
        # the two synchronous widget reconstructions below.
        _h4_dlg = self._start_lang_progress()
        self._update_lang_progress(
            _h4_dlg, 1, t("status_rebuilding_settings"))

        idx = self.stack.indexOf(self.settings_view)
        if idx >= 0:
            self.stack.removeWidget(self.settings_view)
        # NB-80: no-arg disconnect() tore down ALL signal connections
        # on the widget before deletion. deleteLater() already handles
        # C++-side cleanup; blockSignals avoids queued emissions during
        # the deferred destruction without clobbering internal wiring
        # the widget may have set up in its constructor.
        try:
            self.settings_view.blockSignals(True)
        except RuntimeError:
            pass
        self.settings_view.deleteLater()
        # [PATCH-1.1-FIX16-C6] close lang dialog on construction
        # failure (else modal stays up forever).
        try:
            _new_settings_widget = SettingsWidget(self.priority, self.config)
        except Exception:
            self._end_lang_progress(_h4_dlg)
            raise
        self.settings_view = _new_settings_widget
        # [PATCH-1.1-FIX15-H4] Settings construction is the heaviest
        # single step - signal progress before wiring signals.
        self._update_lang_progress(
            _h4_dlg, 2, t("status_rebuilding_manager"))
        self.settings_view.priorities_changed.connect(self.update_priority)
        self.settings_view.cache_settings_changed.connect(self.on_cache_settings_changed)
        self.settings_view.language_load_requested.connect(self.load_language_dialog)
        self.settings_view.language_export_requested.connect(self.export_language_dialog)
        self.settings_view.language_reset_requested.connect(self.reset_language)
        self.settings_view.calendar_export_requested.connect(self.export_calendar)
        self.settings_view.calendar_import_requested.connect(self.load_external_calendar)
        self.settings_view.events_export_requested.connect(self.export_events_json)
        self.settings_view.events_import_requested.connect(self.import_events_json)
        self.settings_view.data_find_missing_requested.connect(self.find_missing_files)
        self.settings_view.data_restore_backup_requested.connect(self.restore_from_backup)
        self.settings_view.tutorial_requested.connect(self.start_tutorial)
        self.settings_view.resort_requested.connect(self.force_resort)
        # hotkey editor signals (must re-connect on every rebuild)
        self.settings_view.hotkey_changed.connect(self.on_hotkey_changed)
        self.settings_view.hotkey_profile_changed.connect(
            self.on_hotkey_profile_changed)
        self.settings_view.hotkey_reset_requested.connect(
            self.on_hotkey_reset_requested)
        if idx >= 0:
            self.stack.insertWidget(idx, self.settings_view)
        else:
            # NB-06: rare - settings_view was already detached
            # (double-fired language_changed or deleteLater race).
            # NB-27: insert BEFORE help_view, not at stack.count().
            # Restores canonical order calendar(0)/manager(1)/
            # settings(2)/help(3)/gallery(4)/viewer(5) -- without
            # this, subsequent switch_tab / retranslate_ui /
            # change_view_mode (hardcoded indices) render wrong widget.
            _anchor = self.stack.indexOf(self.help_view)
            if _anchor < 0:
                _anchor = self.stack.count()
                logger.warning(
                    f"_rebuild: help_view missing too; "
                    f"inserting settings_view at end (idx={_anchor})")
            self.stack.insertWidget(_anchor, self.settings_view)
            logger.warning(
                f"_rebuild: settings_view detached, "
                f"re-inserted before help_view (idx={_anchor})")

        idx = self.stack.indexOf(self.manager_view)
        if idx >= 0:
            self.stack.removeWidget(self.manager_view)
        # NB-80: see settings_view above.
        try:
            self.manager_view.blockSignals(True)
        except RuntimeError:
            pass
        self.manager_view.deleteLater()
        # [PATCH-1.1-FIX16-C6] close lang dialog on construction
        # failure (else modal stays up forever).
        try:
            _new_manager_widget = CalendarManagerWidget(self)
        except Exception:
            self._end_lang_progress(_h4_dlg)
            raise
        self.manager_view = _new_manager_widget
        # [PATCH-1.1-FIX15-H4] final heavy step done - signal + will
        # close after update_combo below.
        self._update_lang_progress(
            _h4_dlg, 3, t("status_finalizing"))
        if idx >= 0:
            self.stack.insertWidget(idx, self.manager_view)
        else:
            # NB-06 + NB-27: insert BEFORE settings_view (which was
            # already handled by NB-27a above, so it is guaranteed
            # to be present and correctly positioned before help_view).
            # Falls back to end only if even settings_view is missing.
            _anchor = self.stack.indexOf(self.settings_view)
            if _anchor < 0:
                _anchor = self.stack.count()
                logger.warning(
                    f"_rebuild: settings_view missing too; "
                    f"inserting manager_view at end (idx={_anchor})")
            self.stack.insertWidget(_anchor, self.manager_view)
            logger.warning(
                f"_rebuild: manager_view detached, "
                f"re-inserted before settings_view (idx={_anchor})")
        self.manager_view.update_combo(self.calendars, self.current_cal_name)

        # [PATCH-1.1-FIX15-H4] end language progress dialog
        self._end_lang_progress(_h4_dlg)
        _h4_dlg = None

        # [PATCH-1.1-FIX15-B6] prefer saved_widget; fall back to index
        # when saved_widget was the settings/manager widget (which
        # got replaced and is no longer in the stack).
        try:
            if saved_widget is not None and self.stack.indexOf(saved_widget) >= 0:
                self.stack.setCurrentWidget(saved_widget)
            else:
                self.stack.setCurrentIndex(saved_idx)
        except Exception:
            self.stack.setCurrentIndex(saved_idx)

    def apply_styles(self):
        # NB-73: derive CSS font-family from FONT_FAMILY (platform
        # system font). Previously 'Segoe UI' was hardcoded first in
        # QSS, which overrides FONT_FAMILY on macOS/Linux - two
        # different fonts in one window.
        if FONT_FAMILY:
            if FONT_FAMILY.startswith(".") or " " in FONT_FAMILY:
                _css_font = f"'{FONT_FAMILY}'"
            else:
                _css_font = FONT_FAMILY
        else:
            _css_font = "'Segoe UI', 'Roboto', 'Helvetica Neue'"
        self.setStyleSheet(f"""
            QMainWindow {{ background-color: {COLOR_BG}; }}
            QStackedWidget {{ background-color: {COLOR_BG}; }}
            QScrollArea {{ background-color: {COLOR_BG}; border: none; }}
            QScrollArea > QWidget > QWidget {{ background-color: {COLOR_BG}; }}
            QMessageBox {{ background-color: {COLOR_SURFACE}; }}
            QDialog {{ background-color: {COLOR_SURFACE}; }}
            /* font stack - derived from FONT_FAMILY */
            QWidget {{ font-family: {_css_font}, sans-serif; color: {COLOR_TEXT}; }}

            QWidget#nav_bar {{ background-color: {COLOR_SURFACE}; border-bottom: 1px solid {COLOR_BORDER}; }}
            QWidget#nav_bar QPushButton {{
                background-color: transparent; border: none; border-radius: 8px;
                padding: 8px 18px; font-size: 13px; font-weight: 500; color: {COLOR_MUTED};
            }}
            QWidget#nav_bar QPushButton:hover {{ background-color: {COLOR_HOVER}; color: {COLOR_TEXT}; }}
            QWidget#nav_bar QPushButton:checked {{ background-color: {COLOR_PRIMARY_LT}; color: {COLOR_TEXT}; font-weight: 600; }}
            QPushButton#accent {{
                border: 1px solid {COLOR_PRIMARY};
                color: {COLOR_PRIMARY};
                background-color: {COLOR_PRIMARY_LT};
                font-weight: 600;
            }}
            QPushButton#accent:hover {{
                background-color: {COLOR_PRIMARY};
                color: #ffffff;
            }}
            QPushButton#accent:pressed {{
                background-color: {COLOR_PRIMARY_DK};
                color: #ffffff;
            }}

            QWidget#cal_toolbar {{ background-color: {COLOR_BG}; border-bottom: 1px solid {COLOR_BORDER}; }}
            QFrame#settings_box {{ background-color: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; border-radius: 10px; }}
            QWidget#settings_view {{ background-color: {COLOR_BG}; }}

            QPushButton {{ background-color: {COLOR_SURFACE}; color: {COLOR_TEXT}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 8px 14px; font-size: 13px; font-weight: 500; }}
            QPushButton:hover {{ background-color: {COLOR_HOVER}; }}
            QPushButton:disabled {{ background-color: {COLOR_HOVER}; color: {COLOR_MUTED}; border: 1px solid {COLOR_BORDER}; }}

            QPushButton#primary {{ background-color: {COLOR_PRIMARY_DK}; color: #ffffff; border: 1px solid {COLOR_PRIMARY_DK}; font-weight: 600; }}
            QPushButton#primary:hover {{ background-color: {COLOR_PRIMARY}; border-color: {COLOR_PRIMARY}; color: #1a1a1a; }}

            QLineEdit, QSpinBox, QDoubleSpinBox, QAbstractSpinBox, QKeySequenceEdit,
            QKeySequenceEdit QLineEdit {{
                color: {COLOR_TEXT}; background-color: {COLOR_SURFACE};
                border: 1px solid {COLOR_BORDER}; border-radius: 4px; padding: 4px;
            }}
            QComboBox {{ color: {COLOR_TEXT}; background-color: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 5px 11px; min-height: 20px; }}
            QComboBox:hover {{ border-color: {COLOR_PRIMARY}; }}
            QComboBox::drop-down {{ border: none; width: 24px; }}
            QComboBox QAbstractItemView {{
                color: {COLOR_TEXT}; background-color: {COLOR_SURFACE};
                border: 1px solid {COLOR_PRIMARY}; border-radius: 6px;
                padding: 4px; outline: 0;
                selection-background-color: {COLOR_PRIMARY_LT};
                selection-color: {COLOR_TEXT};
            }}
            QComboBox QAbstractItemView::item {{
                min-height: 26px; padding: 4px 10px; border-radius: 4px;
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
            }}
            QComboBox QAbstractItemView::item:hover {{
                background-color: {COLOR_HOVER};
            }}
            QComboBox QAbstractItemView::item:selected {{
                background-color: {COLOR_PRIMARY_LT}; color: {COLOR_TEXT};
            }}
            QDateEdit {{
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
                border: 1px solid {COLOR_BORDER}; border-radius: 6px;
                padding: 2px 8px;
            }}
            QCalendarWidget QWidget {{
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
            }}
            QCalendarWidget QToolButton {{
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
                border: 1px solid {COLOR_BORDER}; border-radius: 4px;
                padding: 3px 7px;
            }}
            QCalendarWidget QToolButton:hover {{
                background-color: {COLOR_HOVER};
                border-color: {COLOR_PRIMARY};
            }}
            QCalendarWidget QAbstractItemView {{
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
                selection-background-color: {COLOR_PRIMARY};
                selection-color: #ffffff; outline: 0;
            }}
            QCalendarWidget QMenu {{
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
            }}
            QCalendarWidget QSpinBox {{
                background-color: {COLOR_SURFACE}; color: {COLOR_TEXT};
                border: 1px solid {COLOR_BORDER};
            }}

            QLabel {{ color: {COLOR_TEXT}; }}
            QToolTip {{
                color: #ffffff; background-color: #3b3f46;
                border: 1px solid #6b7280; padding: 5px 7px;
                border-radius: 4px;
            }}
            QCheckBox {{ color: {COLOR_TEXT}; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border-radius: 4px;
                border: 2px solid {COLOR_BORDER};
                background-color: {COLOR_SURFACE};
            }}
            QCheckBox::indicator:hover {{ border-color: {COLOR_PRIMARY}; }}
            QCheckBox::indicator:checked {{
                background-color: {COLOR_PRIMARY};
                border-color: {COLOR_PRIMARY};
            }}
            QCheckBox::indicator:disabled {{
                background-color: {COLOR_HOVER};
                border-color: {COLOR_BORDER};
            }}
            QProgressBar {{ border: 1px solid {COLOR_BORDER}; border-radius: 6px; text-align: center; background-color: {COLOR_SURFACE}; min-height: 18px; max-height: 20px; color: {COLOR_PROGRESS_TEXT}; font-size: 11px; font-weight: 600; }}
            QProgressBar::chunk {{ background-color: {COLOR_PROGRESS_CHUNK}; border-radius: 5px; }}

            QMenu {{ background-color: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; border-radius: 8px; padding: 4px; }}
            QMenu::item {{ padding: 8px 20px; border-radius: 4px; color: {COLOR_TEXT}; }}
            QMenu::item:selected {{ background-color: {COLOR_PRIMARY_LT}; color: {COLOR_TEXT}; }}
            QMenu::separator {{ height: 1px; background-color: {COLOR_BORDER}; margin: 4px 8px; }}

            QToolTip {{ background-color: {COLOR_TEXT}; color: {COLOR_TOOLTIP_TEXT}; border: none; border-radius: 4px; padding: 4px 8px; }}
            QStatusBar {{ background-color: {COLOR_SURFACE}; border-top: 1px solid {COLOR_BORDER}; color: {COLOR_MUTED}; }}

            QScrollBar:vertical {{ border: none; background-color: {COLOR_HOVER}; width: 10px; margin: 0; }}
            QScrollBar::handle:vertical {{ background-color: {COLOR_SCROLL_HANDLE}; min-height: 24px; border-radius: 5px; }}
            QScrollBar::handle:vertical:hover {{ background-color: {COLOR_SCROLL_HANDLE_HOVER}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar:horizontal {{ border: none; background-color: {COLOR_HOVER}; height: 10px; margin: 0; }}
            QScrollBar::handle:horizontal {{ background-color: {COLOR_SCROLL_HANDLE}; min-width: 24px; border-radius: 5px; }}
            QScrollBar::handle:horizontal:hover {{ background-color: {COLOR_SCROLL_HANDLE_HOVER}; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        """)
        try:
            QApplication.instance().setStyleSheet(
                "QToolTip { color: #ffffff; background-color: #3b3f46;"
                " border: 1px solid #6b7280; padding: 5px 7px;"
                " border-radius: 4px; }")
        except Exception:
            pass
        self.brand.setStyleSheet(
            f"font-size: 16px; font-weight: 700; color: {COLOR_TEXT}; margin-right: 10px;")
        self._apply_icons()

    # ---- settings / theme
    # ---- hotkey handlers (called from SettingsWidget signals)
    def on_hotkey_changed(self, action_id, seq):
        """Persist a single binding. Empty seq = explicit disable."""
        if not hasattr(self, "_actions") or not self._actions:
            # Defensive: setup_shortcuts not yet called. Not expected.
            return
        self.config.setdefault("hotkeys", {})[action_id] = seq
        self._save_config_timer.start()
        self.rebind_hotkeys()

    def on_hotkey_profile_changed(self, profile):
        """Switch platform profile. Explicit per-action overrides are
        preserved (they live in config['hotkeys'] and take priority in
        _resolved_hotkey). Only non-overridden actions pick up the new
        profile default.
        """
        if profile not in ("auto", "windows", "darwin", "linux"):
            return
        self.config["hotkey_profile"] = profile
        self._save_config_timer.start()
        self.rebind_hotkeys()
        # Refresh Settings QKeySequenceEdit values from resolved config.
        # The SettingsWidget itself does NOT rebuild (priority-sync
        # invariant -- do not touch settings_view lifecycle here).
        try:
            for aid, edt in self.settings_view._hk_edits.items():
                v = _resolved_hotkey(self.config, aid)
                edt.blockSignals(True)
                edt.setKeySequence(QKeySequence(v) if v else QKeySequence())
                edt.blockSignals(False)
        except (AttributeError, RuntimeError):
            pass

    def on_hotkey_reset_requested(self):
        """Wipe all per-action overrides; return to auto profile.
        SettingsWidget has already updated its own QKeySequenceEdit
        fields to platform defaults (see _on_hk_reset).
        """
        self.config.pop("hotkeys", None)
        self.config["hotkey_profile"] = "auto"
        self._save_config_timer.start()
        self.rebind_hotkeys()

    def on_cache_settings_changed(self, new_settings):
        old_theme = self.config.get("theme", "light")
        if "undo_limit" in new_settings:
            self.undo_limit = int(new_settings["undo_limit"])
        # validate trash_dir BEFORE config.update. If the setter
        # fails, drop the key; the old value in config is preserved.
        # (P0): validate cache_dir symmetric to load_config.
        # Without this, UI-setted root ("C:\\") bypasses the load
        # guard - next save writes root into config, and any
        # clear_cache/auto_clean wipes *.jpg in the drive root.
        if "cache_dir" in new_settings:
            try:
                configure_thumb_cache(new_settings.get("cache_dir"))
            except Exception as e:
                logger.warning(f"thumbnail cache move failed: {e}")
            _new_cd = new_settings.get("cache_dir")
            _cd_ok2 = True
            try:
                _cd_s = str(_new_cd) if _new_cd is not None else ""
                if (not _cd_s or _cd_s.strip() in ("", ".")
                        or not Path(_cd_s).is_absolute()):
                    _cd_ok2 = False
                else:
                    _cp2 = Path(_cd_s)
                    # (P1): resolve() for .. / symlink
                    try:
                        _cp2 = _cp2.resolve()
                    except Exception:
                        pass
                    if _cp2.parent == _cp2:
                        _cd_ok2 = False
                    elif _cp2.exists() and not _cp2.is_dir():
                        _cd_ok2 = False
            except Exception:
                _cd_ok2 = False
            if not _cd_ok2:
                _ns = dict(new_settings)
                _ns.pop("cache_dir", None)
                new_settings = _ns
                try:
                    self.statusBar().showMessage(
                        f"Cache folder rejected: {_new_cd}", 5000)
                    self.settings_view.lbl_cache_path.setText(
                        str(self.config.get("cache_dir", "")))
                except Exception:
                    pass
        if "trash_dir" in new_settings:
            _new_td = new_settings.get("trash_dir")
            # confirm before switching trash location. The folder
            # will receive deleted files and auto-cleanup will run
            # inside it (prefixed files only - see clean_trash).
            # Only prompt when the path actually changes.
            _path_changing = True
            try:
                _path_changing = (
                    Path(str(_new_td)).resolve()
                    != TRASH_DIR.resolve()
                )
            except Exception:
                _path_changing = True
            if _path_changing:
                try:
                    _reply = QMessageBox.question(
                        self, t("title_trash_warning"),
                        t("warn_trash_folder"),
                        QMessageBox.StandardButton.Yes
                        | QMessageBox.StandardButton.No,
                        defaultButton=QMessageBox.StandardButton.No)
                except Exception:
                    _reply = QMessageBox.StandardButton.No
                if _reply != QMessageBox.StandardButton.Yes:
                    # user cancelled - drop the key, roll back label
                    # no early return - continue applying OTHER
                    # settings from the same emit (theme, dups_per_row,
                    # etc.). Previously this return silently lost
                    # those. Currently harmless because change_trash
                    # path emits only {trash_dir}, but fragile.
                    _ns = dict(new_settings)
                    _ns.pop("trash_dir", None)
                    new_settings = _ns
                    try:
                        self.settings_view.lbl_trash_path.setText(
                            str(TRASH_DIR))
                    except Exception:
                        pass
            if "trash_dir" in new_settings and not set_trash_dir(_new_td):
                _ns = dict(new_settings)
                _ns.pop("trash_dir", None)
                new_settings = _ns
                try:
                    self.statusBar().showMessage(
                        f"Trash folder rejected: {_new_td}", 5000)
                except Exception:
                    pass
                try:
                    self.settings_view.lbl_trash_path.setText(str(TRASH_DIR))
                except Exception:
                    pass
        self.config.update(new_settings)
        self._save_config_timer.start()
        if "slideshow_interval" in new_settings:
            try:
                secs = int(new_settings["slideshow_interval"])
                self.slideshow.set_interval(secs)
                self.image_viewer.slideshow_controls.set_interval_value(secs)
            except Exception:
                pass
        if "show_empty_placeholders" in new_settings:
            try:
                self.calendar_view.invalidate_data_cache()
                # Only refresh a visible calendar/gallery. Calling
                # change_view_mode while Settings is open switched the stack
                # back to Calendar on every checkbox click.
                if self.stack.currentIndex() == 0:
                    self.change_view_mode(self.combo_view_mode.currentIndex())
                elif (self.stack.currentIndex() == 4
                      and not self.gallery_view.is_dups_mode):
                    self.gallery_view.refresh_view()
            except Exception:
                pass

        needs_dup_refresh = False
        theme_changed = "theme" in new_settings and new_settings["theme"] != old_theme

        if theme_changed:
            apply_theme(new_settings["theme"])
            self.apply_styles()
            self.calendar_view.update_theme()
            self.gallery_view.update_theme()
            self.settings_view.update_theme()
            self.help_view.update_theme()
            self.manager_view.update_theme()
            self.image_viewer.update_theme()
            if self.stack.currentIndex() == 0:
                self.change_view_mode(self.combo_view_mode.currentIndex())
            elif self.stack.currentIndex() == 4:
                if self.gallery_view.is_dups_mode:
                    needs_dup_refresh = True
                else:
                    self.gallery_view.refresh_view()

        if "dups_per_row" in new_settings and self.last_dups:
            if self.stack.currentIndex() == 4 and self.gallery_view.is_dups_mode:
                needs_dup_refresh = True

        # [PATCH-1.1-FIX8-05]
        if needs_dup_refresh and self.last_dups_groups:
            cols = int(self.config.get("dups_per_row", 2))
            self.gallery_view.dup_gallery.set_groups(
                self.last_dups_groups, self.config["cache_dir"], cols)

        # [PATCH-1.1-FIX9b] toggle handling via _reset_bg_progress
        if "bg_thumb_gen" in new_settings:
            try:
                self._reset_bg_progress()
                if new_settings["bg_thumb_gen"]:
                    # bg enabled -- fresh state, kick off loading
                    self.calendar_view._schedule()
                    self.gallery_view.list_widget._schedule()
                    # [PATCH-1.1-FIX9e] If in gallery, restart the counter
                    if self.stack.currentIndex() == 4 and not self.gallery_view.is_dups_mode:
                        self.gallery_view._start_preview_count(self.gallery_view.raw_grouped_data)
            except Exception:
                logger.exception("on_cache_settings_changed: bg toggle")

    # ---- language
    def load_language_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, t("title_language"), "", "JSON (*.json)")
        if not path:
            return
        try:
            tr.load_from_file(path)
            self.config["language_file"] = path
            self.save_config()
            self.settings_view.update_language_label()
        except Exception as e:
            QMessageBox.critical(self, t("error_title"), f"{e}")

    def export_language_dialog(self):
        path, _ = QFileDialog.getSaveFileName(
            self, t("title_language"), "language_template.json", "JSON (*.json)")
        if not path:
            return
        try:
            tr.export_to_file(path)
            QMessageBox.information(self, t("info_done"),
                                    f"{path}")
        except Exception as e:
            QMessageBox.critical(self, t("error_title"), f"{e}")

    def reset_language(self):
        tr.reset_to_default()
        self.settings_view.update_language_label()
        self.config.pop("language_file", None)
        self._save_config_timer.start()

    # ---- scan guards / dialog
    # [PATCH-1.1-FIX2-07b]
    # [PATCH-1.1-FIX3-C]
    def _check_startup_missing(self):
        if getattr(self, "_busy", False) or getattr(self, "_scan_in_progress", False):
            return
        if not self.config.get("ask_relink_on_startup", True):
            return
        # Only check CURRENT calendar, not all
        _missing = 0
        _current_cal = self.calendars.get(self.current_cal_name, {})
        for files in _current_cal.values():
            for f in files:
                if os.path.exists(f):
                    continue
                _p = os.path.dirname(f) or "."
                try:
                    _p_ok = (os.path.isdir(_p) and os.access(_p, os.R_OK))
                except OSError:
                    _p_ok = False
                if _p_ok:
                    _missing += 1
                    break
            if _missing: break
        if _missing > 0:
            _reply = QMessageBox.question(
                self, t("title_missing_detected"),
                t("confirm_missing_detected", name=self.current_cal_name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                defaultButton=QMessageBox.StandardButton.Yes)
            if _reply == QMessageBox.StandardButton.Yes:
                self.find_missing_files()

    # [PATCH-1.1-FIX7-06]
    # [PATCH-1.1-FIX8-04]
    # [PATCH-1.1-FIX8C-04]
    def _update_bg_progress(self):
        if getattr(self, "_busy", False) or getattr(self, "_scan_in_progress", False):
            return
        if not self.config.get("bg_thumb_gen", False):
            if self._bg_owns_progress:
                self._bg_owns_progress = False
                self.progress_bar.hide()
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setFormat("%v / %m")
            return

        # Gallery mode: determinate, precomputed total
        if self.stack.currentIndex() == 4:
            # handled by GalleryListWidget._on_thumb
            return

        # Calendar mode: indeterminate, just show activity
        _pending = getattr(self.calendar_view, "_bg_pending", 0)
        if _pending > 0:
            if not self._bg_owns_progress:
                self._bg_owns_progress = True
                self.progress_bar.show()
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat("")
            self.statusBar().showMessage(
                t("status_bg_generated", n=self._bg_done))
        else:
            if self._bg_owns_progress:
                self._bg_owns_progress = False
                self.progress_bar.hide()
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setFormat("%v / %m")
                self.statusBar().showMessage(
                    t("status_bg_complete"), 3000)

    def _guard_scan(self):
        """return True if a scan is in progress (caller aborts).
        Used by all destructive ops - during a scan _busy must stay
        False so scan_finished never defers (NB-26 race eliminated).
        """
        if getattr(self, "_scan_in_progress", False):
            try:
                self.statusBar().showMessage(t("status_wait_scan"), 2000)
            except Exception:
                pass
            return True
        return False

    def _should_show_scan_dialog(self, total):
        if total <= 0:
            return False
        if not self.config.get("safe_media_add_enabled", True):
            return False
        try:
            th = int(self.config.get("safe_media_add_threshold", 50))
        except (TypeError, ValueError):
            th = 50
        th = max(10, min(10000, th))
        return total > th

    def _open_scan_dialog(self, total):
        if self._scan_dialog is not None:
            return
        try:
            dlg = ScanProgressDialog(self)
            dlg.cancel_requested.connect(self.cancel_scan)
            dlg.set_progress(0, total)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            self._scan_dialog = dlg
        except Exception as e:
            logger.warning(f"_open_scan_dialog failed: {e}")
            self._scan_dialog = None

    def _close_scan_dialog(self):
        if self._scan_dialog is None:
            return
        try:
            # mark _cancelled BEFORE close() so closeEvent does
            # not emit cancel_requested.
            # also set _force_close flag; ScanProgressDialog
            # .closeEvent checks it and calls event.accept() - without
            # it, close() was ignored (event.ignore() unconditional)
            # and dialog stayed visible until deleteLater ran.
            self._scan_dialog._cancelled = True
            self._scan_dialog._force_close = True
            self._scan_dialog.close()
            self._scan_dialog.deleteLater()
        except RuntimeError:
            pass
        self._scan_dialog = None

    def _end_scan(self):
        """called from every scan_finished / cancel_scan exit path."""
        self._close_scan_dialog()
        self._scan_in_progress = False

    def _reset_bg_progress(self):
        """[PATCH-1.1-FIX9b] Reset background generation state.
        Called when the calendar/view changes, or when the bg thumb
        checkbox is toggled. Increments _bg_gen so stale tasks
        completing in the background are ignored safely."""
        self._bg_gen += 1
        self._bg_done = 0
        self._bg_total = 0
        self._bg_owns_progress = False
        # stop any active preview counter
        if hasattr(self, 'gallery_view') and self.gallery_view:
            pc = getattr(self.gallery_view, '_preview_counter', None)
            if pc is not None:
                if pc.isRunning():
                    pc.stop()
                self.gallery_view._preview_counter = None
        if hasattr(self, 'calendar_view') and self.calendar_view:
            self.calendar_view._bg_pending = 0
            self.calendar_view._bg_pool.clear()
        if hasattr(self, 'gallery_view') and self.gallery_view and hasattr(self.gallery_view, 'list_widget') and self.gallery_view.list_widget:
            self.gallery_view.list_widget._bg_pending = 0
            self.gallery_view.list_widget._bg_pool.clear()
        
        if not self.config.get("bg_thumb_gen", False):
            self.progress_bar.hide()
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setFormat("%v / %m")
        else:
            self._update_bg_progress()

    def _flush_bg_queue(self):
        """[PATCH-1.1-FIX9c] Soft flush of queued background tasks.
        Drops queued tasks without resetting the overall counters,
        so the progress bar doesn't restart from 0 when switching views.
        Running tasks are left to finish gracefully."""
        if not self.config.get("bg_thumb_gen", False):
            return
        try:
            for obj in (self.calendar_view, self.gallery_view.list_widget):
                pool = obj._bg_pool
                active = pool.activeThreadCount()
                queued = obj._bg_pending - active
                if queued > 0:
                    pool.clear()
                    obj._bg_pending -= queued
                    # don't decrement _bg_total -- it's precomputed
            self._update_bg_progress()
        except Exception:
            logger.exception("_flush_bg_queue failed")

    # ---- undo / redo
    def _update_undo_buttons(self):
        has_undo = len(self.history) > 0
        has_redo = len(self.redo_stack) > 0
        if hasattr(self.gallery_view, "btn_undo"):
            self.gallery_view.btn_undo.setEnabled(has_undo)
        if hasattr(self.gallery_view, "btn_redo"):
            self.gallery_view.btn_redo.setEnabled(has_redo)
        if hasattr(self.image_viewer, "btn_undo"):
            self.image_viewer.btn_undo.setEnabled(has_undo)
        if hasattr(self.image_viewer, "btn_redo"):
            self.image_viewer.btn_redo.setEnabled(has_redo)

    def _snapshot_state(self):
        """Compact state dict for undo/redo snapshots."""
        return {
            "calendars": copy.deepcopy(self.calendars),
            "duplicates": copy.deepcopy(self.duplicates),
            "categories": copy.deepcopy(self.categories),
            "current_cal_name": self.current_cal_name,
        }

    def save_state_for_undo(self, action=None):
        state = self._snapshot_state()  # use _snapshot_state (save)
        self.history.append(state)
        self.undo_actions.append(action)
        if len(self.history) > self.undo_limit:
            self.history.pop(0)
            if self.undo_actions:
                self.undo_actions.pop(0)
        self.redo_stack.clear()
        self.redo_actions.clear()  # redo_actions.clear() 
        self._update_undo_buttons()

    @_busy_guard_text_aware  # undo - text-forward + file undo
    def undo(self):
        # if a text-input widget has focus, forward to native undo
        fw = QApplication.focusWidget()
        focus_name = fw.__class__.__name__ if fw is not None else None
        logger.info(
            f"undo: entering (history={len(self.history)}, "
            f"busy={self._busy}, focus={focus_name})")
        # proper isinstance check. Previously used hasattr(setText),
        # but QPushButton also has setText - so after clicking any toolbar
        # button (btn_delete, btn_copy...), Ctrl+Z was silently blocked
        # until user clicked back on the list. Now: only genuine text-input
        # widgets forward to local undo; spin/combo are no-op; buttons and
        # other widgets fall through to file undo.
        if fw is not None and isinstance(
                fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
            try:
                if fw.isUndoAvailable():
                    logger.info(f"undo: forwarded to text widget ({focus_name})")
                    fw.undo()
                else:
                    logger.info(f"undo: focus in text widget ({focus_name}), "
                                f"local undo empty - no-op")
            except Exception as e:
                logger.debug(f"undo: text forward failed: {e}")
            return
        if fw is not None and isinstance(
                fw, (QAbstractSpinBox, QComboBox)):
            logger.info(f"undo: focus on input control "
                        f"({fw.__class__.__name__}), ignored")
            return
        # (P2): QKeySequenceEdit focus guard. QKeySequenceEdit
        # is not a QLineEdit -- without this, Ctrl+Z while editing a
        # hotkey could fall through to file undo.
        if fw is not None and isinstance(fw, QKeySequenceEdit):
            logger.info("undo: focus on QKeySequenceEdit, ignored")
            return
        # NB-15: modal dialog open + focus on non-text widget
        # (e.g. OK button) -- Ctrl+Z must not trigger file undo.
        # Text focus was already forwarded above (local undo).
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            logger.info(
                f"undo: ignored - modal "
                f"{_mw.__class__.__name__} is open")
            return
        if self._guard_scan():  # 
            return
        # file undo applies only in Calendar (0), Gallery (4), Viewer (5).
        # In Manager / Settings / Help - ignore (they have local widgets).
        # Prevents accidental file rollback from Settings spinners etc.
        if self.stack.currentIndex() in (1, 2, 3):
            logger.info(
                f"undo: ignored - stack={self.stack.currentIndex()} "
                f"(file undo only in calendar/gallery/viewer)")
            return
        if not self.history:
            logger.info("undo: history empty, nothing to undo")
            self.statusBar().showMessage(t("status_nothing_undo"), 2000)
            return
        was_gallery = self.stack.currentIndex() == 4
        was_dups = was_gallery and self.gallery_view.is_dups_mode
        scroll = self.gallery_view.list_widget.verticalScrollBar().value() if (was_gallery and not self.gallery_view.is_dups_mode) else 0
        dup_scroll = self.gallery_view.dup_gallery.verticalScrollBar().value() if (was_gallery and self.gallery_view.is_dups_mode) else 0

        current_state = self._snapshot_state()  # use _snapshot_state (undo)
        self.redo_stack.append(current_state)
        # remember for redo 
        self.redo_actions.append(self.undo_actions[-1] if self.undo_actions else None)

        prev_state = self.history.pop()
        action = self.undo_actions.pop() if self.undo_actions else None
        restore_failed = []
        # correct undo order:
        #   1. moved - un-move returns source files, empties destination
        #   2. trash - restore deleted (no path conflict with moved)
        #   3. overwritten - dest is now free, restore original from trash
        #   4. created - left on disk (undo-of-copy limitation)
        # Previous order (trash -> overwritten -> moved) failed for paste-move
        # with overwrite: overwritten tried to restore B into dest while A
        # was still there, leaving B stuck in trash.
        def _purge_path_from_state(state, path):
            for cal in state["calendars"].values():
                for d in list(cal.keys()):
                    if path in cal[d]:
                        cal[d].remove(path)
                        if not cal[d]:
                            del cal[d]
            for cat in state["categories"].values():
                if path in cat:
                    cat.remove(path)
            # NB-63: also clear from the duplicates
            # snapshot. The NB-53 helper purged calendars and
            # categories, but left the path in the duplicates
            # set -- a later open_gallery could apply a stale
            # warning marker to a foreign file at that path.
            for dup_set in state.get("duplicates", {}).values():
                if isinstance(dup_set, set):
                    dup_set.discard(path)

        # Ratings live in SQLite, not in the state snapshot, so they are
        # restored explicitly. Order does not matter: no file is touched.
        if action and action.get("rating"):
            try:
                _pairs = action["rating"]
                _old_paths = {}
                for _p, _pair in _pairs.items():
                    _val = _pair[0] if isinstance(_pair, (tuple, list)) else _pair
                    _old_paths[_p] = _val
                for _p, _v in _old_paths.items():
                    self.store.set_rating([_p], _v)
                self._notify_rating_changed(list(_old_paths.keys()))
            except Exception as e:
                logger.warning(f"undo rating failed: {e}")
        if action and action.get("moved"):
            for src, dst in action["moved"]:
                if os.path.exists(dst) and not os.path.exists(src):
                    try:
                        os.makedirs(os.path.dirname(src) or ".", exist_ok=True)
                        shutil.move(dst, src)
                    except Exception as e:
                        restore_failed.append((src, str(e)))
                        _purge_path_from_state(prev_state, src)
                elif os.path.exists(dst) and os.path.exists(src):
                    logger.warning(f"undo: src {src} occupied by foreign file, purging from snapshot")
                    _purge_path_from_state(prev_state, src)
        if action and action.get("trash"):
            for tp, orig in action["trash"]:
                if tp and os.path.exists(tp):
                    ok, err = restore_from_trash(tp, orig)
                    if not ok:
                        restore_failed.append((orig, str(err)))
                        # (C4): NB-53 analog for the
                        # trash branch. If restore failed
                        # because orig is occupied by a foreign
                        # file, purge the path from prev_state --
                        # otherwise the restored calendar points
                        # at a file the user never had.
                        _purge_path_from_state(prev_state, orig)
        if action and action.get("overwritten"):
            created_set = set(action.get("created", []))
            _new_overwritten = []
            for tp, orig in action["overwritten"]:
                new_tp = tp
                # Copy+overwrite: created copy at orig, must remove it.
                # Move+overwrite: `moved` above already emptied orig.
                if orig in created_set and os.path.exists(orig):
                    # trash instead of os.remove - recoverable
                    ok_t, trashed, _ = move_to_trash(orig)
                    if not ok_t:
                        restore_failed.append((orig, "trash failed"))
                        continue
                    new_tp = trashed
                if tp and os.path.exists(tp):
                    ok, err = restore_from_trash(tp, orig)
                    if not ok:
                        restore_failed.append((orig, str(err)))
                        # (C4b): same as trash branch --
                        # purge path from prev_state if restore
                        # failed due to occupied destination.
                        _purge_path_from_state(prev_state, orig)
                _new_overwritten.append((new_tp, orig))
            action["overwritten"] = _new_overwritten
        if action and action.get("created"):
            # (NB-21): exclude overwritten destinations - those
            # were already moved to trash by the "overwritten" branch
            # above (or are on disk as part of that flow). Log only
            # truly leftover copies; otherwise the message was wrong
            # for the copy+overwrite case.
            _overwritten_dests = {o for _, o in action.get("overwritten", [])}
            _actually_created = [
                c for c in action["created"] if c not in _overwritten_dests]
            if _actually_created:
                logger.info(
                    f"undo copy-paste: {len(_actually_created)} file(s) left "
                    f"on disk (cannot safely redo deletion)")

        self.calendars = prev_state["calendars"]
        self.duplicates = prev_state["duplicates"]
        self.categories = prev_state["categories"]
        prev_cal = prev_state.get("current_cal_name", self.current_cal_name)
        if prev_cal in self.calendars:
            self.current_cal_name = prev_cal
        else:
            self.current_cal_name = next(iter(self.calendars))

        # always reset dup cache after undo - snapshot does not include it
        self.last_dups = None
        self.last_dups_groups = []
        self._dups_stale = False

        # NB-48: signal refresh_all_views() to keep user in
        # Duplicates view instead of silently dropping to Days.
        # Stale cards are cleared; user sees "Press Rescan" hint.
        if was_dups:
            self._restore_dups_after_op = True

        # Persist before the views re-query SQLite, otherwise the gallery
        # is rebuilt from the pre-undo library.
        self._save_timer.stop()
        self._do_save_json(force=True)
        self.refresh_all_views()
        if was_gallery and self.stack.currentIndex() == 4:
            if self.gallery_view.is_dups_mode:
                QTimer.singleShot(50, lambda: self.gallery_view.dup_gallery.verticalScrollBar().setValue(dup_scroll))
            else:
                QTimer.singleShot(50, lambda: self.gallery_view.list_widget.verticalScrollBar().setValue(scroll))
        self._update_undo_buttons()
        if restore_failed:
            msg_warning(self, t("error_title"),
                        t("undo_restore_failed", n=len(restore_failed)))
        self.statusBar().showMessage(t("status_undo_done"), 2000)

    @_busy_guard_text_aware  # redo - text-forward + file redo
    def redo(self):
        # forward to native redo if text input has focus
        fw = QApplication.focusWidget()
        # same isinstance fix as undo
        if fw is not None and isinstance(
                fw, (QLineEdit, QTextEdit, QPlainTextEdit)):
            try:
                if fw.isRedoAvailable():
                    fw.redo()
            except Exception:
                pass
            return
        if fw is not None and isinstance(
                fw, (QAbstractSpinBox, QComboBox)):
            logger.info(f"redo: focus on input control "
                        f"({fw.__class__.__name__}), ignored")
            return
        # (P2): QKeySequenceEdit focus guard (same as undo).
        if fw is not None and isinstance(fw, QKeySequenceEdit):
            logger.info("redo: focus on QKeySequenceEdit, ignored")
            return
        # NB-15: same guard as undo -- modal + non-text focus
        # must not trigger file redo.
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            logger.info(
                f"redo: ignored - modal "
                f"{_mw.__class__.__name__} is open")
            return
        if self._guard_scan():  # 
            return
        # same scope as undo
        if self.stack.currentIndex() in (1, 2, 3):
            logger.info(
                f"redo: ignored - stack={self.stack.currentIndex()}")
            return
        if not self.redo_stack:
            self.statusBar().showMessage(t("status_nothing_redo"), 2000)
            return
        # redo cannot correctly replay paste-with-overwrite - undo's
        # "overwritten" bookkeeping is not symmetric with redo, so a silent
        # replay would desync calendar (points to "new" file at dest) from
        # disk (still contains old file). Instead of guessing, skip this
        # redo step with a clear message. Pure copy-paste (created without
        # overwritten) is still redoable: undo leaves the copy on disk (B1)
        # and redo only restores the calendar entry. See KNOWN_LIMITATIONS B2.
        _next_ra = self.redo_actions[-1] if self.redo_actions else None
        if _next_ra and _next_ra.get("overwritten"):
            logger.warning(
                "redo: refusing to replay paste-with-overwrite "
                "(KNOWN_LIMITATIONS B2); skipping this redo step")
            self.redo_stack.pop()
            self.redo_actions.pop()
            self._update_undo_buttons()
            self.statusBar().showMessage(
                t("status_redo_skipped_overwrite"), 5000)
            return
        was_gallery = self.stack.currentIndex() == 4
        was_dups = was_gallery and self.gallery_view.is_dups_mode
        scroll = self.gallery_view.list_widget.verticalScrollBar().value() if (was_gallery and not self.gallery_view.is_dups_mode) else 0
        dup_scroll = self.gallery_view.dup_gallery.verticalScrollBar().value() if (was_gallery and self.gallery_view.is_dups_mode) else 0

        current_state = self._snapshot_state()  # use _snapshot_state (redo)
        next_state = self.redo_stack.pop()
        # apply move redo first 
        redo_action = self.redo_actions.pop() if self.redo_actions else None
        redo_moved_pairs = []
        redo_conflicts = []  # redo conflicts list
        if redo_action and redo_action.get("rating"):
            try:
                _pairs = redo_action["rating"]
                _new_paths = {}
                for _p, _pair in _pairs.items():
                    if isinstance(_pair, (tuple, list)) and len(_pair) == 2:
                        _new_paths[_p] = _pair[1]
                    else:
                        _new_paths[_p] = _pair
                for _p, _v in _new_paths.items():
                    self.store.set_rating([_p], _v)
                self._notify_rating_changed(list(_new_paths.keys()))
            except Exception as e:
                logger.warning(f"redo rating failed: {e}")
        if redo_action and redo_action.get("moved"):
            for src, dst in redo_action["moved"]:
                src_exists = os.path.exists(src)
                dst_exists = os.path.exists(dst)
                if dst_exists and not src_exists:
                    # already at destination - treat as done
                    redo_moved_pairs.append((src, dst))
                elif dst_exists and src_exists:
                    # dst occupied - skip, don't trash src
                    logger.warning(f"redo move conflict: {dst} occupied, skip {src}")
                    redo_conflicts.append((src, dst))
                elif src_exists:
                    try:
                        os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
                        shutil.move(src, dst)
                        redo_moved_pairs.append((src, dst))
                    except Exception as e:
                        logger.warning(f"redo move failed: {src} -> {dst}: {e}")
                # else both missing - nothing to recover

        # CRITICAL: do NOT compute to_trash from set-diff.
        # Old logic: cur_files - next_files -> move_to_trash(fp) for each.
        # Bug: user cleared calendar (files stay on disk), undo restored
        # them, redo (Ctrl+Y) would move ALL files to TRASH_DIR - silent
        # physical deletion, contradicting the "Files remain" promise of
        # clear_calendar / delete_calendar / import / restore dialogs.
        #
        # Correct: redo replays ONLY recorded actions.
        #   - "moved": handled above (un-move/re-move pair)
        #   - "trash": files undone from trash must go back to trash
        #   - everything else: no disk changes
        trashed_now = []
        if redo_action and redo_action.get("trash"):
            for _tp, _orig in redo_action["trash"]:
                # (BUG-B): only re-trash if undo ACTUALLY restored.
                # If _tp (trash slot) still exists, undo's
                # restore_from_trash() failed - likely because _orig was
                # occupied by an external file. Re-trashing _orig would
                # then purge that foreign file, which the user never
                # deleted via this action.
                if (os.path.exists(_orig)
                        and not os.path.exists(_tp)):
                    ok, new_tp, _ = move_to_trash(_orig)
                    if ok and new_tp:
                        trashed_now.append((new_tp, _orig))

        self.history.append(current_state)
        new_undo_action = {"trash": trashed_now}
        if redo_moved_pairs:
            new_undo_action["moved"] = redo_moved_pairs
        self.undo_actions.append(new_undo_action)

        self.calendars = next_state["calendars"]
        self.duplicates = next_state["duplicates"]
        self.categories = next_state["categories"]
        # on redo conflict, keep BOTH files in calendars.
        # dst is in next_state already. src is on disk but missing from
        # next_state - previously we purged dst too, orphaning both.
        # Leave dst in place; src stays on disk (visible on next rescan).
        next_cal = next_state.get("current_cal_name", self.current_cal_name)
        if next_cal in self.calendars:
            self.current_cal_name = next_cal
        else:
            self.current_cal_name = next(iter(self.calendars))

        # always reset dup cache after redo
        self.last_dups = None
        self.last_dups_groups = []
        self._dups_stale = False

        # NB-48: same Duplicates-preservation flag as undo.
        if was_dups:
            self._restore_dups_after_op = True

        # Persist before the views re-query SQLite, otherwise the gallery
        # is rebuilt from the pre-undo library.
        self._save_timer.stop()
        self._do_save_json(force=True)
        self.refresh_all_views()
        if was_gallery and self.stack.currentIndex() == 4:
            if self.gallery_view.is_dups_mode:
                QTimer.singleShot(50, lambda: self.gallery_view.dup_gallery.verticalScrollBar().setValue(dup_scroll))
            else:
                QTimer.singleShot(50, lambda: self.gallery_view.list_widget.verticalScrollBar().setValue(scroll))
        self._update_undo_buttons()
        # redo conflict status
        if redo_conflicts:
            # aggregate conflict log
            logger.warning(
                f"redo: {len(redo_conflicts)} move conflict(s) skipped: "
                + ", ".join(f"{src}->{dst}" for src, dst in redo_conflicts[:5])  # log src->dst
                + (" ..." if len(redo_conflicts) > 5 else ""))
            self.statusBar().showMessage(
                t("status_redo_conflicts", n=len(redo_conflicts)), 5000)
        else:
            self.statusBar().showMessage(t("status_redo_done"), 2000)

    def refresh_all_views(self):
        if self.current_cal_name not in self.calendars:
            self.current_cal_name = next(iter(self.calendars))
        if self.stack.currentIndex() == 4:
            if self.current_gallery_context == "ALL_DUPLICATES" or self.combo_view_mode.currentIndex() == 4:
                if self.last_dups:
                    self.open_duplicates_gallery()
                elif getattr(self, "_restore_dups_after_op", False):
                    # NB-48: undo/redo in Duplicates. Do NOT
                    # silently drop to Days. Stay in Duplicates view,
                    # clear stale cards, prompt user to Rescan.
                    self._restore_dups_after_op = False
                    self.combo_view_mode.blockSignals(True)
                    self.combo_view_mode.setCurrentIndex(4)
                    self.combo_view_mode.blockSignals(False)
                    self._last_view_index = 4
                    self.was_in_dups = True
                    self.stack.setCurrentIndex(4)
                    self.cal_toolbar_widget.show()
                    try:
                        self.gallery_view.dup_gallery._clear()
                        self.gallery_view.cards = []
                        self.gallery_view.thumbnails = []
                        self.gallery_view.is_dups_mode = True
                        self.gallery_view.stack.setCurrentIndex(1)
                        self.gallery_view.btn_delete_dups.hide()
                        self.gallery_view.btn_back.hide()
                        self.gallery_view.lbl_title.setText(
                            t("dups_rescan_needed"))
                    except Exception:
                        logger.exception(
                            "refresh_all_views: dups clear failed")
                else:
                    self.show_calendar_from_gallery()
            else:
                mode = ["days", "months", "years", "events", "duplicates"][self.combo_view_mode.currentIndex()]
                context = self.current_gallery_context or ""
                if context == "ALL_MEDIA":
                    self.open_all_media()
                elif context.startswith("EVENT:"):
                    self.open_all_media(event=context.split(":", 1)[1])
                elif mode != "duplicates" and context:
                    self.open_gallery(context, mode)
                else:
                    self.change_view_mode(self.combo_view_mode.currentIndex())
        elif self.stack.currentIndex() == 5:
            # NB-84a: any caller of refresh_all_views (undo, redo,
            # find_missing_files, remove_from_event, restore_from_backup)
            # has modified underlying state, so the gallery snapshot
            # (raw_grouped_data + list_widget) is now stale. Force the
            # rebuild flag; _on_viewer_back rebuilds from
            # self.calendars (source of truth) on exit.
            self._gallery_needs_rebuild = True
            # clamp idx 
            idx_v = self.image_viewer.current_index
            if 0 <= idx_v < len(self.image_viewer.files):
                fp = self.image_viewer.files[idx_v]
            else:
                fp = ""
            all_files = []
            if self.gallery_view.is_dups_mode:
                for card in self.gallery_view.dup_gallery.cards:
                    all_files.extend(card.files)
            else:
                for g, files in self.gallery_view.raw_grouped_data.items():
                    all_files.extend(files)
            # viewer fp must be in all_files
            if fp and fp in all_files and os.path.exists(fp):
                # NB-84b: do NOT clear _gallery_needs_rebuild here.
                # `all_files` is derived from gallery_view.raw_grouped_data
                # (a stale snapshot), not from self.calendars, so "fp is
                # valid" cannot prove the gallery is in sync. Leaving the
                # flag True lets _on_viewer_back rebuild from
                # self.calendars on exit. Without this, Ctrl+Z while in
                # viewer left the restored file invisible in the gallery
                # until manual refresh / reopen.
                self.image_viewer.load_image(fp, all_files)
            else:
                # avoid self-recursion - go directly to gallery/calendar
                self._gallery_needs_rebuild = False  # prevent re-trigger
                self.stack.setCurrentIndex(4)
                if self.last_dups:
                    self.open_duplicates_gallery()
                elif self.current_gallery_context:
                    _m = ["days", "months", "years", "events", "duplicates"][
                        self.combo_view_mode.currentIndex()]
                    if _m != "duplicates":
                        self.open_gallery(self.current_gallery_context, _m)
                    else:
                        self.show_calendar_from_gallery()
                else:
                    self.show_calendar_from_gallery()
            self._update_undo_buttons()
            self.save_json()  # save in stack5 
            return
        elif self.stack.currentIndex() == 0:
            self.change_view_mode(self.combo_view_mode.currentIndex())
        # on Settings/Manager/Help - just refresh data, don't jump tabs
        # update undo after refresh 
        self._update_undo_buttons()
        self.save_json()

    def change_view_mode(self, index):
        # block entry to Duplicates view during main-scan
        # (parallel dup-scan + main-scan -> I/O thrash + unreliable
        # file set for dup-scan). Other view modes pass through.
        if index == 4 and self._guard_scan():
            # rollback combo. Without this, the combobox showed
            # "Duplicates" while stack stayed on the previous widget -
            # silent desync between UI and state.
            try:
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(self._last_view_index)
                self.combo_view_mode.blockSignals(False)
            except Exception:
                pass
            return
        # capture prev view
        prev_index = self._last_view_index
        if self.combo_view_mode.currentIndex() != index:
            self.combo_view_mode.blockSignals(True)
            self.combo_view_mode.setCurrentIndex(index)
            self.combo_view_mode.blockSignals(False)
        self._last_view_index = index
        # NB-49: remember non-Duplicates view in config.
        # Persisted via save_config() at close / settings change.
        if index != 4:
            try:
                self.config["last_view_mode"] = index
            except Exception:
                pass
        modes = ["days", "months", "years", "events", "duplicates"]
        mode = modes[index]
        if hasattr(self, "btn_rescan_dups"):
            self.btn_rescan_dups.setVisible(mode == "duplicates")
        if hasattr(self, "btn_force_resort"):
            # Re-sorting is a duplicate-cleanup action, not a calendar one.
            self.btn_force_resort.setVisible(False)

        if mode == "duplicates":
            # busy rollback to previous view
            if getattr(self, "_busy", False):
                self.statusBar().showMessage(t("status_busy"), 2000)
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(prev_index)
                self.combo_view_mode.blockSignals(False)
                self._last_view_index = prev_index
                return
            filepaths = set()
            for _d, files in self.calendars.get(self.current_cal_name, {}).items():
                filepaths.update(files)
            if not filepaths:
                # update_data with empty clears scene + shows empty state
                self.calendar_view.update_data({}, {}, "days",
                                                self.config["cache_dir"])
                self.stack.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(False)
                self._last_view_index = 0
                # NB-14: currentIndexChanged was blocked, so
                # change_view_mode(0) did not run - rescan button
                # stayed visible in Days view. Hide explicitly.
                if hasattr(self, "btn_rescan_dups"):
                    self.btn_rescan_dups.hide()
                return
            if self.last_dups is not None:  # last_dups is not None 
                if self.last_dups:
                    self.open_duplicates_gallery()
                else:
                    # no-dup silent (change_view_mode)
                    self.statusBar().showMessage(t("info_dups_none"), 4000)
                    self.combo_view_mode.blockSignals(True)
                    self.combo_view_mode.setCurrentIndex(0)
                    self.combo_view_mode.blockSignals(False)
                    self.change_view_mode(0)
                return
            if self.dup_thread and self.dup_thread.isRunning():
                _old = self.dup_thread
                self.dup_thread = None
                _old.stop()
                if _old.isRunning():
                    # bounded wait - never block UI forever
                    logger.warning("old dup thread didn't stop in 5s, "
                                   "waiting 10s more")
                    if not _old.wait(10000):
                        logger.error("dup thread won't die, terminating")
                        _old.terminate()
                        _old.wait(2000)
            self.stack.setCurrentIndex(4)
            self.gallery_view.lbl_title.setText(t("status_analyzing"))
            self.gallery_view.list_widget.clear_all()
            self.gallery_view.btn_delete_dups.hide()
            self.gallery_view.btn_back.hide()
            self._update_undo_buttons()
            self.statusBar().showMessage(t("status_analyzing"))
            self.progress_bar.setRange(0, 0)
            self.progress_bar.show()
            # capture dup cal 
            self._dup_cal_name = self.current_cal_name
            self._dup_cal_id = id(self.calendars.get(self.current_cal_name))
            self.dup_thread = DuplicateScanThread(filepaths)
            _thread = self.dup_thread
            self.dup_thread.progress.connect(self.update_progress)
            # capture thread reference for stale check
            self.dup_thread.scan_done.connect(
                lambda d, t=_thread: self.on_duplicates_found(d, t))
            self.dup_thread.start()
        else:
            self.stack.setCurrentIndex(0)
            self.cal_toolbar_widget.show()
            self.calendar_view.update_data(
                self.calendars.get(self.current_cal_name, {}),
                self.categories, mode, self.config["cache_dir"])

    def on_duplicates_found(self, dups, thread=None):
        # re-entrancy guard (same as scan_finished - queued signal
        # from QThread::scan_done can fire inside _process_ui)
        if getattr(self, "_busy", False):
            logger.info("on_duplicates_found: busy, deferring 200ms")
            QTimer.singleShot(
                200, lambda: self.on_duplicates_found(dups, thread))
            return
        # ignore stale thread result
        if thread is not None and thread is not self.dup_thread:
            logger.info("on_duplicates_found: stale thread result, ignored")
            try:
                thread.deleteLater()
            except Exception:
                pass
            return
        # write to captured cal 
        # if the source calendar was deleted mid-scan, DISCARD results.
        # Old fallback wrote duplicates from a deleted calendar into the
        # current one - user could then delete non-duplicate files via
        # "Delete duplicates".
        orig_cal = getattr(self, "_dup_cal_name", None)
        _exp_id = getattr(self, "_dup_cal_id", None)
        if orig_cal and orig_cal not in self.calendars:
            logger.info(
                f"on_duplicates_found: calendar {orig_cal!r} no longer exists, "
                f"discarding results")
            self._dup_cal_name = None
            self.progress_bar.hide()
            self.progress_bar.setRange(0, 100)
            return
        # [PATCH-1.1-FIX11-NB136] identity check
        if (_exp_id is not None and orig_cal
                and id(self.calendars.get(orig_cal)) != _exp_id):
            logger.info(
                f"on_duplicates_found: calendar {orig_cal!r} was recreated "
                f"during scan; discarding results")
            self._dup_cal_name = None
            self.progress_bar.hide()
            self.progress_bar.setRange(0, 100)
            return
        target_cal = orig_cal or self.current_cal_name
        self._dup_cal_name = None
        # A hash group must never contain the same physical file twice under
        # different spellings: that is how a lone photo became a "duplicate"
        # and could be deleted as an extra copy.
        _clean_dups = {}
        for _h, _files in (dups or {}).items():
            _seen_ids = set()
            _uniq = []
            for _f in _files or ():
                _ident = path_identity(_f)
                if _ident in _seen_ids:
                    continue
                _seen_ids.add(_ident)
                _uniq.append(_f)
            if len(_uniq) > 1:
                _clean_dups[_h] = _uniq
        dups = _clean_dups
        # (P1): defensive close. If dialog somehow was opened
        # (bug or race), dup-scan completion MUST NOT leave it up -
        # Cancel would not stop dup-scan and user is stuck.
        self._close_scan_dialog()
        # clear stale after rescan
        self._dups_stale = False
        # last_dups guard - only store if the scan matches current cal
        if target_cal == self.current_cal_name:
            self.last_dups = dups
        else:
            self.last_dups = None
        self.duplicates[target_cal] = (
            {fp for g in dups.values() for fp in g} if dups else set()
        )
        self.save_json()
        self.progress_bar.hide()
        self.progress_bar.setRange(0, 100)
        if not dups:
            # no-dup silent (on_duplicates_found)
            self.statusBar().showMessage(t("info_dups_none"), 4000)
            if (self.stack.currentIndex() == 4
                    and self.combo_view_mode.currentIndex() == 4
                    and target_cal == self.current_cal_name):
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(False)
                self.change_view_mode(0)
            return
        if (self.stack.currentIndex() == 4
                and self.combo_view_mode.currentIndex() == 4
                and target_cal == self.current_cal_name):
            self.open_duplicates_gallery()
        elif dups:
            self.statusBar().showMessage(t("info_dups_found", n=len(dups)), 5000)

    def open_duplicates_gallery(self):
        # [PATCH-1.1-FIX15-A8] set _last_view_index=4 AFTER the empty
        # check - otherwise combo claimed "Duplicates" while view
        # stayed on Days.
        groups = []
        if not self.last_dups:
            self.current_gallery_context = None
            return
        self._last_view_index = 4
        for i, (h, files) in enumerate(self.last_dups.items()):
            existing = []
            _seen_ids = set()
            for f in files:
                if not os.path.exists(f):
                    continue
                _ident = path_identity(f)
                if _ident in _seen_ids:
                    continue
                _seen_ids.add(_ident)
                existing.append(f)
            if len(existing) > 1:
                groups.append((f"{i + 1}", existing))
        if not groups:
            # reset state so combo doesn't stay on "Duplicates"
            self.last_dups = None
            self.last_dups_groups = []
            # [PATCH-1.1-FIX15-A8] clear self.duplicates[cal] - no
            # groups means no warning markers; keeps open_gallery fallback
            # clean after offline filter.
            try:
                self.duplicates[self.current_cal_name] = set()
            except Exception:
                pass
            self._last_view_index = 0
            self.combo_view_mode.blockSignals(True)
            self.combo_view_mode.setCurrentIndex(0)
            self.combo_view_mode.blockSignals(False)
            self.stack.setCurrentIndex(0)
            self.cal_toolbar_widget.show()
            self.change_view_mode(0)
            return
        self.last_dups_groups = groups
        self.current_gallery_context = "ALL_DUPLICATES"
        cols = int(self.config.get("dups_per_row", 2))
        self.gallery_view.set_duplicate_groups(groups, self.config["cache_dir"], cols)
        self.stack.setCurrentIndex(4)
        self.cal_toolbar_widget.show()
        self._update_undo_buttons()

    def _sync_duplicates_from_last_dups(self):
        """NB-70: after a delete, keep self.duplicates[cal] consistent
        with self.last_dups. Otherwise the surviving file in each
        former dup group lingers in self.duplicates, persisted to
        disk - after restart, open_gallery applies a stale warning
        marker to files that no longer have a duplicate."""
        cal = self.current_cal_name
        if cal not in self.duplicates:
            return
        # NB-91: only sync when fresh scan data exists. If last_dups
        # is None (fresh session - duplicates loaded from JSON but no
        # scan yet), do NOT clobber persisted state. Previously the
        # first cut-paste in Explorer during a fresh session wiped
        # all warning markers until manual Rescan.
        # Note: last_dups == {} means "scan ran, zero dups" - that IS
        # a valid signal and we DO want to reset to empty.
        if self.last_dups is None:
            return
        _files = set()
        for g in self.last_dups.values():
            for fp in g:
                if os.path.exists(fp):
                    _files.add(fp)
        self.duplicates[cal] = _files

    def _get_remaining_dups(self):
        if not self.last_dups:
            return {}
        result = {}
        for h, files in self.last_dups.items():
            existing = []
            seen_ids = set()
            for f in files:
                if not os.path.exists(f):
                    continue
                ident = path_identity(f)
                if ident in seen_ids:
                    continue
                seen_ids.add(ident)
                existing.append(f)
            if len(existing) > 1:
                result[h] = existing
        return result

    @_busy_guard  # busy dups-delete
    def on_gallery_delete_dups(self):
        if self._guard_scan():  # 
            return
        to_delete = self.gallery_view.get_files_to_delete_as_dups()
        _safe_delete = []
        _delete_ids = set()
        for _fp in to_delete or ():
            _ident = path_identity(_fp)
            if _ident in _delete_ids:
                continue
            _delete_ids.add(_ident)
            _safe_delete.append(_fp)
        to_delete = _safe_delete
        if not to_delete:
            QMessageBox.information(self, t("info_done"), t("error_no_dups_group"))
            return
        # safe-delete-mode aware default (see _delete_default_button).
        # hard-coded Yes-for-1/No-for-N; threshold now configurable.
        _default_btn = self._delete_default_button(len(to_delete))
        # NB-41: honest message for partial selection. Dialog
        # previously always said "exactly one file per group will
        # remain", but when user selects only SOME files in a card
        # (dup mode), get_files_to_delete_as_dups deletes exactly
        # those -- other files in the group remain. Message now
        # reflects that.
        _has_selection = False
        try:
            if self.gallery_view.is_dups_mode:
                _has_selection = bool(
                    self.gallery_view.dup_gallery.get_selected_files())
            else:
                _has_selection = bool(
                    self.gallery_view.list_widget.selectedItems())
        except Exception:
            _has_selection = False
        if _has_selection:
            _confirm_text = t("confirm_delete_dups_partial",
                              n=len(to_delete))
        else:
            _confirm_text = t("confirm_delete_dups", n=len(to_delete))
        reply = QMessageBox.question(
            self, t("confirm_delete"),
            _confirm_text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            defaultButton=_default_btn)
        if reply != QMessageBox.StandardButton.Yes:
            logger.info(f"on_gallery_delete_dups cancelled (reply={reply!r})")
            return
        n = len(to_delete)
        if n > 1:
            self.progress_bar.setRange(0, n)
            self.progress_bar.setFormat("%v / %m")
            self.progress_bar.show()
            _process_ui()  # 
        self.save_state_for_undo()
        # cal_data removed 
        trashed = []
        failed = 0
        successful = []
        for i, fp in enumerate(to_delete):
            success, tp, err = move_to_trash(fp)
            if success:
                self.gallery_view.list_widget.remove_item_by_filepath(fp)
                if tp:
                    trashed.append((tp, fp))
                successful.append(fp)
            else:
                failed += 1
            if n > 1 and i % 3 == 0:
                self.progress_bar.setValue(i + 1)
                _process_ui()  # 
        # bulk purge dups 
        self._purge_paths_bulk(successful)
        if n > 1:
            self.progress_bar.hide()
        if self.undo_actions:
            self.undo_actions[-1] = {"trash": trashed}
        self.last_dups = self._get_remaining_dups()
        self._sync_duplicates_from_last_dups()  # NB-70
        self.last_dups_groups = []  # force rebuild
        self.save_json()
        if failed:
            QMessageBox.warning(self, t("error_title"),
                                t("error_partial_delete", n=failed))
        if self.last_dups:
            self.open_duplicates_gallery()
        else:
            # clear groups after all dups deleted 
            self.last_dups_groups = []
            QMessageBox.information(self, t("info_done"), t("info_dups_all_gone"))
            self.show_calendar_from_gallery()

    def force_rescan_dups(self):
        self._dups_stale = False  # clear stale on rescan
        self.last_dups = None
        self.last_dups_groups = []  # clear groups too
        if self.dup_thread and self.dup_thread.isRunning():
            _old = self.dup_thread
            self.dup_thread = None
            _old.stop()
            if _old.isRunning():
                logger.warning("force_rescan: dup thread didn't stop, "
                               "waiting 10s more")
                if not _old.wait(10000):
                    logger.error("dup thread won't die, terminating")
                    _old.terminate()
                    _old.wait(2000)
        self.change_view_mode(self.combo_view_mode.currentIndex())

    # ---- shortcuts / drag & drop
    def setup_shortcuts(self):
        # QShortcut -> QAction refactor. Actions are stored in
        # self._actions (dict) so the Python wrapper cannot be GC'd --
        # same invariant, just moved from closure to registry.
        # Live-rebind: see rebind_hotkeys().
        self._actions = {}
        self._bind_app_action("undo",         self.undo)
        self._bind_app_action("redo",         self.redo)
        self._bind_app_action("redo_alt",     self.redo)
        self._bind_app_action("copy",         self._on_copy_action)
        self._bind_app_action("cut",          self.cut_selected_files)
        self._bind_app_action("paste",        self.paste_files)
        self._bind_app_action("delete",       self._on_delete_action)
        self._bind_app_action("select_all",   self._on_select_all_action)
        self._bind_app_action("assign_event", self.assign_event_current)
        self._bind_app_action("remove_event", self.remove_selected_from_event)
        for _n in range(0, 6):
            self._bind_app_action(
                f"rating_{_n}",
                functools.partial(self._on_rating_action, _n))
        # Space plays/pauses the slideshow from the viewer. It is bound as a
        # widget-context action so it never steals Space from text fields.
        self._space_action = QAction("Slideshow", self.image_viewer)
        self._space_action.setShortcut(QKeySequence(Qt.Key.Key_Space))
        self._space_action.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._space_action.triggered.connect(self.toggle_slideshow)
        self.image_viewer.addAction(self._space_action)
        self.image_viewer.rebind_hotkeys(self.config)

    def _bind_app_action(self, action_id, slot):
        """create or replace an ApplicationShortcut QAction.
        Stored in self._actions[action_id]. Shortcut resolved from
        config via _resolved_hotkey.
        """
        key = _resolved_hotkey(self.config, action_id)
        # (U2a): setText -- the same QAction is later
        # added to the Edit menu; without text those
        # entries showed as blank lines.
        _label = t(HOTKEY_ACTIONS[action_id]["label"])
        act = QAction(_label, self)
        if key:
            act.setShortcut(QKeySequence(key))
        # (U2a): always set ApplicationShortcut context,
        # even if key is empty (rebind_hotkeys() later sets
        # a shortcut but would leave WindowShortcut default).
        act.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
        act.triggered.connect(slot)
        self.addAction(act)
        self._actions[action_id] = act

    def rebind_hotkeys(self):
        """re-apply shortcuts from config without restart.
        Actions are NOT recreated -- only setShortcut is updated, so
        menubar references (self._actions) stay valid.
        """
        for aid, act in self._actions.items():
            key = _resolved_hotkey(self.config, aid)
            act.setShortcut(QKeySequence(key) if key else QKeySequence())
        self.image_viewer.rebind_hotkeys(self.config)

    def _on_copy_action(self):
        """dispatch Ctrl+C by current stack widget.
        Gallery (4) -> copy_selected_files; Viewer (5) -> copy_current.
        Other stacks -> no-op (no toast; keep quiet).
        (U1a): forward to text widgets and modal guard.
        ApplicationShortcut would otherwise swallow Ctrl+C in
        QLineEdit / QTextEdit / QPlainTextEdit / QTextBrowser.
        """
        if _dispatch_forward_text("copy"):
            return
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        idx = self.stack.currentIndex()
        if idx == 4:
            self.copy_selected_files()
        elif idx == 5:
            self.image_viewer.copy_current()

    def _on_delete_action(self):
        """dispatch Del by current stack widget.
        Gallery (4) -> delete_selected_files (has @_busy_guard +
        _guard_scan internally); Viewer (5) -> delete_current.
        (U1b): text-forward + modal guard.
        (U5b): _guard_scan on stack 5 too (previously
        Viewer bypassed F17 scan protection).
        """
        if _dispatch_forward_text("delete"):
            return
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        idx = self.stack.currentIndex()
        if idx == 4:
            self.delete_selected_files()
        elif idx == 5:
            if self._guard_scan():
                return
            self.image_viewer.delete_current()

    # ---- search focus
    def _focus_gallery_search(self):
        """Ctrl+F: jump to the gallery search box from anywhere."""
        if self.stack.currentIndex() != 4:
            self.open_all_media()
        try:
            self.gallery_view.filter_bar.focus_search()
        except Exception as e:
            logger.debug(f"search focus failed: {e}")

    # ---- GPS backfill
    def _start_gps_backfill(self):
        """Read EXIF GPS for files without coordinates, entirely off-thread.

        The map is the only consumer, so this starts when the map is opened
        instead of competing with an import. Every write is batched: a
        commit per file held the SQLite writer lock for minutes on a large
        library and made the whole application feel stuck.
        """
        if getattr(self, "_gps_job_running", False):
            return
        self._gps_job_running = True
        self._gps_cancel = threading.Event()
        store = self.store

        def _work():
            todo = []
            try:
                offset = 0
                while not self._gps_cancel.is_set():
                    rows = store.query_files(limit=5000, offset=offset)
                    if not rows:
                        break
                    for r in rows:
                        p = r.get("path") or ""
                        if r.get("gps_lat") is None and not is_video_path(p):
                            todo.append(p)
                    offset += len(rows)
                    if len(rows) < 5000:
                        break
            except Exception:
                logger.exception("gps backfill scan failed")
                self._gps_job_running = False
                return
            total = len(todo)
            if not total:
                self._gps_job_running = False
                self.gps_backfill_finished.emit(0)
                return
            batch = []
            found = 0
            try:
                for i, path in enumerate(todo):
                    if self._gps_cancel.is_set():
                        break
                    try:
                        gps = read_exif_gps(path)
                    except Exception:
                        gps = None
                    if gps:
                        batch.append((path, gps[0], gps[1],
                                      gps[2] if len(gps) > 2 else None))
                        found += 1
                    if len(batch) >= 200:
                        store.set_gps_many(batch)
                        batch = []
                        self.gps_backfill_progress.emit(i + 1, total)
                if batch:
                    store.set_gps_many(batch)
            except Exception:
                logger.exception("gps backfill failed")
            finally:
                self._gps_job_running = False
                self.gps_backfill_finished.emit(found)

        threading.Thread(target=_work, name="gps-backfill",
                         daemon=True).start()
        logger.info("gps backfill started")

    # ---- onboarding
    def start_tutorial(self, welcome=True):
        """Run the guided tour (from the welcome card or Help)."""
        try:
            # The tour spotlights Add folder, All Media and the calendar. From
            # Help those widgets are hidden, so switch home first.
            self.show_calendar_home()
            QApplication.processEvents()
            if getattr(self, "_tour", None) is not None:
                self._tour.deleteLater()
                self._tour = None
            steps = build_tour_steps(self)
            self._tour = OnboardingOverlay(self, steps)
            self._tour.finished.connect(self._on_tour_finished)
            self._tour.setGeometry(self.rect())
            self._tour.show()
            self._tour.raise_()
            self._tour.setFocus()
        except Exception:
            logger.exception("tutorial failed to start")

    def _on_tour_finished(self, dont_show):
        if dont_show:
            self.config["tutorial_done"] = True
            self._save_config_timer.start()
        self._tour = None

    def maybe_show_welcome(self):
        """Offer the tour once, on a first run, and never nag again."""
        if self.config.get("tutorial_done"):
            return
        if self.config.get("tutorial_declined"):
            return
        # QMessageBox is rebound to a metaclass shim in this module, so a
        # three-button dialog has to come from the real Qt class.
        box = _RealQMessageBox(self)
        box.setIcon(_RealQMessageBox.Icon.Question)
        box.setWindowTitle(t("welcome_title"))
        box.setText(t("welcome_body"))
        box.setInformativeText(t("welcome_body2"))
        btn_tour = box.addButton(t("welcome_start"), _RealQMessageBox.ButtonRole.AcceptRole)
        btn_later = box.addButton(t("welcome_later"), _RealQMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_tour)
        box.exec()
        if box.clickedButton() is btn_tour:
            self.start_tutorial()
        else:
            self.config["tutorial_declined"] = True
            self._save_config_timer.start()

    # ---- map
    def open_map(self):
        """Switch to the offline map of geotagged photos."""
        try:
            self._snapshot_calendar_state()
        except Exception:
            pass
        self._set_nav("map")
        self.stack.setCurrentIndex(6)
        self.cal_toolbar_widget.hide()
        try:
            self.map_view.activate()
        except Exception:
            logger.exception("open_map failed")
        # GPS is only needed here, so the first map visit triggers it. The
        # read runs in a worker; the map refreshes when it finishes.
        if not getattr(self, "_gps_job_running", False):
            if not self.map_view._points:
                self._start_gps_backfill()

    def _on_gps_backfill_done(self, found):
        if found:
            self.statusBar().showMessage(
                t("map_gps_found", n=int(found)), 4000)
            if self.stack.currentIndex() == 6:
                self.map_view.reload_points()

    def open_photo_from_map(self, path):
        """Open a single photo, remembering the map viewport for Esc."""
        if not path or not os.path.exists(path):
            return
        self._remember_map_viewport()
        self.open_full_image(path, [path], preserve_origin=True)

    def open_photos_from_map(self, paths, first):
        """Open a whole cluster as the viewer playlist."""
        paths = [p for p in (paths or []) if p and os.path.exists(p)]
        if not paths:
            return
        self._remember_map_viewport()
        self.open_full_image(first if first in paths else paths[0], paths,
                             preserve_origin=True)

    def _remember_map_viewport(self):
        self._viewer_origin = "map"
        try:
            self._map_viewport = self.map_view.viewport_state()
        except Exception:
            self._map_viewport = None

    # ---- album export
    def export_album(self, paths=None, title=None):
        """Export the current selection (or scope) as an HTML/PDF album."""
        if getattr(self, "_busy", False):
            self.statusBar().showMessage(t("status_busy"), 3000)
            return
        if paths is None:
            try:
                paths = self.gallery_view.get_selected_paths()
            except Exception:
                paths = []
            if not paths:
                paths = list(self.gallery_view.current_files or [])
        paths = [p for p in (paths or []) if os.path.exists(p)]
        if not paths:
            msg_info(self, t("info_done"), t("album_error_no_images"))
            return
        dlg = AlbumExportDialog(paths, title or t("album_title_default"),
                                self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        opts = dlg.build_options()
        if opts is None:
            return
        self._album_paths = list(paths)
        self._album_opts = opts
        self._album_exporter = AlbumExporter(self.store, self)
        self._album_exporter.progressChanged.connect(self._on_album_progress)
        self._album_exporter.finished.connect(self._on_album_done)
        self._album_exporter.failed.connect(self._on_album_failed)
        self.statusBar().showMessage(t("album_started"), 4000)
        try:
            self._album_overlay = ScanProgressDialog(self)
            self._album_overlay.btn_cancel.hide()
            self._album_overlay.set_heading(
                t("album_export"), t("album_started"))
            self._album_overlay.bar.setRange(0, 0)
            self._album_overlay.show()
            self._album_overlay.raise_()
        except Exception:
            self._album_overlay = None
        if opts.pdf:
            self._album_exporter.export_pdf(paths, opts)
        else:
            self._album_exporter.export_html(paths, opts)

    def _on_album_progress(self, done, total, stage):
        try:
            overlay = getattr(self, "_album_overlay", None)
            if overlay is not None:
                overlay.set_progress(done, total)
                overlay.lbl.setText(str(stage or ""))
            self.progress_bar.setVisible(True)
            self.progress_bar.setRange(0, max(1, total))
            self.progress_bar.setValue(done)
            self.statusBar().showMessage(f"{stage} {done}/{total}")
        except Exception:
            pass

    def _close_album_overlay(self):
        overlay = getattr(self, "_album_overlay", None)
        self._album_overlay = None
        if overlay is not None:
            try:
                overlay.close()
                overlay.deleteLater()
            except Exception:
                pass

    def _on_album_done(self, output_path):
        self._close_album_overlay()
        try:
            self.progress_bar.setVisible(False)
            self.progress_bar.setRange(0, 100)
        except Exception:
            pass
        self.statusBar().showMessage(t("album_done"), 5000)
        msg_info(self, t("info_done"), t("album_done_body", path=output_path))

    def _on_album_failed(self, message):
        self._close_album_overlay()
        try:
            self.progress_bar.setVisible(False)
        except Exception:
            pass
        msg_error(self, t("error_title"), str(message))

    # ---- photo editor
    def reset_crop_paths(self, paths):
        paths = [p for p in (paths or []) if p]
        if not paths:
            return
        if self.store.reset_crop(paths):
            self.gallery_view.refresh_edits(paths)
            try:
                clear_calendar_pixmap_cache()
                _invalidate_quad_cache_async(self.config.get("cache_dir"))
            except Exception:
                pass
            self.statusBar().showMessage(
                t("status_crop_reset", n=len(paths)), 3000)

    def open_photo_editor(self, paths):
        """Batch-capable non-destructive colour editor."""
        from .features.photo_edit import PhotoEditDialog
        paths = [p for p in (paths or []) if p]
        if not paths:
            return
        try:
            dlg = PhotoEditDialog(self.store, paths, self)
            dlg.applied.connect(
                lambda ps, _values: self.gallery_view.refresh_edits(ps))
            dlg.exec()
        except Exception:
            logger.exception("photo editor failed to open")

    # ---- slideshow
    def _set_slideshow_ui(self, active):
        try:
            self.image_viewer.set_slideshow_active(active)
            self.cal_toolbar_widget.setVisible(not active)
            if active:
                self._ss_was_fullscreen = self.isFullScreen()
                self._ss_saved_geometry = self.saveGeometry()
                self._ss_saved_state = self.windowState()
                try:
                    self.menuBar().hide()
                except Exception:
                    pass
                self.nav_bar.hide()
                self.statusBar().hide()
                self.image_viewer.setStyleSheet(
                    "background: #000; border: none;")
                if not self.isFullScreen():
                    # True fullscreen hides the window frame, so only the
                    # photo remains on the monitor.
                    self.showFullScreen()
            else:
                self.nav_bar.show()
                self.statusBar().show()
                try:
                    self.menuBar().show()
                except Exception:
                    pass
                if not getattr(self, "_ss_was_fullscreen", False):
                    # Restore the exact pre-slideshow state in one repaint.
                    # showMaximized() here produced a visible "small window"
                    # frame before Qt settled on the final size.
                    self.setUpdatesEnabled(False)
                    try:
                        state = getattr(self, "_ss_saved_state", None)
                        if state is not None:
                            self.setWindowState(state)
                        geometry = getattr(self, "_ss_saved_geometry", None)
                        if geometry is not None:
                            self.restoreGeometry(geometry)
                        self.show()
                    finally:
                        self.setUpdatesEnabled(True)
                self.apply_styles()
                self.image_viewer.setStyleSheet("")
                self.image_viewer.update_theme()
            self.image_viewer.slideshow_controls.raise_()
        except Exception as e:
            logger.debug(f"_set_slideshow_ui failed: {e}")

    def _on_slideshow_progress(self, index, total):
        try:
            self.image_viewer.slideshow_controls.set_counter(index, total)
        except Exception as e:
            logger.debug(f"slideshow counter failed: {e}")

    def _on_slideshow_preload(self, path):
        """Render the next photo small, so the transport can show it."""
        try:
            if not path or self.store is None:
                return
            img = render_image(self.store, path, 96, "fill")
            self.image_viewer.slideshow_controls.set_next_preview(path, img)
        except Exception as e:
            logger.debug(f"slideshow preload failed: {e}")

    def _on_slideshow_interval(self, seconds):
        try:
            self.slideshow.set_interval(seconds)
            self.config["slideshow_interval"] = int(seconds)
            self._save_config_timer.start()
        except Exception as e:
            logger.debug(f"slideshow interval failed: {e}")

    def toggle_slideshow(self):
        """Start or pause the slideshow for whatever is on screen."""
        if self.stack.currentIndex() != 5:
            # From a gallery: open the current item first, then play.
            paths = []
            try:
                paths = list(self.gallery_view.get_selected_items() or [])
            except Exception:
                paths = []
            if not paths:
                self.statusBar().showMessage(t("slideshow_need_selection"), 4000)
                return
            fp = paths[0].data(ROLE_FILEPATH) if hasattr(paths[0], "data") else None
            if not fp:
                return
            self.open_full_image(fp, self.gallery_view.current_files)
            QTimer.singleShot(120, self._start_slideshow_from_viewer)
            return
        if self.slideshow.is_playing:
            self.slideshow.pause()
        elif self.slideshow.is_active:
            self.slideshow.resume()
        else:
            # After Stop (Esc or the close button) the session is gone but
            # the file list is still known, so start it again from here.
            self._start_slideshow_from_viewer()

    def _start_slideshow_from_viewer(self):
        files = list(self.image_viewer.files)
        if not files:
            return
        self.slideshow.set_files(files)
        self.slideshow.set_interval(
            self.config.get("slideshow_interval", 5))
        try:
            self.image_viewer.slideshow_controls.set_interval_value(
                self.slideshow.interval)
        except Exception:
            pass
        self.slideshow.start(max(0, self.image_viewer.current_index))

    def stop_slideshow(self):
        try:
            self.slideshow.stop()
        except Exception as e:
            logger.debug(f"stop_slideshow failed: {e}")

    # ---- ratings
    def _rating_targets(self):
        """Files the next rating keystroke applies to.

        In the viewer that is the current file; in a gallery it is the
        whole selection, matching how delete/copy already behave.
        """
        try:
            if self.stack.currentIndex() == 5:
                cur = self.image_viewer.current_file()
                return [cur] if cur else []
            if self.stack.currentIndex() == 4:
                items = self.gallery_view.get_selected_items() or []
                return [it.data(ROLE_FILEPATH) for it in items
                        if it is not None and it.data(ROLE_FILEPATH)]
        except Exception as e:
            logger.debug(f"_rating_targets failed: {e}")
        return []

    def _on_rating_action(self, value):
        """Assign (or clear) a 1-5 star rating on the current selection."""
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser)):
            # The QAction consumes a plain digit before the text widget sees
            # it. Forward an equivalent key event so typing "123" into a
            # search field keeps working on every platform.
            try:
                from PySide6.QtGui import QKeyEvent
                from PySide6.QtCore import QEvent, Qt
                key = Qt.Key.Key_0 + int(value)
                text = str(value)
                QCoreApplication.sendEvent(
                    focus, QKeyEvent(QEvent.Type.KeyPress, key,
                                     Qt.KeyboardModifier.NoModifier, text))
                QCoreApplication.sendEvent(
                    focus, QKeyEvent(QEvent.Type.KeyRelease, key,
                                     Qt.KeyboardModifier.NoModifier, text))
            except Exception as e:
                logger.debug(f"rating key forward failed: {e}")
            return
        if _dispatch_forward_text("rating"):
            return
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        self.apply_rating(value, self._rating_targets())

    def apply_rating(self, value, paths=None):
        """Set a rating and record an undo step (rating is undoable)."""
        paths = list(paths or [])
        if not paths:
            return 0
        try:
            value = max(0, min(5, int(value)))
        except (TypeError, ValueError):
            return 0
        old = self.store.ratings_for(paths)
        changes = {}
        for p in paths:
            changes[p] = (old.get(_canon_path(p), 0), value)
        if all(o == value for o, _n in changes.values()):
            return 0
        self.save_state_for_undo({"rating": changes})
        n = self.store.set_rating(paths, value)
        self._notify_rating_changed(paths)
        if value:
            self.statusBar().showMessage(
                t("status_rating_set", n=n, rating=value), 3000)
        else:
            self.statusBar().showMessage(
                t("status_rating_cleared", n=n), 3000)
        return n

    def _notify_rating_changed(self, paths):
        """Repaint only the affected tiles, not the whole gallery."""
        try:
            self.gallery_view.refresh_ratings(paths)
        except Exception as e:
            logger.debug(f"gallery rating refresh skipped: {e}")
        try:
            if self.stack.currentIndex() == 5:
                self.image_viewer.refresh_rating()
        except Exception as e:
            logger.debug(f"viewer rating refresh skipped: {e}")

    def _on_select_all_action(self):
        """Ctrl+A dispatch. Replaces the QShortcut on
        GalleryWidget. CRITICAL: the stack==4 guard reproduces the
        (NB-05) F10 fix -- without it, Ctrl+A in Settings/Help
        would silently select hidden gallery items. Do not remove
        this check.
        (U1c): text-forward + modal guard.
        """
        if _dispatch_forward_text("select_all"):
            return
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        if self.stack.currentIndex() != 4:
            return
        if self.gallery_view.is_dups_mode:
            self.gallery_view.dup_gallery.select_all()
        else:
            self.gallery_view.list_widget.selectAll()

    # ---- platform / menubar helpers
    def _window_title(self):
        base = t("app_title") + " v2.0"
        if BETA_PLATFORM:
            return base + " " + t("beta_title_suffix")
        return base

    def _build_menubar(self):
        """basic menubar (File / Edit / Settings / Help).

        Edit items reference the SAME QAction objects from
        self._actions (created by setup_shortcuts) -- no ambiguity,
        no double registration. Shortcuts render in the menu
        automatically and live-update on rebind_hotkeys().

        File / Settings / Help items are still local QAction
        objects (Ctrl+O, Ctrl+Q, Ctrl+,, About), kept alive via
        self._menubar_action_refs against PySide6 GC (pattern).
        """
        # NB-69: delete old menubar QActions before recreating them.
        # parent=self, mb.clear() only detaches from the menu - the
        # old QActions stay alive and keep their shortcuts
        # (Ctrl+O, Ctrl+Q, Ctrl+,), so a second _build_menubar on
        # retranslate_ui yields ambiguous shortcuts. Clear shortcut
        # immediately, then deleteLater (C++ cleanup deferred).
        for _old in getattr(self, "_menubar_action_refs", []):
            try:
                _old.setShortcut(QKeySequence())
            except RuntimeError:
                pass
            try:
                _old.deleteLater()
            except RuntimeError:
                pass
        self._menubar_action_refs = []
        # (U2b): refresh labels on retranslate
        for _aid, _act in self._actions.items():
            try:
                _act.setText(t(HOTKEY_ACTIONS[_aid]["label"]))
            except Exception:
                pass
        mb = self.menuBar()
        # [PATCH-1.1-FIX15-P2-5] mb.clear() detaches actions but the
        # QMenu objects (File/Edit/...) stay parented to menuBar.
        # On every retranslate that leaks ~4 QMenu instances.
        for _act in list(mb.actions()):
            try:
                _sub = _act.menu()
                if _sub is not None:
                    _sub.setParent(None)
                    _sub.deleteLater()
            except RuntimeError:
                pass
        mb.clear()

        def _mk(menu, label, slot, shortcut=None):
            a = QAction(label, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
                # [PATCH-1.1-FIX11-NB103] ApplicationShortcut context
                a.setShortcutContext(Qt.ShortcutContext.ApplicationShortcut)
            a.triggered.connect(slot)
            menu.addAction(a)
            self._menubar_action_refs.append(a)
            return a

        # File
        m_file = mb.addMenu(t("menu_file"))
        _mk(m_file, t("toolbar_add_folder"), self.import_folder, "Ctrl+O")
        m_file.addSeparator()
        _mk(m_file, t("btn_album"), self.export_album, "Ctrl+Shift+A")
        m_file.addSeparator()
        _mk(m_file, t("menu_quit"), self.close, "Ctrl+Q")

        # View - the three top-level destinations, so they are reachable
        # from the keyboard and discoverable without the nav bar.
        m_view = mb.addMenu(t("menu_view"))
        _mk(m_view, t("nav_calendar"), lambda: self.switch_tab(0), "Ctrl+1")
        _mk(m_view, t("nav_all_media"), self.open_all_media, "Ctrl+2")
        _mk(m_view, t("nav_map"), self.open_map, "Ctrl+3")
        m_view.addSeparator()
        _mk(m_view, t("btn_slideshow"), self.toggle_slideshow, "Ctrl+L")
        _mk(m_view, t("search_focus"), self._focus_gallery_search, "Ctrl+F")
        _mk(m_view, t("menu_fullscreen"), self.toggle_fullscreen, "F11")

        # Edit -- use shared QActions from self._actions ().
        # Shortcuts rendered by Qt automatically.
        m_edit = mb.addMenu(t("menu_edit"))
        for aid in ("undo", "redo"):
            if aid in self._actions:
                m_edit.addAction(self._actions[aid])
        m_edit.addSeparator()
        for aid in ("copy", "cut", "paste", "delete", "select_all"):
            if aid in self._actions:
                m_edit.addAction(self._actions[aid])
        m_edit.addSeparator()
        for n in range(1, 6):
            _aid = f"rating_{n}"
            if _aid in self._actions:
                m_edit.addAction(self._actions[_aid])
        if "rating_0" in self._actions:
            m_edit.addAction(self._actions["rating_0"])

        # Settings
        m_settings = mb.addMenu(t("menu_settings"))
        _mk(m_settings, t("menu_preferences"),
            lambda: self.switch_tab(2), "Ctrl+,")

        # Help
        m_help = mb.addMenu(t("menu_help"))
        _mk(m_help, t("menu_tutorial"), self.start_tutorial)
        m_help.addSeparator()
        _mk(m_help, t("menu_about"), self._show_about_dialog)

    def _show_about_dialog(self):
        # Enriched About - includes runtime versions so bug reports
        # contain useful diagnostic info without extra questions.
        import platform as _plat
        try:
            import PIL as _pil
            _pil_ver = _pil.__version__
        except Exception:
            _pil_ver = "n/a"
        try:
            import PySide6 as _qt
            _qt_ver = _qt.__version__
        except Exception:
            _qt_ver = "n/a"
        try:
            import cv2 as _cv
            _cv_ver = _cv.__version__
        except Exception:
            _cv_ver = "n/a"
        try:
            import pillow_heif as _ph
            _heif = f"{_ph.__version__} (HEIC enabled)"
        except Exception:
            _heif = "not installed (HEIC disabled)"
        _details = (
            f"Python {sys.version.split()[0]}\n"
            f"PySide6 {_qt_ver}\n"
            f"Pillow {_pil_ver}\n"
            f"OpenCV {_cv_ver}\n"
            f"pillow-heif: {_heif}\n"
            f"Platform: {_plat.system()} {_plat.release()} "
            f"({_plat.machine()})"
        )
        text = t("about_text",
                 version=QApplication.applicationVersion(),
                 details=_details)
        if BETA_PLATFORM:
            text += "\n\n" + t("beta_about_note")
        QMessageBox.about(self, t("app_title"), text)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and event.source() is None:
            event.acceptProposedAction()

    def dropEvent(self, event):
        if event.source() is not None:
            return
        # dropEvent busy
        if getattr(self, "_busy", False):
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        if self.scan_thread and self.scan_thread.isRunning():
            QMessageBox.warning(self, t("title_scan_running"), t("warn_scan_running"))
            return
        if (self.dup_thread and self.dup_thread.isRunning()) or self._scan_in_progress:
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        urls = event.mimeData().urls()
        if urls:
            # NB-140: only trigger a scan for media-file drops; a random
            # .txt / .pdf dropped on the window would otherwise scan the
            # whole parent folder. Multi-URL: first *usable* entry wins
            # (single scan at a time - start_scanning guards duplicates).
            _started = False
            for url in urls:
                if not url.isLocalFile():
                    continue
                path = url.toLocalFile()
                if os.path.isdir(path):
                    self.start_scanning(path)
                    _started = True
                    break
                if os.path.isfile(path) and path.lower().endswith(VALID_EXTS_TUPLE):
                    self.start_scanning(os.path.dirname(path))
                    _started = True
                    break
            if _started:
                event.acceptProposedAction()
            else:
                self.statusBar().showMessage(
                    "Drop a folder or a media file to scan", 3000)

    # ---- viewer callbacks
    def toggle_fullscreen(self):
        """F11: true fullscreen, with a way back to the maximized window."""
        if self._is_fullscreen:
            self.showMaximized()
            self._is_fullscreen = False
        else:
            self.showFullScreen()
            self._is_fullscreen = True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The tour overlay is a plain child widget, so it only follows the
        # window if somebody re-applies its geometry.
        tour = getattr(self, "_tour", None)
        if tour is not None:
            try:
                tour.setGeometry(self.rect())
                tour.raise_()
            except RuntimeError:
                self._tour = None
        overlay = getattr(self, "_scan_dialog", None)
        if overlay is not None:
            try:
                overlay.setGeometry(self.rect())
                overlay.raise_()
            except RuntimeError:
                self._scan_dialog = None

    def _on_viewer_back(self):
        # rebuild dup gallery if needed (files may have been deleted/rotated in viewer)
        if self.stack.currentIndex() != 5:
            return
        self.stop_slideshow()
        if self._viewer_origin == "map":
            self._viewer_origin = None
            self.stack.setCurrentIndex(6)
            self._set_nav("map")
            self.cal_toolbar_widget.hide()
            try:
                self.map_view.restore_viewport(self._map_viewport)
            except Exception:
                pass
            return
        if self.current_gallery_context == "ALL_DUPLICATES":
            # clear stale rebuild flag - dups path rebuilds independently
            self._gallery_needs_rebuild = False
            # rescan on stale - rotation changed hashes, need fresh scan
            if getattr(self, "_dups_stale", False):
                self._dups_stale = False
                self.last_dups = None
                self.last_dups_groups = []
                self.stack.setCurrentIndex(4)
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(4)
                self.combo_view_mode.blockSignals(False)
                self.change_view_mode(4)
                return
            remaining = self._get_remaining_dups()
            if remaining:
                self.last_dups = remaining
                self.open_duplicates_gallery()
                return
            # all dups gone
            self.last_dups = None
            self.last_dups_groups = []
            self.current_gallery_context = None
            self.stack.setCurrentIndex(0)
            self.combo_view_mode.blockSignals(True)
            self.combo_view_mode.setCurrentIndex(0)
            self.combo_view_mode.blockSignals(False)
            self.change_view_mode(0)
            return
        # rebuild only if needed (delete in viewer)
        if self._gallery_needs_rebuild:
            self._gallery_needs_rebuild = False
            if self.current_gallery_context:
                _mode = ["days", "months", "years", "events", "duplicates"][
                    self.combo_view_mode.currentIndex()]
                if _mode != "duplicates":
                    scroll = self.gallery_view.list_widget.verticalScrollBar().value()
                    self.open_gallery(self.current_gallery_context, _mode)
                    QTimer.singleShot(50, lambda: self.gallery_view.list_widget.verticalScrollBar().setValue(scroll))
                    return
        self.stack.setCurrentIndex(4)

    def on_file_rotated_viewer(self, filepath):
        # invalidate thumb cache on rotate - mtime preserved, so key may match
        try:
            cache_path = get_cache_path(filepath, self.config["cache_dir"])
            if cache_path and cache_path.exists():
                cache_path.unlink(missing_ok=True)
        except OSError:
            pass
        # quad-cache keyed on mtime_ns (preserved on rotate) - won't
        # self-invalidate. Clear q_*.jpg off the UI thread.
        _invalidate_quad_cache_async(self.config.get("cache_dir"))
        try:
            clear_calendar_pixmap_cache()
        except Exception:
            pass
        item = self.gallery_view.list_widget._file_to_item.get(filepath)
        if item:
            item.setIcon(QIcon())
            self.gallery_view.list_widget.update_thumbnail_for_file(filepath)
        # The model/view gallery keeps its own pixmap cache; without this the
        # tile (and its hover highlight) keeps showing pre-edit pixels.
        try:
            self.gallery_view.refresh_edits([filepath])
        except Exception as e:
            logger.debug(f"gallery edit refresh failed: {e}")
        try:
            self.calendar_view.invalidate_data_cache()
        except Exception:
            pass
        # Rotation/crop are database edits; the original bytes (and therefore
        # duplicate hashes) are unchanged, so do not mark duplicates stale.

    def on_file_deleted_viewer(self, filepath, trash_path=None):
        # don't reset stale on delete - _on_viewer_back must rescan after rotate
        self.save_state_for_undo({"trash": [(trash_path, filepath)] if trash_path else []})
        # [PATCH-1.1-FIX11-NB126] Only remove the deleted file from
        # dup groups. Survivors may still be duplicates of each other.
        if self.last_dups:
            _cal_dups = self.duplicates.get(self.current_cal_name, set())
            _cal_dups.discard(filepath)
            for _h, _grp in list(self.last_dups.items()):
                if filepath in _grp:
                    _grp.remove(filepath)
                    if len(_grp) <= 1:
                        for _fp in _grp:
                            _cal_dups.discard(_fp)
                        self.last_dups.pop(_h, None)
                    break
        self._purge_path_everywhere(filepath)
        self.save_json()
        self.gallery_view.list_widget.remove_item_by_filepath(filepath)
        # stay in viewer - do not pull user out of fullscreen viewer
        if self.stack.currentIndex() == 5:
            if self.current_gallery_context == "ALL_DUPLICATES" and self.last_dups:
                self.last_dups = self._get_remaining_dups()
            else:
                # always flag rebuild - previously skipped when
                # _dups_stale=True, but that left a ghost item in
                # raw_grouped_data visible after sort change.
                # _on_viewer_back dup-path uses change_view_mode(4) which
                # rebuilds anyway, so this doesn't cause double work.
                self._gallery_needs_rebuild = True
                self.last_dups = None
                self.last_dups_groups = []
            return
        if self.current_gallery_context == "ALL_DUPLICATES":
            self.last_dups = self._get_remaining_dups()
            if self.last_dups:
                self.open_duplicates_gallery()
            else:
                self.stack.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(False)
                self.change_view_mode(0)
        else:
            # clear last_dups too 
            self.last_dups = None
            self.last_dups_groups = []
            if self.current_gallery_context:
                mode = ["days", "months", "years", "events", "duplicates"][self.combo_view_mode.currentIndex()]
                self.open_gallery(self.current_gallery_context, mode)

    @_busy_guard
    def find_missing_files(self):
        """manual cleanup of files that no longer exist on disk.
        Non-destructive by default: shows preview, requires confirmation.
        """
        if self._guard_scan():  # 
            return
        # progress feedback. Previously: os.path.exists scan on a
        # large library (10k+ files on HDD / network drive) froze the
        # window for several seconds with zero UI indication - user
        # thought the app hung. Now: count total upfront (O(lists),
        # no I/O), show determinate progress bar, spin event loop
        # every 200 files to let it paint.
        try:
            _total = sum(len(files) for cal in self.calendars.values()
                         for files in cal.values())
            _total += sum(len(files) for files in self.categories.values())
        except Exception:
            _total = 0
        if _total == 0:
            msg_info(self, t("info_done"), t("info_no_missing_files"))
            return
        self.progress_bar.setRange(0, _total)
        self.progress_bar.setFormat("%v / %m")
        self.progress_bar.show()
        self.statusBar().showMessage(t("status_finding_missing"))
        _process_ui()
        _processed = 0
        report = {}
        for cal_name, cal_data in self.calendars.items():
            missing = []
            for date, files in cal_data.items():
                for f in files:
                    if not os.path.exists(f):
                        missing.append(f)
                    _processed += 1
                    if _processed % 200 == 0:
                        self.progress_bar.setValue(_processed)
                        _process_ui()
            if missing:
                report[cal_name] = missing
        # also scan categories
        cat_missing = []
        for cat_files in self.categories.values():
            for f in cat_files:
                if not os.path.exists(f):
                    cat_missing.append(f)
                _processed += 1
                if _processed % 200 == 0:
                    self.progress_bar.setValue(_processed)
                    _process_ui()
        self.progress_bar.setValue(_total)
        # sentinel key avoids collision with a calendar named "Categories"
        # [PATCH-1.1-FIX11-NB137] structured report, no sentinel collision
        if not report and not cat_missing:
            self.progress_bar.hide()
            self.progress_bar.setRange(0, 100)
            self.statusBar().clearMessage()
            msg_info(self, t("info_done"), t("info_no_missing_files"))
            return
        # found some - hide progress before confirm dialog
        self.progress_bar.hide()
        self.progress_bar.setRange(0, 100)
        self.statusBar().clearMessage()
        total = sum(len(m) for m in report.values()) + len(cat_missing)
        lines = [f"  - {cal}: {len(missing)}"
                 for cal, missing in report.items()]
        if cat_missing:
            lines.append(f"  - Categories: {len(cat_missing)}")
        msg = t("confirm_clean_missing", total=total) + "\n\n" + "\n".join(lines)
        # [PATCH-1.1-FIX2-04b]
        # Ask user: Relink or Remove?
        _relink_reply = QMessageBox.question(
            self, t("title_relink"), t("confirm_relink"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            defaultButton=QMessageBox.StandardButton.Yes)
            
        if _relink_reply == QMessageBox.StandardButton.Yes:
            new_folder = QFileDialog.getExistingDirectory(
                self, t("relink_select_folder"))
            if new_folder:
                # Perform relink
                _processed_relink = 0
                _mapping = {}
                _missing_files = set()
                _all_missing_lists = list(report.values()) + [cat_missing]
                for missing_list in _all_missing_lists:
                    for old_path in missing_list:
                        _missing_files.add(os.path.basename(old_path))
                
                # [PATCH-1.1-FIX15-A2] collect ALL candidates per
                # basename. If a basename has >1 match, skip it -
                # relinking to an arbitrary one risks pointing the
                # calendar at a foreign file.
                _found_names = {}
                for root, dirs, files in os.walk(new_folder):
                    for f in files:
                        if f in _missing_files:
                            _found_names.setdefault(f, []).append(
                                os.path.join(root, f))

                _ambiguous_count = 0
                _seen_targets = set()
                for missing_list in _all_missing_lists:
                    for old_path in missing_list:
                        _filename = os.path.basename(old_path)
                        _cands = _found_names.get(_filename, [])
                        if len(_cands) == 1:
                            _target = _cands[0]
                            if _target in _seen_targets:
                                _ambiguous_count += 1
                                continue
                            _seen_targets.add(_target)
                            _mapping[old_path] = _target
                        elif len(_cands) > 1:
                            _ambiguous_count += 1
                            
                if _mapping:
                    self.save_state_for_undo()
                    # Update calendars
                    for cal_data in self.calendars.values():
                        for d in list(cal_data.keys()):
                            new_list = []
                            for f in cal_data[d]:
                                if f in _mapping:
                                    new_list.append(_mapping[f])
                                    _processed_relink += 1
                                else:
                                    new_list.append(f)
                            cal_data[d] = new_list
                    # Update categories
                    for cat_files in self.categories.values():
                        for i, f in enumerate(cat_files):
                            if f in _mapping:
                                cat_files[i] = _mapping[f]
                    # Update duplicates
                    for dup_set in self.duplicates.values():
                        _new_dups = set()
                        for f in dup_set:
                            if f in _mapping:
                                _new_dups.add(_mapping[f])
                            else:
                                _new_dups.add(f)
                        dup_set.clear()
                        dup_set.update(_new_dups)
                        
                    self.last_dups = None
                    self.last_dups_groups = []
                    self._dups_stale = False
                    self.save_json()
                    # Persist before the views re-query SQLite, otherwise the gallery
                    # is rebuilt from the pre-undo library.
                    self._save_timer.stop()
                    self._do_save_json(force=True)
                    self.refresh_all_views()
                    _msg = t("relink_success", n=_processed_relink)
                    if _ambiguous_count:
                        _msg += " " + t(
                            "relink_ambiguous",
                            n=_ambiguous_count)
                    msg_info(self, t("info_done"), _msg)
                    return
                else:
                    msg_info(self, t("error_title"),
                             t("status_no_matching_files"))
                    return
            else:
                return # User cancelled folder selection

        # If No to relink, proceed with standard removal
        reply = QMessageBox.question(
            self, t("title_clean_missing"), msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        # re-check existence right before purge - drive may have
        # reconnected while the dialog was open.
        # (P1): also require parent accessible. If external drive
        # disconnected between dialog and purge, os.path.exists False
        # for EVERY file -> all_missing = all files -> calendar purged.
        # Undo exists but user may not realize what happened.
        all_missing = []
        for missing in list(report.values()) + [cat_missing]:
            for f in missing:
                if os.path.exists(f):
                    continue
                _p = os.path.dirname(f) or "."
                try:
                    _p_ok = (os.path.isdir(_p)
                             and os.access(_p, os.R_OK))
                except OSError:
                    _p_ok = False
                if _p_ok:
                    all_missing.append(f)
        if not all_missing:
            msg_info(self, t("info_done"), t("info_no_missing_files"))
            return
        self.save_state_for_undo()
        # use real removed count (deduplicated by set inside purge)
        removed = self._purge_specific_paths(all_missing)
        self.last_dups = None
        self.last_dups_groups = []
        self._dups_stale = False
        self.save_json()
        # Persist before the views re-query SQLite, otherwise the gallery
        # is rebuilt from the pre-undo library.
        self._save_timer.stop()
        self._do_save_json(force=True)
        self.refresh_all_views()
        self.statusBar().showMessage(
            t("status_cleaned_missing", n=removed), 5000)
    @staticmethod
    def _db_backup_stats(db_path):
        """(path_count, calendar_count) of a snapshot DB, or None."""
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                p = con.execute("SELECT COUNT(*) FROM calendar_files").fetchone()[0]
                c = con.execute("SELECT COUNT(*) FROM calendars").fetchone()[0]
                return int(p), int(c)
            finally:
                con.close()
        except Exception as e:
            logger.debug(f"backup stats failed for {db_path}: {e}")
            return None

    def _reload_from_store(self):
        """Push the persisted library back into the in-memory state."""
        st = self.store.read_state()
        self.calendars = st.get("calendars") or {}
        self.duplicates = st.get("duplicates") or {}
        self.categories = st.get("categories") or {}
        self.priority = _sanitize_priority_list(
            st.get("priority") or list(DEFAULT_PRIORITY))
        if platform.system() == "Linux":
            self.priority = [p for p in self.priority if p != PRIO_CTIME]
            if not self.priority:
                self.priority = [p for p in DEFAULT_PRIORITY if p != PRIO_CTIME]
        if not self.calendars:
            self.calendars = {DEFAULT_CALENDAR_NAME: {}}
        if self.current_cal_name not in self.calendars:
            self.current_cal_name = next(iter(self.calendars))
        self.duplicates.setdefault(self.current_cal_name, set())
        self.last_dups = None
        self.last_dups_groups = []
        self._dups_stale = False

    def restore_from_backup(self):
        """Restore the library from a snapshot.

        Offers both v2 database snapshots (preferred: they carry ratings,
        crops and rotations) and legacy v1 JSON backups, which are
        imported. Restoring is destructive, so it is undoable and always
        confirmed.
        """
        if self._guard_scan():
            return
        db_backups = self.store.list_backups()
        json_backups = sorted(BACKUP_DIR.glob("calendar_data_*.json"),
                              reverse=True)
        if not db_backups and not json_backups:
            msg_info(self, t("info_done"), t("info_no_backups"))
            return
        items, sources = [], []
        for b in list(reversed(db_backups))[:20]:
            stats = self._db_backup_stats(b)
            if stats:
                items.append(t("backup_item_v2", name=b.stem, files=stats[0],
                               calendars=stats[1]))
            else:
                items.append(b.stem)
            sources.append(("db", b))
        for b in json_backups[:20]:
            try:
                count = _count_files_in_json(str(b))
            except Exception:
                count = -1
            items.append(t("backup_item_v1", name=b.stem, files=count))
            sources.append(("json", b))
        choice, ok = QInputDialog.getItem(
            self, t("title_restore_backup"),
            t("label_restore_backup"), items, 0, False)
        if not ok or not choice:
            return
        try:
            kind, src_path = sources[items.index(choice)]
        except (ValueError, IndexError):
            return
        reply = QMessageBox.question(
            self, t("confirm_overwrite"),
            t("confirm_restore_body", name=src_path.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return

        if kind == "db":
            self.save_state_for_undo()
            if not self.store.restore_from_file(src_path):
                msg_error(self, t("error_title"), t("error_restore_invalid"))
                return
            try:
                self._reload_from_store()
            except Exception as e:
                msg_error(self, t("error_title"), str(e))
                return
        else:
            try:
                with open(src_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                msg_error(self, t("error_title"), str(e))
                return
            if not isinstance(data, dict):
                msg_error(self, t("error_title"),
                          t("error_restore_invalid"))
                return
            _cal = data.get("calendars", {})
            _dups = data.get("duplicates", {})
            _cats = data.get("categories", {})
            if not isinstance(_cal, dict) or not isinstance(_dups, dict) \
                    or not isinstance(_cats, dict):
                msg_error(self, t("error_title"), t("error_restore_invalid"))
                return
            _dups_converted = {}
            for _dk, _dv in _dups.items():
                try:
                    _dups_converted[_dk] = set(_dv) if _dv is not None else set()
                except (TypeError, ValueError):
                    msg_error(self, t("error_title"), t("error_restore_invalid"))
                    return
            self.save_state_for_undo()
            self.calendars = _cal or {DEFAULT_CALENDAR_NAME: {}}
            self.duplicates = _dups_converted
            self.categories = _cats
            self.priority = _sanitize_priority_list(
                data.get("priority", DEFAULT_PRIORITY))
            if platform.system() == "Linux":
                self.priority = [p for p in self.priority if p != PRIO_CTIME]
                if not self.priority:
                    self.priority = [p for p in DEFAULT_PRIORITY
                                     if p != PRIO_CTIME]
            self.last_dups = None
            self.last_dups_groups = []
            self._dups_stale = False
        try:
            self._sanitize_calendars()
        except Exception as e:
            logger.warning(f"restore: sanitize failed: {e}")
        if (not isinstance(self.current_cal_name, str)
                or self.current_cal_name not in self.calendars):
            self.current_cal_name = next(iter(self.calendars)) \
                if self.calendars else DEFAULT_CALENDAR_NAME
            self.calendars.setdefault(self.current_cal_name, {})
        self.duplicates.setdefault(self.current_cal_name, set())
        self.update_combo()
        try:
            self._rebuild_translatable_widgets()
        except Exception as e:
            logger.warning(f"restore: settings rebuild failed: {e}")
        # Restoring is destructive: write immediately, with the backup
        # question enabled so a failed snapshot can never be silent.
        self._save_timer.stop()
        saved = self._do_save_json(force=True, skip_backup_dialog=False)
        _target_view = self.combo_view_mode.currentIndex()
        QTimer.singleShot(0, lambda: self.change_view_mode(_target_view))
        if saved is not True:
            msg_error(self, t("error_title"), t("error_save_failed"))
            return
        msg_info(self, t("info_done"), t("info_restore_done"))


    def _sanitize_calendars(self):
        """Remove invalid keys/values from all calendars. Returns count removed."""
        # NB-116: dead date_re removed - validation goes through
        # datetime.strptime + roundtrip (see _dt below). G8 flagged.
        removed = 0
        for cal_name in list(self.calendars.keys()):
            # (P1 crash): non-str calendar keys. Corrupted
            # JSON {"calendars": {123: {...}}} passes isinstance
            # checks but crashes later in update_combo ->
            # combo_cal.addItems(calendars.keys()) with TypeError
            # (Qt expects Sequence[str]). Drop them at sanitize
            # time -- update_combo runs right after load_last_session.
            if not isinstance(cal_name, str):
                logger.warning(
                    f"Dropping non-str calendar name {cal_name!r}")
                try:
                    self.calendars.pop(cal_name, None)
                except Exception:
                    pass
                removed += 1
                continue
            cal_data = self.calendars[cal_name]
            if not isinstance(cal_data, dict):
                logger.warning(f"Calendar {cal_name!r} is not a dict, resetting")
                self.calendars[cal_name] = {}
                removed += 1
                continue
            clean = {}
            # [PATCH-1.1-FIX15-A5] cross-date dedupe: a path must appear
            # in only ONE date-list per calendar. Without this,
            # GalleryListWidget._file_to_item gets overwritten and
            # orphan QListWidgetItems remain.
            _global_seen = set()
            for k, v in cal_data.items():
                if not isinstance(k, str):
                    logger.warning(f"Dropping non-str key {k!r} in calendar {cal_name!r}")
                    removed += 1
                    continue
                # validate via strptime (regex passes "2024-99-99")
                # (NB-38): roundtrip check. strptime accepts
                # non-canonical forms like "2024-1-1"; draw_days /
                # draw_months filter by ^\d{4}-\d{2}-\d{2}$, so such
                # entries would silently be invisible in the calendar.
                try:
                    _dt = datetime.datetime.strptime(k, "%Y-%m-%d")
                    if _dt.strftime("%Y-%m-%d") != k:
                        raise ValueError(f"non-canonical date {k!r}")
                except (ValueError, TypeError):
                    logger.warning(f"Dropping invalid date {k!r} in calendar {cal_name!r}")
                    removed += 1
                    continue
                if not isinstance(v, list):
                    logger.warning(f"Dropping non-list value for {k!r}")
                    removed += 1
                    continue
                files = [f for f in v if isinstance(f, str)]
                if len(files) < len(v):
                    removed += len(v) - len(files)
                # [PATCH-1.1-FIX15-A5] dedupe paths across ALL date-lists
                # of this calendar (superset of per-list dedupe).
                _uniq = []
                for _f in files:
                    _ident = path_identity(_f)
                    if _ident in _global_seen:
                        removed += 1
                        continue
                    _global_seen.add(_ident)
                    _uniq.append(_f)
                if _uniq:
                    clean[k] = _uniq
            self.calendars[cal_name] = clean
            # sanitize dups 
            valid_files = {f for files in clean.values() for f in files}
            # duplicates may be non-set from corrupted JSON
            # NB-81: set(_dup_v) on unhashable items (list-of-lists from
            # a manually edited JSON) raised TypeError outside any
            # try/except. Wrap; fallback to empty set with a warning.
            # No data loss - surviving dup paths are re-derived from
            # calendars[cal_name] which is already validated above.
            _dup_v = self.duplicates.get(cal_name)
            if isinstance(_dup_v, set):
                self.duplicates[cal_name] = _dup_v & valid_files
            elif isinstance(_dup_v, (list, tuple)):
                try:
                    _as_set = set(_dup_v)
                    self.duplicates[cal_name] = _as_set & valid_files
                except (TypeError, ValueError) as _de:
                    logger.warning(
                        f"sanitize: dup {cal_name!r} contains "
                        f"unhashable items ({_de}), resetting")
                    self.duplicates[cal_name] = set()
            elif cal_name in self.duplicates:
                logger.warning(
                    f"sanitize: dup {cal_name!r} is "
                    f"{type(_dup_v).__name__}, resetting")
                self.duplicates[cal_name] = set()
        # remove duplicates entries for deleted calendars
        self.duplicates = {k: v for k, v in self.duplicates.items()
                           if k in self.calendars}
        # sanitize categories - null/bad values crash Events view
        try:
            _clean_cats = {}
            _cat_removed = 0
            for _cname, _cfiles in list(self.categories.items()):
                if not isinstance(_cname, str):
                    _cat_removed += 1
                    continue
                if not isinstance(_cfiles, list):
                    logger.warning(
                        f"sanitize: category {_cname!r} is "
                        f"{type(_cfiles).__name__}, dropping")
                    _cat_removed += 1
                    continue
                _valid = [f for f in _cfiles if isinstance(f, str)]
                if len(_valid) < len(_cfiles):
                    _cat_removed += len(_cfiles) - len(_valid)
                _cseen = set()
                _cuniq = []
                for _f in _valid:
                    if _f in _cseen:
                        _cat_removed += 1
                        continue
                    _cseen.add(_f)
                    _cuniq.append(_f)
                _valid = _cuniq
                # (P2): preserve EMPTY events. Previously
                # `if _valid: _clean_cats[...]` dropped empty lists,
                # so a user-created "New event" without any files
                # was silently deleted on next launch.
                # Empty list is valid state - filtering for display
                # happens in draw_events (F5), not here.
                _clean_cats[_cname] = _valid
            self.categories = _clean_cats
            removed += _cat_removed
        except Exception as e:
            # (NB-01): NEVER wipe all categories on exception.
            # A partial failure mid-loop used to leave `self.categories = {}`
            # user's entire event list gone, only recoverable from backup.
            # Better: leave as-is (some invalid entries, but 99%+ valid),
            # then best-effort per-item cleanup. Worst case: stale entries
            # remain, which is far less harmful than wiping.
            logger.warning(
                f"sanitize: categories fix failed: {e}; "
                f"leaving as-is to avoid data loss")
            try:
                for _cname in list(self.categories.keys()):
                    _cv = self.categories.get(_cname)
                    if (not isinstance(_cname, str)
                            or not isinstance(_cv, list)):
                        self.categories.pop(_cname, None)
                    else:
                        self.categories[_cname] = [
                            f for f in _cv if isinstance(f, str)]
            except Exception:
                pass  # leave as-is; partial > wiped
        if removed:
            logger.info(f"Sanitized {removed} invalid entries")
        return removed

    def _purge_paths_bulk(self, paths):
        """Bulk remove paths from all calendars, duplicates and categories."""
        to_remove = set(paths)
        if not to_remove:
            return
        for cal_data in self.calendars.values():
            for d in list(cal_data.keys()):
                cal_data[d] = [f for f in cal_data[d] if f not in to_remove]
                if not cal_data[d]:
                    del cal_data[d]
        for cat_files in self.categories.values():
            cat_files[:] = [f for f in cat_files if f not in to_remove]
        # dup clear in bulk 
        for dup_set in self.duplicates.values():
            dup_set -= to_remove

    def _purge_path_everywhere(self, filepath):
        """Remove a path from every calendar, duplicates set and category. Fix 1.25."""
        for cal_name, cal_data in self.calendars.items():
            for d_str in list(cal_data.keys()):
                if filepath in cal_data[d_str]:
                    cal_data[d_str] = [f for f in cal_data[d_str]
                                        if f != filepath]
                    if not cal_data[d_str]:
                        del cal_data[d_str]
            # no phantom set 
            if cal_name in self.duplicates:
                self.duplicates[cal_name].discard(filepath)
        # drop list in purge - dict not mutated, only inner lists
        # NB-106: full removal via comprehension. list.remove removes
        # only the first occurrence; a corrupted JSON with duplicate
        # paths would leave a stale entry.
        for cat_files in self.categories.values():
            if filepath in cat_files:
                cat_files[:] = [f for f in cat_files if f != filepath]

    def keyPressEvent(self, event):
        """Window-level Escape fallback.

        Focus can end up on the viewer, the slideshow controls or a toolbar
        button after a slideshow, leaving the gallery view without keyboard
        focus; without this, Esc silently stopped leaving the gallery.
        """
        if (event.key() == Qt.Key.Key_Escape
                and not (event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier)):
            stack = self.stack.currentIndex()
            if stack == 5:
                self._on_viewer_back()
                event.accept()
                return
            if stack == 4:
                self.show_calendar_from_gallery()
                event.accept()
                return
        super().keyPressEvent(event)

    def show_calendar_from_gallery(self):
        self._cal_state = {}
        self._active_tab = 0
        was_dups = (self.combo_view_mode.currentIndex() == 4)
        self.was_in_dups = False
        self.current_gallery_context = None
        if was_dups:
            self.combo_view_mode.blockSignals(True)
            self.combo_view_mode.setCurrentIndex(0)
            self.combo_view_mode.blockSignals(False)
        self.stack.setCurrentIndex(0)
        self._last_non_tab_stack = 0
        self.switch_tab(0)

    # ---- calendar CRUD
    def update_combo(self):
        self.manager_view.update_combo(self.calendars, self.current_cal_name)

    # [PATCH-1.1-FIX2-03]
    def on_cal_changed(self, name):
        if self._guard_scan():
            try:
                cb = self.manager_view.combo_cal
                cb.blockSignals(True)
                cb.setCurrentText(self.current_cal_name)
                cb.blockSignals(False)
            except Exception:
                pass
            return
        # [PATCH-1.1-FIX15-B8] validate name FIRST - do not clear view
        # state (or run a second _guard_scan) when combo re-emits the
        # same value or an invalid one. Second _guard_scan previously
        # duplicated the one at method top.
        if not name or name not in self.calendars or name == self.current_cal_name:
            return
        # Clear stale view state before the actual switch.
        if hasattr(self, "calendar_view"):
            self.calendar_view._pending.clear()
            self.calendar_view.scene_.clear()
        if hasattr(self, "gallery_view") and hasattr(self.gallery_view, "list_widget"):
            self.gallery_view.list_widget.clear_all()
            self.gallery_view.list_widget._pending.clear()
        self._reset_bg_progress()  # [PATCH-1.1-FIX9b]
        # [PATCH-1.1-FIX15-B8] drop cross-calendar gallery context so
        # refresh_all_views() cannot reopen a stale gallery context in
        # the new calendar.
        self.current_gallery_context = None
        self._last_non_tab_stack = 0
        # [PATCH-1.1-FIX3-D]
        self.current_cal_name = name
        self.duplicates.setdefault(self.current_cal_name, set())
        self.last_dups = None
        self.last_dups_groups = []
        self.save_json()
        # Check this new calendar for missing files
        if self.config.get("ask_relink_on_startup", True):
            QTimer.singleShot(500, self._check_startup_missing)
        # Don't force a tab switch: user may be on Manage or Settings.
        # When they click Calendar, switch_tab(0) will refresh the view.

    def create_calendar(self):
        # NB-55: match rename/clear/delete_calendar, which all guard
        # against mid-scan CRUD. Without this, current_cal_name changes
        # while scan writes to captured _scan_cal_name -> user sees
        # empty new calendar after merge (files landed in old one).
        if self._guard_scan():
            return
        name, ok = QInputDialog.getText(self, t("title_new_calendar"), t("label_calendar_name"))
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.calendars:
            # create_cal conflict 
            msg_warning(self, t("error_title"), t("error_name_exists", name=name))
            self.statusBar().showMessage(t("error_name_exists", name=name), 3000)  # status after conflict cal 
            return
        self.save_state_for_undo()
        self.calendars[name] = {}
        self.duplicates[name] = set()
        self.current_cal_name = name
        self.last_dups = None
        self.update_combo()
        self.change_view_mode(self.combo_view_mode.currentIndex())
        self.save_json()

    def rename_calendar(self):
        if self._guard_scan():  # 
            return
        old = self.current_cal_name
        new, ok = QInputDialog.getText(
            self, t("title_rename_calendar"),
            t("label_rename_calendar", old=old), text=old)
        if not ok:
            return
        # strip early 
        new = new.strip()
        if not new or new == old:
            return
        if new in self.calendars:
            # rename_cal conflict 
            msg_warning(self, t("error_title"), t("error_name_exists", name=new))
            self.statusBar().showMessage(t("error_name_exists", name=new), 3000)  # status after conflict rename cal 
            return
        self.save_state_for_undo()
        self.calendars[new] = self.calendars.pop(old)
        # defensive - old may be missing from duplicates if loaded
        # from corrupted/legacy JSON where _sanitize didn't fill it
        self.duplicates[new] = self.duplicates.pop(old, set())
        self.current_cal_name = new
        self.last_dups = None
        self.last_dups_groups = []
        self.update_combo()
        self.save_json()

    def export_calendar(self):
        if not self.calendars[self.current_cal_name]:
            # NB-101: silent no-op was confusing. Tell the user.
            msg_info(self, t("info_done"), t("error_calendar_empty"))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, t("title_save_calendar"),
            f"{self.current_cal_name}.json", "JSON (*.json)")
        if path:
            try:
                _atomic_write_json(
                    path, self.calendars[self.current_cal_name])
                self.statusBar().showMessage(
                    t("info_done"), 2000)
            except Exception as e:
                logger.error(f"export_calendar failed: {e}")
                msg_error(self, t("error_title"),
                          t("error_save_failed"))

    # [PATCH-1.1-06d]
    def export_events_json(self):
        if not self.categories:
            msg_info(self, t("info_done"), "No events to export.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, t("title_save_calendar"),
            "events.json", "JSON (*.json)")
        if path:
            try:
                _atomic_write_json(path, self.categories)
                self.statusBar().showMessage(t("info_done"), 2000)
            except Exception as e:
                logger.error(f"export_events_json failed: {e}")
                msg_error(self, t("error_title"), t("error_save_failed"))

    # [PATCH-1.1-FIX2-05d]
    def import_events_json(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import events (JSON)", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object (event name -> list of paths)")
            _to_add = {}
            for ev_name, files in data.items():
                if not isinstance(ev_name, str) or not isinstance(files, list):
                    continue
                _existing = self.categories.get(ev_name, [])
                _new = [f for f in files if isinstance(f, str) and f not in _existing]
                if _new:
                    _to_add[ev_name] = _new
            if not _to_add:
                msg_info(self, t("info_done"), t("info_import_events_none"))
                return
            self.save_state_for_undo()
            _added = 0
            for ev_name, _new_files in _to_add.items():
                if ev_name not in self.categories:
                    self.categories[ev_name] = []
                for f in _new_files:
                    self.categories[ev_name].append(f)
                    _added += 1
            self.last_dups = None
            self.last_dups_groups = []
            self.save_json()
            # Persist before the views re-query SQLite, otherwise the gallery
            # is rebuilt from the pre-undo library.
            self._save_timer.stop()
            self._do_save_json(force=True)
            self.refresh_all_views()
            self.manager_view.update_combo(self.calendars, self.current_cal_name)
            msg_info(self, t("info_done"),
                     t("status_import_events", n=_added))
        except Exception as e:
            msg_error(self, t("error_title"), f"Failed to import events: {e}")

    def load_external_calendar(self):
        if self._guard_scan():  # 
            return
        path, _ = QFileDialog.getOpenFileName(
            self, t("title_import_calendar"), "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            # If user pointed at the app's own state file, unwrap it
            if isinstance(data, dict) and "calendars" in data and isinstance(data["calendars"], dict):
                cals = data["calendars"]
                if len(cals) == 1:
                    data = next(iter(cals.values()))
                else:
                    items = list(cals.keys())
                    choice, ok = QInputDialog.getItem(
                        self, t("title_import_calendar"),
                        t("import_pick_calendar"),
                        items, 0, False)
                    if not ok or not choice:
                        return
                    data = cals[choice]

            if not isinstance(data, dict):
                QMessageBox.warning(self, t("error_title"),
                                    t("import_invalid_format"))
                return

            date_re = re.compile(r'^\d{4}-\d{2}-\d{2}$')
            clean_data = {}
            bad = 0
            for k, v in data.items():
                if isinstance(k, str) and date_re.match(k) and isinstance(v, list):
                    clean_data[k] = [f for f in v if isinstance(f, str)]
                else:
                    bad += 1
            if bad:
                logger.warning(f"Import: skipped {bad} invalid entries")
            if not clean_data:
                QMessageBox.warning(self, t("error_title"),
                                    t("import_no_valid_dates", n=bad))
                return

            name, ok = QInputDialog.getText(
                self, t("title_import_calendar"), t("label_import_calendar"),
                text=os.path.basename(path).replace(".json", ""))
            if ok and name.strip():
                name = name.strip()
                # confirm overwrite of existing calendar
                if name in self.calendars:
                    reply = QMessageBox.question(
                        self, t("confirm_overwrite"),
                        t("confirm_overwrite_body", name=name),
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                    if reply != QMessageBox.StandardButton.Yes:
                        return
                self.save_state_for_undo()
                self.calendars[name] = clean_data
                self.duplicates[name.strip()] = set()
                self.current_cal_name = name.strip()
                self.last_dups = None
                self.update_combo()
                self._sanitize_calendars()  # validate imported dates
                self.change_view_mode(self.combo_view_mode.currentIndex())
                self.save_json()
                if bad:
                    self.statusBar().showMessage(
                        t("import_partial_success", n=bad), 5000)
        except Exception as e:
            QMessageBox.critical(self, t("error_title"), t("error_load", err=str(e)))

    def clear_calendar(self):
        if self._guard_scan():  # 
            return
        if not self.calendars[self.current_cal_name]:
            return
        reply = QMessageBox.question(self, t("confirm_delete"),
                                     t("confirm_clear_cal"),
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        # default No (safe)
        if reply == QMessageBox.StandardButton.Yes:
            self.save_state_for_undo()
            self.calendars[self.current_cal_name] = {}
            self.duplicates[self.current_cal_name] = set()
            self.last_dups = None
            self.last_dups_groups = []
            self.change_view_mode(self.combo_view_mode.currentIndex())
            self.save_json()

    def delete_calendar(self):
        if self._guard_scan():  # 
            return
        name = self.current_cal_name
        if len(self.calendars) <= 1:
            msg_warning(self, t("error_title"), t("error_cant_delete_last_cal"))
            return
        reply = QMessageBox.question(
            self, t("confirm_delete"),
            t("confirm_delete_cal", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.save_state_for_undo()
        self.calendars.pop(name, None)
        self.duplicates.pop(name, None)
        self.current_cal_name = next(iter(self.calendars))
        self.last_dups = None
        self.last_dups_groups = []
        self.update_combo()
        self.change_view_mode(self.combo_view_mode.currentIndex())
        self.save_json()

    # ---- events
    def create_event(self):
        name, ok = QInputDialog.getText(self, t("title_new_event"), t("label_event_name"))
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.categories:
            # create_ev conflict 
            msg_warning(self, t("error_title"), t("error_name_exists", name=name))
            self.statusBar().showMessage(t("error_name_exists", name=name), 3000)  # status after conflict ev 
            return
        self.save_state_for_undo()
        self.categories[name] = []
        self.save_json()
        self.manager_view.update_combo(self.calendars, self.current_cal_name)

    def rename_event(self):
        item = self.manager_view.list_events.currentItem()
        if not item:
            return
        old = item.text()
        new, ok = QInputDialog.getText(
            self, t("title_rename_event"), t("label_event_new_name"), text=old)
        if not ok or not new.strip():
            return
        new = new.strip()
        if new == old:
            return
        if new in self.categories:
            # rename_ev conflict 
            msg_warning(self, t("error_title"), t("error_name_exists", name=new))
            self.statusBar().showMessage(t("error_name_exists", name=new), 3000)  # status after conflict rename ev 
            return
        self.save_state_for_undo()
        files = self.categories.pop(old)
        self.categories[new] = files
        self.save_json()
        self.manager_view.update_combo(self.calendars, self.current_cal_name)

    def delete_event(self):
        item = self.manager_view.list_events.currentItem()
        if not item:
            return
        name = item.text()
        reply = QMessageBox.question(
            self, t("confirm_delete"), t("confirm_delete_event", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.save_state_for_undo()
            if name in self.categories:
                del self.categories[name]
            self.save_json()
            self.manager_view.update_combo(self.calendars, self.current_cal_name)

    def assign_event_current(self):
        """Ctrl+E in the viewer or gallery assigns one/selected photos."""
        if _dispatch_forward_text("assign_event"):
            return
        if self.stack.currentIndex() == 5:
            path = self.image_viewer.current_file()
            if path:
                self.assign_category_dialog([path])
            return
        if self.stack.currentIndex() == 4:
            paths = self._rating_targets()
            if paths:
                self.assign_category_dialog(paths)

    def assign_category_dialog(self, files):
        if not files:
            return
        dialog = AssignEventDialog(list(self.categories.keys()), self,
                                   default_name=self.config.get("last_event"))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name = dialog.get_name()
        if not name:
            return
        self.config["last_event"] = name
        self._save_config_timer.start()
        _existing = self.categories.get(name, [])
        _to_add = [f for f in files if f not in _existing]
        if not _to_add:
            return
        self.save_state_for_undo()
        if name not in self.categories:
            self.categories[name] = []
        for f in _to_add:
            self.categories[name].append(f)
        self.save_json()
        self.manager_view.update_combo(self.calendars, self.current_cal_name)
        self.statusBar().showMessage(t("status_files_added", name=name), 3000)

    def remove_selected_from_event(self):
        # [PATCH-1.1-FIX11-NB129] modal/busy/scan guard
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        if getattr(self, "_busy", False):
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        if self._guard_scan():
            return
        files = []
        if self.stack.currentIndex() == 4:
            items = self.gallery_view.get_selected_items()
            files = [it.data(ROLE_FILEPATH) for it in items]
        elif self.stack.currentIndex() == 5:
            if 0 <= self.image_viewer.current_index < len(self.image_viewer.files):
                files = [self.image_viewer.files[self.image_viewer.current_index]]
        if files:
            self.remove_from_event(files)

    def remove_from_event(self, files):
        if not files:
            return
        # [PATCH-1.1-FIX11-NB127] If we're in an event context, remove
        # only from THAT event.
        _ev = None
        # [PATCH-1.1-FIX15-B1] honor event context from BOTH
        # gallery-event mode (stack 4 + combo 3) AND viewer opened
        # from an event (stack 5 with current_gallery_context pointing
        # at an event name). Previously viewer context was ignored ->
        # file removed from ALL events.
        if self.stack.currentIndex() == 4 and self.combo_view_mode.currentIndex() == 3:
            _ev = self.current_gallery_context
        elif self.stack.currentIndex() == 5:
            _ctx = self.current_gallery_context
            if _ctx and _ctx in self.categories:
                _ev = _ctx
        if _ev and _ev in self.categories:
            _cat = self.categories[_ev]
            # [PATCH-1.1-FIX15-B1] dedupe input to avoid ValueError on
            # duplicate paths in `files`.
            _files_dedup = list(dict.fromkeys(files))
            _toremove = [f for f in _files_dedup if f in _cat]
            if not _toremove:
                return
            self.save_state_for_undo()
            for f in _toremove:
                _cat.remove(f)
            self.save_json()
            # Persist before the views re-query SQLite, otherwise the gallery
            # is rebuilt from the pre-undo library.
            self._save_timer.stop()
            self._do_save_json(force=True)
            self.refresh_all_views()
            self.statusBar().showMessage(
                t("status_removed_from_event", n=len(_toremove)), 3000)
            return
        self.save_state_for_undo()
        removed = 0
        for cat_files in self.categories.values():
            for f in files:
                if f in cat_files:
                    cat_files.remove(f)
                    removed += 1
        self.save_json()
        # Persist before the views re-query SQLite, otherwise the gallery
        # is rebuilt from the pre-undo library.
        self._save_timer.stop()
        self._do_save_json(force=True)
        self.refresh_all_views()
        if removed:
            self.statusBar().showMessage(t("status_removed_from_event", n=removed), 3000)

    # ---- tabs
    def switch_tab(self, index):
        """Switch a top-level tab, remembering where each tab was left.

        Memory covers the stack page (calendar / gallery / viewer), the
        calendar view mode, the open gallery scope and the current photo, so
        Help -> Calendar returns to exactly what the user was doing.
        """
        self._set_nav({0: "cal", 1: "mgr", 2: "set", 3: "help"}.get(index, "cal"))
        self._remember_tab_state()
        if index == 0:
            self._restore_calendar_tab()
        elif index in (1, 2, 3):
            self.stack.setCurrentIndex(index)
            self.cal_toolbar_widget.hide()
            if index == 1:
                self.manager_view.update_combo(self.calendars,
                                               self.current_cal_name)
        self._active_tab = index

    # ---- per-tab memory -------------------------------------------------
    def _is_calendar_gallery(self):
        """True when the visible gallery belongs to the Calendar tab."""
        context = self.current_gallery_context or ""
        return bool(context) and not context.startswith("EVENT:") \
            and context != "ALL_MEDIA"

    def _snapshot_calendar_state(self):
        """Remember the last real Calendar-tab spot (gallery/viewer/Days).

        All Media and Events are their own destinations, so they must never
        become the "last calendar page" - otherwise returning to Calendar
        reopens an empty All Media.
        """
        stack = self.stack.currentIndex()
        if stack not in (0, 4, 5):
            return
        if stack == 4 and not self._is_calendar_gallery():
            return
        scroll = 0
        try:
            if stack == 4:
                scroll = self.gallery_view.view.verticalScrollBar().value()
        except Exception:
            scroll = 0
        self._cal_state = {
            "stack": stack,
            "context": self.current_gallery_context,
            "view": self.combo_view_mode.currentIndex(),
            "scroll": scroll,
            "file": (self.image_viewer.current_file()
                     if stack == 5 else None),
        }

    def _remember_tab_state(self):
        if not hasattr(self, "_cal_state"):
            self._cal_state = {}
        self._snapshot_calendar_state()

    def _restore_calendar_tab(self):
        state = getattr(self, "_cal_state", {}) or {}
        stack = int(state.get("stack") or 0)
        context = state.get("context")
        view_index = int(state.get("view") or 0)
        scroll = int(state.get("scroll") or 0)
        if view_index != self.combo_view_mode.currentIndex():
            self.combo_view_mode.blockSignals(True)
            self.combo_view_mode.setCurrentIndex(view_index)
            self.combo_view_mode.blockSignals(False)
        if stack == 5 and state.get("file") \
                and os.path.exists(state["file"]):
            files = list(self.image_viewer.files)
            if state["file"] in files:
                self.open_full_image(state["file"], files)
                return
        if stack == 4 and context:
            self.open_gallery(context, ["days", "months", "years",
                                        "events", "duplicates"][view_index])
            if scroll:
                bar = self.gallery_view.view.verticalScrollBar()
                QTimer.singleShot(0, lambda: bar.setValue(scroll))
                QTimer.singleShot(120, lambda: bar.setValue(scroll))
            return
        self.show_calendar_home()

    def show_calendar_home(self):
        """Force the plain calendar view (used by the tour and by Esc)."""
        self._last_non_tab_stack = 0
        self.current_gallery_context = None
        self.was_in_dups = False
        self.last_dups_groups = []
        self.combo_view_mode.blockSignals(True)
        if self.combo_view_mode.currentIndex() == 4:
            self.combo_view_mode.setCurrentIndex(0)
        self.combo_view_mode.blockSignals(False)
        self.stack.setCurrentIndex(0)
        self.cal_toolbar_widget.show()
        self.change_view_mode(self.combo_view_mode.currentIndex())
        self._cal_state = {}
        self._active_tab = 0

    def update_priority(self, new_priority):
        self.priority = new_priority
        self.save_json()

    # ---- scanning
    # [PATCH-1.1-FIX2-08d]
    # [PATCH-1.1-FIX3-B]
    # [PATCH-1.1-FIX4-05b]
    # [PATCH-1.1-FIX6-02]
    def force_resort(self):
        if self._guard_scan():
            return
        if getattr(self, "_busy", False):
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        cal_data = self.calendars.get(self.current_cal_name, {})
        _total = sum(len(v) for v in cal_data.values())
        if _total == 0:
            return
        
        # [PATCH-1.1-FIX7-02]
        # [PATCH-1.1-FIX16-C7] save redo history before save_state
        _saved_redo_stack = list(self.redo_stack)
        _saved_redo_actions = list(self.redo_actions)
        self.save_state_for_undo()
        self._busy = True
        dlg = None
        try:
            dlg = QProgressDialog(t("btn_apply_priority_msg"),
                                  t("toolbar_cancel"), 0, _total, self)
            dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
            dlg.setMinimumDuration(0)
            dlg.setValue(0)
            _processed = 0
            _new_data = {}
            # [PATCH-1.1-FIX15-B2] dedupe paths - a file that was in
            # multiple dates must land in only one new date, otherwise
            # saves duplicate entries into calendar_data.json.
            _seen_paths = set()

            def _try_cancel():
                if dlg is not None and dlg.wasCanceled():
                    logger.info("force_resort cancelled by user")
                    # pop the snapshot we pushed at start - otherwise
                    # Ctrl+Z "undoes" nothing.
                    if self.history:
                        self.history.pop()
                    if self.undo_actions:
                        self.undo_actions.pop()
                    # [PATCH-1.1-FIX16-C7] restore redo history
                    self.redo_stack = _saved_redo_stack
                    self.redo_actions = _saved_redo_actions
                    self._update_undo_buttons()
                    return True
                return False

            for date_str, files in cal_data.items():
                for fp in files:
                    if not os.path.exists(fp):
                        # [FIX15-B2] missing files still keep their
                        # date, but respect dedupe and count toward
                        # progress so bar reaches 100%.
                        if fp not in _seen_paths:
                            _new_data.setdefault(date_str, []).append(fp)
                            _seen_paths.add(fp)
                        _processed += 1
                        if _processed % 50 == 0:
                            dlg.setValue(_processed)
                            if _try_cancel():
                                return
                        continue
                    if fp in _seen_paths:
                        _processed += 1
                        continue
                    _seen_paths.add(fp)
                    folder_name = os.path.basename(os.path.dirname(fp))
                    _d = get_file_date(fp, folder_name, self.priority)
                    if _d is None:
                        _d_str = date_str
                    else:
                        _d_str = _d.strftime("%Y-%m-%d")
                    _new_data.setdefault(_d_str, []).append(fp)
                    _processed += 1
                    if _processed % 50 == 0:
                        dlg.setValue(_processed)
                        if _try_cancel():
                            return
            self.calendars[self.current_cal_name] = _new_data
            # [FIX15-B2] sanitize after resort - validates dates and
            # dedupes any residual cross-date duplicates.
            self._sanitize_calendars()
            self.save_json()
            self.change_view_mode(self.combo_view_mode.currentIndex())
            self.statusBar().showMessage(
                t("status_found", total=_processed, dups=0), 5000)
        except Exception as e:
            logger.exception("force_resort failed")
            msg_error(self, t("error_title"), str(e))
        finally:
            if dlg is not None:
                try:
                    dlg.close()
                    dlg.deleteLater()
                except RuntimeError:
                    pass
            self._busy = False

    def import_folder(self):
        if self._guard_scan():  # (covers scan_thread.isRunning too)
            return
        # import_folder _busy
        if getattr(self, "_busy", False):
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        folder = QFileDialog.getExistingDirectory(self, t("toolbar_add_folder"))
        if folder:
            self.start_scanning(folder)

    def cancel_scan(self):
        if self.scan_thread and self.scan_thread.isRunning():
            self._scan_cancelled = True
            # NB-47: show "Stopping..." BEFORE blocking stop().
            # stop() waits up to 5s; message previously appeared
            # only AFTER wait() returned -- on network drives / AV
            # the OS could show "Not Responding" during that gap.
            self.statusBar().showMessage(
                t("status_stopping_scan"), 3000)
            _process_ui()
            stopped = self.scan_thread.stop()  # wait timeout check 
            if not stopped:
                return  # let finished-handler clean up
            self.scan_thread = None
            self._scanned_files.clear()
            self._end_scan()  # 
            self.btn_import.setEnabled(True)
            self.btn_cancel_scan.hide()
            self.progress_bar.hide()
            self.statusBar().showMessage(t("status_ready"), 3000)

    def start_scanning(self, folder):
        if self.scan_thread and self.scan_thread.isRunning():
            return
        # (NB-37): refuse to start a new scan while dup-scan runs.
        # Both use update_progress; on_duplicates_found could apply
        # stale last_dups; also I/O thrash on HDD.
        if self.dup_thread and self.dup_thread.isRunning():
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        # set flag BEFORE thread starts - destructive ops are
        # blocked from the very first second, no race window.
        self._scan_in_progress = True
        # (NB-35): guard setup. If ScannerThread()/start() raises
        # (rare, but possible on misbehaving platform), _scan_in_progress
        # must be cleared or destructive ops are blocked until restart.
        try:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setFormat(t("status_counting_files"))  # counting files localized 
            self.progress_bar.show()
            self.btn_import.setEnabled(False)
            self.btn_cancel_scan.show()
            self._open_scan_dialog(0)
            self.statusBar().showMessage(t("status_counting_files"))
            # reset was_in_dups 
            self.was_in_dups = False
            # reset combo before switch_tab 
            self.combo_view_mode.blockSignals(True)
            self.combo_view_mode.setCurrentIndex(0)
            self.combo_view_mode.blockSignals(False)
            try:
                self.switch_tab(0)
            except Exception:
                logger.exception("switch_tab failed during scan start")
            self._scanned_files.clear()
            self._scan_cal_name = self.current_cal_name
            self._scan_cancelled = False  # reset scan flags 
            self.last_dups = None
            # [PATCH-1.1-FIX15-A6] pass current cache_dir/trash_dir
            # so ScannerThread skips them even if they live outside
            # DATA_DIR.
            _extra_skip = []
            try:
                _cd = self.config.get("cache_dir")
                if _cd:
                    _extra_skip.append(str(_cd))
                _td = self.config.get("trash_dir")
                if _td:
                    _extra_skip.append(str(_td))
            except Exception:
                pass
            self.scan_thread = ScannerThread(folder, self.priority,
                                             extra_skip_paths=_extra_skip)
            _thread = self.scan_thread
            self._scan_cal_id = id(self.calendars.get(self.current_cal_name))
            self.scan_thread.progress.connect(self.update_progress)
            self.scan_thread.file_found.connect(self.add_file_to_data)
            # capture thread reference for stale check
            self.scan_thread.finished.connect(
                lambda t=_thread: self.scan_finished(t))
            self.scan_thread.start()
        except Exception:
            logger.exception("start_scanning failed")
            self._scan_in_progress = False
            self.btn_import.setEnabled(True)
            self.btn_cancel_scan.hide()
            self.progress_bar.hide()
            self.scan_thread = None
            self.statusBar().showMessage(t("status_ready"), 3000)
            # no raise - exception in slot goes to Qt
            # excepthook; in --noconsole may cause abort. Cleanup
            # already done, nothing useful to propagate.
            return

    def update_progress(self, cur, total):
        # NB-96: do not clobber a progress bar owned by an active
        # file operation (delete / paste / restore). Dup-scan runs
        # concurrently with delete; without this guard its emissions
        # reset the bar that delete just set.
        if getattr(self, "_busy", False):
            return
        # (P1): ScanProgressDialog is for MAIN scan only.
        # update_progress is connected to BOTH ScannerThread.progress
        # and DuplicateScanThread.progress. Without the
        # _scan_in_progress guard, dup-scan (which runs while
        # _scan_in_progress == False) would open the modal dialog,
        # and Cancel would not stop it (cancel_scan only handles
        # self.scan_thread). That is a modal deadlock - regression.
        if (self._scan_in_progress
                and total > 0
                and self._scan_dialog is None):
            if self._should_show_scan_dialog(total):
                self._open_scan_dialog(total)
        if self._scan_dialog is not None:
            self._scan_dialog.set_progress(cur, total)
        if total > 0:
            # NB-09: dup-scan now reports a monotonic total
            # (sizing count + hashing count). Sizing phase already
            # set maximum to the sizing-only total; hashing phase
            # sends a larger total. Re-set range whenever the
            # incoming total exceeds the current maximum, so the
            # bar keeps climbing instead of appearing stalled.
            if (self.progress_bar.maximum() == 0
                    or total > self.progress_bar.maximum()):
                self.progress_bar.setRange(0, total)
                self.progress_bar.setFormat("%v / %m")
            self.progress_bar.setValue(cur)
            self.statusBar().showMessage(t("status_scanning", cur=cur, total=total))

    def add_file_to_data(self, filepath, date_str):
        self._scanned_files[filepath] = date_str

    def scan_finished(self, thread=None):
        # re-entrancy guard - _process_ui inside delete/paste does NOT
        # block queued signals from worker threads. If scan finished while
        # user is mid-operation, defer until _busy clears, otherwise
        # save_state_for_undo() corrupts undo history (undo_actions[-1] will
        # be overwritten by the caller after this returns).
        if getattr(self, "_busy", False):
            logger.info("scan_finished: busy, deferring 200ms")
            QTimer.singleShot(200, lambda: self.scan_finished(thread))
            return
        # ignore stale thread result
        if thread is not None and thread is not self.scan_thread:
            logger.info("scan_finished: stale thread result, ignored")
            try:
                thread.deleteLater()
            except Exception:
                pass
            return
        if self._scan_cancelled:
            self._scan_cancelled = False
            self._scan_cal_name = None
            self._scanned_files.clear()
            self.btn_import.setEnabled(True)
            self.btn_cancel_scan.hide()
            self.progress_bar.hide()
            self.scan_thread = None
            self._end_scan()  # 
            return
        # scan into captured calendar
        target_name = getattr(self, "_scan_cal_name", self.current_cal_name)
        _expected_id = getattr(self, "_scan_cal_id", None)
        if target_name not in self.calendars:
            # log fallback 
            # [PATCH-1.1-FIX15-A3] target calendar deleted/renamed
            # mid-scan - DISCARD results, never merge into a different
            # calendar. Same policy as on_duplicates_found.
            logger.warning(
                f"scan_finished: target calendar {target_name!r} "
                f"no longer exists, discarding results")
            self._scanned_files.clear()
            self._scan_cal_name = None
            self.btn_import.setEnabled(True)
            self.btn_cancel_scan.hide()
            self.progress_bar.hide()
            self.scan_thread = None
            self._end_scan()
            return
        # [PATCH-1.1-FIX11-NB136] identity check
        if _expected_id is not None and target_name in self.calendars:
            if id(self.calendars[target_name]) != _expected_id:
                logger.warning(
                    f"scan_finished: calendar {target_name!r} was recreated "
                    f"during scan; discarding results")
                self._scanned_files.clear()
                self._scan_cal_name = None
                self.btn_import.setEnabled(True)
                self.btn_cancel_scan.hide()
                self.progress_bar.hide()
                self.scan_thread = None
                self._end_scan()
                return
        if target_name not in self.calendars:
            logger.error("scan_finished: no valid calendar, discarding scan results")
            self._scanned_files.clear()
            self._scan_cal_name = None
            self.btn_import.setEnabled(True)
            self.btn_cancel_scan.hide()
            self.progress_bar.hide()
            self.scan_thread = None
            self._end_scan()  # 
            return
        # NB-17: save undo state ONLY when we have a valid target.
        # Before: empty undo entry was pushed when target calendar had
        # been deleted mid-scan (harmless but noisy - see KNOWN_LIM. B4).
        # (NB-17b): also skip when _scanned_files is empty - a scan
        # that found nothing would otherwise push an undo step that
        # Ctrl+Z silently rolls back (user thinks undo is broken).
        try:
            if self._scanned_files:
                self.save_state_for_undo()
            cal_data = self.calendars[target_name]
            for fp in self._scanned_files:
                _parent = os.path.dirname(fp) or "."
                try:
                    _parent_ok = (os.path.isdir(_parent) and os.access(_parent, os.R_OK))
                except OSError:
                    _parent_ok = False
                if not _parent_ok:
                    continue  # [PATCH-1.1-FIX10-05] drive offline, don't purge
                _ident = path_identity(fp)
                for d in list(cal_data.keys()):
                    # Compare identities, not raw strings: a rescan can emit
                    # a different case/separator spelling for the same file.
                    _kept = [x for x in cal_data[d]
                             if path_identity(x) != _ident]
                    if len(_kept) != len(cal_data[d]):
                        cal_data[d] = _kept
                    if not cal_data[d]:
                        del cal_data[d]
            for fp, ds in self._scanned_files.items():
                if not os.path.exists(fp):
                    continue
                cal_data.setdefault(ds, [])
                if fp not in cal_data[ds]:
                    cal_data[ds].append(fp)

            # NB-62: reset dup cache BEFORE view refresh
            # below. open_gallery() reads last_dups and would
            # otherwise apply stale warning markers to freshly
            # scanned files (regression: this reset lived
            # in the finally block, which runs after the try
            # block, so open_gallery saw the old last_dups).
            self.last_dups = None
            self.last_dups_groups = []
            self._dups_stale = False
            
            # Commit the merged scan to SQLite BEFORE any view refresh: the
            # gallery pages and All Media are SQL queries, and a debounced
            # save used to leave them looking at the pre-import database.
            self._save_timer.stop()
            _saved = self._do_save_json(force=True)
            if _saved is not True:
                logger.warning(
                    f"scan_finished: immediate flush returned {_saved!r}; "
                    f"views may show stale rows until the next save")

            cur_stack = self.stack.currentIndex()
            if cur_stack == 0:
                self.change_view_mode(self.combo_view_mode.currentIndex())
            elif cur_stack == 4 and self.current_gallery_context:
                _m = ["days", "months", "years", "events", "duplicates"][
                    self.combo_view_mode.currentIndex()]
                if _m != "duplicates":
                    self.open_gallery(self.current_gallery_context, _m)
            total = sum(len(v) for v in cal_data.values())
            self.statusBar().showMessage(t("status_found", total=total, dups=0), 5000)
        except Exception as e:
            logger.exception("scan_finished: merge failed")
        finally:
            self._scanned_files.clear()
            self._scan_cal_name = None
            self.btn_import.setEnabled(True)
            self.btn_cancel_scan.hide()
            self.progress_bar.hide()
            self.progress_bar.setRange(0, 100)
            self.scan_thread = None
            self._end_scan()

    def _watch_cut_files(self):
        """poll for external cut+paste.

        Improvements over previous versions:
          - skips ticks while _busy (paste/delete running)
          - tracks partial moves: removes only disappeared files from
            clipboard, keeps watching the rest
          - uses _purge_specific_paths (safe - only confirmed-missing)
          - rebuilds view from any tab (not only gallery)
          - clear status message on partial moves
        """
        if getattr(self, "_busy", False):
            return  # let current operation finish
        # also skip during scan. _purge_specific_paths + view
        # rebuild mid-scan causes needless I/O; scan_finished will
        # re-run os.path.exists filter on merge (). Skip cleanly.
        if getattr(self, "_scan_in_progress", False):
            return
        if self.clipboard_action != "move" or not self.clipboard_files:
            self._cut_watch_timer.stop()
            return
        # distinguish "moved" from "drive disconnected"
        def _file_confirmed_missing(fp):
            if os.path.exists(fp):
                return False
            parent = os.path.dirname(fp) or "."
            try:
                return os.path.isdir(parent) and os.access(parent, os.R_OK)
            except OSError:
                return False
        # reset streak for files that reappeared
        for _fp in list(self._cut_missing_streak.keys()):
            if os.path.exists(_fp):
                self._cut_missing_streak.pop(_fp, None)
        missing_now = [fp for fp in self.clipboard_files
                       if _file_confirmed_missing(fp)]
        if not missing_now:
            return
        # require N consecutive ticks before purge (AV/backup defense)
        confirmed_missing = []
        for fp in missing_now:
            self._cut_missing_streak[fp] = (
                self._cut_missing_streak.get(fp, 0) + 1)
            if self._cut_missing_streak[fp] >= self._cut_confirmation_ticks:
                confirmed_missing.append(fp)
        if not confirmed_missing:
            return
        logger.info(
            f"_watch_cut_files: {len(confirmed_missing)}/"
            f"{len(self.clipboard_files)} cut file(s) confirmed moved "
            f"(>= {self._cut_confirmation_ticks} ticks)")
        # keep remaining files under watch
        _removed_set = set(confirmed_missing)
        self.clipboard_files = [fp for fp in self.clipboard_files
                                if fp not in _removed_set]
        if not self.clipboard_files:
            self.clipboard_action = None
            self.btn_paste.setEnabled(False)
            self._cut_watch_timer.stop()
        # purge only the confirmed-missing files
        # capture remaining BEFORE clearing last_dups
        # (pre-existing bug from patch 7 - same as _on_files_moved_externally)
        # purge confirmed_missing (>=3 ticks), not raw missing
        remaining_dups = self._get_remaining_dups()
        removed = self._purge_specific_paths(confirmed_missing)
        # pop streak entries for purged files. Otherwise
        # _cut_missing_streak retains every path that was ever
        # confirmed-missing, growing unbounded over long sessions.
        for _fp in confirmed_missing:
            self._cut_missing_streak.pop(_fp, None)
        # always proceed - even if removed==0, categories/dups may
        # have been touched and UI needs refreshing.
        # [PATCH-1.1-FIX15-A4] {} sentinel (not None) so sync clears
        # stale warning markers when remaining is empty.
        self.last_dups = remaining_dups if remaining_dups else {}
        self._sync_duplicates_from_last_dups()  # NB-70
        self.last_dups_groups = []
        # [PATCH-1.1-FIX16-C11] do NOT clear _dups_stale - if the user
        # rotated a file, _dups_stale is True and the viewer back path
        # must rescan to pick up the new hash.
        self.save_json()
        # rebuild current view
        if self.stack.currentIndex() == 4:
            # NB-98: state already purged+saved; a failure in the
            # rebuild would leave the UI stale until next tick.
            # Log instead of crashing the Qt slot.
            try:
                scroll = 0
                dup_scroll = 0
                if self.gallery_view.is_dups_mode:
                    dup_scroll = self.gallery_view.dup_gallery.verticalScrollBar().value()
                else:
                    scroll = self.gallery_view.list_widget.verticalScrollBar().value()
                if self.current_gallery_context == "ALL_DUPLICATES":
                    if remaining_dups:
                        self.open_duplicates_gallery()
                        QTimer.singleShot(50, lambda: self.gallery_view.dup_gallery
                                          .verticalScrollBar().setValue(dup_scroll))
                    else:
                        self.show_calendar_from_gallery()
                elif self.current_gallery_context:
                    mode = ["days", "months", "years", "events", "duplicates"][
                        self.combo_view_mode.currentIndex()]
                    if mode != "duplicates":
                        self.open_gallery(self.current_gallery_context, mode)
                        QTimer.singleShot(50, lambda: self.gallery_view.list_widget
                                          .verticalScrollBar().setValue(scroll))
            except Exception:
                logger.exception("_watch_cut_files: view rebuild failed")
        elif self.stack.currentIndex() == 0:
            self.change_view_mode(self.combo_view_mode.currentIndex())
        elif self.stack.currentIndex() == 5:
            # NB-58: filter image_viewer.files to drop confirmed-
            # missing paths, then clamp/re-locate current_index.
            # Without this, external move of non-current cut files
            # leaves stale entries in viewer: next/prev hit 'Could
            # not load' for files already purged from calendar.
            _missing_set = set(confirmed_missing)
            _viewer_files_changed = False
            if _missing_set:
                _old_cur = self.image_viewer.current_index
                _old_fp = (self.image_viewer.files[_old_cur]
                           if 0 <= _old_cur < len(self.image_viewer.files)
                           else None)
                _new_files = [f for f in self.image_viewer.files
                              if f not in _missing_set]
                if len(_new_files) != len(self.image_viewer.files):
                    self.image_viewer.files = _new_files
                    _viewer_files_changed = True
                    if _old_fp and _old_fp in _new_files:
                        self.image_viewer.current_index = _new_files.index(_old_fp)
                    elif _new_files:
                        self.image_viewer.current_index = min(
                            _old_cur, len(_new_files) - 1)
                    else:
                        self.image_viewer.current_index = -1
            cur_idx = self.image_viewer.current_index
            cur_fp = None
            if 0 <= cur_idx < len(self.image_viewer.files):
                cur_fp = self.image_viewer.files[cur_idx]
            # NB-66: viewer had files, all moved externally.
            # update_view() is a no-op when index = -1, so the
            # viewer would hang on the last removed pixmap. Back
            # out first.
            if not self.image_viewer.files:
                self._gallery_needs_rebuild = True
                self._on_viewer_back()
            elif cur_fp and not os.path.exists(cur_fp):
                self._gallery_needs_rebuild = True
                self._on_viewer_back()
            elif _viewer_files_changed or cur_fp:
                # NB-67: flag gallery rebuild - raw_grouped_data
                # snapshot is not updated by purge, so a non-current
                # file moved externally leaves a stale tile.
                self._gallery_needs_rebuild = True
                self.image_viewer.update_view()
            else:
                self._gallery_needs_rebuild = True
                self._on_viewer_back()
        elif self.stack.currentIndex() in (1, 2, 3):
            # [PATCH-1.1-FIX16-C5] non-viewer tabs: update viewer files
            # and flag gallery rebuild so returning to viewer is safe.
            _ms = set(confirmed_missing)
            if self.image_viewer.files:
                self.image_viewer.files = [
                    f for f in self.image_viewer.files if f not in _ms]
                if self.image_viewer.current_index >= len(self.image_viewer.files):
                    self.image_viewer.current_index = max(
                        0, len(self.image_viewer.files) - 1)
            self._gallery_needs_rebuild = True
        # use len(missing) - actual files moved; `removed` counts
        # calendar entries, which differs if same file was in two places.
        moved_count = len(confirmed_missing)
        if self.clipboard_files:
            self.statusBar().showMessage(
                t("status_cut_partial",
                  moved=moved_count, left=len(self.clipboard_files)), 5000)
        else:
            self.statusBar().showMessage(
                t("status_cut_done", n=moved_count), 5000)

    def _purge_specific_paths(self, paths):
        """remove known-dead paths from ALL calendars, categories, dups.

        Safe: only touches paths you explicitly pass. No scan, no O(n).
        Used by _watch_cut_files after confirmed external moves.
        """
        to_remove = set(paths)
        if not to_remove:
            return 0
        removed = 0
        for cal_name, cal_data in self.calendars.items():
            for date in list(cal_data.keys()):
                files = cal_data[date]
                kept = [f for f in files if f not in to_remove]
                if len(kept) < len(files):
                    removed += len(files) - len(kept)
                if kept:
                    cal_data[date] = kept
                else:
                    del cal_data[date]
        for cat_files in self.categories.values():
            before = len(cat_files)
            cat_files[:] = [f for f in cat_files if f not in to_remove]
            removed += before - len(cat_files)
        for dup_set in self.duplicates.values():
            dup_set -= to_remove
        return removed

    # removed _purge_missing_files_in_current_cal (dead code)

    # ---- gallery open
    def open_gallery(self, key, mode):
        """Open a calendar bucket (day / month / year / event).

        v1.x built a {heading: [paths]} dict by walking the whole library in
        Python and handed it to a QListWidget that created one widget item per
        file. v2 asks the database for exactly the rows in scope and lets the
        paged model pull them in as the user scrolls.
        """
        # NO auto-purge: a disconnected drive must never empty the calendar.
        # Missing files are cleaned only through Settings -> Find missing
        # files, and external cut+paste through _watch_cut_files.
        self.current_gallery_context = key
        title = ""
        state = MediaFilterState.default()
        state.scope = "calendar"
        state.scope_value = self.current_cal_name
        state.sort = "date_asc"
        try:
            if mode == "days":
                state.date_from = key
                state.date_to = key
                title = key
                self.gallery_view.model_group_by = "none"
            elif mode == "months":
                state.date_from = key + "-01"
                state.date_to = key + "-31"
                y, m = key.split("-")[:2]
                title = f"{month_name(int(m))} {y}"
                self.gallery_view.model_group_by = "day"
            elif mode == "years":
                state.date_from = key + "-01-01"
                state.date_to = key + "-12-31"
                title = str(key)
                self.gallery_view.model_group_by = "month"
            elif mode == "events":
                state.scope = "event"
                state.scope_value = key
                title = key
                self.gallery_view.model_group_by = "day"
        except (ValueError, TypeError) as e:
            logger.warning(f"open_gallery: bad key {key!r} ({e})")
        total = 0
        try:
            total = self.store.count_files(**state.to_query_kwargs())
        except Exception:
            total = 0
        if total and total > 1:
            title += f" - {total}"
        self.gallery_view.set_calendars([], show=False)
        self.gallery_view.apply_scope(state, title, group_by=
                                       self.gallery_view.model_group_by)
        self.stack.setCurrentIndex(4)
        self.cal_toolbar_widget.hide()
        self._update_undo_buttons()


    def _set_nav(self, which):
        """Mark exactly one navigation button as active."""
        for name, btn in (("cal", self.btn_nav_cal), ("all", self.btn_nav_all),
                          ("map", self.btn_nav_map), ("mgr", self.btn_nav_mgr),
                          ("set", self.btn_nav_set), ("help", self.btn_nav_help)):
            try:
                btn.setChecked(name == which)
            except Exception:
                pass

    def _library_rows(self, **filters):
        """Library rows for All Media / event browsing, newest first."""
        try:
            rows = self.store.query_files(sort=filters.pop("sort", "date_desc"),
                                          limit=filters.pop("limit", 200000),
                                          **filters)
        except Exception as e:
            logger.error(f"_library_rows failed: {e}")
            rows = []
        return rows

    @staticmethod
    def _group_rows_by_month(rows):
        """{month heading: [paths]} in chronological order, undated last."""
        buckets = {}
        undated = []
        for r in rows:
            d = r.get("capture_date") or ""
            p = r.get("path")
            if not p:
                continue
            if len(d) >= 7:
                buckets.setdefault(d[:7], []).append(p)
            else:
                undated.append(p)
        grouped = {}
        for ms in sorted(buckets.keys()):
            try:
                y, m = map(int, ms.split("-"))
                grouped[f"{month_name(m)} {y}"] = buckets[ms]
            except (ValueError, TypeError):
                continue
        if undated:
            grouped[t("group_undated")] = undated
        return grouped

    def open_all_media(self, event=None):
        """Switch to All Media immediately, then fill it on the next tick.

        The first query can take a moment on a large library; showing the page
        instantly stops the button from feeling dead or requiring repeat
        clicks.
        """
        try:
            self._snapshot_calendar_state()
        except Exception:
            pass
        self._set_nav("all")
        if not isinstance(event, str):
            event = None
        self.stack.setCurrentIndex(4)
        self.cal_toolbar_widget.hide()
        try:
            self.gallery_view.lbl_title.setText(t("loading"))
            self.gallery_view.filter_bar.set_results_unknown()
        except Exception:
            pass
        self._all_media_token = getattr(self, "_all_media_token", 0) + 1
        token = self._all_media_token
        QTimer.singleShot(0, lambda: self._open_all_media_now(event, token))

    def _open_all_media_now(self, event=None, token=None):
        if not isinstance(event, str):
            event = None
        if token is not None and token != getattr(self, "_all_media_token", token):
            return
        # A pending debounced save means SQLite does not have the newest
        # rows yet; All Media would open on a stale (sometimes empty) page.
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._do_save_json(force=True)
        state = MediaFilterState.default()
        if event:
            state.scope = "event"
            state.scope_value = event
        elif self.current_cal_name in self.calendars:
            # All Media opens scoped to the calendar the user is working in;
            # the dropdown still offers "All calendars" explicitly.
            state.scope = "calendar"
            state.scope_value = self.current_cal_name
        else:
            state.scope = "all"
        total = 0
        try:
            total = self.store.count_files(**state.to_query_kwargs())
        except Exception:
            total = 0
        if not total and state.scope == "calendar":
            # An empty current calendar must not open an empty All Media.
            state.scope = "all"
            state.scope_value = None
            try:
                total = self.store.count_files(**state.to_query_kwargs())
            except Exception:
                total = 0
        self.current_gallery_context = ("EVENT:" + event) if event else "ALL_MEDIA"
        if not total:
            # Still open the gallery: an empty result must be visible and
            # explain itself, not bounce the user back to the calendar.
            title = (t("event_title", name=event, n=0) if event
                     else t("all_media_empty"))
        else:
            title = (t("event_title", name=event, n=total) if event
                     else t("all_media_title", n=total))
        self.gallery_view.set_events(list(self.categories.keys()))
        self.gallery_view.set_calendars(list(self.calendars.keys()), show=True)
        self.gallery_view.apply_scope(state, title, group_by="month")
        self.stack.setCurrentIndex(4)
        self.cal_toolbar_widget.hide()
        self._update_undo_buttons()
        if not total:
            self.statusBar().showMessage(
                t("all_media_empty") if not event else
                t("event_empty", name=event), 5000)


    def open_event_gallery(self, event_name):
        """Browse one event as a self-contained library view."""
        self.open_all_media(event=event_name)

    def open_full_image(self, filepath, files, preserve_origin=False):
        # video to system player 
        ext = os.path.splitext(filepath)[1].lower()
        if ext in VIDEO_EXTS:
            QDesktopServices.openUrl(QUrl.fromLocalFile(filepath))
            return
        if not preserve_origin:
            self._viewer_origin = None
            self._map_viewport = None
        self.image_viewer.load_image(filepath, files)
        self.stack.setCurrentIndex(5)
        self.cal_toolbar_widget.hide()
        self.image_viewer.setFocus()
        self._update_undo_buttons()

    # [PATCH-1.1-07g]
    def export_event_media(self):
        if self.current_gallery_context == "ALL_DUPLICATES" or not self.current_gallery_context:
            return
        if self._guard_scan(): return
        if getattr(self, "_busy", False):
            self.statusBar().showMessage(t("status_busy"), 2000)
            return
        files = self.categories.get(self.current_gallery_context, [])
        if not files:
            msg_info(self, t("info_done"), "No files in this event.")
            return
        folder = QFileDialog.getExistingDirectory(self, t("settings_share_export"))
        if not folder:
            return
        self._busy = True
        try:
            n = len(files)
            self.progress_bar.setRange(0, n)
            self.progress_bar.show()
            _process_ui()
            copied = 0
            for i, f in enumerate(files):
                if os.path.exists(f):
                    try:
                        dest = os.path.join(folder, os.path.basename(f))
                        # [PATCH-1.1-FIX15-P2-3] if dest == source, no
                        # copy needed - previously SameFileError,
                        # logged, file silently not counted.
                        try:
                            if os.path.exists(dest) and os.path.samefile(f, dest):
                                copied += 1
                                continue
                        except (OSError, ValueError):
                            pass
                        if os.path.exists(dest):
                            base, ext = os.path.splitext(dest)
                            _n = 1
                            while os.path.exists(dest):
                                dest = f"{base}_{_n}{ext}"
                                _n += 1
                        shutil.copy2(f, dest)
                        copied += 1
                    except Exception as e:
                        logger.warning(f"export_event_media: {f} -> {folder}: {e}")
                if i % 10 == 0:
                    self.progress_bar.setValue(i+1)
                    _process_ui()
            msg_info(self, t("info_done"),
                     t("status_export_media", n=copied))
        finally:
            self.progress_bar.hide()
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setFormat("%v / %m")
            self._busy = False

    def _on_viewer_copy(self, filepath):
        """viewer copy also populates internal clipboard."""
        # always stop cut-watch - intent changed to copy
        self._cut_watch_timer.stop()
        self._cut_missing_streak.clear()
        if filepath and os.path.exists(filepath):
            self.clipboard_files = [filepath]
            self.clipboard_action = "copy"
            self.btn_paste.setEnabled(True)

    def _on_files_moved_externally(self, filepaths, _attempt=0):
        # (P1): regression of _guard_scan() previously
        # returned early, dropping the signal. But OS ALREADY moved
        # the files - calendar was left with stale paths until manual
        # rescan / Find missing files. This is the exact class of bug
        # NB-08 fixed for _busy. Defer instead of drop.
        # Idempotent: _on_files_moved_externally_impl uses set purge
        # and idempotent clipboard filter.
        # cap retries at 60 (~30 seconds). If scan never finishes
        # or _busy never clears, log once and give up instead of
        # spamming forever.
        # [PATCH-1.1-FIX15-A9-NB123] cap raised 60 (~30s) -> 300 (~150s).
        # Long HDD/network scans can take minutes; 30s was too short.
        _CAP = 300
        if getattr(self, "_scan_in_progress", False):
            if _attempt >= _CAP:
                logger.warning(
                    "drag move: scan never finished, giving up")
                return
            logger.info(
                "drag move: scan in progress, deferring 500ms")
            QTimer.singleShot(
                500, lambda: self._on_files_moved_externally(
                    filepaths, _attempt + 1))
            return
        """drag-Move from gallery to Explorer purged source files.

        (NB-08): replaced @_busy_guard with defer-on-busy. The OS has
        already moved the files; silently dropping the signal under
        _busy=True left stale calendar entries until manual rescan /
        Find missing files. Deferred retry is idempotent (purge uses set,
        clipboard filter is idempotent).
        """
        if getattr(self, "_busy", False):
            if _attempt >= _CAP:
                logger.warning(
                    "drag move: busy never cleared, giving up")
                return
            logger.info("drag move: busy, deferring 500ms")
            QTimer.singleShot(
                500, lambda: self._on_files_moved_externally(
                    filepaths, _attempt + 1))
            return
        if not filepaths:
            return
        self._busy = True
        try:
            self._on_files_moved_externally_impl(filepaths)
        finally:
            self._busy = False

    def _on_files_moved_externally_impl(self, filepaths):
        # stop cut-watch
        self._cut_watch_timer.stop()
        # [PATCH-1.1-FIX15-A7] compute confirmed-moved set FIRST, then
        # filter clipboard ONLY by confirmed-moved. Previously the
        # whole batch was removed from clipboard even if OS only
        # moved some of them (partial drag-move).
        # (P1 data-loss-adjacent): parent-dir accessibility
        # check. If external drive disconnected after drag-move,
        # os.path.exists() returns False for ALL files -> purge
        # wipes calendar entries though files remain on the
        # (offline) drive. Same class as G32/G33. Undo
        # snapshot is not created here, so Ctrl+Z cannot recover.
        missing = []
        for f in filepaths:
            if os.path.exists(f):
                continue
            _p = os.path.dirname(f) or "."
            try:
                _p_ok = (os.path.isdir(_p)
                         and os.access(_p, os.R_OK))
            except OSError:
                _p_ok = False
            if _p_ok:
                missing.append(f)
        _miss_set = set(missing)
        self.clipboard_files = [f for f in self.clipboard_files
                                if f not in _miss_set]
        if not self.clipboard_files:
            self.clipboard_action = None
            self.btn_paste.setEnabled(False)
        elif self.clipboard_action == "move":
            # some files still in clipboard - resume external-move watch
            self._cut_watch_timer.start()
        if not missing:
            return
        logger.info(
            f"drag move: {len(missing)} file(s) moved externally")
        # capture remaining dups from the OLD last_dups BEFORE clearing
        remaining_dups = self._get_remaining_dups()
        # [PATCH-1.1-FIX16-C12] save old duplicates to detect changes
        _old_dups = copy.deepcopy(self.duplicates)
        removed = self._purge_specific_paths(missing)
        # use None (not {}) when empty - change_view_mode(4) relies on
        # `last_dups is not None` to know a scan was already done
        # [PATCH-1.1-FIX15-A4] {} sentinel (not None) so sync clears
        # stale warning markers when remaining is empty.
        self.last_dups = remaining_dups if remaining_dups else {}
        self._sync_duplicates_from_last_dups()  # NB-70
        self.last_dups_groups = []
        # [PATCH-1.1-FIX16-C11] do NOT clear _dups_stale.
        # [PATCH-1.1-FIX16-C12] save even if removed==0 when dups
        # actually changed.
        if removed or self.duplicates != _old_dups:
            self.save_json()
        # rebuild whichever view is active
        # [PATCH-1.1-FIX15-P2-12] handle stack 0 (Calendar) and 5 (Viewer)
        # too - previously only stack 4 refreshed, so a deferred drag-move
        # (after _busy/scan) left a stale UI in Calendar/Viewer.
        _cur_stack = self.stack.currentIndex()
        if _cur_stack == 4:
            in_dups = (self.gallery_view.is_dups_mode
                       or self.current_gallery_context == "ALL_DUPLICATES")
            if in_dups:
                if remaining_dups:
                    self.open_duplicates_gallery()
                else:
                    self.current_gallery_context = None
                    self.show_calendar_from_gallery()
            elif self.current_gallery_context:
                mode = ["days", "months", "years", "events", "duplicates"][
                    self.combo_view_mode.currentIndex()]
                if mode != "duplicates":
                    scroll = self.gallery_view.list_widget.verticalScrollBar().value()
                    self.open_gallery(self.current_gallery_context, mode)
                    QTimer.singleShot(50, lambda: self.gallery_view.list_widget
                                      .verticalScrollBar().setValue(scroll))
        elif _cur_stack == 0:
            try:
                self.change_view_mode(self.combo_view_mode.currentIndex())
            except Exception:
                logger.exception(
                    "_on_files_moved: change_view_mode(stack 0) failed")
        elif _cur_stack == 5:
            try:
                _viewer_files = self.image_viewer.files
                if _viewer_files:
                    _removed_set = set(missing)
                    _new_files = [f for f in _viewer_files
                                  if f not in _removed_set]
                    if len(_new_files) != len(_viewer_files):
                        _cur_idx = self.image_viewer.current_index
                        _cur_fp = (_viewer_files[_cur_idx]
                                   if 0 <= _cur_idx < len(_viewer_files)
                                   else None)
                        self.image_viewer.files = _new_files
                        if _cur_fp and _cur_fp in _new_files:
                            self.image_viewer.current_index = _new_files.index(_cur_fp)
                        elif _new_files:
                            self.image_viewer.current_index = min(
                                _cur_idx, len(_new_files) - 1)
                        else:
                            self.image_viewer.current_index = -1
                        self._gallery_needs_rebuild = True
                        if not _new_files:
                            self._on_viewer_back()
                        else:
                            self.image_viewer.update_view()
            except Exception:
                logger.exception(
                    "_on_files_moved: viewer refresh failed")
        self.statusBar().showMessage(
            t("status_move_done", n=len(missing)), 5000)

    # ---- delete / copy / cut / paste

    def _delete_default_button(self, count):
        """default button for delete-confirm dialogs.

        Safe delete mode ON (default):
            count <= threshold -> Yes  (batch, undoable in one step)
            count >  threshold -> No   (Ctrl+A / shift-range guard)
        Safe delete mode OFF (user opted out):
            always Yes  (pre-behavior, user accepts the risk)

        Threshold configurable via Settings ('safe_delete_threshold',
        default 50). Corrupted config values fall back to safe defaults;
        this method never raises.
        """
        _sd = self.config.get("safe_delete_enabled", True)
        if _sd is False:  # only explicit Python False disables
            return QMessageBox.StandardButton.Yes
        try:
            _th = int(self.config.get("safe_delete_threshold", 50))
        except (TypeError, ValueError):
            _th = 50
        _th = max(1, min(10000, _th))
        return (QMessageBox.StandardButton.Yes if count <= _th
                else QMessageBox.StandardButton.No)

    @_busy_guard  # busy delete
    def delete_selected_files(self):
        if self._guard_scan():  # 
            return
        logger.info(
            f"delete_selected_files: entering "
            f"(stack={self.stack.currentIndex()}, busy={self._busy})")
        if self.stack.currentIndex() != 4:
            logger.warning(
                f"delete_selected_files: wrong stack "
                f"({self.stack.currentIndex()}), aborting")
            return
        items = self.gallery_view.get_selected_items()
        logger.info(f"delete_selected_files: {len(items)} item(s) selected")
        if not items:
            self.statusBar().showMessage(t("status_no_selection"), 3000)
            return
        # safe-delete-mode aware default. Previously hard-coded
        # Yes-for-1/No-for-N. Threshold now configurable in Settings
        # (default: Yes up to 50, No above - Ctrl+A guard). User can
        # disable safe mode entirely (checkbox off) to restore pre-safe-mode behavior.
        _default_btn = self._delete_default_button(len(items))
        _is_event = str(self.current_gallery_context or "").startswith("EVENT:")
        _confirm_text = (t("confirm_delete_files_event", n=len(items))
                         if _is_event else
                         t("confirm_delete_files", n=len(items)))
        reply = QMessageBox.question(
            self, t("confirm_delete"), _confirm_text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            defaultButton=_default_btn)
        if reply != QMessageBox.StandardButton.Yes:
            logger.info(f"delete_selected_files cancelled (reply={reply!r})")
            self.statusBar().showMessage(t("status_ready"), 1500)
            return
        logger.info(f"delete_selected_files: proceeding with {len(items)} item(s)")
        n = len(items)
        if n > 1:
            self.progress_bar.setRange(0, n)
            self.progress_bar.setFormat("%v / %m")
            self.progress_bar.show()
            _process_ui()  # 
        scroll = self.gallery_view.list_widget.verticalScrollBar().value()
        dup_scroll = self.gallery_view.dup_gallery.verticalScrollBar().value() if hasattr(self.gallery_view, "dup_gallery") else 0
        self.save_state_for_undo()
        _gallery_anchor = self.gallery_view.delete_anchor()
        trashed = []
        failed = 0
        successful = []
        for i, item in enumerate(items):
            fp = item.data(ROLE_FILEPATH)
            success, tp, err = move_to_trash(fp)
            if success:
                if tp:
                    trashed.append((tp, fp))
                successful.append(fp)
                if not self.gallery_view.is_dups_mode:
                    self.gallery_view.list_widget.remove_item_by_filepath(fp)
            else:
                failed += 1
            if n > 1 and i % 3 == 0:
                self.progress_bar.setValue(i + 1)
                _process_ui()  # 
        # bulk purge delete 
        self._purge_paths_bulk(successful)
        try:
            self.gallery_view.view.viewport().update()
        except Exception:
            pass
        if n > 1:
            self.progress_bar.hide()
        if self.undo_actions:
            self.undo_actions[-1] = {"trash": trashed}
        if failed:
            QMessageBox.warning(self, t("error_title"), t("error_partial_delete", n=failed))
        logger.info(f"delete_selected_files done: ok={len(successful)}, failed={failed}")
        # A debounced save would leave the deleted rows in SQLite while the
        # user is already pressing Undo. Persist immediately.
        self._save_timer.stop()
        self._do_save_json(force=True)
        try:
            self.gallery_view.view.viewport().update()
            QTimer.singleShot(
                0, lambda: self.gallery_view.restore_delete_anchor(
                    _gallery_anchor))
        except Exception:
            pass
        if self.current_gallery_context == "ALL_DUPLICATES":
            remaining = self._get_remaining_dups()
            # [PATCH-1.1-FIX15-A4] use {} (not None) when empty so
            # _sync_duplicates_from_last_dups() actually clears stale
            # warning markers. change_view_mode(4) uses `is not None` and
            # still works - {} is not None.
            self.last_dups = remaining if remaining else {}
            self._sync_duplicates_from_last_dups()  # NB-70
            if remaining:
                self.open_duplicates_gallery()
                QTimer.singleShot(50, lambda: self.gallery_view.dup_gallery.verticalScrollBar().setValue(dup_scroll))
            else:
                # clear groups on empty 
                self.last_dups = None
                self.last_dups_groups = []
                QMessageBox.information(self, t("info_done"), t("info_no_more_dups"))
                self.stack.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(True)
                self.combo_view_mode.setCurrentIndex(0)
                self.combo_view_mode.blockSignals(False)
                self.change_view_mode(0)
        else:
            # The model already dropped the deleted rows in place, so a full
            # reopen is both unnecessary and harmful: it resets the scroll
            # position the user is working from.
            self.last_dups = None
            self.last_dups_groups = []
            try:
                self.gallery_view.restore_delete_anchor(_gallery_anchor)
            except Exception:
                pass

    def copy_selected_files(self):
        if self.stack.currentIndex() != 4:
            return
        items = self.gallery_view.get_selected_items()
        if not items:
            logger.info("copy_selected_files: no selection")
            self.statusBar().showMessage(t("status_no_selection"), 2000)
            return
        files = [it.data(ROLE_FILEPATH) for it in items
                 if it.data(ROLE_FILEPATH) and os.path.exists(it.data(ROLE_FILEPATH))]
        if not files:
            logger.info("copy_selected_files: selection has no existing files")
            self.statusBar().showMessage(t("status_no_selection"), 2000)
            return
        self.clipboard_files = files
        self.clipboard_action = "copy"
        self.btn_paste.setEnabled(True)
        # clear streak - previous move-state entries never match
        # this copy set and would accumulate forever (memory leak).
        self._cut_missing_streak.clear()
        # put into SYSTEM clipboard so Explorer can paste
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(fp) for fp in self.clipboard_files])
        QApplication.clipboard().setMimeData(mime)
        logger.info(f"copy_selected_files: {len(self.clipboard_files)} file(s)")
        self._cut_watch_timer.stop()  # not a move, nothing to watch
        self.statusBar().showMessage(t("status_copied", n=len(self.clipboard_files)), 3000)

    def cut_selected_files(self):
        # (U1d): text-forward + modal guard.
        if _dispatch_forward_text("cut"):
            return
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        if self.stack.currentIndex() != 4:
            return
        items = self.gallery_view.get_selected_items()
        if not items:
            logger.info("cut_selected_files: no selection")
            self.statusBar().showMessage(t("status_no_selection"), 2000)
            return
        files = [it.data(ROLE_FILEPATH) for it in items
                 if it.data(ROLE_FILEPATH) and os.path.exists(it.data(ROLE_FILEPATH))]
        if not files:
            logger.info("cut_selected_files: selection has no existing files")
            self.statusBar().showMessage(t("status_no_selection"), 2000)
            return
        self.clipboard_files = files
        self.clipboard_action = "move"
        self.btn_paste.setEnabled(True)
        # clear old streak (fresh cut, fresh detection)
        self._cut_missing_streak.clear()
        # put into SYSTEM clipboard with Move intent (Windows Explorer "Cut")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(fp) for fp in self.clipboard_files])
        try:
            # Preferred DropEffect: DROPEFFECT_MOVE = 2 (little-endian DWORD)
            mime.setData("Preferred DropEffect", b"\x02\x00\x00\x00")
        except Exception:
            pass
        QApplication.clipboard().setMimeData(mime)
        logger.info(f"cut_selected_files: {len(self.clipboard_files)} file(s)")
        # start watching for external move (Explorer Ctrl+V elsewhere)
        self._cut_watch_timer.start()
        self.statusBar().showMessage(t("status_cut", n=len(self.clipboard_files)), 3000)

    @_busy_guard_text_aware  # busy paste - text-forward + file paste
    def paste_files(self):
        # if text input focused - forward to native paste
        fw = QApplication.focusWidget()
        if fw is not None and hasattr(fw, "canPaste") and hasattr(fw, "paste"):
            try:
                if fw.canPaste():
                    fw.paste()
                    return
                else:
                    if isinstance(fw, (QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser)):
                        return
            except Exception:
                pass
        # [PATCH-1.1-FIX11-NB128] modal guard
        _mw = QApplication.activeModalWidget()
        if _mw is not None and _mw is not self:
            return
        if self._guard_scan():
            return
        # require gallery 
        if self.stack.currentIndex() != 4:
            self.statusBar().showMessage(t("status_paste_gallery_only"), 2000)
            return
        # forbid paste in dups-view (no meaningful target)
        if self.current_gallery_context == "ALL_DUPLICATES":
            self.statusBar().showMessage(t("status_paste_dups_forbidden"), 2000)
            return
        if not self.clipboard_files or not self.current_gallery_context:
            return
        # defensive - clip board state must be valid
        if self.clipboard_action not in ("copy", "move"):
            logger.warning(
                f"paste_files: unknown clipboard_action "
                f"{self.clipboard_action!r}, aborting")
            return
        # forbid paste in months/years - no single target folder
        # (current_gallery_context = "2024-03" or "2024" is not a date key).
        _paste_mode = ["days", "months", "years", "events", "duplicates"][
            self.combo_view_mode.currentIndex()]
        if _paste_mode in ("months", "years"):
            self.statusBar().showMessage(t("status_paste_gallery_only"), 2000)
            return
        # internal paste - stop external-move watcher
        self._cut_watch_timer.stop()
        # determine target dir first - avoid phantom undo step
        cal_data = self.calendars[self.current_cal_name]
        target_dir = ""
        mode_for_paste = ["days", "months", "years", "events", "duplicates"][
            self.combo_view_mode.currentIndex()]
        if mode_for_paste == "events":
            # event context is event name, not date
            ev_files = self.categories.get(self.current_gallery_context, [])
            if not ev_files:
                self.statusBar().showMessage(t("status_paste_empty_event"), 3000)
                return
            target_dir = os.path.dirname(ev_files[0])
        elif self.current_gallery_context in cal_data and cal_data[self.current_gallery_context]:
            target_dir = os.path.dirname(cal_data[self.current_gallery_context][0])
        elif self.current_gallery_context == "ALL_DUPLICATES" or not target_dir:
            target_dir = os.path.dirname(self.clipboard_files[0]) if self.clipboard_files else ""
        if not target_dir:
            return
        # pre-scan paste - skip if nothing to do (no phantom undo step)
        has_work = False
        for _fp in self.clipboard_files:
            if not os.path.exists(_fp):
                continue
            _dest = os.path.join(target_dir, os.path.basename(_fp))
            if os.path.abspath(_dest) != os.path.abspath(_fp):
                has_work = True
                break
        if not has_work:
            # no-op paste feedback 
            self.statusBar().showMessage(t("status_nothing_to_paste"), 2000)
            if self.clipboard_files:
                self.btn_paste.setEnabled(False)
                self.clipboard_files = []
            return
        n = len(self.clipboard_files)
        if n > 1:
            self.progress_bar.setRange(0, n)
            self.progress_bar.setFormat("%v / %m")
            self.progress_bar.show()
            _process_ui()  # 
        self.save_state_for_undo()
        success_count = 0
        moved = []       # src->dest for move
        created = []     # dest paths for copy (for undo)
        remaining = []   # files user skipped or that failed
        overwritten = [] # (trash_path, orig_path) of replaced dest
        for idx, fp in enumerate(self.clipboard_files):
            if n > 1 and idx % 3 == 0:
                self.progress_bar.setValue(idx + 1)
                _process_ui()  # 
            if not os.path.exists(fp):
                continue  # gone, drop silently
            dest = os.path.join(target_dir, os.path.basename(fp))
            # samefile catches hardlinks + case-insensitive FS
            _is_same = False
            try:
                if os.path.exists(dest):
                    _is_same = os.path.samefile(dest, fp)
                else:
                    _is_same = os.path.abspath(dest) == os.path.abspath(fp)
            except (OSError, ValueError):
                _is_same = os.path.abspath(dest) == os.path.abspath(fp)
            if _is_same:
                success_count += 1
                continue
            if os.path.exists(dest):
                reply = QMessageBox.question(
                    self, t("confirm_overwrite"),
                    t("confirm_overwrite_body", name=os.path.basename(dest)),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                if reply != QMessageBox.StandardButton.Yes:
                    remaining.append(fp)
                    continue
                # preserve overwritten file for undo BEFORE copy/move
                # destroys it. If trash fails (locked, permission), skip the
                # whole paste for this file - otherwise copy2/move would
                # silently overwrite dest and lose original content forever.
                ok_trash, tp, _ = move_to_trash(dest)
                if not ok_trash:
                    logger.warning(
                        f"paste: could not trash {dest}, skipping to "
                        f"avoid overwriting without backup")
                    remaining.append(fp)
                    continue
                # tp can be None if file already gone - no undo needed
                if tp:
                    overwritten.append((tp, dest))
            _dest_existed_before = os.path.exists(dest)
            try:
                if self.clipboard_action == "copy":
                    shutil.copy2(fp, dest)
                    created.append(dest)  # track for undo
                elif self.clipboard_action == "move":
                    shutil.move(fp, dest)
                    # (P0): record BEFORE purge. If purge
                    # raises, undo still has the pair -- otherwise
                    # cleanup in except deletes the only copy.
                    moved.append((fp, dest))
                    self._purge_path_everywhere(fp)
                date_obj = get_file_date(dest, os.path.basename(target_dir), self.priority)
                if date_obj is None:
                    date_obj = datetime.date.today()
                dest_date = date_obj.strftime("%Y-%m-%d")
                # dedupe path across OTHER dates (preserve categories)
                for _d in list(cal_data.keys()):
                    if _d != dest_date and dest in cal_data[_d]:
                        cal_data[_d].remove(dest)
                        if not cal_data[_d]:
                            del cal_data[_d]
                cal_data.setdefault(dest_date, [])
                if dest not in cal_data[dest_date]:
                    cal_data[dest_date].append(dest)
                # (P2): events mode - the file was copied/moved
                # INTO the event folder, but self.categories was not
                # updated. open_gallery("events") rebuilds from
                # categories, so the user saw "nothing happened".
                # For copy: add dest to event. For move:
                # _purge_path_everywhere above already removed the
                # OLD path; add dest to the SAME event so membership
                # survives the move-in-place (A6 still applies to
                # cross-calendar moves).
                if mode_for_paste == "events":
                    _ev = self.current_gallery_context
                    if _ev and _ev != "ALL_DUPLICATES":
                        _evlist = self.categories.setdefault(_ev, [])
                        if dest not in _evlist:
                            _evlist.append(dest)
                success_count += 1
            except Exception as e:
                QMessageBox.warning(self, t("error_title"),
                                    t("error_paste", path=fp, err=str(e)))
                # [PATCH-1.1-FIX12-NB95] if we trashed the original
                # dest during overwrite, restore it on copy failure
                # (otherwise the file is lost - only in trash, and
                # user may not realize Ctrl+Z is needed).
                _restored_overwrite = False
                if (self.clipboard_action == "copy"
                        and overwritten
                        and overwritten[-1][1] == dest):
                    _last_tp, _last_orig = overwritten[-1]
                    if os.path.exists(dest):
                        try:
                            os.remove(dest)
                        except OSError:
                            pass
                    if os.path.exists(_last_tp):
                        _ok_rst, _ = restore_from_trash(_last_tp, dest)
                        if _ok_rst:
                            overwritten.pop()
                            _restored_overwrite = True
                            logger.info(
                                f"paste: restored overwritten dest "
                                f"after failed copy: {dest}")
                        else:
                            logger.warning(
                                f"paste: could not restore overwritten "
                                f"dest - original remains in trash: {dest}")
                if (not _restored_overwrite
                        and self.clipboard_action == "copy"
                        and not _dest_existed_before
                        and os.path.exists(dest)):
                    try:
                        os.remove(dest)
                    except OSError:
                        pass
                # [PATCH-1.1-FIX15-A1-NB125] move + overwrite + partial
                # dest: original dest was trashed, shutil.move failed
                # mid-copy (dest partial, fp still on disk). Treat dest
                # as partial of this attempt, restore original, keep fp
                # for retry. Without this, fp dropped from clipboard,
                # partial dest orphaned, undo blocked by occupied path.
                if (self.clipboard_action == "move"
                        and overwritten
                        and overwritten[-1][1] == dest
                        and os.path.exists(fp)):
                    _last_tp, _last_orig = overwritten[-1]
                    if os.path.exists(dest):
                        try:
                            os.remove(dest)
                        except OSError:
                            pass
                    if os.path.exists(_last_tp):
                        _ok_rst2, _ = restore_from_trash(_last_tp, dest)
                        if _ok_rst2:
                            overwritten.pop()
                            _restored_overwrite = True
                            logger.info(
                                f"paste: restored overwritten dest "
                                f"after failed move: {dest}")
                    remaining.append(fp)
                    continue
                # NB-52: for move, dest is the only copy on disk.
                # Main-body exception fired after shutil.move but
                # before calendar update -> phantom calendar (fp in
                # calendar but file no longer there, dest orphaned).
                # Purge fp and add dest with fallback today-date so
                # calendar matches disk. Best-effort: if this also
                # raises, user will pick it up on next rescan.
                # NB-90: only fixup when move ACTUALLY removed src.
                # shutil.move on cross-FS may fail mid-copy - dest is
                # created, src still present. Previously we purged
                # valid src from calendar and installed a possibly-
                # corrupt dest (data-loss-adjacent).
                if (self.clipboard_action == "move"
                        and os.path.exists(dest)
                        and not os.path.exists(fp)):
                    try:
                        for _dd in list(cal_data.keys()):
                            if fp in cal_data[_dd]:
                                cal_data[_dd].remove(fp)
                                if not cal_data[_dd]:
                                    del cal_data[_dd]
                        _today = datetime.date.today().strftime("%Y-%m-%d")
                        for _dd in list(cal_data.keys()):
                            if _dd != _today and dest in cal_data[_dd]:
                                cal_data[_dd].remove(dest)
                                if not cal_data[_dd]:
                                    del cal_data[_dd]
                        cal_data.setdefault(_today, [])
                        if dest not in cal_data[_today]:
                            cal_data[_today].append(dest)
                    except Exception as _e2:
                        logger.warning(
                            f"paste: post-move calendar fixup failed: {_e2}")
                # [PATCH-1.1-FIX16-C2] move without overwrite:
                # if shutil.move failed mid-copy, fp still exists,
                # dest is partial. Remove partial dest, keep fp.
                if (self.clipboard_action == "move"
                        and os.path.exists(fp)
                        and os.path.exists(dest)):
                    if os.path.exists(dest):
                        try:
                            os.remove(dest)
                        except OSError:
                            pass
                    remaining.append(fp)
                    continue
                # NB-72: for move-action, if shutil.move already
                # succeeded, fp no longer exists on disk. Re-adding it
                # to `remaining` yields a dead path in the clipboard
                # and a misleading "kept in clipboard: M" message.
                if self.clipboard_action == "copy" or not os.path.exists(dest):
                    remaining.append(fp)  # keep for retry
        # record action for undo
        _action = {}
        if moved:
            _action["moved"] = moved
        if created:
            _action["created"] = created
        if overwritten:
            _action["overwritten"] = overwritten
        if _action and self.undo_actions:
            self.undo_actions[-1] = _action
        elif not _action and self.undo_actions:
            self.history.pop()
            self.undo_actions.pop()
            self._update_undo_buttons()
        self.last_dups = None
        self.last_dups_groups = []
        # NB-71: progress bar was shown above for n > 1; hide here.
        if n > 1:
            self.progress_bar.hide()
        self.save_json()
        # NB-22: skip change_view_mode when opening a gallery directly -
        # it caused a brief calendar->gallery flash. open_gallery rebuilds
        # the target view itself.
        mode = ["days", "months", "years", "events", "duplicates"][self.combo_view_mode.currentIndex()]
        if self.current_gallery_context and mode != "duplicates":
            self.open_gallery(self.current_gallery_context, mode)
        else:
            self.change_view_mode(self.combo_view_mode.currentIndex())
        # retain failed/skipped in clipboard
        self.clipboard_files = remaining
        self.btn_paste.setEnabled(bool(remaining))
        # if cut and some files remain unprocessed, resume watching
        # for external moves so user can still Ctrl+V them in Explorer.
        if remaining and self.clipboard_action == "move":
            self._cut_watch_timer.start()
        if remaining:
            self.statusBar().showMessage(
                t("status_paste_partial", n=success_count, left=len(remaining)), 4000)

    # ---- persistence
    def save_json(self):
        """Debounced: restart 500ms timer. Real write happens in _do_save_json."""
        self._save_timer.start()

    def _ask_backup_fail_save_anyway(self):
        """Confirm a destructive save that could not be backed up.

        Returns True if the user accepts that the previous on-disk state
        will be replaced without a snapshot. Returns False to cancel this
        attempt, leaving the (possibly intact) DB as it is.
        """
        try:
            reply = QMessageBox.question(
                self, t("backup_fail_title"), t("backup_fail_body"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                defaultButton=QMessageBox.StandardButton.No)
        except Exception:
            logger.exception("backup-fail dialog failed, cancelling save")
            return False
        return reply == QMessageBox.StandardButton.Yes

    def _do_save_json(self, force=False, skip_backup_dialog=None):
        """Persist the in-memory state into SQLite.

        Returns True=ok, False=failed-or-cancelled, None=deferred.

        The method name is kept from v1.x because about thirty call sites
        and the closeEvent path depend on this return contract. v2 writes
        rows, not a JSON document: the whole-document rewrite is gone, so
        a save no longer costs proportional to library size.

        force=True bypasses the busy check (closeEvent, restore).
        skip_backup_dialog=True bypasses the backup-failure question and
        defaults to `force` for backward compatibility.
        """
        if skip_backup_dialog is None:
            skip_backup_dialog = force
        if not force and getattr(self, "_busy", False):
            # never write mid-file-operation; the final save follows
            self._save_timer.start()
            return None
        try:
            new_state = {
                "calendars": self.calendars,
                "duplicates": {k: list(v) for k, v in self.duplicates.items()},
                "categories": self.categories,
                "priority": self.priority,
                "current_cal": self.current_cal_name,
            }
            new_count, _new_cal, _new_cat = _count_files_in_state(new_state), \
                *_count_files_in_state_split(new_state)
            old_count = getattr(self, "_last_saved_count", -1)
            _old_cal = getattr(self, "_last_saved_cal_count", -1)
            _old_cat = getattr(self, "_last_saved_cat_count", -1)

            # Snapshot before a save that would remove a large share of the
            # library. Thresholds mirror v1.x: any drop to zero always
            # triggers, below _MIN_BACKUP_THRESHOLD small deltas do not
            # (otherwise tiny libraries churn every backup slot).
            _needs_backup = False
            if old_count > 0 and new_count == 0:
                _needs_backup = True
            elif (old_count >= _MIN_BACKUP_THRESHOLD and new_count >= 0
                    and new_count < old_count * 0.95):
                _needs_backup = True
            if _old_cal > 0 and _new_cal == 0:
                _needs_backup = True
            elif (_old_cal >= _MIN_BACKUP_THRESHOLD and _new_cal >= 0
                    and _new_cal < _old_cal * 0.95):
                _needs_backup = True
            if _old_cat > 0 and _new_cat == 0:
                _needs_backup = True
            elif (_old_cat >= _MIN_BACKUP_THRESHOLD and _new_cat >= 0
                    and _new_cat < _old_cat * 0.95):
                _needs_backup = True

            _backup_failed = False
            if _needs_backup:
                try:
                    _b = self.store.backup(
                        reason=f"counts {old_count}->{new_count} "
                               f"cal {_old_cal}->{_new_cal} "
                               f"cat {_old_cat}->{_new_cat}")
                    if _b is None:
                        _backup_failed = True
                except Exception as e:
                    logger.error(f"pre-save backup raised: {e}")
                    _backup_failed = True
                if _backup_failed:
                    # Do not silently replace the library with a smaller
                    # one and no snapshot to fall back to.
                    if not skip_backup_dialog:
                        if not self._ask_backup_fail_save_anyway():
                            logger.warning("User cancelled save (backup failed)")
                            try:
                                self.statusBar().showMessage(
                                    t("backup_fail_cancelled"), 5000)
                            except Exception:
                                pass
                            return False
                        logger.warning("User accepted save without backup")

            if not self.store.sync_state(new_state, reason="save"):
                try:
                    self.statusBar().showMessage(t("error_save_failed"), 5000)
                except Exception:
                    pass
                return False

            # The DB was written, so these become the next baseline even if
            # the backup above failed.
            self._last_saved_count = new_count
            if _new_cal >= 0:
                self._last_saved_cal_count = _new_cal
            if _new_cat >= 0:
                self._last_saved_cat_count = _new_cat
            if _backup_failed:
                try:
                    self.statusBar().showMessage(t("warn_backup_failed"), 5000)
                except Exception:
                    pass
            return True
        except Exception:
            logger.exception("save failed")
            try:
                self.statusBar().showMessage(t("error_save_failed"), 5000)
            except Exception:
                pass
            return False

    def _migrate_v1_json(self):
        """One-shot v1 JSON -> SQLite migration at startup.

        A copy of the source JSON is kept next to it so the user can always
        go back to a v1 build. Any mismatch in row counts aborts the
        migration, drops the partial DB and returns None, which leaves the
        app in a clean empty state rather than a silently truncated one.
        """
        _copy = Path(str(self.json_path) + ".pre-v2.bak")
        try:
            if not _copy.exists():
                shutil.copy2(self.json_path, str(_copy))
                logger.info(f"v1 JSON copied to {_copy.name}")
        except OSError as e:
            logger.warning(f"pre-migration copy failed: {e}")
        try:
            report = self.store.migrate_from_json(self.json_path)
        except MigrationError as e:
            logger.error(f"migration failed: {e}")
            self.store.close()
            for suffix in ("", "-wal", "-shm"):
                f = Path(str(self.store.db_path) + suffix)
                try:
                    if f.exists():
                        f.unlink()
                except OSError:
                    pass
            QTimer.singleShot(100, lambda: msg_error(
                self, t("migration_failed_title"),
                t("migration_failed_body", error=str(e))))
            return None
        logger.info(f"migrated v1 JSON: {report['stored']}")
        self.store.backup(reason="post-migration")
        QTimer.singleShot(100, lambda: self.statusBar().showMessage(
            t("migration_done", n=report["stored"].get("paths", 0)), 8000))
        return self.store.read_state()

    def load_last_session(self):
        """Load the library from SQLite, migrating v1 JSON on first v2 run.

        The v1 JSON is never rewritten or deleted: it stays as the user's
        downgrade path and as the export format.
        """
        _state = None
        try:
            # Make sure the schema exists before anything asks is_ready():
            # a first run has no DB file at all, and a save must never be
            # the first thing that touches a missing schema.
            self.store.ensure_schema()
            if self.store.is_ready():
                _state = self.store.read_state()
                logger.info(f"loaded v2 library: {self.store.counts()}")
            elif os.path.exists(self.json_path):
                _state = self._migrate_v1_json()
            else:
                _state = {
                    "calendars": {}, "duplicates": {}, "categories": {},
                    "priority": list(DEFAULT_PRIORITY), "current_cal": "",
                }
        except Exception as e:
            logger.exception(f"load_last_session failed: {e}")
            _state = None
        if _state:
            try:
                # Validate everything, then commit: a bad value must not
                # leave half-updated state behind (see BUG-A in v1.x).
                _raw_cals = _state.get("calendars") or {}
                if not isinstance(_raw_cals, dict):
                    logger.warning("load: calendars is not a dict, resetting")
                    _raw_cals = {}
                _raw_dups = _state.get("duplicates") or {}
                _dups_ok = {}
                if isinstance(_raw_dups, dict):
                    for _dk, _dv in _raw_dups.items():
                        try:
                            _dups_ok[_dk] = set(_dv) if _dv is not None else set()
                        except (TypeError, ValueError):
                            logger.warning(
                                f"load: bad duplicates value for {_dk!r}, "
                                f"using empty set")
                            _dups_ok[_dk] = set()
                _raw_cats = _state.get("categories") or {}
                if not isinstance(_raw_cats, dict):
                    logger.warning("load: categories is not a dict, resetting")
                    _raw_cats = {}
                self.calendars = _raw_cals
                self.duplicates = _dups_ok
                self.categories = _raw_cats
                self.priority = _state.get("priority") or list(DEFAULT_PRIORITY)
                self.current_cal_name = _state.get("current_cal") or ""
            except Exception as e:
                logger.warning(f"load_last_session state apply failed: {e}")
        # validate types BEFORE _sanitize_calendars() - a corrupted
        # JSON with "calendars": [...] or "categories": null would crash
        # at .keys() call outside try/except in _sanitize.
        if not isinstance(self.calendars, dict):
            logger.warning(
                f"load: calendars is {type(self.calendars).__name__}, "
                f"resetting to empty")
            self.calendars = {DEFAULT_CALENDAR_NAME: {}}
        if not isinstance(self.duplicates, dict):
            logger.warning(
                f"load: duplicates is {type(self.duplicates).__name__}, "
                f"resetting to empty")
            self.duplicates = {}
        if not isinstance(self.categories, dict):
            logger.warning(
                f"load: categories is {type(self.categories).__name__}, "
                f"resetting to empty")
            self.categories = {}
        # (NB-28): sanitize priority ELEMENTS, not just list-ness.
        # A corrupted JSON like "priority": [1, 2, 3] previously passed
        # isinstance(list) and yielded 0 files on next scan.
        self.priority = _sanitize_priority_list(self.priority)
        # (P0): PRIO_CTIME is unsupported on Linux (st_ctime = metadata change,
        # not creation). Filter it out and notify user if it was present.
        if platform.system() == "Linux":
            _had_ctime = PRIO_CTIME in self.priority
            self.priority = [p for p in self.priority if p != PRIO_CTIME]
            # (U4a): if priority was ["ctime"] only, the
            # filter leaves an empty list -> get_file_date returns
            # None for every file -> "0 files" scan. Fall back.
            if not self.priority:
                self.priority = [p for p in DEFAULT_PRIORITY
                                 if p != PRIO_CTIME]
            if _had_ctime:
                QTimer.singleShot(100, lambda: self.statusBar().showMessage(
                    "File creation date (PRIO_CTIME) is unavailable on Linux", 5000))
        if not self.calendars:
            self.calendars = {DEFAULT_CALENDAR_NAME: {}}
        if (not self.current_cal_name
                or not isinstance(self.current_cal_name, str)
                or self.current_cal_name not in self.calendars):
            self.current_cal_name = next(iter(self.calendars))
        removed = self._sanitize_calendars()
        if removed:
            # Persist the cleanup before any view queries SQLite; otherwise
            # the old duplicate path spellings remain visible until the
            # debounced save fires.
            self._save_timer.stop()
            self._do_save_json(force=True)
            QTimer.singleShot(100, lambda: msg_warning(
                self, t("data_cleanup_title"),
                t("data_cleanup_body", n=removed)))
        # re-validate current_cal_name AFTER sanitize. 
        # dropped non-str calendar names but the pre-sanitize fallback
        # could pick one (next(iter(calendars)) returns int key if
        # present), and the old `not in calendars: calendars[...] = {}
        # ` block would re-add it, crashing update_combo -> addItems.
        # Scenario unreachable via plain JSON (keys always str) but
        # the fix closes the loop.
        if (not isinstance(self.current_cal_name, str)
                or self.current_cal_name not in self.calendars):
            if self.calendars:
                self.current_cal_name = next(iter(self.calendars))
            else:
                self.calendars = {DEFAULT_CALENDAR_NAME: {}}
                self.current_cal_name = DEFAULT_CALENDAR_NAME
        if self.current_cal_name not in self.calendars:
            self.calendars[self.current_cal_name] = {}
        if self.current_cal_name not in self.duplicates:
            self.duplicates[self.current_cal_name] = set()
        # restore language file if configured
        lang_file = self.config.get("language_file")
        # (P2): validate type -- corrupted config with
        # "language_file": 123 would crash os.path.exists(123)
        # at startup (outside try block).
        if not isinstance(lang_file, str):
            lang_file = None
        if lang_file and os.path.exists(lang_file):
            try:
                tr.load_from_file(lang_file)
                self.settings_view.update_language_label()
            except Exception:
                pass
        self.update_combo()
        # (P1): sync Settings priority UI with loaded priority.
        # SettingsWidget created in setup_ui with default priority;
        # load_last_session changes self.priority but not the UI list.
        # Without sync, first user action on the list fires
        # save_priorities() with DEFAULT order -- overwrites custom
        # priority silently. User prefs lost.
        try:
            _lw = self.settings_view.list_widget
            _lw.blockSignals(True)
            try:
                _lw.clear()
                for _p in self.priority:
                    self.settings_view._add_priority_item(_p)
            finally:
                # NB-89: blockSignals(False) MUST run even if a
                # priority item raises. Otherwise rowsMoved ->
                # save_priorities stays disconnected forever, and
                # drag-n-drop in priority list silently no-ops.
                _lw.blockSignals(False)
        except Exception as _e:
            logger.warning(
                f"load_last_session: settings sync failed: {_e}")
        # Baseline counters for the drop-detection that guards backups.
        # Taken from what is actually persisted, so the first save of a
        # session never mistakes a fresh DB for a catastrophic loss.
        try:
            _c = self.store.counts()
            self._last_saved_cal_count = _c.get("paths", 0)
            self._last_saved_cat_count = _c.get("event_paths", 0)
            self._last_saved_count = self._last_saved_cal_count + \
                self._last_saved_cat_count
        except Exception as _e:
            logger.warning(f"load_last_session: baseline counters failed: {_e}")
            self._last_saved_cal_count = 0
            self._last_saved_cat_count = 0
            self._last_saved_count = 0
        # NB-49: apply saved view mode (already set in setup_ui,
        # but this call also triggers the actual view render).
        self.change_view_mode(self.combo_view_mode.currentIndex())

    def closeEvent(self, event):
        # busy close guard - don't destroy window during file operation
        if getattr(self, "_busy", False):
            try:
                self.statusBar().showMessage(t("status_busy"), 3000)
            except Exception:
                pass
            event.ignore()
            return
        # stop cut-watch BEFORE any dialog - QMessageBox.exec spins
        # a nested event loop, letting the timer fire mid-close (purge +
        # rebuild racing with the final save).
        try:
            self._cut_watch_timer.stop()
        except Exception:
            pass
        # flush debounced save 
        self._save_timer.stop()
        # [PATCH-1.1-FIX10-07]
        # Stop PreviewCounterThread before anything else
        if hasattr(self.gallery_view, "_preview_counter") and self.gallery_view._preview_counter:
            _pc = self.gallery_view._preview_counter
            self.gallery_view._preview_counter = None
            _pc.stop()
            if _pc.isRunning():
                _pc.wait(2000)
        # NB-135: first save with skip_backup_dialog=False so user is
        # prompted before overwriting if backup fails.
        save_ok = self._do_save_json(skip_backup_dialog=False) is not False
        _user_forced_close = not save_ok
        if save_ok:
            reply = QMessageBox.question(
                self, t("title_exit"), t("confirm_exit"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        else:
            reply = QMessageBox.question(
                self, t("title_exit"),
                t("error_save_failed") + "\n\n" + t("confirm_exit_anyway"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            # config save only when actually closing
            self.save_config()
            # short timeouts 
            self.statusBar().showMessage(t("status_closing"), 5000)
            # bounded waits - never freeze the window forever
            if self.scan_thread:
                self._scan_cancelled = True
                _th = self.scan_thread
                self.scan_thread = None
                _th.stop()  # waits up to 5s
                if _th.isRunning():
                    logger.warning("closeEvent: scan thread alive, "
                                   "waiting 10s more")
                    if not _th.wait(10000):
                        logger.error("scan thread won't die, terminating")
                        _th.terminate()
                        _th.wait(2000)
            if self.dup_thread:
                _th = self.dup_thread
                self.dup_thread = None
                _th.stop()
                if _th.isRunning():
                    logger.warning("closeEvent: dup thread alive, "
                                   "waiting 10s more")
                    if not _th.wait(10000):
                        logger.error("dup thread won't die, terminating")
                        _th.terminate()
                        _th.wait(2000)
            self._cut_watch_timer.stop()  # stop polling timer
            # [PATCH-1.1-FIX3-G]
            _pools = [
                self.calendar_view.threadpool,
                self.gallery_view.list_widget.threadpool,
                self.gallery_view.dup_gallery.threadpool,
            ]
            _bg_pool = getattr(self.gallery_view.list_widget, "_bg_pool", None)
            if _bg_pool is not None:
                _pools.append(_bg_pool)
            # [PATCH-1.1-FIX12] also drain calendar_view._bg_pool -
            # otherwise calendar bg threads may linger after close
            _cal_bg = getattr(self.calendar_view, "_bg_pool", None)
            if _cal_bg is not None:
                _pools.append(_cal_bg)
            for pool in _pools:
                pool.clear()
                pool.waitForDone(1500)
            QThreadPool.globalInstance().clear()
            QThreadPool.globalInstance().waitForDone(2000)
            self._end_scan()  # - close the dialog if still open
            # final save after all threads stopped - scan_finished may
            # have added files during the confirmation dialog's nested event
            # loop, and the debounced save timer was stopped before dialog.
            self._save_timer.stop()
            # check final save. If it fails (disk lost right
            # at close), user must see at least a warning before
            # the window is destroyed.
            # (C5c): force=True bypasses _busy (we already
            # checked it at the top), but skip_backup_dialog=False
            # so NB-36 dialog fires if backup fails again -- user
            # gets a final chance to cancel the destructive save.
            # [PATCH-1.1-02b]
            _final_ok = self._do_save_json(
                force=True, skip_backup_dialog=False)
            if _final_ok is False:
                if _user_forced_close:
                    logger.warning(
                        "closeEvent: final save failed after user "
                        "chose close-anyway - closing anyway")
                    event.accept()
                    return
                try:
                    logger.error(
                        "closeEvent: final save failed")
                    msg_error(self, t("error_title"),
                              t("error_save_failed"))
                except Exception:
                    pass
                # NB-87: do not force-close on save failure. User must
                # be able to fix disk-full / permissions and retry.
                # NB-133: restore UI state we tore down above so the
                # window is usable again (btn_import was disabled and
                # thread pools already drained).
                try:
                    self.btn_import.setEnabled(True)
                    self.btn_cancel_scan.hide()
                    self.progress_bar.hide()
                    self.progress_bar.setRange(0, 100)
                    self.statusBar().showMessage(
                        t("error_save_failed"), 5000)
                    if (self.clipboard_action == "move"
                            and self.clipboard_files):
                        self._cut_watch_timer.start()
                    # [PATCH-1.1-FIX16-C13] restart preview counter
                    if (self.config.get("bg_thumb_gen", False)
                            and self.stack.currentIndex() == 4
                            and not self.gallery_view.is_dups_mode
                            and getattr(self.gallery_view, "_preview_counter", None) is None):
                        _gdata = getattr(self.gallery_view, "raw_grouped_data", None)
                        if _gdata:
                            self.gallery_view._start_preview_count(_gdata)
                except Exception:
                    logger.exception("closeEvent: UI restore failed")
                event.ignore()
                return
            event.accept()
        else:
            # (NB-27): resume cut-watch if it was active before close.
            # Otherwise user's "cancel close" silently disables
            # external-move detection for the rest of the session:
            # subsequent Explorer Ctrl+V would leave stale calendar
            # entries until manual rescan / Find missing files.
            if (self.clipboard_action == "move"
                    and self.clipboard_files):
                try:
                    self._cut_watch_timer.start()
                except Exception:
                    pass
            # [PATCH-1.1-FIX15-P2-7] closeEvent stopped PreviewCounterThread
            # before confirmation. If user cancels, restart it so
            # background preview progress doesn't silently stay dead.
            try:
                if (self.config.get("bg_thumb_gen", False)
                        and self.stack.currentIndex() == 4
                        and not self.gallery_view.is_dups_mode):
                    if getattr(self.gallery_view, "_preview_counter", None) is None:
                        _gdata = getattr(self.gallery_view, "raw_grouped_data", None)
                        if _gdata:
                            self.gallery_view._start_preview_count(_gdata)
            except Exception:
                logger.exception(
                    "closeEvent cancel: preview counter restart failed")
            event.ignore()


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
