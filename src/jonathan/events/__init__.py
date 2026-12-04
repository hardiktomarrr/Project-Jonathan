"""Platform-specific paste shortcut observation backends."""

from .base import PasteEventMonitor, PasteShortcutMatch, ShortcutMonitorStatus, is_paste_shortcut
from .caret_tracker import CaretTracker
from .factory import create_event_monitor, detect_session_platform

__all__ = [
    "CaretTracker",
    "PasteEventMonitor",
    "PasteShortcutMatch",
    "ShortcutMonitorStatus",
    "create_event_monitor",
    "detect_session_platform",
    "is_paste_shortcut",
]
