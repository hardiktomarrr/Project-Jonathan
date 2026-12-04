"""Tests for controller cooldowns, pause state, failure isolation, and asset loading."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from jonathan.controller import JonathanController
from jonathan.events.base import PasteEventMonitor
from jonathan.settings import Settings, SettingsManager


class DummyMonitor(PasteEventMonitor):
    def start(self) -> bool:
        self._set_status("dummy", True, "Dummy active")
        return True

    def stop(self) -> None:
        self._set_status("dummy", False, "Dummy stopped")


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_controller_cooldowns_and_pause(qapp, tmp_path: Path) -> None:
    mgr = SettingsManager(path=tmp_path / "settings.json")
    mgr.save(Settings(copy_cooldown_ms=250, paste_cooldown_ms=150))

    now = [10.0]
    ctrl = JonathanController(
        settings_manager=mgr,
        assets_dir=tmp_path / "assets",
        event_monitor=DummyMonitor(),
        clock=lambda: now[0],
    )
    ctrl.start()

    # First copy fires
    assert ctrl.handle_copy() is True
    # Within 250ms cooldown -> suppressed
    now[0] += 0.10
    assert ctrl.handle_copy() is False
    # After cooldown -> fires
    now[0] += 0.20
    assert ctrl.handle_copy() is True

    # Pause suppresses passive triggers without touching clipboard
    ctrl.set_paused(True)
    now[0] += 1.0
    assert ctrl.handle_copy() is False
    assert ctrl.handle_paste("ctrl+v") is None

    # Force preview still works even when paused
    profile = ctrl.handle_paste("preview", force=True)
    assert profile is not None

    ctrl.stop()


def test_controller_isolates_audio_and_animation_errors(qapp, tmp_path: Path, monkeypatch) -> None:
    mgr = SettingsManager(path=tmp_path / "settings.json")
    ctrl = JonathanController(
        settings_manager=mgr,
        assets_dir=tmp_path / "assets",
        event_monitor=DummyMonitor(),
        clock=lambda: 100.0,
    )

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated device failure")

    monkeypatch.setattr(ctrl.sound_manager, "play", boom)
    monkeypatch.setattr(ctrl.animation_manager, "trigger_paste_animation", boom)

    # Must not raise even if both audio and animation blow up
    assert ctrl.handle_paste("ctrl+v") is None
    assert ctrl.handle_copy() is False


def test_lightning_assets_loaded_from_effects_and_lightning_subdirs(qapp, tmp_path: Path) -> None:
    effects_dir = tmp_path / "assets" / "effects"
    lightning_dir = effects_dir / "lightning"
    effects_dir.mkdir(parents=True)
    lightning_dir.mkdir(parents=True)

    img = QImage(16, 16, QImage.Format.Format_ARGB32)
    img.fill(0xFF00AAFF)
    assert img.save(str(effects_dir / "bolt_01.png"))
    assert img.save(str(lightning_dir / "bolt_02.png"))

    mgr = SettingsManager(path=tmp_path / "settings.json")
    ctrl = JonathanController(
        settings_manager=mgr,
        assets_dir=tmp_path / "assets",
        event_monitor=DummyMonitor(),
    )
    status = ctrl.animation_manager.asset_status()
    assert status["lightning_pngs"] == 2


def test_real_project_assets_load_and_route_audio_safely(qapp, tmp_path: Path) -> None:
    from jonathan.audio.sound_manager import is_standard_pcm_wav
    from jonathan.settings import get_assets_dir

    assets_dir = get_assets_dir()
    mgr = SettingsManager(path=tmp_path / "settings.json")
    ctrl = JonathanController(
        settings_manager=mgr,
        assets_dir=assets_dir,
        event_monitor=DummyMonitor(),
    )
    vis = ctrl.animation_manager.asset_status()
    snd = ctrl.sound_manager.asset_counts()
    assert vis["mjolnir_png"] is True
    assert vis["lightning_pngs"] == 3
    assert snd["copy"] == 1
    assert snd["paste"] == 1

    paste_wav = assets_dir / "sounds" / "paste" / "paste.wav"
    assert is_standard_pcm_wav(paste_wav) is False
    assert ctrl.handle_copy(force=True) is True
    assert ctrl.handle_paste("preview", force=True) is not None
    ctrl.stop()


def test_cursor_target_mode_routes_to_caret_and_enables_cursor_lightning(qapp, tmp_path: Path) -> None:
    from jonathan.animation.paths import Point2D
    from jonathan.events.caret_tracker import CaretTracker
    from jonathan.ui.settings_window import SettingsWindow

    class FakeCaretTracker(CaretTracker):
        def __init__(self) -> None:
            super().__init__()
            self.enabled_history: list[bool] = []
            self.caret: Point2D | None = Point2D(240.0, 180.0)

        def set_enabled(self, enabled: bool) -> None:
            self.enabled_history.append(enabled)

        def get_caret_point(self) -> Point2D | None:
            return self.caret

    mgr = SettingsManager(path=tmp_path / "settings.json")
    mgr.save(Settings(paste_target_mode="cursor"))
    tracker = FakeCaretTracker()
    ctrl = JonathanController(
        settings_manager=mgr,
        assets_dir=tmp_path / "assets",
        event_monitor=DummyMonitor(),
        caret_tracker=tracker,
    )
    ctrl.start()
    assert tracker.enabled_history[-1] is True

    profile = ctrl.handle_paste("ctrl+v")
    assert profile is not None
    overlay = ctrl.animation_manager._active_overlays[-1]
    assert overlay._cursor_lightning is True
    assert overlay._path.end.x == 240.0
    assert overlay._path.end.y == 180.0

    # Render cursor lightning frame cleanly
    overlay._on_tick(0.85)
    overlay.grab()

    # SettingsWindow syncs mode selector and updates CaretTracker when switched back to mouse
    win = SettingsWindow(ctrl)
    assert win._target_mode_combo.currentData() == "cursor"
    win._target_mode_combo.setCurrentIndex(0)
    assert ctrl.settings.paste_target_mode == "mouse"
    assert tracker.enabled_history[-1] is False
    win.close()
    ctrl.stop()
