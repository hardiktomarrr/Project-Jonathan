"""Background AT-SPI2 caret tracker for targeting the active text cursor on paste."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from jonathan.animation.paths import Point2D

from .base import ensure_system_dist_packages
from .linux_x11 import _import_xlib

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CaretLocation:
    """Cached screen-space coordinates of the active text cursor."""

    x: float
    y: float
    height: float
    timestamp: float
    pid: int | None = None


def _import_atspi() -> tuple[Any, Any]:
    """Import Atspi 2.0 and GLib, falling back to system dist-packages inside venvs."""
    for append_system in (False, True):
        if append_system:
            ensure_system_dist_packages()
        try:
            import gi

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi, GLib

            return Atspi, GLib
        except (ImportError, ValueError):
            if append_system:
                raise
    raise ImportError("Atspi 2.0 bindings unavailable")


def _is_valid_rect(rect: Any) -> bool:
    if rect is None:
        return False
    w = getattr(rect, "width", 0)
    h = getattr(rect, "height", 0)
    x = getattr(rect, "x", 0)
    y = getattr(rect, "y", 0)
    if w <= 0 and h <= 0:
        return False
    if x < -10000 or y < -10000:
        return False
    return True


def _is_text_accessible(acc: Any, atspi_mod: Any, has_text_iface: bool) -> bool:
    if has_text_iface:
        return True
    try:
        if acc.get_editable_text_iface() is not None:
            return True
    except Exception:
        pass
    try:
        role = acc.get_role()
        text_roles = {
            atspi_mod.Role.TEXT,
            atspi_mod.Role.ENTRY,
            atspi_mod.Role.PASSWORD_TEXT,
            atspi_mod.Role.TERMINAL,
            atspi_mod.Role.PARAGRAPH,
            atspi_mod.Role.DOCUMENT_TEXT,
            atspi_mod.Role.DOCUMENT_WEB,
            atspi_mod.Role.COMBO_BOX,
            atspi_mod.Role.SPIN_BUTTON,
        }
        return role in text_roles
    except Exception:
        return False


def extract_caret_location(acc: Any, atspi_mod: Any, now: float) -> CaretLocation | None:
    """Extract screen-space caret coordinates from an AT-SPI accessible object."""
    if acc is None:
        return None

    pid: int | None = None
    try:
        raw_pid = acc.get_process_id()
        if isinstance(raw_pid, int) and raw_pid > 0:
            pid = raw_pid
    except Exception:
        pid = None

    coord_screen = atspi_mod.CoordType.SCREEN
    text_iface = None
    try:
        text_iface = acc.get_text_iface()
    except Exception:
        text_iface = None

    def _loc_from_rect(rect: Any, add_width: bool = False) -> CaretLocation | None:
        if not _is_valid_rect(rect):
            return None
        h = float(max(14, rect.height))
        dx = float(max(0, rect.width)) if add_width else 0.0
        return CaretLocation(
            x=float(rect.x) + dx,
            y=float(rect.y + max(0, rect.height) * 0.5),
            height=h,
            timestamp=now,
            pid=pid,
        )

    if text_iface is not None:
        try:
            offset = int(text_iface.get_caret_offset())
            char_count = int(text_iface.get_character_count())
        except Exception:
            offset, char_count = -1, 0

        if offset >= 0:
            try:
                loc = _loc_from_rect(text_iface.get_character_extents(offset, coord_screen))
            except Exception:
                loc = None
            if loc is not None:
                return loc

            if offset > 0 and char_count > 0:
                prev_idx = min(offset - 1, char_count - 1)
                try:
                    loc = _loc_from_rect(
                        text_iface.get_character_extents(prev_idx, coord_screen),
                        add_width=True,
                    )
                except Exception:
                    loc = None
                if loc is not None:
                    return loc

        if char_count > 0:
            try:
                loc = _loc_from_rect(text_iface.get_character_extents(0, coord_screen))
            except Exception:
                loc = None
            if loc is not None:
                return loc

    if not _is_text_accessible(acc, atspi_mod, text_iface is not None):
        return None

    try:
        comp = acc.get_component_iface()
        box = comp.get_extents(coord_screen) if comp is not None else None
    except Exception:
        box = None

    if _is_valid_rect(box) and box.width > 0 and box.height > 0:
        if box.height <= 72:
            cx = box.x + min(18.0, box.width * 0.15)
            cy = box.y + box.height * 0.5
        else:
            cx = box.x + min(24.0, box.width * 0.10)
            cy = box.y + min(24.0, box.height * 0.15)
        return CaretLocation(x=float(cx), y=float(cy), height=18.0, timestamp=now, pid=pid)

    return None


def _find_focused_caret(
    root: Any,
    atspi_mod: Any,
    now: float,
    max_nodes: int = 120,
    max_depth: int = 10,
) -> CaretLocation | None:
    """Bounded BFS over visible descendants to locate the focused text widget."""
    queue: deque[tuple[Any, int]] = deque([(root, 0)])
    visited = 0
    while queue and visited < max_nodes:
        node, depth = queue.popleft()
        visited += 1
        try:
            states = node.get_state_set()
            if states is not None and states.contains(atspi_mod.StateType.FOCUSED):
                loc = extract_caret_location(node, atspi_mod, now)
                if loc is not None:
                    return loc
        except Exception:
            pass

        if depth >= max_depth:
            continue
        try:
            count = min(int(node.get_child_count()), 40)
        except Exception:
            continue
        for idx in range(count):
            try:
                child = node.get_child_at_index(idx)
                if child is None:
                    continue
                c_states = child.get_state_set()
                if c_states is not None and not c_states.contains(atspi_mod.StateType.SHOWING):
                    continue
                queue.append((child, depth + 1))
            except Exception:
                continue
    return None


def map_physical_point_to_logical(
    phys_x: float,
    phys_y: float,
    phys_bounds: tuple[int, int, int, int],
    logical_bounds: tuple[int, int, int, int],
) -> Point2D:
    """Map physical Win32 screen coordinates on a monitor into Qt logical coordinates."""
    pl, pt, pr, pb = phys_bounds
    lx, ly, lw, lh = logical_bounds
    pw = max(1, pr - pl)
    ph = max(1, pb - pt)
    return Point2D(
        x=lx + ((phys_x - pl) / pw) * lw,
        y=ly + ((phys_y - pt) / ph) * lh,
    )


def _get_windows_caret_point() -> Point2D | None:
    """Query the foreground Win32 thread's caret position in Qt screen coordinates."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        from PySide6.QtGui import QGuiApplication

        class GUITHREADINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND),
                ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND),
                ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT),
            ]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        hwnd_fg = user32.GetForegroundWindow()
        if not hwnd_fg:
            return None
        tid = user32.GetWindowThreadProcessId(hwnd_fg, None)
        if not tid:
            return None

        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        if not user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return None
        if not info.hwndCaret:
            return None

        rc = info.rcCaret
        if rc.left == 0 and rc.top == 0 and rc.right == 0 and rc.bottom == 0:
            return None

        pt = wintypes.POINT(rc.left, (rc.top + rc.bottom) // 2)
        if not user32.ClientToScreen(info.hwndCaret, ctypes.byref(pt)):
            return None

        MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
        if hmon:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                mon = mi.rcMonitor
                phys_w = mon.right - mon.left
                phys_h = mon.bottom - mon.top
                screens = QGuiApplication.screens()
                matched = None
                for scr in screens:
                    g = scr.geometry()
                    dpr = scr.devicePixelRatio()
                    if (
                        abs(g.width() * dpr - phys_w) <= 6
                        and abs(g.height() * dpr - phys_h) <= 6
                    ):
                        matched = scr
                        break
                if matched is None:
                    matched = QGuiApplication.primaryScreen()
                if matched is not None:
                    g = matched.geometry()
                    return map_physical_point_to_logical(
                        float(pt.x),
                        float(pt.y),
                        (mon.left, mon.top, mon.right, mon.bottom),
                        (g.x(), g.y(), g.width(), g.height()),
                    )

        return Point2D(float(pt.x), float(pt.y))
    except Exception:
        return None


class CaretTracker:
    """Passively tracks the focused text cursor (AT-SPI2 on Linux, Win32 on Windows)."""

    STALE_SECONDS = 15.0

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._last_caret: CaretLocation | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._loop: Any = None
        self._glib: Any = None
        self._x11_lock = threading.Lock()
        self._x11_disp: Any = None

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self.start()
        else:
            self.stop()

    def start(self) -> bool:
        if sys.platform == "win32":
            return True
        if self._thread is not None and self._thread.is_alive():
            return True
        try:
            _import_atspi()
        except ImportError as exc:
            logger.info("AT-SPI2 caret tracking unavailable (%s); falling back to mouse pointer.", exc)
            return False

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="jonathan-atspi-caret",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        loop = self._loop
        glib = self._glib
        if loop is not None and glib is not None:
            try:
                glib.idle_add(loop.quit)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._loop = None
        self._glib = None
        with self._lock:
            self._last_caret = None
        with self._x11_lock:
            if self._x11_disp is not None:
                try:
                    self._x11_disp.close()
                except Exception:
                    pass
                self._x11_disp = None

    def _get_active_window_pid(self) -> int | None:
        """Query _NET_WM_PID of the active X11 window to reject stale cross-app carets."""
        with self._x11_lock:
            try:
                _, _, xdisplay, _, _ = _import_xlib()
                if self._x11_disp is None:
                    self._x11_disp = xdisplay.Display()
                disp = self._x11_disp
                root = disp.screen().root
                active_atom = disp.intern_atom("_NET_ACTIVE_WINDOW")
                pid_atom = disp.intern_atom("_NET_WM_PID")
                prop = root.get_full_property(active_atom, 0)
                if not prop or not prop.value:
                    return None
                win_id = int(prop.value[0])
                if win_id <= 0:
                    return None
                win = disp.create_resource_object("window", win_id)
                pid_prop = win.get_full_property(pid_atom, 0)
                if pid_prop and pid_prop.value:
                    return int(pid_prop.value[0])
            except Exception:
                if self._x11_disp is not None:
                    try:
                        self._x11_disp.close()
                    except Exception:
                        pass
                    self._x11_disp = None
                return None
        return None

    def get_caret_point(self) -> Point2D | None:
        """Return the latest valid text cursor point in global screen coordinates."""
        if sys.platform == "win32":
            return _get_windows_caret_point()

        with self._lock:
            cached = self._last_caret
        if cached is None:
            return None

        active_pid = self._get_active_window_pid()
        if active_pid is not None and cached.pid is not None:
            if active_pid != cached.pid:
                return None
        elif (self._clock() - cached.timestamp) > self.STALE_SECONDS:
            return None

        return Point2D(cached.x, cached.y)

    def _update_cache(self, loc: CaretLocation | None) -> None:
        if loc is None:
            return
        with self._lock:
            self._last_caret = loc

    def _run_loop(self) -> None:
        try:
            Atspi, GLib = _import_atspi()
            init_rc = Atspi.init()
            if init_rc not in (0, 1):
                logger.info("AT-SPI2 bus inactive (rc=%s); caret mode will fall back to mouse.", init_rc)
                return
            try:
                Atspi.set_timeout(150, 150)
            except Exception:
                pass
        except Exception as exc:
            logger.debug("AT-SPI2 initialization failed: %s", exc)
            return

        loop = GLib.MainLoop()
        self._glib = GLib
        self._loop = loop
        listeners: list[Any] = []

        def on_event(event: Any, *_args: Any) -> None:
            if self._stop_event.is_set() or event is None:
                return
            ev_type = str(getattr(event, "type", ""))
            source = getattr(event, "source", None)
            if source is None:
                return

            now = self._clock()
            if ev_type.startswith("object:state-changed:focused") and getattr(event, "detail1", 0) != 1:
                return
            if ev_type.startswith("window:activate"):
                loc = _find_focused_caret(source, Atspi, now)
                if loc is not None:
                    self._update_cache(loc)
                else:
                    try:
                        win_pid = source.get_process_id()
                    except Exception:
                        win_pid = None
                    with self._lock:
                        if self._last_caret is not None and win_pid and self._last_caret.pid != win_pid:
                            self._last_caret = None
                return

            loc = extract_caret_location(source, Atspi, now)
            self._update_cache(loc)

        events = (
            "object:text-caret-moved",
            "object:state-changed:focused",
            "focus:",
            "window:activate",
        )
        try:
            for ev_name in events:
                listener = Atspi.EventListener.new(on_event)
                listener.register(ev_name)
                listeners.append(listener)
            logger.info("AT-SPI2 caret tracker active.")
            if not self._stop_event.is_set():
                loop.run()
        except Exception as exc:
            logger.debug("AT-SPI2 caret loop exited: %s", exc)
        finally:
            for listener, ev_name in zip(listeners, events):
                try:
                    listener.deregister(ev_name)
                except Exception:
                    pass
