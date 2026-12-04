"""Windows paste event monitor placeholder for Phase 6."""

from __future__ import annotations

import logging
from PySide6.QtCore import QObject

from .base import PasteEventMonitor

logger = logging.getLogger(__name__)


class WindowsPasteEventMonitor(PasteEventMonitor):
    """Windows low-level hook backend (planned for Phase 6)."""

    BACKEND_NAME = "windows-hook-stub"

    def start(self) -> bool:
        msg = "Windows global keyboard hook backend is scheduled for Phase 6."
        logger.info(msg)
        self._set_status(self.BACKEND_NAME, False, msg)
        return False

    def stop(self) -> None:
        self._set_status(self.BACKEND_NAME, False, "Stopped")
