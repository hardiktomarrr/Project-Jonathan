"""Wayland paste event monitor stub with honest capability reporting."""

from __future__ import annotations

import logging
from PySide6.QtCore import QObject

from .base import PasteEventMonitor

logger = logging.getLogger(__name__)


class WaylandPasteEventMonitor(PasteEventMonitor):
    """Reports Wayland global-input restrictions honestly without failing."""

    BACKEND_NAME = "wayland-restricted"

    def start(self) -> bool:
        msg = (
            "Wayland restricts global keyboard observation across applications. "
            "Copy sound works when clipboard events reach the app, but global "
            "paste shortcut detection requires X11 or a compositor shortcut trigger."
        )
        logger.warning(msg)
        self._set_status(self.BACKEND_NAME, False, msg)
        return False

    def stop(self) -> None:
        self._set_status(self.BACKEND_NAME, False, "Stopped")
