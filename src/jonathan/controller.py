"""Application controller coordinating clipboard, shortcuts, audio, and animations."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from jonathan.animation import AnimationManager, FlightProfile
from jonathan.audio import SoundCategory, SoundManager
from jonathan.clipboard import ClipboardAdapter
from jonathan.events import CaretTracker, PasteEventMonitor, ShortcutMonitorStatus, create_event_monitor
from jonathan.settings import Settings, SettingsManager, get_assets_dir, set_launch_on_login

logger = logging.getLogger(__name__)


class JonathanController(QObject):
    """Coordinates event observation and audiovisual effects cleanly."""

    settings_changed = Signal(object)  # Settings
    monitor_status_changed = Signal(object)  # ShortcutMonitorStatus
    copy_triggered = Signal()
    paste_triggered = Signal(object)  # FlightProfile | None

    def __init__(
        self,
        settings_manager: SettingsManager | None = None,
        assets_dir: Path | None = None,
        event_monitor: PasteEventMonitor | None = None,
        clipboard_adapter: ClipboardAdapter | None = None,
        caret_tracker: CaretTracker | None = None,
        clock: Callable[[], float] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings_manager = settings_manager or SettingsManager()
        self.assets_dir = assets_dir or get_assets_dir()
        self._clock = clock or time.monotonic

        self.caret_tracker = caret_tracker or CaretTracker(clock=self._clock)
        self.sound_manager = SoundManager(
            assets_dir=self.assets_dir,
            settings=self.settings_manager.settings,
            parent=self,
        )
        self.animation_manager = AnimationManager(
            assets_dir=self.assets_dir,
            settings=self.settings_manager.settings,
            caret_point_provider=self.caret_tracker.get_caret_point,
            parent=self,
        )

        self.clipboard = clipboard_adapter or ClipboardAdapter(parent=self)
        self.event_monitor = event_monitor or create_event_monitor(parent=self)

        self._last_copy_ts: float = -1e9
        self._last_paste_ts: float = -1e9
        self._started = False

        self.clipboard.copy_detected.connect(self._on_copy_detected)
        self.event_monitor.paste_detected.connect(self._on_paste_detected)
        self.event_monitor.status_changed.connect(self.monitor_status_changed.emit)

    @property
    def settings(self) -> Settings:
        return self.settings_manager.settings

    @property
    def monitor_status(self) -> ShortcutMonitorStatus:
        return self.event_monitor.status

    def start(self) -> None:
        if self._started:
            return
        self.clipboard.start()
        self.event_monitor.start()
        self.caret_tracker.set_enabled(self.settings.paste_target_mode == "cursor")
        self._started = True
        logger.info("Project Jonathan controller started.")

    def stop(self) -> None:
        if not self._started:
            return
        self.caret_tracker.stop()
        self.event_monitor.stop()
        self.clipboard.stop()
        self.sound_manager.stop()
        self.animation_manager.stop_all()
        self._started = False
        logger.info("Project Jonathan controller stopped.")

    def _on_copy_detected(self) -> None:
        self.handle_copy(force=False)

    def _on_paste_detected(self, shortcut: str) -> None:
        self.handle_paste(shortcut=shortcut, force=False)

    def handle_copy(self, force: bool = False) -> bool:
        """Handle a detected or previewed copy event."""
        settings = self.settings
        if not force and settings.paused:
            return False

        now = self._clock()
        if not force and (now - self._last_copy_ts) * 1000.0 < settings.copy_cooldown_ms:
            return False
        self._last_copy_ts = now

        played = False
        try:
            played = self.sound_manager.play(SoundCategory.COPY, force=force)
        except Exception as exc:
            logger.warning("Copy sound error ignored: %s", exc)

        try:
            self.animation_manager.trigger_copy_cue()
        except Exception as exc:
            logger.debug("Copy cue error ignored: %s", exc)

        self.copy_triggered.emit()
        return played or force

    def handle_paste(
        self,
        shortcut: str = "manual",
        force: bool = False,
    ) -> FlightProfile | None:
        """Handle a detected or previewed paste event without delaying the paste."""
        settings = self.settings
        if not force and settings.paused:
            return None

        now = self._clock()
        if not force and (now - self._last_paste_ts) * 1000.0 < settings.paste_cooldown_ms:
            return None
        self._last_paste_ts = now

        try:
            self.sound_manager.play(SoundCategory.PASTE, force=force)
        except Exception as exc:
            logger.warning("Paste sound error ignored: %s", exc)

        profile: FlightProfile | None = None
        try:
            profile = self.animation_manager.trigger_paste_animation(force=force)
        except Exception as exc:
            logger.warning("Paste animation error ignored: %s", exc)

        logger.debug("Paste handled (shortcut=%s)", shortcut)
        self.paste_triggered.emit(profile)
        return profile

    def set_paused(self, paused: bool) -> None:
        updated = Settings(**{**self.settings.to_dict(), "paused": paused})
        self.apply_settings(updated)

    def toggle_paused(self) -> bool:
        new_state = not self.settings.paused
        self.set_paused(new_state)
        return new_state

    def apply_settings(self, new_settings: Settings, update_autostart: bool = True) -> None:
        validated = new_settings.validated()
        prev_autostart = self.settings.launch_on_login
        self.settings_manager.save(validated)
        self.sound_manager.settings = validated
        self.animation_manager.settings = validated
        if self._started:
            self.caret_tracker.set_enabled(validated.paste_target_mode == "cursor")

        if update_autostart and validated.launch_on_login != prev_autostart:
            try:
                set_launch_on_login(validated.launch_on_login)
            except Exception as exc:
                logger.warning("Failed updating launch-on-login: %s", exc)

        self.settings_changed.emit(validated)

    def reset_settings(self) -> Settings:
        defaults = self.settings_manager.reset()
        self.sound_manager.settings = defaults
        self.animation_manager.settings = defaults
        if self._started:
            self.caret_tracker.set_enabled(defaults.paste_target_mode == "cursor")
        try:
            set_launch_on_login(defaults.launch_on_login)
        except Exception:
            pass
        self.settings_changed.emit(defaults)
        return defaults

    def reload_assets(self) -> None:
        self.sound_manager.reload_assets()
        self.animation_manager.reload_assets()
