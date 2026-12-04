"""Tests for paste shortcut matching and session platform detection."""

from __future__ import annotations

from jonathan.events.base import (
    KEYSYM_INSERT,
    KEYSYM_KP_INSERT,
    KEYSYM_V_LOWER,
    KEYSYM_V_UPPER,
    MASK_CONTROL,
    MASK_MOD1_ALT,
    MASK_MOD4_SUPER,
    MASK_SHIFT,
    is_paste_shortcut,
)
from jonathan.events.factory import detect_session_platform


def test_is_paste_shortcut_accepts_standard_triggers() -> None:
    assert is_paste_shortcut(KEYSYM_V_LOWER, MASK_CONTROL) == "ctrl+v"
    assert is_paste_shortcut(KEYSYM_V_UPPER, MASK_CONTROL | MASK_SHIFT) == "ctrl+shift+v"
    assert is_paste_shortcut(KEYSYM_V_LOWER, 0, pressed_ctrl=True) == "ctrl+v"
    assert is_paste_shortcut(KEYSYM_INSERT, MASK_SHIFT) == "shift+insert"
    assert is_paste_shortcut(KEYSYM_KP_INSERT, 0, pressed_shift=True) == "shift+insert"


def test_is_paste_shortcut_rejects_non_paste_combinations() -> None:
    # Plain 'v'
    assert is_paste_shortcut(KEYSYM_V_LOWER, 0) is None
    # Ctrl+C (0x0063)
    assert is_paste_shortcut(0x0063, MASK_CONTROL) is None
    # Alt+Ctrl+V or Super+V
    assert is_paste_shortcut(KEYSYM_V_LOWER, MASK_CONTROL | MASK_MOD1_ALT) is None
    assert is_paste_shortcut(KEYSYM_V_LOWER, MASK_MOD4_SUPER) is None
    # Ctrl+Insert is Copy, not Paste
    assert is_paste_shortcut(KEYSYM_INSERT, MASK_CONTROL) is None


