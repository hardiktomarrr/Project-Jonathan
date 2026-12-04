"""Tests for settings validation, clamping, and JSON persistence."""

from __future__ import annotations

from pathlib import Path

from jonathan.settings import Settings, SettingsManager


def test_settings_validation_clamps_out_of_bounds_values() -> None:
    raw = {
        "master_volume": 4.2,
        "copy_volume": -0.5,
        "animation_duration_ms": 50,
        "max_hammer_scale": 10.0,
        "paste_target_mode": "invalid_mode",
        "unknown_field": "ignored",
    }
    s = Settings.from_dict(raw)
    assert s.master_volume == 1.0
    assert s.copy_volume == 0.0
    assert s.animation_duration_ms == 200
    assert s.max_hammer_scale == 2.5
    assert s.paste_target_mode == "mouse"

    assert Settings.from_dict({"paste_target_mode": "  CURSOR "}).paste_target_mode == "cursor"


def test_settings_manager_handles_corrupt_json(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    cfg.write_text("{not valid json", encoding="utf-8")
    mgr = SettingsManager(path=cfg)
    assert mgr.settings == Settings()


def test_settings_manager_round_trip_and_reset(tmp_path: Path) -> None:
    cfg = tmp_path / "nested" / "settings.json"
    mgr = SettingsManager(path=cfg)
    custom = Settings(
        master_volume=0.75,
        paste_target_mode="cursor",
        reduced_motion=True,
        paused=True,
    )
    mgr.save(custom)
    reloaded = SettingsManager(path=cfg)
    assert reloaded.settings.master_volume == 0.75
    assert reloaded.settings.paste_target_mode == "cursor"
    assert reloaded.settings.reduced_motion is True
    assert reloaded.settings.paused is True

    defaults = reloaded.reset()
    assert defaults == Settings()
    assert SettingsManager(path=cfg).settings == Settings()
