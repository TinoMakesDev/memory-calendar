"""Non-destructive colour editing dialog.

Every slider writes a JSON profile into the library database; the original
file is never touched. A profile can be saved as a named preset and applied to
a whole selection, which is what makes batch grading practical.
"""
import os

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QHBoxLayout, QInputDialog, QLabel, QPushButton,
                               QSlider, QVBoxLayout, QWidget)

from ..core import logger
from .adjustments import (ADJUSTMENT_FIELDS, ADJUSTMENT_LIMITS,
                          adjustments_from_row, apply_adjustments_qimage,
                          clamp_adjustments, is_neutral, load_presets,
                          save_preset)
from ..i18n import t


class PhotoEditDialog(QDialog):
    """Slider-based grading with presets and batch application."""

    applied = Signal(list, dict)   # paths, profile

    FIELDS_ORDER = ("temperature", "tint", "brightness", "contrast",
                    "saturation", "highlights", "shadows", "whites",
                    "sharpness")

    def __init__(self, store, paths, parent=None, start_index=0):
        super().__init__(parent)
        self.store = store
        self.paths = [p for p in (paths or []) if p]
        if not self.paths:
            raise ValueError("no paths")
        self.index = max(0, min(int(start_index), len(self.paths) - 1))
        self.values = dict(adjustments_from_row(
            store.get_file_meta(self.paths[self.index])))
        self.presets = load_presets(store)
        self.last_preset = ""
        try:
            self.last_preset = str(store.get_meta("last_edit_preset", "") or "")
        except Exception:
            self.last_preset = ""
        self.setWindowTitle(t("edit_dialog_title"))
        self.setMinimumSize(900, 600)
        self.resize(1080, 680)

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(16)

        left = QVBoxLayout()
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(520, 400)
        self.preview.setStyleSheet("background: #14161a; border-radius: 10px;")
        self.lbl_name = QLabel("")
        self.lbl_name.setStyleSheet("color: #8b93a1; font-size: 12px;")
        left.addWidget(self.preview, 1)
        left.addWidget(self.lbl_name)
        root.addLayout(left, 3)

        right = QVBoxLayout()
        right.setSpacing(8)
        self.combo_preset = QComboBox()
        self.combo_preset.addItem(t("edit_preset_custom"), "")
        for name in sorted(self.presets):
            self.combo_preset.addItem(name, name)
        self.combo_preset.currentIndexChanged.connect(self._on_preset)
        right.addWidget(QLabel(t("edit_preset_label")))
        right.addWidget(self.combo_preset)
        if self.last_preset in self.presets and is_neutral(self.values):
            # Reopening Adjust for an untouched photo starts from the preset
            # used last time, which makes repeated grading a single click.
            self.values = clamp_adjustments(self.presets[self.last_preset])
            idx = self.combo_preset.findData(self.last_preset)
            if idx >= 0:
                self.combo_preset.blockSignals(True)
                self.combo_preset.setCurrentIndex(idx)
                self.combo_preset.blockSignals(False)

        self.sliders = {}
        self.value_labels = {}
        for name in self.FIELDS_ORDER:
            row = QHBoxLayout()
            caption = QLabel(t("edit_field_" + name))
            caption.setMinimumWidth(96)
            slider = QSlider(Qt.Orientation.Horizontal)
            lo, hi = ADJUSTMENT_LIMITS[name]
            slider.setRange(int(lo), int(hi))
            slider.setValue(int(round(self.values.get(name, 0))))
            slider.valueChanged.connect(
                lambda value, field=name: self._on_slider(field, value))
            value_lbl = QLabel(str(slider.value()))
            value_lbl.setFixedWidth(38)
            value_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
            row.addWidget(caption)
            row.addWidget(slider, 1)
            row.addWidget(value_lbl)
            right.addLayout(row)
            self.sliders[name] = slider
            self.value_labels[name] = value_lbl

        preset_row = QHBoxLayout()
        self.btn_save_preset = QPushButton(t("edit_save_preset"))
        self.btn_save_preset.clicked.connect(self._save_preset)
        self.btn_reset = QPushButton(t("edit_reset"))
        self.btn_reset.clicked.connect(self._reset)
        preset_row.addWidget(self.btn_save_preset)
        preset_row.addWidget(self.btn_reset)
        right.addLayout(preset_row)

        self.chk_batch = QCheckBox(
            t("edit_apply_to_selection", n=len(self.paths)))
        self.chk_batch.setChecked(len(self.paths) > 1)
        self.chk_batch.setVisible(len(self.paths) > 1)
        right.addWidget(self.chk_batch)

        self.lbl_hint = QLabel(t("edit_hint"))
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("color: #8b93a1; font-size: 11px;")
        right.addWidget(self.lbl_hint)
        right.addStretch()

        btns = QDialogButtonBox()
        btns.addButton(t("dialog_cancel"),
                       QDialogButtonBox.ButtonRole.RejectRole)
        self.btn_apply = btns.addButton(
            t("edit_apply"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.btn_apply.setObjectName("primary")
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self._apply)
        right.addWidget(btns)
        root.addLayout(right, 2)

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(120)
        self._render_timer.timeout.connect(self._refresh_preview)
        self._refresh_preview()

    # ---- state
    def _current_path(self):
        return self.paths[self.index]

    def _on_slider(self, field, value):
        self.values[field] = float(value)
        self.value_labels[field].setText(str(int(value)))
        self.combo_preset.blockSignals(True)
        self.combo_preset.setCurrentIndex(0)
        self.combo_preset.blockSignals(False)
        self._render_timer.start()

    def _on_preset(self, _index):
        name = self.combo_preset.currentData()
        if not name:
            return
        values = clamp_adjustments(self.presets.get(name) or {})
        self._set_values(values)

    def _set_values(self, values):
        self.values = clamp_adjustments(values)
        for name, slider in self.sliders.items():
            slider.blockSignals(True)
            slider.setValue(int(round(self.values.get(name, 0))))
            slider.blockSignals(False)
            self.value_labels[name].setText(str(int(slider.value())))
        self._render_timer.start()

    def _reset(self):
        self._set_values({})
        self.combo_preset.setCurrentIndex(0)

    def _save_preset(self):
        name, ok = QInputDialog.getText(
            self, t("edit_save_preset"), t("edit_preset_name"))
        if not ok or not name.strip():
            return
        if save_preset(self.store, name.strip(), self.values):
            self.presets = load_presets(self.store)
            self.combo_preset.blockSignals(True)
            self.combo_preset.addItem(name.strip(), name.strip())
            self.combo_preset.setCurrentIndex(
                self.combo_preset.findData(name.strip()))
            self.combo_preset.blockSignals(False)

    # ---- preview / apply
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_render_timer"):
            self._render_timer.start()

    def _refresh_preview(self):
        from ..render import render_image
        try:
            img = render_image(self.store, self._current_path(), 900, "fit",
                               use_cache=False, use_adjustments=False)
            if img.isNull():
                self.preview.setText(t("edit_preview_failed"))
                return
            img = apply_adjustments_qimage(img, self.values)
            self.preview.setPixmap(QPixmap.fromImage(img).scaled(
                self.preview.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
            self.lbl_name.setText(os.path.basename(self._current_path()))
        except Exception:
            logger.exception("edit preview failed")

    def _apply(self):
        paths = self.paths if self.chk_batch.isChecked() else [self._current_path()]
        if self.store.set_adjustments(paths, self.values):
            try:
                self.store.set_meta(
                    "last_edit_preset",
                    str(self.combo_preset.currentData() or ""))
            except Exception:
                pass
            self.applied.emit(paths, dict(self.values))
            self.accept()
            return
        self.reject()