def test_detect_session_platform_x11_vs_wayland(monkeypatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert detect_session_platform() == "linux-x11"

    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert detect_session_platform() == "linux-wayland"


def test_x11_monitor_syncs_context_before_enabling_and_emits_paste(monkeypatch) -> None:
    from types import SimpleNamespace
    from jonathan.events.linux_x11 import X11PasteEventMonitor, _import_xlib

    X, XK, xdisplay, record, rq = _import_xlib()

    call_order: list[str] = []
    captured: list[str] = []

    class FakeDisplay:
        def __init__(self, name=None):
            self.display = self

        def get_display_name(self):
            return ":0"

        def has_extension(self, ext):
            return ext == "RECORD"

        def record_get_version(self, maj, min_):
            call_order.append("get_version")

        def record_create_context(self, flags, clients, ranges):
            call_order.append("create_context")
            return 99

        def sync(self):
            call_order.append("sync")

        def keycode_to_keysym(self, keycode, index):
            if keycode == 37:
                return XK.XK_Control_L
            if keycode == 55:
                return XK.XK_v
            return 0

        def record_enable_context(self, ctx, callback):
            call_order.append("enable_context")
            callback(SimpleNamespace(category=record.StartOfData, client_swapped=False, data=b""))
            # Simulate Ctrl press + 'v' press + releases
            callback(SimpleNamespace(category=record.FromServer, client_swapped=False, data=b"ctrl_press"))
            callback(SimpleNamespace(category=record.FromServer, client_swapped=False, data=b"v_press"))
            callback(SimpleNamespace(category=record.FromServer, client_swapped=False, data=b"v_rel"))
            callback(SimpleNamespace(category=record.FromServer, client_swapped=False, data=b"ctrl_rel"))

        def record_free_context(self, ctx):
            pass

        def flush(self):
            pass

        def close(self):
            pass

    class FakeEventField:
        def __init__(self, *_a):
            pass

        def parse_binary_value(self, data, *_a):
            if data == b"ctrl_press":
                return SimpleNamespace(type=X.KeyPress, detail=37, state=0), b""
            if data == b"v_press":
                return SimpleNamespace(type=X.KeyPress, detail=55, state=MASK_CONTROL), b""
            if data == b"v_rel":
                return SimpleNamespace(type=X.KeyRelease, detail=55, state=MASK_CONTROL), b""
            return SimpleNamespace(type=X.KeyRelease, detail=37, state=0), b""

    monkeypatch.setattr(xdisplay, "Display", FakeDisplay)
    monkeypatch.setattr(rq, "EventField", FakeEventField)

    mon = X11PasteEventMonitor()
    mon.paste_detected.connect(captured.append)
    mon._run_loop()

    assert "sync" in call_order
    assert call_order.index("create_context") < call_order.index("sync") < call_order.index("enable_context")
    assert captured == ["ctrl+v"]


def test_extract_caret_location_handles_extents_eol_and_empty_box() -> None:
    from types import SimpleNamespace
    from jonathan.events.caret_tracker import CaretLocation, CaretTracker, extract_caret_location

    fake_atspi = SimpleNamespace(
        CoordType=SimpleNamespace(SCREEN=0),
        Role=SimpleNamespace(
            TEXT=1, ENTRY=2, PASSWORD_TEXT=3, TERMINAL=4, PARAGRAPH=5,
            DOCUMENT_TEXT=6, DOCUMENT_WEB=7, COMBO_BOX=8, SPIN_BUTTON=9, PUSH_BUTTON=10,
        ),
    )

    class FakeText:
        def __init__(self, offset: int, count: int, rects: dict[int, tuple[int, int, int, int]]):
            self._offset = offset
            self._count = count
            self._rects = rects

        def get_caret_offset(self) -> int:
            return self._offset

        def get_character_count(self) -> int:
            return self._count

        def get_character_extents(self, idx: int, _coord: int):
            x, y, w, h = self._rects.get(idx, (0, 0, 0, 0))
            return SimpleNamespace(x=x, y=y, width=w, height=h)

    class FakeComp:
        def __init__(self, rect):
            self._rect = rect

        def get_extents(self, _coord: int):
            return self._rect

    class FakeAcc:
        def __init__(self, text_iface=None, comp_rect=None, role=1, pid=1234, editable=False):
            self._text = text_iface
            self._comp = FakeComp(comp_rect) if comp_rect is not None else None
            self._role = role
            self._pid = pid
            self._editable = editable

        def get_process_id(self):
            return self._pid

        def get_text_iface(self):
            return self._text

        def get_editable_text_iface(self):
            return object() if self._editable else None

        def get_role(self):
            return self._role

        def get_component_iface(self):
            return self._comp

    # 1. Exact character extents at caret offset
    acc1 = FakeAcc(text_iface=FakeText(2, 5, {2: (300, 200, 9, 20)}))
    loc1 = extract_caret_location(acc1, fake_atspi, now=10.0)
    assert loc1 == CaretLocation(x=300.0, y=210.0, height=20.0, timestamp=10.0, pid=1234)

    # 2. End-of-line caret falls back to previous character right edge
    acc2 = FakeAcc(text_iface=FakeText(5, 5, {4: (340, 200, 10, 20)}))
    loc2 = extract_caret_location(acc2, fake_atspi, now=11.0)
    assert loc2 == CaretLocation(x=350.0, y=210.0, height=20.0, timestamp=11.0, pid=1234)

    # 3. Empty text entry falls back to component bounding box
    acc3 = FakeAcc(
        text_iface=FakeText(0, 0, {}),
        comp_rect=SimpleNamespace(x=100, y=400, width=220, height=32),
        role=fake_atspi.Role.ENTRY,
    )
    loc3 = extract_caret_location(acc3, fake_atspi, now=12.0)
    assert loc3 is not None and loc3.x == 118.0 and loc3.y == 416.0

    # 4. Non-text button widget is ignored
    acc4 = FakeAcc(
        text_iface=None,
        comp_rect=SimpleNamespace(x=10, y=10, width=80, height=30),
        role=fake_atspi.Role.PUSH_BUTTON,
    )
    assert extract_caret_location(acc4, fake_atspi, now=13.0) is None

    # 5. CaretTracker rejects stale / cross-PID cache and accepts matching PID
    now = [100.0]
    tracker = CaretTracker(clock=lambda: now[0])
    tracker._update_cache(CaretLocation(x=512.0, y=384.0, height=18.0, timestamp=100.0, pid=4242))

    tracker._get_active_window_pid = lambda: 9999  # type: ignore[method-assign]
    assert tracker.get_caret_point() is None

    tracker._get_active_window_pid = lambda: 4242  # type: ignore[method-assign]
    pt = tracker.get_caret_point()
    assert pt is not None and pt.x == 512.0 and pt.y == 384.0

    # Without active X11 PID, stale entries expire after STALE_SECONDS
    tracker._get_active_window_pid = lambda: None  # type: ignore[method-assign]
    now[0] += tracker.STALE_SECONDS + 1.0
    assert tracker.get_caret_point() is None


def test_windows_paste_shortcut_and_dpi_mapping(monkeypatch) -> None:
    from jonathan.events.caret_tracker import map_physical_point_to_logical
    from jonathan.events.factory import create_event_monitor
    from jonathan.events.windows import (
        VK_INSERT,
        VK_V,
        WindowsPasteEventMonitor,
        is_windows_paste_shortcut,
    )

    assert is_windows_paste_shortcut(VK_V, ctrl=True, shift=False) == "ctrl+v"
    assert is_windows_paste_shortcut(VK_V, ctrl=True, shift=True) == "ctrl+shift+v"
    assert is_windows_paste_shortcut(VK_INSERT, ctrl=False, shift=True) == "shift+insert"
    assert is_windows_paste_shortcut(VK_V, ctrl=False, shift=False) is None
    assert is_windows_paste_shortcut(VK_V, ctrl=True, shift=False, alt=True) is None
    assert is_windows_paste_shortcut(VK_V, ctrl=True, shift=False, win=True) is None
    assert is_windows_paste_shortcut(VK_INSERT, ctrl=True, shift=False) is None

    # 150% DPI scaling on a secondary monitor: 3840x2160 physical -> 2560x1440 logical
    mapped = map_physical_point_to_logical(
        phys_x=1920.0 + 1920.0,
        phys_y=1080.0,
        phys_bounds=(1920, 0, 1920 + 3840, 2160),
        logical_bounds=(1920, 0, 2560, 1440),
    )
    assert mapped.x == 1920.0 + 1280.0
    assert mapped.y == 720.0

    monkeypatch.setattr("sys.platform", "win32")
    assert detect_session_platform() == "windows"
    mon = create_event_monitor()
    assert isinstance(mon, WindowsPasteEventMonitor)
