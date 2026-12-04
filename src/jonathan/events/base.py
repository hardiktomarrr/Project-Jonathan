"""Base abstractions and pure shortcut matching helpers."""

from __future__ import annotations

from dataclasses import dataclass
import os
import sys
from PySide6.QtCore import QObject, Signal

_SYSTEM_DIST_PACKAGE_DIRS = (
    "/usr/lib/python3/dist-packages",
    "/usr/local/lib/python3/dist-packages",
)


def ensure_system_dist_packages() -> None:
    """Append standard Linux system dist-packages dirs so venvs see system bindings."""
    for candidate in _SYSTEM_DIST_PACKAGE_DIRS:
        if os.path.isdir(candidate) and candidate not in sys.path:
            sys.path.append(candidate)

# Standard X11 keysyms (also usable as portable integer constants in tests)
KEYSYM_V_LOWER = 0x0076  # 'v'
KEYSYM_V_UPPER = 0x0056  # 'V'
KEYSYM_INSERT = 0xFF63
KEYSYM_KP_INSERT = 0xFF9E

# Standard X11 modifier masks
MASK_SHIFT = 1 << 0
MASK_CONTROL = 1 << 2
MASK_MOD1_ALT = 1 << 3
MASK_MOD4_SUPER = 1 << 6


@dataclass(frozen=True)
class PasteShortcutMatch:
    """Describes a detected paste shortcut without any clipboard content."""

    shortcut: str


@dataclass(frozen=True)
class ShortcutMonitorStatus:
    """Current backend status for diagnostics and UI display."""

    backend: str
    active: bool
    message: str


def is_paste_shortcut(
    keysym: int,
    state_mask: int,
    pressed_ctrl: bool = False,
    pressed_shift: bool = False,
) -> str | None:
    """Return canonical shortcut name if keysym+modifiers represent a paste trigger.

    Supports:
    - Ctrl+V
    - Ctrl+Shift+V (terminals)
    - Shift+Insert
    Rejects shortcuts combined with Alt or Super to avoid false triggers.
    """
    ctrl = bool(state_mask & MASK_CONTROL) or pressed_ctrl
    shift = bool(state_mask & MASK_SHIFT) or pressed_shift
    alt_or_super = bool(state_mask & (MASK_MOD1_ALT | MASK_MOD4_SUPER))

    if alt_or_super:
        return None

    if keysym in (KEYSYM_V_LOWER, KEYSYM_V_UPPER) and ctrl:
        return "ctrl+shift+v" if shift else "ctrl+v"

    if keysym in (KEYSYM_INSERT, KEYSYM_KP_INSERT) and shift and not ctrl:
        return "shift+insert"

    return None


class PasteEventMonitor(QObject):
    """Abstract base QObject for passive global paste shortcut monitors."""

    paste_detected = Signal(str)
    status_changed = Signal(object)  # ShortcutMonitorStatus

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status = ShortcutMonitorStatus(
            backend="none", active=False, message="Not started"
        )

    @property
    def status(self) -> ShortcutMonitorStatus:
        return self._status

    def _set_status(self, backend: str, active: bool, message: str) -> None:
        self._status = ShortcutMonitorStatus(backend=backend, active=active, message=message)
        self.status_changed.emit(self._status)

    def start(self) -> bool:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError
