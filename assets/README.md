# Project Jonathan Assets

Drop your visual and audio assets into the folders below. Project Jonathan discovers them automatically at startup (or when clicking **Reload Assets** in Settings) and falls back cleanly if any file is absent.

## Images (`assets/images/`)
- `mjolnir.png` — Primary transparent Mjölnir PNG (high resolution, transparent background).

## Lightning Effects (`assets/effects/` or `assets/effects/lightning/`)
- Drop one or more transparent lightning `.png` files directly into `assets/effects/` (or `assets/effects/lightning/`).
- Multiple PNGs sorted by filename (for example `lightning_01.png`, `lightning_02.png`, ...) animate sequentially as a small crackling lightning effect around Mjölnir during flight; a single PNG animates with flicker and angle jitter near the hammer.

## Sounds (`assets/sounds/`)
Supported formats: `.wav`, `.ogg`, `.mp3`, `.flac`, `.m4a`. When multiple files are placed in a folder, one is chosen at random for variety.
- `assets/sounds/copy/` — Short low growls / metallic charges played on copy.
- `assets/sounds/paste/` — Whooshes / thunder strikes played during paste flights.
