"""crop and album dialogs.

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



# ============================================================
#                     ALBUM EXPORT DIALOG (v2)
# ============================================================
class AlbumExportDialog(QDialog):
    """Pick a format, a visual theme and what to include in the album."""

    def __init__(self, paths, default_title, parent=None):
        super().__init__(parent)
        self.paths = list(paths)
        self.setWindowTitle(t("album_dialog_title"))
        self.setMinimumWidth(520)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        info = QLabel(t("album_dialog_count", n=len(self.paths)))
        root.addWidget(info)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        row = 0

        grid.addWidget(QLabel(t("album_field_format")), row, 0)
        self.combo_format = QComboBox()
        self.combo_format.addItem(t("album_format_html"), "html")
        self.combo_format.addItem(t("album_format_pdf"), "pdf")
        grid.addWidget(self.combo_format, row, 1)
        row += 1

        grid.addWidget(QLabel(t("album_field_theme")), row, 0)
        self.combo_theme = QComboBox()
        for name in sorted(ALBUM_THEMES.keys()):
            self.combo_theme.addItem(name.capitalize(), name)
        grid.addWidget(self.combo_theme, row, 1)
        row += 1

        grid.addWidget(QLabel(t("album_field_title")), row, 0)
        self.edit_title = QLineEdit(default_title)
        grid.addWidget(self.edit_title, row, 1)
        row += 1

        grid.addWidget(QLabel(t("album_field_columns")), row, 0)
        self.spin_cols = QSpinBox()
        self.spin_cols.setRange(2, 5)
        self.spin_cols.setValue(3)
        grid.addWidget(self.spin_cols, row, 1)
        row += 1
        root.addLayout(grid)

        self.chk_dates = QCheckBox(t("album_include_dates"))
        self.chk_dates.setChecked(True)
        self.chk_names = QCheckBox(t("album_include_names"))
        self.chk_names.setChecked(False)
        self.chk_ratings = QCheckBox(t("album_include_ratings"))
        self.chk_gps = QCheckBox(t("album_include_gps"))
        self.chk_crop = QCheckBox(t("album_include_crop"))
        self.chk_crop.setChecked(True)
        self.chk_crop.setToolTip(t("album_include_crop_tip"))
        self.chk_adjust = QCheckBox(t("album_include_adjustments"))
        self.chk_adjust.setChecked(True)
        self.chk_adjust.setToolTip(t("album_include_adjustments_tip"))
        self.chk_gps.setToolTip(t("album_gps_tip"))
        for w in (self.chk_dates, self.chk_names, self.chk_ratings,
                  self.chk_gps, self.chk_crop, self.chk_adjust):
            root.addWidget(w)

        root.addWidget(QLabel(t("album_field_folder")))
        path_row = QHBoxLayout()
        self.edit_dir = QLineEdit()
        self.edit_dir.setReadOnly(True)
        btn_pick = QPushButton(t("album_browse"))
        path_row.addWidget(self.edit_dir, 1)
        path_row.addWidget(btn_pick)
        root.addLayout(path_row)
        btn_pick.clicked.connect(self._pick_dir)

        btns = QDialogButtonBox()
        btns.addButton(t("btn_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        self.btn_export = btns.addButton(
            t("album_export"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.btn_export.setObjectName("primary")
        root.addWidget(btns)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self._on_accept)
        self._options = None

    def _pick_dir(self):
        folder = QFileDialog.getExistingDirectory(
            self, t("album_field_folder"), self.edit_dir.text() or "")
        if folder:
            self.edit_dir.setText(folder)

    def _on_accept(self):
        if not self.edit_dir.text():
            msg_warning(self, t("album_error_no_dir"), t("album_field_folder"))
            return
        self.accept()

    def build_options(self):
        folder = self.edit_dir.text()
        if not folder:
            return None
        opts = AlbumExportOptions()
        opts.source_dir = folder
        opts.title = self.edit_title.text() or t("album_title_default")
        opts.theme = self.combo_theme.currentData() or "light"
        opts.columns = int(self.spin_cols.value())
        opts.include_dates = self.chk_dates.isChecked()
        opts.include_titles = self.chk_names.isChecked()
        opts.include_ratings = self.chk_ratings.isChecked()
        opts.include_gps = self.chk_gps.isChecked()
        opts.rendered = True
        opts.include_crop = self.chk_crop.isChecked()
        opts.include_adjustments = self.chk_adjust.isChecked()
        opts.pdf = (self.combo_format.currentData() == "pdf")
        return opts



class CropDialog(QDialog):
    """Non-destructive crop editor.

    The crop is stored as four normalised floats in the library database, so
    the file itself is never touched and the crop can always be re-opened,
    adjusted or dropped. Coordinates are relative to the post-rotation image,
    which is what the render pipeline applies.
    """

    def __init__(self, filepath, store, parent=None):
        super().__init__(parent)
        self.filepath = filepath
        self.store = store
        self.setWindowTitle(t("crop_title", name=os.path.basename(filepath)))
        self.setMinimumSize(720, 560)
        self.resize(980, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.lbl_aspect = QLabel(t("crop_aspect_label"))
        self.combo_aspect = QComboBox()
        for name in CropAspect.names():
            self.combo_aspect.addItem(CropAspect.label(name), name)
        self.btn_apply_aspect = QPushButton(t("crop_apply_aspect"))
        self.btn_reset = QPushButton(t("crop_reset"))
        self.lbl_hint = QLabel(t("crop_hint"))
        self.lbl_hint.setStyleSheet(f"color: {COLOR_MUTED}; font-size: 12px;")
        bar.addWidget(self.lbl_aspect)
        bar.addWidget(self.combo_aspect)
        bar.addWidget(self.btn_apply_aspect)
        bar.addWidget(self.btn_reset)
        bar.addSpacing(12)
        bar.addWidget(self.lbl_hint, 1)
        root.addLayout(bar)

        self.stage = QWidget()
        self.stage.setMinimumHeight(320)
        stage_layout = QVBoxLayout(self.stage)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        self.overlay = CropEditorOverlay(self.stage)
        stage_layout.addWidget(self.overlay)
        root.addWidget(self.stage, 1)

        btns = QDialogButtonBox()
        self.btn_cancel = btns.addButton(
            t("btn_cancel"), QDialogButtonBox.ButtonRole.RejectRole)
        self.btn_apply = btns.addButton(
            t("crop_apply"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.btn_apply.setObjectName("primary")
        root.addWidget(btns)

        self.btn_cancel.clicked.connect(self.reject)
        self.btn_apply.clicked.connect(self._apply)
        self.btn_reset.clicked.connect(self._reset)
        self.btn_apply_aspect.clicked.connect(self._apply_aspect)
        self.combo_aspect.currentIndexChanged.connect(self._on_aspect_changed)
        self.overlay.cropAccepted.connect(lambda _c: self._apply())

        self._load()

    def _load(self):
        img = QImage()
        try:
            img = render_image(self.store, self.filepath, 1400, "fit",
                               use_cache=False, ignore_crop=True,
                               use_adjustments=False)
        except Exception:
            logger.exception("crop dialog: render failed")
        self.overlay.set_image(img)
        _rot, crop, _rev = (0, None, 1)
        try:
            _rot, crop, _rev = edit_signature(self.store, self.filepath)
        except Exception:
            pass
        if crop:
            try:
                self.overlay.set_crop(*crop)
            except Exception:
                pass
        _default = "original"
        try:
            _mw = self.window()
            _default = getattr(_mw, "config", {}).get(
                "default_crop_aspect", "original")
        except Exception:
            pass
        idx = self.combo_aspect.findData(_default)
        if idx >= 0:
            self.combo_aspect.setCurrentIndex(idx)
        self._on_aspect_changed()

    def _on_aspect_changed(self, *_):
        try:
            self.overlay.set_aspect(self.combo_aspect.currentData())
        except Exception as e:
            logger.debug(f"crop aspect change failed: {e}")

    def _apply_aspect(self):
        self._on_aspect_changed()

    def _reset(self):
        try:
            self.overlay.reset()
        except Exception as e:
            logger.debug(f"crop reset failed: {e}")

    def _apply(self):
        try:
            x, y, w, h = self.overlay.current_crop()
        except Exception:
            self.reject()
            return
        # A full-frame crop is the same as "no crop": keep the DB clean so a
        # later re-crop starts from the original framing.
        if w >= 0.999 and h >= 0.999 and x <= 0.001 and y <= 0.001:
            ok = self.store.set_edit(self.filepath, clear_crop=True)
        else:
            ok = self.store.set_edit(self.filepath, crop=(x, y, w, h))
        if not ok:
            msg_error(self, t("error_title"), t("error_save_failed"))
            return
        self.accept()


# Names exported to the next layer. The old single-file build shared
# one flat namespace; this keeps that contract explicit and greppable.
__all__ = [n for n in globals() if not n.startswith("__")]
