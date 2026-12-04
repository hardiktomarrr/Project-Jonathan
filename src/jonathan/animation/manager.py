"""Animation coordinator: asset loading, monitor selection, and overlay lifecycle."""

from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from jonathan.settings import Settings

from .overlay import MjolnirOverlay
from .paths import Point2D
from .profiles import FlightProfile, generate_flight_profile

logger = logging.getLogger(__name__)


class ChargeCueOverlay(QWidget):
    """Brief, non-activating electric pulse near the cursor when Mjolnir charges."""

    def __init__(self, center: QPoint) -> None:
        super().__init__(None)
        size = 110
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.BypassWindowManagerHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setGeometry(center.x() - size // 2, center.y() - size // 2, size, size)

        self._progress = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(220)
        self._anim.valueChanged.connect(self._on_tick)
        self._anim.finished.connect(self.close)

    def start(self) -> None:
        self.show()
        self._anim.start()

    def _on_tick(self, value: float) -> None:
        self._progress = float(value)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        r = (self.width() * 0.45) * (0.35 + 0.65 * self._progress)
        alpha = int((1.0 - self._progress) * 160)
        grad = QRadialGradient(cx, cy, r)
        grad.setColorAt(0.0, QColor(200, 245, 255, alpha))
        grad.setColorAt(0.55, QColor(80, 190, 255, int(alpha * 0.55)))
        grad.setColorAt(1.0, QColor(30, 120, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(QPointF(cx, cy), r, r)
        painter.end()


class AnimationManager(QObject):
    """Loads visual assets and spawns bounded screen-crossing overlays."""

    MAX_ACTIVE_OVERLAYS = 4

    def __init__(
        self,
        assets_dir: Path,
        settings: Settings,
        rng: random.Random | None = None,
        caret_point_provider: Callable[[], Point2D | None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.assets_dir = assets_dir
        self.settings = settings
        self._rng = rng or random.Random()
        self._caret_point_provider = caret_point_provider
        self._hammer_pixmap: QPixmap | None = None
        self._lightning_pixmaps: list[QPixmap] = []
        self._active_overlays: list[MjolnirOverlay] = []
        self._active_cues: list[ChargeCueOverlay] = []
        self.reload_assets()

    def reload_assets(self) -> None:
        """Load hammer and lightning PNG assets if present."""
        images_dir = self.assets_dir / "images"
        self._hammer_pixmap = self._load_pixmap(images_dir / "mjolnir.png")

        effect_dirs = [
            self.assets_dir / "effects",
            self.assets_dir / "effects" / "lightning",
        ]
        png_paths: list[Path] = []
        for folder in effect_dirs:
            if folder.is_dir():
                png_paths.extend(
                    sorted(
                        p
                        for p in folder.iterdir()
                        if p.is_file() and p.suffix.lower() == ".png"
                    )
                )

        loaded_lightning: list[QPixmap] = []
        for path in png_paths:
            pm = self._load_pixmap(path)
            if pm is not None:
                loaded_lightning.append(pm)
        self._lightning_pixmaps = loaded_lightning

        logger.info(
            "Visual assets status: mjolnir.png=%s, lightning_pngs=%d",
            self._hammer_pixmap is not None,
            len(self._lightning_pixmaps),
        )

    def asset_status(self) -> dict[str, object]:
        return {
            "mjolnir_png": self._hammer_pixmap is not None,
            "lightning_pngs": len(self._lightning_pixmaps),
        }

    @staticmethod
    def _load_pixmap(path: Path, max_dim: int = 512) -> QPixmap | None:
        if not path.is_file():
            return None
        pm = QPixmap(str(path))
        if pm.isNull():
            logger.warning("Failed to load image asset: %s", path)
            return None
        if max(pm.width(), pm.height()) > max_dim:
            pm = pm.scaled(
                max_dim,
                max_dim,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return pm

    def active_screen_and_target(self) -> tuple[QRect | None, Point2D | None]:
        """Return active screen geometry and paste target in screen-local coordinates."""
        if self.settings.paste_target_mode == "cursor" and self._caret_point_provider is not None:
            try:
                caret_pt = self._caret_point_provider()
            except Exception:
                caret_pt = None
            if caret_pt is not None:
                q_caret = QPoint(round(caret_pt.x), round(caret_pt.y))
                screen = QGuiApplication.screenAt(q_caret) or QGuiApplication.primaryScreen()
                if screen is not None:
                    geom = screen.geometry()
                    local_x = max(0.0, min(float(geom.width()), caret_pt.x - geom.x()))
                    local_y = max(0.0, min(float(geom.height()), caret_pt.y - geom.y()))
                    return geom, Point2D(local_x, local_y)

        cursor_pos: QPoint | None = None
        screen = None
        try:
            cursor_pos = QCursor.pos()
            screen = QGuiApplication.screenAt(cursor_pos) or QGuiApplication.primaryScreen()
        except Exception:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None, None
        geom = screen.geometry()
        if cursor_pos is not None and geom.contains(cursor_pos):
            target = Point2D(
                float(cursor_pos.x() - geom.x()),
                float(cursor_pos.y() - geom.y()),
            )
        else:
            target = Point2D(geom.width() * 0.5, geom.height() * 0.5)
        return geom, target

    def active_screen_geometry(self) -> QRect | None:
        """Return geometry of the monitor containing the cursor, or primary screen."""
        geom, _ = self.active_screen_and_target()
        return geom

    def trigger_paste_animation(
        self,
        force: bool = False,
    ) -> FlightProfile | None:
        """Generate a randomized profile and launch a non-blocking overlay."""
        if not force and (self.settings.paused or not self.settings.enable_paste_animation):
            return None

        geom, target = self.active_screen_and_target()
        if geom is None or geom.width() <= 0 or geom.height() <= 0:
            logger.warning("No active screen geometry available for overlay.")
            return None

        profile = generate_flight_profile(
            self.settings,
            rng=self._rng,
        )

        # Enforce overlay cap so rapid repeated pastes cannot accumulate windows.
        while len(self._active_overlays) >= self.MAX_ACTIVE_OVERLAYS:
            oldest = self._active_overlays.pop(0)
            try:
                oldest.close()
            except Exception:
                pass

        try:
            overlay = MjolnirOverlay(
                screen_geometry=geom,
                profile=profile,
                hammer_pixmap=self._hammer_pixmap,
                lightning_pixmaps=self._lightning_pixmaps if self.settings.lightning_effects else [],
                target_point=target,
                seed=self._rng.randint(0, 1_000_000),
                cursor_lightning=(self.settings.paste_target_mode == "cursor"),
            )
            overlay.animation_finished.connect(self._on_overlay_finished)
            self._active_overlays.append(overlay)
            overlay.start()
        except Exception as exc:
            logger.error("Failed to display Mjolnir overlay: %s", exc)
            return None

        return profile

    def trigger_copy_cue(self) -> None:
        """Show a subtle cursor pulse when copy notification/cue is enabled."""
        if self.settings.paused or self.settings.reduced_motion or not self.settings.enable_copy_notification:
            return
        try:
            pos = QCursor.pos()
            cue = ChargeCueOverlay(pos)
            cue.destroyed.connect(lambda *_: self._active_cues.remove(cue) if cue in self._active_cues else None)
            self._active_cues.append(cue)
            cue.start()
        except Exception as exc:
            logger.debug("Ignoring copy cue error: %s", exc)

    def _on_overlay_finished(self, overlay: object) -> None:
        if overlay in self._active_overlays:
            self._active_overlays.remove(overlay)

    def stop_all(self) -> None:
        for overlay in list(self._active_overlays):
            try:
                overlay.close()
            except Exception:
                pass
        self._active_overlays.clear()
        for cue in list(self._active_cues):
            try:
                cue.close()
            except Exception:
                pass
        self._active_cues.clear()
