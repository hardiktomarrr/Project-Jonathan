"""Settings persistence and validation for Project Jonathan."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any


def get_project_root() -> Path:
    """Return the repository root containing assets/ when running from source."""
    return Path(__file__).resolve().parents[2]


def get_assets_dir() -> Path:
    """Resolve the assets directory (env override or project root)."""
    env_dir = os.environ.get("JONATHAN_ASSETS_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return get_project_root() / "assets"


def get_default_config_path() -> Path:
    """Return the user-local JSON settings file path."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "project-jonathan" / "settings.json"


def _clamp_float(value: Any, low: float, high: float, default: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN
        return default
    return max(low, min(high, num))


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


PASTE_TARGET_MODES = ("mouse", "cursor")


def _coerce_choice(value: Any, allowed: tuple[str, ...], default: str) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in allowed:
            return normalized
    return default


@dataclass
class Settings:
    """User preferences with safe defaults and bounds."""

    paused: bool = False
    enable_copy_sound: bool = True
    enable_copy_notification: bool = False
    enable_paste_animation: bool = True
    enable_paste_sound: bool = True
    master_volume: float = 0.50
    copy_volume: float = 0.85
    paste_volume: float = 1.00
    mute_all: bool = False
    copy_cooldown_ms: int = 250
    paste_cooldown_ms: int = 120
    animation_duration_ms: int = 400
    random_flight_paths: bool = True
    random_rotation: bool = True
    lightning_effects: bool = True
    max_hammer_scale: float = 1.35
    paste_target_mode: str = "mouse"
    reduced_motion: bool = False
    launch_on_login: bool = False

    def validated(self) -> "Settings":
        """Return a copy of settings clamped to safe ranges."""
        defaults = Settings()
        return Settings(
            paused=_coerce_bool(self.paused, defaults.paused),
            enable_copy_sound=_coerce_bool(self.enable_copy_sound, defaults.enable_copy_sound),
            enable_copy_notification=_coerce_bool(
                self.enable_copy_notification, defaults.enable_copy_notification
            ),
            enable_paste_animation=_coerce_bool(
                self.enable_paste_animation, defaults.enable_paste_animation
            ),
            enable_paste_sound=_coerce_bool(self.enable_paste_sound, defaults.enable_paste_sound),
            master_volume=_clamp_float(self.master_volume, 0.0, 1.0, defaults.master_volume),
            copy_volume=_clamp_float(self.copy_volume, 0.0, 1.0, defaults.copy_volume),
            paste_volume=_clamp_float(self.paste_volume, 0.0, 1.0, defaults.paste_volume),
            mute_all=_coerce_bool(self.mute_all, defaults.mute_all),
            copy_cooldown_ms=_clamp_int(self.copy_cooldown_ms, 0, 5000, defaults.copy_cooldown_ms),
            paste_cooldown_ms=_clamp_int(
                self.paste_cooldown_ms, 0, 5000, defaults.paste_cooldown_ms
            ),
            animation_duration_ms=_clamp_int(
                self.animation_duration_ms, 200, 900, defaults.animation_duration_ms
            ),
            random_flight_paths=_coerce_bool(
                self.random_flight_paths, defaults.random_flight_paths
            ),
            random_rotation=_coerce_bool(self.random_rotation, defaults.random_rotation),
            lightning_effects=_coerce_bool(self.lightning_effects, defaults.lightning_effects),
            max_hammer_scale=_clamp_float(
                self.max_hammer_scale, 0.5, 2.5, defaults.max_hammer_scale
            ),
            paste_target_mode=_coerce_choice(
                self.paste_target_mode, PASTE_TARGET_MODES, defaults.paste_target_mode
            ),
            reduced_motion=_coerce_bool(self.reduced_motion, defaults.reduced_motion),
            launch_on_login=_coerce_bool(self.launch_on_login, defaults.launch_on_login),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        """Construct Settings from an untrusted dictionary, ignoring unknown keys."""
        known = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data.items() if k in known}
        return cls(**filtered).validated()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SettingsManager:
    """Loads, validates, and saves Settings to a local JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or get_default_config_path()
        self.settings = self.load()

    def load(self) -> Settings:
        if not self.path.exists():
            return Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return Settings()
        if not isinstance(raw, dict):
            return Settings()
        return Settings.from_dict(raw)

    def save(self, settings: Settings | None = None) -> None:
        if settings is not None:
            self.settings = settings.validated()
        else:
            self.settings = self.settings.validated()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.settings.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def reset(self) -> Settings:
        self.settings = Settings()
        self.save()
        return self.settings


def set_launch_on_login(enabled: bool) -> bool:
    """Best-effort launch-on-login registration for Linux (XDG) and Windows (HKCU Run)."""
    if sys.platform == "win32":
        import winreg

        run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        value_name = "ProjectJonathan"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
            if not enabled:
                try:
                    winreg.DeleteValue(key, value_name)
                except FileNotFoundError:
                    pass
                return True
            exe = Path(sys.executable)
            pythonw = exe.with_name("pythonw.exe")
            runner = pythonw if pythonw.is_file() else exe
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, f'"{runner}" -m jonathan.app')
        return True

    if not sys.platform.startswith("linux"):
        return False
    autostart_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart"
    desktop_file = autostart_dir / "project-jonathan.desktop"
    if not enabled:
        if desktop_file.exists():
            desktop_file.unlink()
        return True

    autostart_dir.mkdir(parents=True, exist_ok=True)
    exec_cmd = f'"{sys.executable}" -m jonathan.app'
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Project Jonathan\n"
        "Comment=Cinematic clipboard experience inspired by Mjolnir\n"
        f"Exec={exec_cmd}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    desktop_file.write_text(content, encoding="utf-8")
    return True
