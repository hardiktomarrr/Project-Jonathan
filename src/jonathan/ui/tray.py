"""System tray icon and quick controls for Project Jonathan."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from jonathan.animation.overlay import draw_fallback_mjolnir
from jonathan.controller import JonathanController
from jonathan.events import ShortcutMonitorStatus
from jonathan.settings import Settings


def build_tray_icon(controller: JonathanController, paused: bool = False) -> QIcon:
    """Create a 64x64 tray icon from mjolnir.png or vector fallback."""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    if paused:
        painter.setOpacity(0.45)

    custom_pm = controller.animation_manager._hammer_pixmap
    if custom_pm is not None and not custom_pm.isNull():
        scaled = custom_pm.scaled(
            56,
            56,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap((64 - scaled.width()) // 2, (64 - scaled.height()) // 2, scaled)
    else:
        painter.translate(32.0, 32.0)
        painter.rotate(-22.0)
        draw_fallback_mjolnir(painter, 54.0)

    painter.end()
    return QIcon(pm)


class JonathanTray(QSystemTrayIcon):
    """System tray menu for pausing, previewing, and opening settings."""

    open_settings_requested = Signal()
    quit_requested = Signal()

    def __init__(self, controller: JonathanController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller

        self._menu = QMenu()
        self._status_action = QAction("Project Jonathan — Active", self._menu)
        self._status_action.setEnabled(False)

        self._pause_action = QAction("Pause Effects", self._menu)
        self._pause_action.triggered.connect(self._on_toggle_pause)

        self._test_copy_action = QAction("Test Copy Sound", self._menu)
        self._test_copy_action.triggered.connect(lambda: self.controller.handle_copy(force=True))

        self._test_paste_action = QAction("Preview Hammer Flight", self._menu)
        self._test_paste_action.triggered.connect(
            lambda: self.controller.handle_paste(shortcut="preview", force=True)
        )

        self._settings_action = QAction("Settings...", self._menu)
        self._settings_action.triggered.connect(self.open_settings_requested.emit)

        self._reload_action = QAction("Reload Assets", self._menu)
        self._reload_action.triggered.connect(self._on_reload_assets)

        self._quit_action = QAction("Quit", self._menu)
        self._quit_action.triggered.connect(self.quit_requested.emit)

        self._menu.addAction(self._status_action)
        self._menu.addAction(self._pause_action)
        self._menu.addSeparator()
        self._menu.addAction(self._test_copy_action)
        self._menu.addAction(self._test_paste_action)
        self._menu.addSeparator()
        self._menu.addAction(self._settings_action)
        self._menu.addAction(self._reload_action)
        self._menu.addSeparator()
        self._menu.addAction(self._quit_action)

        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)

        self.controller.settings_changed.connect(self._refresh_from_settings)
        self.controller.monitor_status_changed.connect(self._refresh_status)

        self._refresh_from_settings(self.controller.settings)
        self._refresh_status(self.controller.monitor_status)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_settings_requested.emit()

    def _on_toggle_pause(self) -> None:
        self.controller.toggle_paused()

    def _on_reload_assets(self) -> None:
        self.controller.reload_assets()
        self.setIcon(build_tray_icon(self.controller, paused=self.controller.settings.paused))

    def _refresh_from_settings(self, settings: Settings) -> None:
        self.setIcon(build_tray_icon(self.controller, paused=settings.paused))
        self._pause_action.setText("Resume Effects" if settings.paused else "Pause Effects")
        self._update_status_text(settings, self.controller.monitor_status)

    def _refresh_status(self, status: ShortcutMonitorStatus) -> None:
        self._update_status_text(self.controller.settings, status)

    def _update_status_text(self, settings: Settings, status: ShortcutMonitorStatus) -> None:
        state_label = "Paused" if settings.paused else "Active"
        backend_label = status.backend if status.active else f"{status.backend} (inactive)"
        self._status_action.setText(f"Project Jonathan — {state_label} [{backend_label}]")
        self.setToolTip(f"Project Jonathan ({state_label})\nYour clipboard, worthy of the hammer.")
