"""Passive X11 global paste shortcut monitor using XRecord."""

from __future__ import annotations

import logging
import threading
from typing import Any

from PySide6.QtCore import QObject

from .base import PasteEventMonitor, ensure_system_dist_packages, is_paste_shortcut

logger = logging.getLogger(__name__)


def _import_xlib() -> tuple[Any, Any, Any, Any, Any]:
    """Import python-xlib modules, falling back to system dist-packages inside isolated venvs."""
    for append_system in (False, True):
        if append_system:
            ensure_system_dist_packages()
        try:
            from Xlib import X, XK, display as xdisplay
            from Xlib.ext import record
            from Xlib.protocol import rq

            return X, XK, xdisplay, record, rq
        except ImportError:
            if append_system:
                raise
    raise ImportError("No module named 'Xlib'")


class X11PasteEventMonitor(PasteEventMonitor):
    """Passively observes KeyPress/KeyRelease events via X11 XRecord.

    Does not grab keys or intercept/replay input, ensuring copy/paste always
    proceeds immediately and natively.
    """

    BACKEND_NAME = "x11-xrecord"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._context: Any = None
        self._display_name: str | None = None
        self._pressed_ctrl_keycodes: set[int] = set()
        self._pressed_shift_keycodes: set[int] = set()

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True

        try:
            _, _, xdisplay, _, _ = _import_xlib()
        except ImportError as exc:
            msg = f"python-xlib unavailable ({exc}); global paste detection disabled."
            logger.warning(msg)
            self._set_status(self.BACKEND_NAME, False, msg)
            return False

        try:
            probe = xdisplay.Display()
            self._display_name = probe.get_display_name()
            has_record = bool(probe.has_extension("RECORD"))
            probe.close()
        except Exception as exc:
            msg = f"Cannot connect to X11 display: {exc}"
            logger.warning(msg)
            self._set_status(self.BACKEND_NAME, False, msg)
            return False

        if not has_record:
            msg = "X11 RECORD extension is not enabled on this X server."
            logger.warning(msg)
            self._set_status(self.BACKEND_NAME, False, msg)
            return False

        self._stop_event.clear()
        self._pressed_ctrl_keycodes.clear()
        self._pressed_shift_keycodes.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="jonathan-x11-xrecord",
            daemon=True,
        )
        self._thread.start()
        self._set_status(
            self.BACKEND_NAME,
            True,
            "Observing Ctrl+V, Ctrl+Shift+V, and Shift+Insert passively via X11 XRecord.",
        )
        return True

    def stop(self) -> None:
        self._stop_event.set()
        ctx = self._context
        if ctx is not None:
            try:
                _, _, xdisplay, _, _ = _import_xlib()

                closer = xdisplay.Display(self._display_name)
                closer.record_disable_context(ctx)
                closer.flush()
                closer.close()
            except Exception as exc:
                logger.debug("Ignoring XRecord disable error on shutdown: %s", exc)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._context = None
        self._set_status(self.BACKEND_NAME, False, "Stopped")

    def _run_loop(self) -> None:
        X, XK, xdisplay, record, rq = _import_xlib()

        ctrl_disp = None
        data_disp = None
        ctx = None

        ctrl_keysyms = {XK.XK_Control_L, XK.XK_Control_R}
        shift_keysyms = {XK.XK_Shift_L, XK.XK_Shift_R}

        try:
            ctrl_disp = xdisplay.Display(self._display_name)
            data_disp = xdisplay.Display(self._display_name)

            # Query RECORD version on both displays so extension metadata is initialized.
            ctrl_disp.record_get_version(0, 0)
            data_disp.record_get_version(0, 0)

            ctx = ctrl_disp.record_create_context(
                0,
                [record.AllClients],
                [
                    {
                        "core_requests": (0, 0),
                        "core_replies": (0, 0),
                        "ext_requests": (0, 0, 0, 0),
                        "ext_replies": (0, 0, 0, 0),
                        "delivered_events": (0, 0),
                        "device_events": (X.KeyPress, X.KeyRelease),
                        "errors": (0, 0),
                        "client_started": False,
                        "client_died": False,
                    }
                ],
            )
            # CreateContext is an asynchronous request; sync so the X server creates
            # the context before data_disp enables it on a separate connection.
            ctrl_disp.sync()
            self._context = ctx

            def callback(reply: Any) -> None:
                if self._stop_event.is_set():
                    return
                if reply.category == record.StartOfData:
                    logger.info("X11 XRecord stream active.")
                    return
                if reply.category != record.FromServer:
                    return
                if reply.client_swapped:
                    return
                if not reply.data:
                    return

                data = reply.data
                while len(data):
                    event, data = rq.EventField(None).parse_binary_value(
                        data, ctrl_disp.display, None, None
                    )
                    ev_type = event.type & 0x7F
                    if ev_type not in (X.KeyPress, X.KeyRelease):
                        continue

                    keycode = event.detail
                    keysym = ctrl_disp.keycode_to_keysym(keycode, 0)
                    if keysym == 0:
                        keysym = ctrl_disp.keycode_to_keysym(keycode, 1)

                    if ev_type == X.KeyPress:
                        if keysym in ctrl_keysyms:
                            self._pressed_ctrl_keycodes.add(keycode)
                            continue
                        if keysym in shift_keysyms:
                            self._pressed_shift_keycodes.add(keycode)
                            continue

                        shortcut = is_paste_shortcut(
                            keysym=keysym,
                            state_mask=getattr(event, "state", 0),
                            pressed_ctrl=bool(self._pressed_ctrl_keycodes),
                            pressed_shift=bool(self._pressed_shift_keycodes),
                        )
                        if shortcut is not None:
                            logger.debug("Detected paste shortcut via XRecord: %s", shortcut)
                            self.paste_detected.emit(shortcut)

                    elif ev_type == X.KeyRelease:
                        self._pressed_ctrl_keycodes.discard(keycode)
                        self._pressed_shift_keycodes.discard(keycode)

            data_disp.record_enable_context(ctx, callback)
        except Exception as exc:
            if not self._stop_event.is_set():
                msg = f"X11 XRecord monitor stopped with error: {exc}"
                logger.error(msg)
                self._set_status(self.BACKEND_NAME, False, msg)
        finally:
            if ctx is not None and ctrl_disp is not None:
                try:
                    ctrl_disp.record_free_context(ctx)
                    ctrl_disp.flush()
                except Exception:
                    pass
            for disp in (data_disp, ctrl_disp):
                if disp is not None:
                    try:
                        disp.close()
                    except Exception:
                        pass
