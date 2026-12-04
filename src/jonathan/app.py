"""Application entrypoint for Project Jonathan."""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from jonathan import __app_name__, __version__
from jonathan.controller import JonathanController
from jonathan.ui import JonathanTray, SettingsWindow


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="jonathan",
        description="Project Jonathan — Cinematic randomized Mjölnir clipboard utility.",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.add_argument(
        "--settings",
        action="store_true",
        help="Show the Settings window on startup.",
    )
    parser.add_argument(
        "--preview-copy",
        action="store_true",
        help="Play a copy sound shortly after startup.",
    )
    parser.add_argument(
        "--preview-paste",
        action="store_true",
        help="Launch a preview hammer flight shortly after startup.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    app = QApplication(sys.argv if argv is None else ["jonathan", *argv])
    app.setApplicationName(__app_name__)
    app.setOrganizationName("Project Jonathan")
    app.setQuitOnLastWindowClosed(False)

    controller = JonathanController()
    settings_window = SettingsWindow(controller)
    tray = JonathanTray(controller)

    tray.open_settings_requested.connect(lambda: (settings_window.show(), settings_window.raise_(), settings_window.activateWindow()))
    tray.quit_requested.connect(app.quit)

    controller.start()

    if QSystemTrayIcon.isSystemTrayAvailable():
        tray.show()
    else:
        logging.getLogger(__name__).warning(
            "System tray unavailable; opening Settings window directly."
        )
        settings_window.show()

    if args.settings:
        settings_window.show()
        settings_window.raise_()

    if args.preview_copy:
        QTimer.singleShot(250, lambda: controller.handle_copy(force=True))
    if args.preview_paste:
        QTimer.singleShot(
            300,
            lambda: controller.handle_paste(shortcut="cli-preview", force=True),
        )

    # Allow SIGINT/SIGTERM to wake the Qt event loop cleanly.
    def _request_quit(*_args) -> None:
        app.quit()

    signal.signal(signal.SIGINT, _request_quit)
    signal.signal(signal.SIGTERM, _request_quit)
    sig_timer = QTimer()
    sig_timer.start(250)
    sig_timer.timeout.connect(lambda: None)

    app.aboutToQuit.connect(controller.stop)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
