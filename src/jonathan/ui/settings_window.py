"""Settings and diagnostics dialog for Project Jonathan."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from jonathan.controller import JonathanController
from jonathan.events import ShortcutMonitorStatus
from jonathan.settings import Settings


class SettingsWindow(QDialog):
    """Configuration, preview, and status window."""

    def __init__(self, controller: JonathanController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._syncing = False

        self.setWindowTitle("Project Jonathan — Settings")
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setSpacing(12)

        # Header
        subtitle = QLabel("Mjölnir carries the message. Effects remain independent of clipboard reliability.")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        # Status & Assets group
        status_group = QGroupBox("Runtime & Assets Status")
        status_layout = QVBoxLayout(status_group)
        self._monitor_label = QLabel()
        self._monitor_label.setWordWrap(True)
        self._assets_label = QLabel()
        self._assets_label.setWordWrap(True)
        reload_btn = QPushButton("Reload Assets")
        reload_btn.clicked.connect(self._on_reload_assets)
        status_layout.addWidget(self._monitor_label)
        status_layout.addWidget(self._assets_label)
        status_layout.addWidget(reload_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        root.addWidget(status_group)

        # Effects & Audio group
        audio_group = QGroupBox("Audio & Copy/Paste Effects")
        audio_form = QFormLayout(audio_group)

        self._paused_cb = QCheckBox("Pause all effects (keep normal clipboard)")
        self._enable_copy_sound_cb = QCheckBox("Enable copy sound (growl)")
        self._enable_copy_cue_cb = QCheckBox("Enable subtle cursor charge pulse on copy")
        self._enable_paste_anim_cb = QCheckBox("Enable paste hammer animation")
        self._enable_paste_sound_cb = QCheckBox("Enable paste sound")
        self._mute_all_cb = QCheckBox("Mute all sounds")

        self._master_vol_slider, self._master_vol_lbl = self._make_percent_slider()
        self._copy_vol_slider, self._copy_vol_lbl = self._make_percent_slider()
        self._paste_vol_slider, self._paste_vol_lbl = self._make_percent_slider()

        audio_form.addRow(self._paused_cb)
        audio_form.addRow(self._enable_copy_sound_cb)
        audio_form.addRow(self._enable_copy_cue_cb)
        audio_form.addRow(self._enable_paste_anim_cb)
        audio_form.addRow(self._enable_paste_sound_cb)
        audio_form.addRow(self._mute_all_cb)
        audio_form.addRow("Master volume:", self._wrap_slider(self._master_vol_slider, self._master_vol_lbl))
        audio_form.addRow("Copy volume:", self._wrap_slider(self._copy_vol_slider, self._copy_vol_lbl))
        audio_form.addRow("Paste volume:", self._wrap_slider(self._paste_vol_slider, self._paste_vol_lbl))
        root.addWidget(audio_group)

        # Flight group
        anim_group = QGroupBox("Flight Engine")
        anim_form = QFormLayout(anim_group)

        self._duration_spin = QSpinBox()
        self._duration_spin.setRange(200, 900)
        self._duration_spin.setSingleStep(25)
        self._duration_spin.setSuffix(" ms")

        self._max_scale_spin = QDoubleSpinBox()
        self._max_scale_spin.setRange(0.5, 2.5)
        self._max_scale_spin.setSingleStep(0.05)

        self._target_mode_combo = QComboBox()
        self._target_mode_combo.addItem("Mouse pointer (hammer flies to pointer)", "mouse")
        self._target_mode_combo.addItem(
            "Text cursor (hammer & small lightning at paste cursor)", "cursor"
        )

        self._random_paths_cb = QCheckBox("Random flight paths (edges, arcs, curves)")
        self._random_rotation_cb = QCheckBox("Random hammer rotation")
        self._lightning_cb = QCheckBox("Lightning animation and sparks")
        self._reduced_motion_cb = QCheckBox("Reduced motion (no spin or screen flash)")
        self._launch_login_cb = QCheckBox("Launch on login (Linux autostart)")

        anim_form.addRow("Paste target mode:", self._target_mode_combo)
        anim_form.addRow("Target flight duration:", self._duration_spin)
        anim_form.addRow("Max hammer scale:", self._max_scale_spin)
        anim_form.addRow(self._random_paths_cb)
        anim_form.addRow(self._random_rotation_cb)
        anim_form.addRow(self._lightning_cb)
        anim_form.addRow(self._reduced_motion_cb)
        anim_form.addRow(self._launch_login_cb)
        root.addWidget(anim_group)

        # Preview & Footer buttons
        preview_row = QHBoxLayout()
        test_copy_btn = QPushButton("Test Copy Sound")
        test_copy_btn.clicked.connect(lambda: self.controller.handle_copy(force=True))
        test_paste_btn = QPushButton("Preview Hammer")
        test_paste_btn.clicked.connect(
            lambda: self.controller.handle_paste(shortcut="preview", force=True)
        )
        preview_row.addWidget(test_copy_btn)
        preview_row.addWidget(test_paste_btn)
        root.addLayout(preview_row)

        footer_row = QHBoxLayout()
        reset_btn = QPushButton("Reset Defaults")
        reset_btn.clicked.connect(self._on_reset)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.hide)
        footer_row.addWidget(reset_btn)
        footer_row.addStretch(1)
        footer_row.addWidget(close_btn)
        root.addLayout(footer_row)

        self._connect_change_signals()
        self.controller.settings_changed.connect(self._load_from_settings)
        self.controller.monitor_status_changed.connect(self._refresh_status)

        self._load_from_settings(self.controller.settings)
        self._refresh_status(self.controller.monitor_status)
        self._refresh_asset_status()

    @staticmethod
    def _make_percent_slider() -> tuple[QSlider, QLabel]:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        label = QLabel("50%")
        label.setMinimumWidth(38)
        slider.valueChanged.connect(lambda v: label.setText(f"{v}%"))
        return slider, label

    @staticmethod
    def _wrap_slider(slider: QSlider, label: QLabel) -> QWidget:
        box = QWidget()
        layout = QHBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(slider, 1)
        layout.addWidget(label)
        return box

    def _connect_change_signals(self) -> None:
        checkboxes = [
            self._paused_cb,
            self._enable_copy_sound_cb,
            self._enable_copy_cue_cb,
            self._enable_paste_anim_cb,
            self._enable_paste_sound_cb,
            self._mute_all_cb,
            self._random_paths_cb,
            self._random_rotation_cb,
            self._lightning_cb,
            self._reduced_motion_cb,
            self._launch_login_cb,
        ]
        for cb in checkboxes:
            cb.toggled.connect(self._push_to_controller)
        for slider in (self._master_vol_slider, self._copy_vol_slider, self._paste_vol_slider):
            slider.valueChanged.connect(self._push_to_controller)
        self._duration_spin.valueChanged.connect(self._push_to_controller)
        self._max_scale_spin.valueChanged.connect(self._push_to_controller)
        self._target_mode_combo.currentIndexChanged.connect(self._push_to_controller)

    def _load_from_settings(self, s: Settings) -> None:
        self._syncing = True
        try:
            self._paused_cb.setChecked(s.paused)
            self._enable_copy_sound_cb.setChecked(s.enable_copy_sound)
            self._enable_copy_cue_cb.setChecked(s.enable_copy_notification)
            self._enable_paste_anim_cb.setChecked(s.enable_paste_animation)
            self._enable_paste_sound_cb.setChecked(s.enable_paste_sound)
            self._mute_all_cb.setChecked(s.mute_all)

            self._master_vol_slider.setValue(int(round(s.master_volume * 100)))
            self._copy_vol_slider.setValue(int(round(s.copy_volume * 100)))
            self._paste_vol_slider.setValue(int(round(s.paste_volume * 100)))

            self._duration_spin.setValue(s.animation_duration_ms)
            self._max_scale_spin.setValue(s.max_hammer_scale)
            mode_idx = self._target_mode_combo.findData(s.paste_target_mode)
            self._target_mode_combo.setCurrentIndex(mode_idx if mode_idx >= 0 else 0)
            self._random_paths_cb.setChecked(s.random_flight_paths)
            self._random_rotation_cb.setChecked(s.random_rotation)
            self._lightning_cb.setChecked(s.lightning_effects)
            self._reduced_motion_cb.setChecked(s.reduced_motion)
            self._launch_login_cb.setChecked(s.launch_on_login)
        finally:
            self._syncing = False

    def _push_to_controller(self, *args) -> None:
        if self._syncing:
            return
        current = self.controller.settings
        updated = Settings(
            paused=self._paused_cb.isChecked(),
            enable_copy_sound=self._enable_copy_sound_cb.isChecked(),
            enable_copy_notification=self._enable_copy_cue_cb.isChecked(),
            enable_paste_animation=self._enable_paste_anim_cb.isChecked(),
            enable_paste_sound=self._enable_paste_sound_cb.isChecked(),
            master_volume=self._master_vol_slider.value() / 100.0,
            copy_volume=self._copy_vol_slider.value() / 100.0,
            paste_volume=self._paste_vol_slider.value() / 100.0,
            mute_all=self._mute_all_cb.isChecked(),
            copy_cooldown_ms=current.copy_cooldown_ms,
            paste_cooldown_ms=current.paste_cooldown_ms,
            animation_duration_ms=self._duration_spin.value(),
            random_flight_paths=self._random_paths_cb.isChecked(),
            random_rotation=self._random_rotation_cb.isChecked(),
            lightning_effects=self._lightning_cb.isChecked(),
            max_hammer_scale=self._max_scale_spin.value(),
            paste_target_mode=str(self._target_mode_combo.currentData() or "mouse"),
            reduced_motion=self._reduced_motion_cb.isChecked(),
            launch_on_login=self._launch_login_cb.isChecked(),
        )
        self.controller.apply_settings(updated)

    def _on_reset(self) -> None:
        self.controller.reset_settings()

    def _on_reload_assets(self) -> None:
        self.controller.reload_assets()
        self._refresh_asset_status()

    def _refresh_status(self, status: ShortcutMonitorStatus) -> None:
        state = "Active" if status.active else "Inactive"
        self._monitor_label.setText(f"Shortcut Monitor ({status.backend}, {state}): {status.message}")

    def _refresh_asset_status(self) -> None:
        vis = self.controller.animation_manager.asset_status()
        snd = self.controller.sound_manager.asset_counts()
        hammer_txt = "custom PNG" if vis["mjolnir_png"] else "vector fallback (drop assets/images/mjolnir.png)"
        self._assets_label.setText(
            f"Images: Mjölnir={hammer_txt}, Lightning PNGs={vis['lightning_pngs']}\n"
            f"Sounds: copy={snd['copy']}, paste={snd['paste']} "
            f"(synthesized fallback active where 0)"
        )

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        event.ignore()
        self.hide()
