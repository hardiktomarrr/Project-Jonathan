# Project Jonathan

Desktop utility that plays a sound when you copy and flies Mjölnir across the screen when you paste (`Ctrl+V`, `Ctrl+Shift+V`, or `Shift+Insert`). It listens to clipboard change signals and passive key events without reading or storing your clipboard contents.

## Platform Support

- **Linux (X11):** Tested on Linux X11 (e.g., Linux Mint / Ubuntu). Global paste detection uses X11 `XRecord`, so Wayland sessions can trigger copy sounds and manual previews but cannot detect global paste shortcuts across windows.
- **Windows (10/11):** Implemented using the Win32 `WH_KEYBOARD_LL` keyboard hook for paste detection, `GetGUIThreadInfo` for text-cursor mode (with mouse-pointer fallback for apps that don't expose a Win32 caret), and `HKCU\...\Run` for launch-on-login. (Not yet tested on a live Windows machine from this Linux dev environment.)

## Preloaded Assets (and Customizing Them)

Preloaded hammer, lightning, and sound assets are already included in `assets/` and are used out of the box:

- `assets/images/mjolnir.png` — hammer image
- `assets/effects/lightning/lightning_01.png` .. `lightning_03.png` — lightning frames shown near the hammer
- `assets/sounds/copy/copy.mp3` — sound played on copy
- `assets/sounds/paste/paste.wav` — sound played on paste

If you want to change them, replace or add your own files in those folders (supported audio: `.wav`, `.ogg`, `.mp3`, `.flac`, `.m4a`). If you put multiple sound files in `copy/` or `paste/`, one is picked at random each time. After updating files, click **Reload Assets** in the Settings window (or tray menu) or restart the app.

## How to Run on Linux

1. Install the X11 Qt dependency (and `python3-xlib` / AT-SPI bindings if not already installed):

```bash
sudo apt update && sudo apt install -y libxcb-cursor0 python3-xlib python3-gi gir1.2-atspi-2.0
```

2. Create a virtual environment and install dependencies (if you haven't already):

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .
```

3. Start the app:

```bash
.venv/bin/jonathan
```

Or run it as a module and open Settings right away:

```bash
.venv/bin/python -m jonathan.app --settings
```

## How to Run on Windows (PowerShell)

1. Create a virtual environment and install dependencies (Python 3.11+):

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pip install -e .
```

2. Start the app (use `pythonw` if you don't want a console window):

```powershell
.venv\Scripts\pythonw -m jonathan.app
```

Or run with Settings open:

```powershell
.venv\Scripts\python -m jonathan.app --settings
```

Useful flags (Linux & Windows):

- `--settings` — open the Settings window on startup
- `--preview-copy` — trigger a test copy sound on startup
- `--preview-paste` — trigger a test hammer flight on startup
- `-v` / `--verbose` — print debug logs

## Settings Overview

From the tray icon (or `--settings`), you can toggle sounds, volume, flight duration, hammer scale, rotation, curved trajectories, reduced motion, autostart on login, and switch between two paste target modes:

1. **Mouse pointer** — Mjölnir flies to the current mouse pointer location.
2. **Text cursor** — Mjölnir flies to the active text cursor/caret (via AT-SPI2 on Linux or Win32 `GetGUIThreadInfo` on Windows, falling back to the mouse pointer if an app doesn't expose cursor coordinates) with a small lightning effect at the cursor.

## Running Tests

```bash
.venv/bin/pytest
```
