"""Privacy-first clipboard change detector using Qt's QClipboard."""

from __future__ import annotations

import logging
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QClipboard, QGuiApplication

logger = logging.getLogger(__name__)


class ClipboardAdapter(QObject):
    """Observes system clipboard change notifications without reading contents."""

    copy_detected = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._clipboard: QClipboard | None = None
        self._started = False

    def start(self) -> bool:
        if self._started:
            return True
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            logger.warning("QClipboard unavailable; copy detection disabled.")
            return False
        self._clipboard = clipboard
        self._clipboard.changed.connect(self._on_clipboard_changed)
        self._started = True
        logger.info("ClipboardAdapter listening to QClipboard.changed (Clipboard mode only).")
        return True

    def stop(self) -> None:
        if not self._started or self._clipboard is None:
            return
        try:
            self._clipboard.changed.disconnect(self._on_clipboard_changed)
        except RuntimeError:
            pass
        self._started = False

    def _on_clipboard_changed(self, mode: QClipboard.Mode) -> None:
        # Ignore X11 primary selection (highlight-to-select) and FindBuffer.
        if mode != QClipboard.Mode.Clipboard:
            return
        self.copy_detected.emit()
