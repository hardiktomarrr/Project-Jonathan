"""Passive Windows global paste shortcut monitor using WH_KEYBOARD_LL."""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

from PySide6.QtCore import QObject

from .base import PasteEventMonitor

logger = logging.getLogger(__name__)

# Windows virtual-key codes (kept as module constants for cross-platform unit tests)
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_INSERT = 0x2D
VK_V = 0x56
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5

_CTRL_VKS = {VK_CONTROL, VK_LCONTROL, VK_RCONTROL}
_SHIFT_VKS = {VK_SHIFT, VK_LSHIFT, VK_RSHIFT}
_ALT_VKS = {VK_MENU, VK_LMENU, VK_RMENU}
_WIN_VKS = {VK_LWIN, VK_RWIN}


def is_windows_paste_shortcut(
    vk_code: int,
    ctrl: bool,
    shift: bool,
    alt: bool = False,
    win: bool = False,
) -> str | None:
    """Return canonical paste shortcut name for a Windows virtual-key event."""
    if alt or win:
        return None
    if vk_code == VK_V and ctrl:
        return "ctrl+shift+v" if shift else "ctrl+v"
    if vk_code == VK_INSERT and shift and not ctrl:
        return "shift+insert"
    return None


class WindowsPasteEventMonitor(PasteEventMonitor):
    """Passively observes global paste shortcuts via a Win32 WH_KEYBOARD_LL hook."""

    BACKEND_NAME = "windows-ll-hook"

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._started_ok = False
        self._thread_id: int | None = None
        self._hook_proc: Any = None

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        if sys.platform != "win32":
            msg = "Windows keyboard hook is only available on Windows."
            self._set_status(self.BACKEND_NAME, False, msg)
            return False

        self._stop_event.clear()
        self._ready_event.clear()
        self._started_ok = False
        self._thread_id = None

        self._thread = threading.Thread(
            target=self._run_loop,
            name="jonathan-win32-kb-hook",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=2.0)

        if not self._started_ok:
            return False

        self._set_status(
            self.BACKEND_NAME,
            True,
            "Observing Ctrl+V, Ctrl+Shift+V, and Shift+Insert passively via Win32 WH_KEYBOARD_LL.",
        )
        return True

    def stop(self) -> None:
        self._stop_event.set()
        tid = self._thread_id
        if sys.platform == "win32" and tid is not None:
            try:
                import ctypes

                WM_QUIT = 0x0012
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception as exc:
                logger.debug("Ignoring PostThreadMessageW error on shutdown: %s", exc)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._thread_id = None
        self._hook_proc = None
        self._set_status(self.BACKEND_NAME, False, "Stopped")

    def _run_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        WH_KEYBOARD_LL = 13
        HC_ACTION = 0
        WM_KEYDOWN = 0x0100
        WM_KEYUP = 0x0101
        WM_SYSKEYDOWN = 0x0104
        WM_SYSKEYUP = 0x0105
        PM_NOREMOVE = 0x0000

        LRESULT = ctypes.c_ssize_t
        WPARAM = ctypes.c_size_t
        LPARAM = ctypes.c_ssize_t

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            HOOKPROC,
            wintypes.HINSTANCE,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = wintypes.HANDLE
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.CallNextHookEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            WPARAM,
            LPARAM,
        ]
        user32.CallNextHookEx.restype = LRESULT
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.PeekMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = LRESULT
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        self._thread_id = int(kernel32.GetCurrentThreadId())

        # Ensure thread message queue exists before PostThreadMessageW can be sent.
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)

        pressed_ctrl: set[int] = set()
        pressed_shift: set[int] = set()
        hook_handle: Any = None

        def is_down(vks: set[int], tracked: set[int]) -> bool:
            if tracked:
                return True
            return any(bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in vks)

        def callback(n_code: int, w_param: int, l_param: int) -> int:
            if n_code == HC_ACTION and not self._stop_event.is_set():
                try:
                    kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    vk = int(kb.vkCode)
                    if w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        if vk in _CTRL_VKS:
                            pressed_ctrl.add(vk)
                        elif vk in _SHIFT_VKS:
                            pressed_shift.add(vk)
                        else:
                            shortcut = is_windows_paste_shortcut(
                                vk_code=vk,
                                ctrl=is_down(_CTRL_VKS, pressed_ctrl),
                                shift=is_down(_SHIFT_VKS, pressed_shift),
                                alt=any(bool(user32.GetAsyncKeyState(k) & 0x8000) for k in _ALT_VKS),
                                win=any(bool(user32.GetAsyncKeyState(k) & 0x8000) for k in _WIN_VKS),
                            )
                            if shortcut is not None:
                                logger.debug("Detected paste shortcut via Win32 hook: %s", shortcut)
                                self.paste_detected.emit(shortcut)
                    elif w_param in (WM_KEYUP, WM_SYSKEYUP):
                        pressed_ctrl.discard(vk)
                        pressed_shift.discard(vk)
                except Exception as exc:
                    logger.debug("Ignoring Win32 hook callback error: %s", exc)
            return int(user32.CallNextHookEx(hook_handle, n_code, w_param, l_param))

        self._hook_proc = HOOKPROC(callback)
        hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, None, 0)
        if not hook_handle:
            err = ctypes.get_last_error()
            msg_txt = f"Failed to install Win32 keyboard hook (error={err})."
            logger.warning(msg_txt)
            self._set_status(self.BACKEND_NAME, False, msg_txt)
            self._started_ok = False
            self._ready_event.set()
            return

        self._started_ok = True
        self._ready_event.set()

        try:
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnhookWindowsHookEx(hook_handle)
            except Exception:
                pass
