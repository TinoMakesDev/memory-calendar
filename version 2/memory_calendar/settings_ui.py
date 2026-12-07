"""settings, help and Organize pages.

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



# [PATCH-1.1-FIX4-05a]
# ============================================================
#                     RESORT PROGRESS DIALOG
# ============================================================
class ResortProgressDialog(QDialog):
    def __init__(self, total, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Applying priority")
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        # [PATCH-1.1-FIX9-10] bigger dialog + larger text/bar
        self.setFixedSize(480, 160)
        self.setWindowFlags(
            self.windowFlags() & ~Qt.WindowType.WindowCloseButtonHint
            & ~Qt.WindowType.WindowContextHelpButtonHint
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)
        lbl = QLabel("Please wait while files are re-sorted...")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("font-size: 14px;")
        layout.addWidget(lbl)
        self.bar = QProgressBar()
        self.bar.setRange(0, total)
        self.bar.setFormat("%v / %m")
        self.bar.setTextVisible(True)
        # local override: taller bar + larger font, so %-numbers stay
        # legible even when the chunk fills the whole widget.
        self.bar.setStyleSheet(
            "QProgressBar { font-size: 14px; font-weight: bold; "
            "min-height: 28px; max-height: 30px; border-radius: 8px; } "
            "QProgressBar::chunk { border-radius: 7px; }")
        layout.addWidget(self.bar)
    def set_progress(self, cur, total):
        try:
            if total > 0 and self.bar.maximum() != total:
                self.bar.setRange(0, total)
            self.bar.setValue(cur)
        except RuntimeError:
            pass


# ============================================================
#                     SCAN PROGRESS DIALOG ()
# ============================================================
class ScanProgressDialog(QWidget):
    """Translucent, centred import overlay.

    It covers the window with a dim layer and a progress card, but it is not
    a modal dialog: the event loop keeps running, so the bar actually moves
    and the window can repaint while a large folder is scanned.
    """

    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("scan_overlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self._cancelled = False
        self._force_close = False

        self.card = QFrame(self)
        self.card.setObjectName("scan_card")
        self.card.setFixedWidth(460)
        self.card.setStyleSheet(
            f"QFrame#scan_card {{ background-color: {COLOR_SURFACE};"
            f" border: 1px solid {COLOR_BORDER}; border-radius: 14px; }}")
        card = QVBoxLayout(self.card)
        card.setContentsMargins(26, 22, 26, 20)
        card.setSpacing(12)

        title = QLabel(t("dialog_scanning_title"))
        self._title = title
        title.setStyleSheet(
            f"color: {COLOR_TEXT}; font-size: 17px; font-weight: 600;")
        self.lbl = QLabel(t("dialog_scanning_body"))
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 13px;")
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(True)
        self.bar.setFixedHeight(18)
        self.lbl_count = QLabel("")
        self.lbl_count.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 12px;")
        self.btn_cancel = QPushButton(t("toolbar_cancel"))
        self.btn_cancel.clicked.connect(self._on_cancel)
        row = QHBoxLayout()
        row.addWidget(self.lbl_count, 1)
        row.addWidget(self.btn_cancel)

        card.addWidget(title)
        card.addWidget(self.lbl)
        card.addWidget(self.bar)
        card.addLayout(row)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # ---- overlay behaviour
    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self._center_card()
        self.raise_()
        self.setFocus()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._center_card()

    def _center_card(self):
        try:
            self.card.adjustSize()
            w = self.card.width() or 460
            h = self.card.sizeHint().height()
            self.card.setGeometry(max(0, (self.width() - w) // 2),
                                  max(0, (self.height() - h) // 2), w, h)
        except Exception:
            pass

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(8, 10, 14, 150))

    def mousePressEvent(self, event):
        # Swallow clicks: the overlay is a progress surface, not a window.
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._on_cancel()
            return
        super().keyPressEvent(event)

    # ---- state
    def set_heading(self, title, body=""):
        try:
            if hasattr(self, "_title"):
                self._title.setText(title)
            self.lbl.setText(body or "")
        except RuntimeError:
            pass

    def set_progress(self, cur, total):
        try:
            if total and total > 0 and self.bar.maximum() != total:
                self.bar.setRange(0, total)
                self.bar.setFormat("%v / %m")
            if total and total > 0:
                self.bar.setValue(cur)
                self.lbl_count.setText(
                    t("scan_progress_count", cur=cur, total=total))
            else:
                self.lbl_count.setText(t("scan_progress_scanning"))
        except RuntimeError:
            pass

    def _on_cancel(self):
        if self._cancelled:
            return
        self._cancelled = True
        try:
            self.btn_cancel.setEnabled(False)
            self.btn_cancel.setText(t("status_stopping_scan"))
        except RuntimeError:
            pass
        self.cancel_requested.emit()

    def close(self):
        self._force_close = True
        super().close()

    def reject(self):
        self._on_cancel()


# ============================================================
#                     SETTINGS
# ============================================================
class SettingsWidget(QWidget):
    priorities_changed = Signal(list)
    cache_settings_changed = Signal(dict)
    cache_cleared = Signal()
    language_load_requested = Signal()
    language_export_requested = Signal()
    language_reset_requested = Signal()
    tutorial_requested = Signal()
    # [PATCH-1.1-06a]
    calendar_export_requested = Signal()
    # [PATCH-1.1-FIX2-05a]
    events_export_requested = Signal()
    events_import_requested = Signal()
    calendar_import_requested = Signal()
    data_find_missing_requested = Signal()  # 
    data_restore_backup_requested = Signal()  # 
    # hotkey editor signals
    hotkey_changed = Signal(str, str)          # (action_id, portable_seq)
    hotkey_profile_changed = Signal(str)       # "auto"|"windows"|"darwin"|"linux"
    hotkey_reset_requested = Signal()
    resort_requested = Signal()

    def __init__(self, current_priority, cache_config):
        super().__init__()        # keep live reference to MainWindow.config so conflict
        # detection and profile rendering always read current state
        # (same dict object as MainWindow.config).
        self._cache_cfg = cache_config
        self._hk_edits = {}
        self._hk_labels = {}
        self._btn_hk_reset = None
        # wrap content in QScrollArea to prevent layout squishing
        # when the number of settings grows (e.g. hotkey editor).
        _outer = QVBoxLayout(self)
        _outer.setContentsMargins(0, 0, 0, 0)
        _scroll = QScrollArea()
        _scroll.setWidgetResizable(True)
        _scroll.setFrameShape(QFrame.Shape.NoFrame)
        _content = QWidget()
        layout = QVBoxLayout(_content)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.setSpacing(14)

        self.title = QLabel(t("settings_title"))
        self.title.setStyleSheet(f"font-size: 26px; font-weight: 700; color: {COLOR_TEXT};")
        self.desc = QLabel(t("settings_priority_desc"))
        self.desc.setStyleSheet(f"color: {COLOR_MUTED};")
        self.desc.setWordWrap(True)

        self.list_widget = QListWidget()
        self.list_widget.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        for prio in current_priority:
            self._add_priority_item(prio)
        self.list_widget.model().rowsMoved.connect(self.save_priorities)

        fmt_layout = QHBoxLayout()
        self.btn_resort = QPushButton(t("btn_force_resort"))
        self.btn_resort.setToolTip(t("btn_force_resort_tip"))
        self.btn_resort.setStyleSheet(
            f"QPushButton {{ font-weight: 700; color: {COLOR_TEXT};"
            f" background-color: {COLOR_PRIMARY_LT};"
            f" border: 1px solid {COLOR_PRIMARY}; border-radius: 6px;"
            f" padding: 6px 12px; }}"
            f" QPushButton:hover {{ color: #ffffff;"
            f" background-color: {COLOR_PRIMARY}; }}")
        self.btn_resort.clicked.connect(self.resort_requested.emit)
        btn_add_fmt = QPushButton(t("settings_add_format"))
        btn_add_fmt.clicked.connect(self.add_custom_format)
        btn_del_fmt = QPushButton(t("settings_remove_format"))
        btn_del_fmt.clicked.connect(self.remove_custom_format)
        fmt_layout.addWidget(self.btn_resort)
        fmt_layout.addWidget(btn_add_fmt)
        fmt_layout.addWidget(btn_del_fmt)

        layout.addWidget(self.title)
        layout.addWidget(self.desc)
        layout.addWidget(self.list_widget)
        layout.addLayout(fmt_layout)

        # ---- cache box
        self.cache_box = QFrame()
        self.cache_box.setObjectName("settings_box")
        cb = QVBoxLayout(self.cache_box)
        cb.setContentsMargins(16, 14, 16, 14)
        cb.addWidget(QLabel(t("settings_cache_box")))
        path_l = QHBoxLayout()
        self.lbl_cache_path = QLabel(str(cache_config.get("cache_dir", "")))
        self.lbl_cache_path.setStyleSheet(f"color: {COLOR_MUTED};")
        btn_change = QPushButton(t("settings_cache_change"))
        btn_change.clicked.connect(self.change_cache_path)
        path_l.addWidget(QLabel(t("settings_cache_path")))
        path_l.addWidget(self.lbl_cache_path)
        path_l.addWidget(btn_change)
        auto_l = QHBoxLayout()
        self.chk_auto = QCheckBox(t("settings_cache_auto"))
        self.chk_auto.setChecked(cache_config.get("auto_clean_enabled", True))
        self.spin_days = QSpinBox()
        self.spin_days.setRange(1, 365)
        self.spin_days.setValue(cache_config.get("auto_clean_days", 7))
        self.spin_days.setSuffix(t("settings_cache_days"))
        auto_l.addWidget(self.chk_auto)
        auto_l.addWidget(self.spin_days)
        auto_l.addStretch()
        self.chk_auto.toggled.connect(self.emit_cache_settings)
        self.spin_days.valueChanged.connect(self.emit_cache_settings)
        self.lbl_cache_size = QLabel()
        self.update_cache_size(cache_config)
        btn_clear = QPushButton(t("settings_cache_clear"))
        btn_clear.clicked.connect(self.force_clear_cache)
        cb.addLayout(path_l)
        cb.addLayout(auto_l)
        cb.addWidget(self.lbl_cache_size)
        cb.addWidget(btn_clear)

        # ---- display box
        self.view_box = QFrame()
        self.view_box.setObjectName("settings_box")
        vb = QVBoxLayout(self.view_box)
        vb.setContentsMargins(16, 14, 16, 14)
        vb.setSpacing(10)
        vb.addWidget(QLabel(t("settings_display_box")))

        dr = QHBoxLayout()
        dr.addWidget(QLabel(t("settings_dups_per_row")))
        self.combo_dups = QComboBox()
        for i in (1, 2, 3, 4):
            self.combo_dups.addItem(str(i), i)
        cur_v = cache_config.get("dups_per_row", 2)
        idx_ = self.combo_dups.findData(cur_v)
        if idx_ < 0:
            idx_ = 1
        self.combo_dups.setCurrentIndex(idx_)
        self.combo_dups.currentIndexChanged.connect(self.emit_cache_settings)
        dr.addWidget(self.combo_dups)
        dr.addStretch()
        vb.addLayout(dr)

        ul = QHBoxLayout()
        ul.addWidget(QLabel(t("settings_undo_limit")))
        self.spin_undo = QSpinBox()
        self.spin_undo.setRange(1, 200)
        self.spin_undo.setValue(cache_config.get("undo_limit", 30))
        self.spin_undo.valueChanged.connect(self.emit_cache_settings)
        ul.addWidget(self.spin_undo)
        ul.addStretch()
        vb.addLayout(ul)

        # safe delete mode - default 'No' above N files
        sl = QHBoxLayout()
        self.chk_safe_delete = QCheckBox(t("settings_safe_delete"))
        _sd_enabled = cache_config.get("safe_delete_enabled", True)
        # Only explicit False disables; None/0/corrupt -> treated as ON
        self.chk_safe_delete.setChecked(_sd_enabled is not False)
        try:
            _sd_th = int(cache_config.get("safe_delete_threshold", 50))
        except (TypeError, ValueError):
            _sd_th = 50
        _sd_th = max(1, min(10000, _sd_th))
        self.spin_safe_delete = QSpinBox()
        self.spin_safe_delete.setRange(1, 10000)
        self.spin_safe_delete.setValue(_sd_th)
        self.spin_safe_delete.setEnabled(self.chk_safe_delete.isChecked())
        self.chk_safe_delete.toggled.connect(self.spin_safe_delete.setEnabled)
        self.chk_safe_delete.toggled.connect(self.emit_cache_settings)
        self.spin_safe_delete.valueChanged.connect(self.emit_cache_settings)
        sl.addWidget(self.chk_safe_delete)
        sl.addWidget(self.spin_safe_delete)
        sl.addWidget(QLabel(t("settings_safe_files")))
        sl.addStretch()
        vb.addLayout(sl)

        # safe media add - block UI for large scans
        sm = QHBoxLayout()
        self.chk_safe_media_add = QCheckBox(t("settings_safe_media_add"))
        _sma = cache_config.get("safe_media_add_enabled", True)
        self.chk_safe_media_add.setChecked(_sma is not False)
        try:
            _sma_th = int(cache_config.get("safe_media_add_threshold", 50))
        except (TypeError, ValueError):
            _sma_th = 50
        _sma_th = max(10, min(10000, _sma_th))
        self.spin_safe_media = QSpinBox()
        self.spin_safe_media.setRange(10, 10000)
        self.spin_safe_media.setValue(_sma_th)
        self.spin_safe_media.setEnabled(self.chk_safe_media_add.isChecked())
        self.chk_safe_media_add.toggled.connect(
            self.spin_safe_media.setEnabled)
        self.chk_safe_media_add.toggled.connect(self.emit_cache_settings)
        self.spin_safe_media.valueChanged.connect(self.emit_cache_settings)
        sm.addWidget(self.chk_safe_media_add)
        sm.addWidget(self.spin_safe_media)
        sm.addWidget(QLabel(t("settings_safe_media_files")))
        sm.addStretch()
        # [PATCH-1.1-08b]
        vb.addLayout(sm)

        # [PATCH-1.1-FIX2-06b]
        # [PATCH-1.1-FIX3-E1]
        _bg = cache_config.get("bg_thumb_gen", True)
        self.chk_bg_thumbs = QCheckBox(t("settings_bg_previews"))
        self.chk_bg_thumbs.setChecked(_bg is True)
        self.chk_bg_thumbs.toggled.connect(self.emit_cache_settings)
        vb.addWidget(self.chk_bg_thumbs)

        tl = QHBoxLayout()
        tl.addWidget(QLabel(t("settings_theme")))
        self.combo_theme = QComboBox()
        self.combo_theme.addItem(t("settings_theme_light"), "light")
        self.combo_theme.addItem(t("settings_theme_dark"), "dark")
        cur_theme = cache_config.get("theme", "light")
        for i in range(self.combo_theme.count()):
            if self.combo_theme.itemData(i) == cur_theme:
                self.combo_theme.setCurrentIndex(i)
                break
        self.combo_theme.currentIndexChanged.connect(self.emit_cache_settings)
        tl.addWidget(self.combo_theme)
        tl.addStretch()
        vb.addLayout(tl)

        # ---- editing & slideshow defaults (v2)
        ed = QHBoxLayout()
        ed.addWidget(QLabel(t("settings_slideshow_interval")))
        self.spin_slideshow = QSpinBox()
        self.spin_slideshow.setRange(1, 60)
        self.spin_slideshow.setSuffix(" s")
        try:
            _si = int(cache_config.get("slideshow_interval", 5))
        except (TypeError, ValueError):
            _si = 5
        self.spin_slideshow.setValue(max(1, min(60, _si)))
        self.spin_slideshow.valueChanged.connect(self.emit_cache_settings)
        ed.addWidget(self.spin_slideshow)
        ed.addStretch()
        vb.addLayout(ed)

        crop_row = QHBoxLayout()
        crop_row.addWidget(QLabel(t("settings_default_crop")))
        self.combo_crop_aspect = QComboBox()
        for _name in CropAspect.names():
            self.combo_crop_aspect.addItem(CropAspect.label(_name), _name)
        _dc = cache_config.get("default_crop_aspect", "original")
        for i in range(self.combo_crop_aspect.count()):
            if self.combo_crop_aspect.itemData(i) == _dc:
                self.combo_crop_aspect.setCurrentIndex(i)
                break
        self.combo_crop_aspect.currentIndexChanged.connect(
            self.emit_cache_settings)
        crop_row.addWidget(self.combo_crop_aspect)
        crop_row.addStretch()
        vb.addLayout(crop_row)

        tour_row = QHBoxLayout()
        self.btn_tour = QPushButton(t("settings_show_tutorial"))
        self.btn_tour.clicked.connect(self.tutorial_requested.emit)
        tour_row.addWidget(self.btn_tour)
        tour_row.addStretch()
        vb.addLayout(tour_row)

        self.chk_empty_placeholders = QCheckBox(
            t("settings_empty_placeholders"))
        self.chk_empty_placeholders.setChecked(
            cache_config.get("show_empty_placeholders", True) is not False)
        self.chk_empty_placeholders.toggled.connect(self.emit_cache_settings)
        vb.addWidget(self.chk_empty_placeholders)

        self.chk_dnd_crop = QCheckBox(t("settings_dnd_crop"))
        self.chk_dnd_crop.setChecked(
            cache_config.get("dnd_apply_crop", False) is True)
        self.chk_dnd_crop.setToolTip(t("settings_dnd_crop_tip"))
        self.chk_dnd_crop.toggled.connect(self.emit_cache_settings)
        vb.addWidget(self.chk_dnd_crop)
        self.chk_dnd_adjust = QCheckBox(t("settings_dnd_adjustments"))
        self.chk_dnd_adjust.setChecked(
            cache_config.get("dnd_apply_adjustments", False) is True)
        self.chk_dnd_adjust.setToolTip(t("settings_dnd_adjustments_tip"))
        self.chk_dnd_adjust.toggled.connect(self.emit_cache_settings)
        vb.addWidget(self.chk_dnd_adjust)

        # ---- language box
        self.lang_box = QFrame()
        self.lang_box.setObjectName("settings_box")
        lb = QVBoxLayout(self.lang_box)
        lb.setContentsMargins(16, 14, 16, 14)
        lb.setSpacing(8)
        lb.addWidget(QLabel(t("settings_lang_box")))
        self.lbl_lang = QLabel(t("settings_lang_current", name=tr.name))
        self.lbl_lang.setStyleSheet(f"color: {COLOR_MUTED};")
        lb.addWidget(self.lbl_lang)
        lb_row = QHBoxLayout()
        btn_load_lang = QPushButton(t("settings_lang_load"))
        btn_load_lang.clicked.connect(self.language_load_requested.emit)
        btn_export_lang = QPushButton(t("settings_lang_export"))
        btn_export_lang.clicked.connect(self.language_export_requested.emit)
        btn_reset_lang = QPushButton(t("settings_lang_reset"))
        btn_reset_lang.clicked.connect(self.language_reset_requested.emit)
        lb_row.addWidget(btn_load_lang)
        lb_row.addWidget(btn_export_lang)
        lb_row.addWidget(btn_reset_lang)
        lb_row.addStretch()
        lb.addLayout(lb_row)

        # ---- share box
        self.share_box = QFrame()
        self.share_box.setObjectName("settings_box")
        sb = QVBoxLayout(self.share_box)
        sb.setContentsMargins(16, 14, 16, 14)
        sb.setSpacing(8)
        sb.addWidget(QLabel(t("settings_share_box")))
        hint = QLabel(t("settings_share_hint"))
        hint.setStyleSheet(f"color: {COLOR_MUTED};")
        hint.setWordWrap(True)
        sb.addWidget(hint)
        # [PATCH-1.1-06b]
        sb_row = QHBoxLayout()
        btn_exp_cal = QPushButton(t("settings_share_export"))
        btn_exp_cal.clicked.connect(self.calendar_export_requested.emit)
        btn_imp_cal = QPushButton(t("settings_share_import"))
        btn_imp_cal.clicked.connect(self.calendar_import_requested.emit)
        # [PATCH-1.1-FIX2-05b]
        btn_exp_ev = QPushButton(t("settings_export_events"))
        btn_exp_ev.clicked.connect(self.events_export_requested.emit)
        btn_imp_ev = QPushButton(t("settings_import_events"))
        btn_imp_ev.clicked.connect(self.events_import_requested.emit)
        sb_row.addWidget(btn_exp_cal)
        sb_row.addWidget(btn_imp_cal)
        sb_row.addWidget(btn_exp_ev)
        sb_row.addWidget(btn_imp_ev)
        sb_row.addStretch()
        sb.addLayout(sb_row)

        # ---- data safety box
        self.data_box = QFrame()
        self.data_box.setObjectName("settings_box")
        db = QVBoxLayout(self.data_box)
        db.setContentsMargins(16, 14, 16, 14)
        db.setSpacing(8)
        db.addWidget(QLabel(t("settings_data_box")))
        dhint = QLabel(t("settings_data_hint"))
        dhint.setStyleSheet(f"color: {COLOR_MUTED};")
        dhint.setWordWrap(True)
        db.addWidget(dhint)
        # configurable trash folder + retention (min 7d)
        db.addWidget(QLabel(t("settings_trash_box")))
        _thint = QLabel(t("settings_trash_hint"))
        _thint.setStyleSheet(f"color: {COLOR_MUTED};")
        _thint.setWordWrap(True)
        db.addWidget(_thint)
        _tb = QHBoxLayout()
        self.lbl_trash_path = QLabel(
            str(cache_config.get("trash_dir", str(TRASH_DIR))))
        self.lbl_trash_path.setStyleSheet(f"color: {COLOR_MUTED};")
        _btn_trash = QPushButton(t("settings_trash_change"))
        _btn_trash.clicked.connect(self.change_trash_path)
        _tb.addWidget(QLabel(t("settings_trash_path")))
        _tb.addWidget(self.lbl_trash_path)
        _tb.addWidget(_btn_trash)
        db.addLayout(_tb)
        _tr = QHBoxLayout()
        _tr.addWidget(QLabel(t("settings_trash_retention")))
        self.spin_trash_days = QSpinBox()
        # Q3: min 7 days - idiot-proof guard
        self.spin_trash_days.setRange(7, 365)
        try:
            _trd = int(cache_config.get("trash_retention_days", 7))
        except (TypeError, ValueError):
            _trd = 7
        self.spin_trash_days.setValue(max(7, min(365, _trd)))
        self.spin_trash_days.setSuffix(t("settings_cache_days"))
        self.spin_trash_days.valueChanged.connect(self.emit_cache_settings)
        _tr.addWidget(self.spin_trash_days)
        _tr.addStretch()
        db.addLayout(_tr)
        # [PATCH-1.1-FIX3-E2]
        db_row = QHBoxLayout()
        btn_find = QPushButton(t("settings_find_missing"))
        btn_find.clicked.connect(self.data_find_missing_requested.emit)
        btn_restore = QPushButton(t("settings_restore_backup"))
        btn_restore.clicked.connect(self.data_restore_backup_requested.emit)
        db_row.addWidget(btn_find)
        db_row.addWidget(btn_restore)
        db_row.addStretch()
        db.addLayout(db_row)
        
        _ask_relink = cache_config.get("ask_relink_on_startup", True)
        self.chk_ask_relink = QCheckBox(t("settings_ask_relink"))
        self.chk_ask_relink.setChecked(_ask_relink is not False)
        self.chk_ask_relink.toggled.connect(self.emit_cache_settings)
        db.addWidget(self.chk_ask_relink)

        # ---- hotkey editor box
        self.hk_box = QFrame()
        self.hk_box.setObjectName("settings_box")
        hk = QVBoxLayout(self.hk_box)
        hk.setContentsMargins(16, 14, 16, 14)
        hk.setSpacing(8)
        self.lbl_hk_title = QLabel(t("hk_section_title"))
        self.lbl_hk_title.setStyleSheet(
            f"color: {COLOR_TEXT}; font-weight: 600; font-size: 14px;")
        hk.addWidget(self.lbl_hk_title)
        self.lbl_hk_hint = QLabel(t("hk_section_hint"))
        self.lbl_hk_hint.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 11px;")
        self.lbl_hk_hint.setWordWrap(True)
        hk.addWidget(self.lbl_hk_hint)
        # profile combo
        _prof_row = QHBoxLayout()
        self.lbl_hk_profile = QLabel(t("hk_profile_label"))
        self.combo_hk_profile = QComboBox()
        self.combo_hk_profile.addItem(
            t("hk_profile_auto", os=_platform_key().capitalize()), "auto")
        self.combo_hk_profile.addItem("Windows", "windows")
        self.combo_hk_profile.addItem("macOS", "darwin")
        self.combo_hk_profile.addItem("Linux", "linux")
        _cur_prof = cache_config.get("hotkey_profile", "auto")
        if _cur_prof not in ("auto", "windows", "darwin", "linux"):
            _cur_prof = "auto"
        for _i in range(self.combo_hk_profile.count()):
            if self.combo_hk_profile.itemData(_i) == _cur_prof:
                self.combo_hk_profile.setCurrentIndex(_i)
                break
        self.combo_hk_profile.currentIndexChanged.connect(
            self._on_hk_profile_changed)
        _prof_row.addWidget(self.lbl_hk_profile)
        _prof_row.addWidget(self.combo_hk_profile)
        _prof_row.addStretch()
        hk.addLayout(_prof_row)
        # sub-section header: Global
        self._hk_global_header = QLabel(t("hk_btn_global"))
        self._hk_global_header.setStyleSheet(
            f"color: {COLOR_MUTED}; font-weight: 600; margin-top: 6px;")
        hk.addWidget(self._hk_global_header)

        def _make_hk_row(_aid):
            _row = QHBoxLayout()
            _lbl = QLabel(t(HOTKEY_ACTIONS[_aid]["label"]))
            _lbl.setMinimumWidth(180)
            _edt = QKeySequenceEdit()
            # (C6): setMaximumSequenceLength added in
            # Qt 6.5. On PySide6 6.0-6.4 (README says 6.0+) the
            # attribute is missing -> AttributeError at startup
            # when Settings tab constructs. Guard for compatibility.
            if hasattr(_edt, "setMaximumSequenceLength"):
                _edt.setMaximumSequenceLength(1)
            _edt.setToolTip("Click to change shortcut")
            _edt.setFixedWidth(220)  # fits Ctrl+Shift+Alt+Key
            _edt.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            _v = _resolved_hotkey(cache_config, _aid)
            _edt.setKeySequence(QKeySequence(_v) if _v else QKeySequence())
            _edt.editingFinished.connect(
                lambda _a=_aid, _e=_edt: self._on_hk_changed(
                    _a, _e.keySequence()))
            _btn = QPushButton("\u2715")
            _btn.setFixedWidth(30)
            _btn.setCursor(Qt.CursorShape.PointingHandCursor)
            _btn.setStyleSheet(f"QPushButton {{ color: {COLOR_DANGER}; font-weight: bold; "
                               f"border: 1px solid {COLOR_BORDER}; border-radius: 4px; }} "
                               f"QPushButton:hover {{ background: {COLOR_HOVER}; border-color: {COLOR_DANGER}; }}")
            _btn.setToolTip(t("hk_disable"))
            _btn.clicked.connect(lambda _=False, _a=_aid: self._on_hk_clear(_a))
            _row.addWidget(_lbl)
            _row.addWidget(_edt)
            _row.addWidget(_btn)
            _row.addStretch()  # keep widgets left-aligned
            hk.addLayout(_row)
            self._hk_edits[_aid] = _edt
            self._hk_labels[_aid] = _lbl

        for _aid in ("undo", "redo", "redo_alt", "copy", "cut",
                     "paste", "delete", "select_all", "remove_event"):
            _make_hk_row(_aid)

        # sub-section header: gallery / viewer
        self._hk_gallery_header = QLabel(t("hk_btn_gallery"))
        self._hk_gallery_header.setStyleSheet(
            f"color: {COLOR_MUTED}; font-weight: 600; margin-top: 6px;")
        hk.addWidget(self._hk_gallery_header)

        for _aid in ("assign_event", "prev_image", "next_image",
                     "close_viewer"):
            _make_hk_row(_aid)

        # Rating keys are ordinary app actions; expose them so 0-5 can be
        # rebound or disabled without editing the config file.
        for _aid in ("rating_0", "rating_1", "rating_2", "rating_3",
                     "rating_4", "rating_5"):
            _make_hk_row(_aid)

        self._btn_hk_reset = QPushButton(t("hk_reset_all"))
        self._btn_hk_reset.clicked.connect(self._on_hk_reset)
        hk.addWidget(self._btn_hk_reset)

        layout.addWidget(self.cache_box)
        layout.addWidget(self.view_box)
        layout.addWidget(self.hk_box)       # 
        layout.addWidget(self.lang_box)
        layout.addWidget(self.share_box)
        layout.addWidget(self.data_box)
        layout.addStretch()
        _scroll.setWidget(_content)
        _outer.addWidget(_scroll)
        self.update_theme()

    def retranslate(self):
        """Rebuild priority list labels after a language change."""
        prios = []
        for i in range(self.list_widget.count()):
            prios.append(self.list_widget.item(i).data(ROLE_FILEPATH))
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for p in prios:
            self._add_priority_item(p)
        self.list_widget.blockSignals(False)
        self.update_language_label()
        # re-label hotkey editor widgets. currentIndex of
        # profile combo preserved; only item 0 (Auto) is localized
        # (Windows/macOS/Linux are brand names, not translated).
        try:
            self.lbl_hk_title.setText(t("hk_section_title"))
            self.lbl_hk_hint.setText(t("hk_section_hint"))
            self.lbl_hk_profile.setText(t("hk_profile_label"))
            self._hk_global_header.setText(t("hk_btn_global"))
            self._hk_gallery_header.setText(t("hk_btn_gallery"))
            for _aid, _lbl in self._hk_labels.items():
                _lbl.setText(t(HOTKEY_ACTIONS[_aid]["label"]))
            self.combo_hk_profile.setItemText(
                0, t("hk_profile_auto", os=_platform_key().capitalize()))
            if self._btn_hk_reset is not None:
                self._btn_hk_reset.setText(t("hk_reset_all"))
        except (AttributeError, RuntimeError):
            pass

    def _add_priority_item(self, prio):
        if prio == PRIO_CTIME and platform.system() == "Linux":
            return  # creation time unsupported on Linux
        if prio == PRIO_FOLDER:
            name = t("prio_folder")
        elif prio == PRIO_EXIF:
            name = t("prio_exif")
        elif prio == PRIO_CTIME:
            name = t("prio_ctime")
        elif prio == PRIO_MTIME:
            name = t("prio_mtime")
        elif str(prio).startswith("custom:"):
            name = t("prio_custom", fmt=str(prio).split(":", 1)[1])
        else:
            name = str(prio)
        item = QListWidgetItem(name)
        item.setData(ROLE_FILEPATH, prio)
        self.list_widget.addItem(item)

    def add_custom_format(self):
        text, ok = QInputDialog.getText(self, t("title_new_format"), t("label_format_hint"))
        if ok and text.strip():
            fmt = text.strip()
            # NB-102: reject formats with no Y/M/D tokens. Previously
            # "ABC" compiled to a literal regex that never matched -
            # user saw 0 files with no diagnostic.
            if not all(_c in fmt for _c in ("Y", "M", "D")):
                msg_warning(self, t("error_title"),
                            t("error_invalid_format"))
                return
            self._add_priority_item(f"custom:{fmt}")
            self.save_priorities()

    def remove_custom_format(self):
        item = self.list_widget.currentItem()
        if not item:
            return
        if str(item.data(ROLE_FILEPATH)).startswith("custom:"):
            self.list_widget.takeItem(self.list_widget.row(item))
            self.save_priorities()

    # ---- hotkey editor handlers
    def _on_hk_changed(self, action_id, ks):
        """Save new portable sequence. Empty string = disabled.
        Conflict: if this sequence is already bound to a different
        action (via _resolved_hotkey of current config), confirm
        before applying. Cancel restores previous displayed value.
        """
        portable = ks.toString(QKeySequence.SequenceFormat.PortableText)
        current = _resolved_hotkey(self._cache_cfg, action_id)
        if portable == current:
            return  # no-op (editingFinished fires on focus-out too)
        if portable:
            # NB-83: only same-context actions can conflict. Esc for
            # close_viewer (widget-ctx) cannot clash with an app-ctx
            # action on Esc - Qt shortcut contexts are disjoint
            # namespaces at runtime. Previously every action was
            # scanned regardless of ctx, producing false conflicts.
            # [PATCH-1.1-FIX11-NB138] reserved shortcut check
            if portable in RESERVED_SHORTCUTS:
                _reply = QMessageBox.question(
                    self, t("hk_section_title"),
                    f"'{portable}' is reserved for the File menu. Assign anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    defaultButton=QMessageBox.StandardButton.No)
                if _reply != QMessageBox.StandardButton.Yes:
                    edt = self._hk_edits.get(action_id)
                    if edt is not None:
                        edt.blockSignals(True)
                        edt.setKeySequence(
                            QKeySequence(current) if current
                            else QKeySequence())
                        edt.blockSignals(False)
                    return
            _my_ctx = HOTKEY_ACTIONS[action_id].get("ctx", "app")
            conflict_aid = None
            for other in HOTKEY_ACTIONS:
                if other == action_id:
                    continue
                if HOTKEY_ACTIONS[other].get("ctx", "app") != _my_ctx:
                    continue
                if _resolved_hotkey(self._cache_cfg, other) == portable:
                    conflict_aid = other
                    break
            if conflict_aid is not None:
                _reply = QMessageBox.question(
                    self, t("hk_section_title"),
                    t("hk_conflict",
                      a=t(HOTKEY_ACTIONS[action_id]["label"]),
                      b=t(HOTKEY_ACTIONS[conflict_aid]["label"])),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    defaultButton=QMessageBox.StandardButton.No)
                if _reply != QMessageBox.StandardButton.Yes:
                    edt = self._hk_edits.get(action_id)
                    if edt is not None:
                        edt.blockSignals(True)
                        edt.setKeySequence(
                            QKeySequence(current) if current
                            else QKeySequence())
                        edt.blockSignals(False)
                    return
        self.hotkey_changed.emit(action_id, portable)

    def _on_hk_clear(self, action_id):
        edt = self._hk_edits.get(action_id)
        if edt is None:
            return
        edt.blockSignals(True)
        edt.setKeySequence(QKeySequence())
        edt.blockSignals(False)
        self.hotkey_changed.emit(action_id, "")

    def _on_hk_reset(self):
        # Reset UI to platform defaults for current (auto) profile
        for aid, edt in self._hk_edits.items():
            _d = _default_hotkey(aid)  # auto profile
            edt.blockSignals(True)
            edt.setKeySequence(QKeySequence(_d) if _d else QKeySequence())
            edt.blockSignals(False)
        # Reset combo to auto
        self.combo_hk_profile.blockSignals(True)
        for i in range(self.combo_hk_profile.count()):
            if self.combo_hk_profile.itemData(i) == "auto":
                self.combo_hk_profile.setCurrentIndex(i)
                break
        self.combo_hk_profile.blockSignals(False)
        self.hotkey_reset_requested.emit()

    def _on_hk_profile_changed(self, _idx):
        profile = self.combo_hk_profile.currentData()
        self.hotkey_profile_changed.emit(profile)

    def update_theme(self):
        self.title.setStyleSheet(f"font-size: 26px; font-weight: 700; color: {COLOR_TEXT};")
        self.desc.setStyleSheet(f"color: {COLOR_MUTED};")
        # refresh inline-styled labels too
        try:
            self.lbl_cache_path.setStyleSheet(f"color: {COLOR_MUTED};")
            self.lbl_cache_size.setStyleSheet(f"color: {COLOR_MUTED};")
            self.lbl_lang.setStyleSheet(f"color: {COLOR_MUTED};")
        except AttributeError:
            pass
        self.list_widget.setStyleSheet(
            f"QListWidget {{ font-size: 15px; border: 1px solid {COLOR_BORDER}; border-radius: 10px; "
            f"padding: 6px; background: {COLOR_SURFACE}; }} "
            f"QListWidget::item {{ padding: 14px; border-bottom: 1px solid {COLOR_HOVER}; "
            f"border-radius: 6px; color: {COLOR_TEXT}; }} "
            f"QListWidget::item:selected {{ background: {COLOR_PRIMARY_LT}; color: {COLOR_TEXT}; }}")
        # QKeySequenceEdit theme. QKeySequenceEdit is not a
        # QLineEdit subclass -- style the widget and its inner
        # QLineEdit separately for both light and dark theme.
        try:
            _hk_qss = (
                f"QKeySequenceEdit {{ border: none; background: transparent; padding: 0; }} "
                f"QKeySequenceEdit QLineEdit {{ "
                f"background-color: {COLOR_BG}; "
                f"border: 1px solid {COLOR_MUTED}; "
                f"border-radius: 4px; "
                f"padding: 4px 8px; "
                f"color: {COLOR_TEXT}; "
                f"font-weight: bold; }} "
                f"QKeySequenceEdit QLineEdit:hover {{ "
                f"border-color: {COLOR_PRIMARY}; "
                f"background-color: {COLOR_SURFACE}; }} "
                f"QKeySequenceEdit QLineEdit:focus {{ "
                f"border: 2px solid {COLOR_PRIMARY}; "
                f"background-color: {COLOR_SURFACE}; }}"
            )
            for _edt in self._hk_edits.values():
                _edt.setStyleSheet(_hk_qss)
        except (AttributeError, RuntimeError):
            pass

        # Resort button lives next to the priority list and uses inline
        # colours, so it has to be re-themed explicitly.
        try:
            self.btn_resort.setStyleSheet(
                f"QPushButton {{ font-weight: 700; color: {COLOR_TEXT};"
                f" background-color: {COLOR_PRIMARY_LT};"
                f" border: 1px solid {COLOR_PRIMARY}; border-radius: 6px;"
                f" padding: 6px 12px; }}"
                f" QPushButton:hover {{ color: #ffffff;"
                f" background-color: {COLOR_PRIMARY}; }}")
        except (AttributeError, RuntimeError):
            pass

    def update_language_label(self):
        self.lbl_lang.setText(t("settings_lang_current", name=tr.name))

    def emit_cache_settings(self):
        self.cache_settings_changed.emit({
            "auto_clean_enabled": self.chk_auto.isChecked(),
            "auto_clean_days": self.spin_days.value(),
            "dups_per_row": self.combo_dups.currentData(),
            "undo_limit": self.spin_undo.value(),
            "theme": self.combo_theme.currentData(),
            "safe_delete_enabled": self.chk_safe_delete.isChecked(),   # 
            "safe_delete_threshold": self.spin_safe_delete.value(),    # 
            "trash_retention_days": self.spin_trash_days.value(),      # 
            "safe_media_add_enabled": self.chk_safe_media_add.isChecked(),    # 
            # [PATCH-1.1-08c]
"safe_media_add_threshold": self.spin_safe_media.value(),         # 
            # [PATCH-1.1-FIX2-06c]
            "bg_thumb_gen": self.chk_bg_thumbs.isChecked(),
            "ask_relink_on_startup": self.chk_ask_relink.isChecked(),
            "slideshow_interval": self.spin_slideshow.value(),
            "default_crop_aspect": self.combo_crop_aspect.currentData(),
            "show_empty_placeholders": self.chk_empty_placeholders.isChecked(),
            "dnd_apply_crop": self.chk_dnd_crop.isChecked(),
            "dnd_apply_adjustments": self.chk_dnd_adjust.isChecked(),
        })

    def change_cache_path(self):
        folder = QFileDialog.getExistingDirectory(self, t("settings_cache_change"))
        if not folder:
            return
        # warn if chosen folder has foreign *.jpg. Pattern
        # filtering already protects them, but user should know
        # what they are doing.
        try:
            _cache_re = re.compile(r"^(q_)?[0-9a-f]{40}[.]jpg$")
            _foreign = [
                f for f in Path(folder).glob("*.jpg")
                if not _cache_re.match(f.name)
            ]
            if _foreign:
                _reply = QMessageBox.question(
                    self, t("title_cache_warning"),
                    t("warn_cache_folder", n=len(_foreign)),
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    defaultButton=QMessageBox.StandardButton.No)
                if _reply != QMessageBox.StandardButton.Yes:
                    return
        except Exception as _e:
            logger.debug(f"cache-folder check failed: {_e}")
        self.lbl_cache_path.setText(folder)
        # NB-139: refresh "Used: N MB" so the label matches the new folder.
        self.update_cache_size({"cache_dir": folder})
        self.cache_settings_changed.emit({"cache_dir": folder})

    def change_trash_path(self):
        """pick a trash folder. Validation lives in MainWindow
        (set_trash_dir); on rejection, MainWindow rolls the label back."""
        folder = QFileDialog.getExistingDirectory(
            self, t("settings_trash_change"),
            self.lbl_trash_path.text())
        if folder:
            self.lbl_trash_path.setText(folder)
            self.cache_settings_changed.emit({"trash_dir": folder})

    def update_cache_size(self, cache_config):
        self.lbl_cache_size.setText(t("settings_cache_size",
                                      size=get_cache_size_mb(cache_config.get("cache_dir", ""))))

    def force_clear_cache(self):
        cache_dir = self.lbl_cache_path.text()
        n = clear_cache(cache_dir)
        try:
            get_render_cache().clear()
        except Exception:
            pass
        self.update_cache_size({"cache_dir": cache_dir})
        self.cache_cleared.emit()
        QMessageBox.information(self, t("info_done"), t("info_cache_cleared", n=n))

    def save_priorities(self):
        prios = [self.list_widget.item(i).data(ROLE_FILEPATH) for i in range(self.list_widget.count())]
        self.priorities_changed.emit(prios)


class HelpWidget(QWidget):
    replay_tutorial = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 40, 40, 40)
        header = QHBoxLayout()
        title = QLabel(t("help_title"))
        title.setStyleSheet(f"font-size: 22px; font-weight: 600; color: {COLOR_TEXT};")
        self.btn_replay = QPushButton(t("settings_show_tutorial"))
        self.btn_replay.clicked.connect(self.replay_tutorial.emit)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.btn_replay)
        layout.addLayout(header)
        self.browser = QTextBrowser()
        layout.addWidget(self.browser)
        self.update_theme()

    def update_theme(self):
        self.browser.setStyleSheet(
            f"border: none; font-size: 15px; background-color: {COLOR_BG}; color: {COLOR_TEXT};")
        sections = [("help_import", "help_import_body"), ("help_views", "help_views_body"),
                    ("help_gallery", "help_gallery_body"), ("help_viewer", "help_viewer_body"),
                    # [PATCH-1.1-FIX2-09c]
                    ("help_events", "help_events_body"),
                    ("help_dups", "help_dups_body"), ("help_undo", "help_undo_body"),
                    ("help_themes", "help_themes_body")]
        html = ""
        _mod = tr._current.get("modifier_key", "Ctrl")
        _del = tr._current.get("delete_key", "Del")
        for head, body in sections:
            try:
                _body = t(body).format(modifier=_mod, delete=_del)
            except (KeyError, IndexError, ValueError):
                _body = t(body)
            html += f'<h3 style="color:{COLOR_TEXT};">{t(head)}</h3><p>{_body}</p>'
        self.browser.setHtml(html)


class CalendarManagerWidget(QWidget):
    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        # NB-25: cache event keys to skip list rebuilds
        self._cached_events = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 40, 40, 40)
        self.title = QLabel(t("manager_title"))
        layout.addWidget(self.title)

        self.tabs = QTabWidget()
        cal_tab = QWidget()
        cal_layout = QVBoxLayout(cal_tab)
        self.combo_cal = QComboBox()
        self.combo_cal.setMinimumWidth(280)
        self.combo_cal.setStyleSheet("padding: 10px; font-size: 15px;")
        self.combo_cal.currentTextChanged.connect(self.main_window.on_cal_changed)
        btn_row = QHBoxLayout()
        for label, slot in [
            (t("manager_new"), self.main_window.create_calendar),
            (t("manager_rename"), self.main_window.rename_calendar),
            (t("manager_load"), self.main_window.load_external_calendar),
            (t("manager_save"), self.main_window.export_calendar),
            (t("manager_clear"), self.main_window.clear_calendar),
            (t("manager_delete_cal"), self.main_window.delete_calendar),
        ]:
            b = QPushButton(label)
            b.clicked.connect(slot)
            btn_row.addWidget(b)
        btn_row.addStretch()
        cal_layout.addWidget(QLabel(t("manager_active_cal")))
        cal_layout.addWidget(self.combo_cal)
        cal_layout.addLayout(btn_row)
        cal_layout.addStretch()

        ev_tab = QWidget()
        ev_layout = QVBoxLayout(ev_tab)
        self.list_events = QListWidget()
        btn_ev = QHBoxLayout()
        for label, slot in [
            (t("manager_add"), self.main_window.create_event),
            (t("manager_rename_ev"), self.main_window.rename_event),
            (t("manager_delete"), self.main_window.delete_event),
        ]:
            b = QPushButton(label)
            b.clicked.connect(slot)
            btn_ev.addWidget(b)
        ev_layout.addWidget(QLabel(t("manager_events_list")))
        ev_layout.addWidget(self.list_events)
        ev_layout.addLayout(btn_ev)

        self.tabs.addTab(cal_tab, t("manager_tab_cal"))
        self.tabs.addTab(ev_tab, t("manager_tab_ev"))
        layout.addWidget(self.tabs)
        self.update_theme()

    def update_theme(self):
        self.title.setStyleSheet(
            f"font-size: 26px; font-weight: 700; color: {COLOR_TEXT}; margin-bottom: 10px;")
        self.tabs.setStyleSheet(
            f"QTabWidget::pane {{ border: 1px solid {COLOR_BORDER}; border-radius: 8px; "
            f"background: {COLOR_SURFACE}; }} "
            f"QTabBar::tab {{ padding: 10px 20px; background: {COLOR_HOVER}; "
            f"border-top-left-radius: 8px; border-top-right-radius: 8px; color: {COLOR_TEXT}; }} "
            f"QTabBar::tab:selected {{ background: {COLOR_SURFACE}; font-weight: bold; color: {COLOR_PRIMARY}; }}")
        # style list_events explicitly. Without this, QListWidget
        # falls back to default palette Base color (white in Fusion
        # dark theme, since setPalette is never called) - appeared as
        # a white box inside the grey Manage -> Events panel.
        try:
            self.list_events.setStyleSheet(
                f"QListWidget {{ font-size: 15px; "
                f"border: 1px solid {COLOR_BORDER}; border-radius: 10px; "
                f"padding: 6px; background: {COLOR_SURFACE}; }} "
                f"QListWidget::item {{ padding: 14px; "
                f"border-bottom: 1px solid {COLOR_HOVER}; "
                f"border-radius: 6px; color: {COLOR_TEXT}; }} "
                f"QListWidget::item:selected {{ "
                f"background: {COLOR_PRIMARY_LT}; color: {COLOR_TEXT}; }}")
        except AttributeError:
            pass

    def update_combo(self, calendars, current_cal):
        self.combo_cal.blockSignals(True)
        self.combo_cal.clear()
        self.combo_cal.addItems(calendars.keys())
        self.combo_cal.setCurrentText(current_cal)
        self.combo_cal.blockSignals(False)
        # NB-25: rebuild the events list only when the key set changed.
        # Previously ran on every calendar switch / dup-rescan - O(events)
        # work with no visible change.
        _events_key = tuple(self.main_window.categories.keys())
        if _events_key != self._cached_events:
            self._cached_events = _events_key
            self.list_events.clear()
            for ev in _events_key:
                self.list_events.addItem(ev)


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
