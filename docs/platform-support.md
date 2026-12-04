# Platform Support & Limitations

## Linux (X11 — Primary Target, e.g., Linux Mint Cinnamon)

- **System dependency**: PySide6 (>= 6.5) requires `libxcb-cursor0` on X11 (`sudo apt install -y libxcb-cursor0`).
- **Copy detection**: Uses Qt's `QClipboard.changed` filtered strictly to `QClipboard.Mode.Clipboard` (ignoring X11 primary text-selection highlights). Clipboard contents are never read, logged, or stored.
- **Paste detection**: Uses `python-xlib` with the X11 `RECORD` extension (`XRecord`) for purely passive observation of `Ctrl+V`, `Ctrl+Shift+V`, and `Shift+Insert`. Keystrokes are never grabbed, intercepted, or replayed, so paste executes immediately and natively.
- **Overlay**: Frameless, transparent, always-on-top, non-activating, click-through `QWidget` positioned on the display containing the cursor.
- **Known limitation**: Right-click context-menu or Edit-menu paste does not emit a global keyboard shortcut and therefore does not trigger the flight animation.

## Linux (Wayland)

- Wayland compositors restrict global keyboard observation across applications for security and privacy.
- `WaylandPasteEventMonitor` detects Wayland sessions and reports this restriction cleanly rather than faking support. Global paste shortcut detection requires X11 or a future compositor-specific shortcut integration.

## Windows (Planned Phase 6)

- `WindowsPasteEventMonitor` is stubbed in `src/jonathan/events/windows.py` and ready for a passive `WH_KEYBOARD_LL` implementation.
