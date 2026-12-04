"""Platform detection and event monitor factory."""

from __future__ import annotations

import os
import sys
from PySide6.QtCore import QObject

from .base import PasteEventMonitor
from .linux_wayland import WaylandPasteEventMonitor
from .linux_x11 import X11PasteEventMonitor
from .windows import WindowsPasteEventMonitor


def detect_session_platform() -> str:
    """Identify the active desktop platform backend."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
        if session_type == "wayland" or (
            os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY")
        ):
            return "linux-wayland"
        if session_type == "x11" or os.environ.get("DISPLAY"):
            return "linux-x11"
        return "linux-unknown"
    return sys.platform


def create_event_monitor(parent: QObject | None = None) -> PasteEventMonitor:
    """Create the appropriate paste shortcut monitor for the current environment."""
    platform = detect_session_platform()
    if platform == "linux-x11":
        return X11PasteEventMonitor(parent=parent)
    if platform == "linux-wayland":
        return WaylandPasteEventMonitor(parent=parent)
    if platform == "windows":
        return WindowsPasteEventMonitor(parent=parent)
    return WaylandPasteEventMonitor(parent=parent)
