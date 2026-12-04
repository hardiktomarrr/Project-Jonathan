"""Transparent, click-through PySide6 overlay for Mjolnir strike animations."""

from __future__ import annotations

import logging
import math
import random
import sys
from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from .paths import FlightPath, Point2D, ScreenBounds, apply_easing, compute_flight_path, evaluate_bezier, evaluate_tangent
from .profiles import ExitEffect, FlightProfile, LightningStyle

logger = logging.getLogger(__name__)


@dataclass
class SparkParticle:
    angle_rad: float
    speed: float
    length: float


def draw_fallback_mjolnir(painter: QPainter, size: float) -> None:
    """Draw a stylized metallic Mjolnir vector silhouette when no PNG asset is present."""
    painter.save()
    half = size / 2.0

    # Handle (wooden/leather shaft extending downward)
    handle_w = size * 0.14
    handle_h = size * 0.56
    handle_rect = QRectF(-handle_w / 2.0, size * 0.02, handle_w, handle_h)
    handle_grad = QLinearGradient(handle_rect.left(), 0, handle_rect.right(), 0)
    handle_grad.setColorAt(0.0, QColor("#3a281d"))
    handle_grad.setColorAt(0.5, QColor("#6b4a35"))
    handle_grad.setColorAt(1.0, QColor("#2a1c14"))
    painter.setPen(QPen(QColor("#1a110c"), 1.5))
    painter.setBrush(handle_grad)
    painter.drawRoundedRect(handle_rect, 4.0, 4.0)

    # Pommel cap
    pommel_rect = QRectF(-handle_w * 0.85, handle_rect.bottom() - 4, handle_w * 1.7, size * 0.09)
    painter.setBrush(QColor("#8c96a3"))
    painter.drawRoundedRect(pommel_rect, 4.0, 4.0)

    # Hammer head (beveled Uru steel block)
    head_w = size * 0.72
    head_h = size * 0.42
    head_rect = QRectF(-head_w / 2.0, -half * 0.72, head_w, head_h)
    steel = QLinearGradient(head_rect.topLeft(), head_rect.bottomRight())
    steel.setColorAt(0.0, QColor("#d9e1eb"))
    steel.setColorAt(0.5, QColor("#8e9aa8"))
    steel.setColorAt(1.0, QColor("#454e59"))

    painter.setPen(QPen(QColor("#232931"), 2.0))
    painter.setBrush(steel)
    painter.drawRoundedRect(head_rect, 8.0, 8.0)

    # Restrained electric runes
    painter.setPen(QPen(QColor("#5bc8ff"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    cx = head_rect.center().x()
    cy = head_rect.center().y()
    painter.drawLine(QPointF(cx - head_w * 0.14, cy - head_h * 0.22), QPointF(cx - head_w * 0.14, cy + head_h * 0.22))
    painter.drawLine(QPointF(cx - head_w * 0.14, cy), QPointF(cx + head_w * 0.14, cy - head_h * 0.2))
    painter.drawLine(QPointF(cx - head_w * 0.14, cy), QPointF(cx + head_w * 0.14, cy + head_h * 0.2))
    painter.drawLine(QPointF(cx + head_w * 0.14, cy - head_h * 0.22), QPointF(cx + head_w * 0.14, cy + head_h * 0.22))

    painter.restore()


def configure_overlay_widget(widget: QWidget) -> None:
    """Apply click-through, always-on-top, non-activating overlay flags and attributes."""
    flags = (
        Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.Tool
        | Qt.WindowType.WindowTransparentForInput
        | Qt.WindowType.WindowDoesNotAcceptFocus
    )
    if sys.platform.startswith("linux"):
        flags |= Qt.WindowType.BypassWindowManagerHint
    widget.setWindowFlags(flags)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)


class MjolnirOverlay(QWidget):
    """Frameless, transparent, click-through overlay animating a cursor-targeted strike."""

    animation_finished = Signal(object)

    BASE_HAMMER_PX = 160.0

    def __init__(
        self,
        screen_geometry: QRect,
        profile: FlightProfile,
        hammer_pixmap: QPixmap | None = None,
        lightning_pixmaps: list[QPixmap] | None = None,
        target_point: Point2D | None = None,
        seed: int | None = None,
        cursor_lightning: bool = False,
    ) -> None:
        super().__init__(None)
        self._profile = profile
        self._hammer_pixmap = hammer_pixmap
        self._lightning_pixmaps = lightning_pixmaps or []
        self._rng = random.Random(seed)
        self._cursor_lightning = cursor_lightning
        self._progress = 0.0

        configure_overlay_widget(self)
        self.setGeometry(screen_geometry)

        local_bounds = ScreenBounds(0, 0, screen_geometry.width(), screen_geometry.height())
        hammer_radius = (self.BASE_HAMMER_PX * profile.base_scale) * 0.55
        self._path: FlightPath = compute_flight_path(
            profile,
            local_bounds,
            target=target_point,
            hammer_radius_px=hammer_radius,
        )

        # Precompute jitter seeds for lightning & arrival sparks
        self._lightning_jitter = [self._rng.uniform(-1.0, 1.0) for _ in range(36)]
        self._lightning_angles = [self._rng.uniform(-22.0, 22.0) for _ in range(16)]
        self._sparks = [
            SparkParticle(
                angle_rad=self._rng.uniform(0.0, math.tau),
                speed=self._rng.uniform(45.0, 130.0),
                length=self._rng.uniform(14.0, 32.0),
            )
            for _ in range(10)
        ]

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(profile.duration_ms)
        self._anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.Linear))
        self._anim.valueChanged.connect(self._on_tick)
        self._anim.finished.connect(self._on_finished)

    def start(self) -> None:
        self.show()
        self._anim.start()

    def _on_tick(self, value: float) -> None:
        self._progress = float(value)
        self.update()

    def _on_finished(self) -> None:
        self.animation_finished.emit(self)
        self.close()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        t = self._progress
        arrive_f = max(0.3, min(0.9, self._profile.arrival_fraction))
        flight_u = min(1.0, t / arrive_f)
        eased = apply_easing(flight_u, self._profile.speed_ease)
        spin_eased = apply_easing(flight_u, "out_quad")

        # Once t >= arrive_f, eased == 1.0 so Mjolnir stops directly on path.end (cursor)
        pos = evaluate_bezier(self._path, eased)
        tangent = evaluate_tangent(self._path, min(0.995, eased))

        settle_t = max(0.0, (t - arrive_f) / max(0.01, 1.0 - arrive_f))

        # Entry fade-in, brief hold on impact (settle_t <= 0.30), then vanish at target
        opacity = 1.0
        scale_mult = 1.0
        if t < 0.08:
            opacity = t / 0.08
        elif settle_t > 0.0:
            if settle_t <= 0.30:
                if not self._profile.reduced_motion:
                    scale_mult = 1.0 + 0.08 * math.sin(math.pi * (settle_t / 0.30))
            else:
                vanish_t = (settle_t - 0.30) / 0.70
                opacity = max(0.0, 1.0 - vanish_t)
                scale_mult = 1.0 - 0.18 * vanish_t

        painter.setOpacity(max(0.0, min(1.0, opacity)))

        # 1. Lightning trail behind Mjolnir (fades cleanly as Mjolnir stops)
        if self._profile.lightning != LightningStyle.NONE and settle_t < 0.45:
            trail_fade = 1.0 if settle_t == 0.0 else max(0.0, 1.0 - settle_t / 0.45)
            self._paint_lightning_trail(painter, eased, tangent, trail_fade)

        # 2. Hammer sprite or vector fallback
        self._paint_hammer(painter, spin_eased, pos, tangent, scale_mult)

        # 3. Small animated lightning crackle near Mjolnir
        if self._profile.lightning != LightningStyle.NONE:
            self._paint_near_hammer_lightning(painter, t, pos, tangent, scale_mult)

        # 4. Impact burst / sparks when Mjolnir stops at cursor and vanishes
        if settle_t > 0.0 and not self._profile.reduced_motion:
            self._paint_arrival_effect(painter, self._path.end, settle_t)

        # 5. Small localized lightning strike at the paste cursor in cursor target mode
        if self._cursor_lightning and settle_t > 0.0:
            self._paint_cursor_lightning(painter, self._path.end, settle_t)

        painter.end()

    def _paint_lightning_trail(
        self,
        painter: QPainter,
        eased: float,
        tangent: Point2D,
        alpha_mult: float = 1.0,
    ) -> None:
        style = self._profile.lightning
        if style == LightningStyle.SUBTLE:
            tail_span, segments, jitter_amp, core_w, glow_w = 0.12, 6, 8.0, 1.8, 6.0
        elif style == LightningStyle.TRAIL:
            tail_span, segments, jitter_amp, core_w, glow_w = 0.22, 10, 14.0, 2.4, 8.5
        else:  # INTENSE
            tail_span, segments, jitter_amp, core_w, glow_w = 0.28, 13, 20.0, 3.0, 11.5

        t_start = max(0.0, eased - tail_span)
        if eased <= t_start + 0.005:
            return

        points: list[QPointF] = []
        nx, ny = -tangent.y, tangent.x
        for i in range(segments + 1):
            frac = i / segments
            sample_t = t_start + (eased - t_start) * frac
            pt = evaluate_bezier(self._path, sample_t)
            if 0 < i < segments:
                jit = self._lightning_jitter[(i + int(eased * 100)) % len(self._lightning_jitter)]
                offset = jit * jitter_amp * (1.0 - frac * 0.4)
                points.append(QPointF(pt.x + nx * offset, pt.y + ny * offset))
            else:
                points.append(QPointF(pt.x, pt.y))

        path = QPainterPath(points[0])
        for p in points[1:]:
            path.lineTo(p)

        painter.save()
        painter.setOpacity(painter.opacity() * alpha_mult)
        painter.setPen(
            QPen(
                QColor(90, 200, 255, 130),
                glow_w,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        painter.drawPath(path)
        painter.setPen(
            QPen(
                QColor(230, 250, 255, 220),
                core_w,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        painter.drawPath(path)
        painter.restore()

    def _paint_near_hammer_lightning(
        self,
        painter: QPainter,
        t: float,
        pos: Point2D,
        tangent: Point2D,
        scale_mult: float = 1.0,
    ) -> None:
        """Render a small, crackling lightning animation tightly around Mjolnir."""
        draw_size = self.BASE_HAMMER_PX * self._profile.base_scale * scale_mult
        step = int((t * self._profile.duration_ms) / 48.0)

        if self._lightning_pixmaps:
            sprite = self._lightning_pixmaps[step % len(self._lightning_pixmaps)]
            if not sprite.isNull():
                painter.save()
                painter.translate(pos.x, pos.y)

                flight_angle = math.degrees(math.atan2(tangent.y, tangent.x))
                jitter_deg = 0.0 if self._profile.reduced_motion else self._lightning_angles[step % len(self._lightning_angles)]
                painter.rotate(flight_angle + jitter_deg)

                pulse = 1.0 if self._profile.reduced_motion else (0.88 + 0.18 * ((step % 3) / 2.0))
                sw = float(sprite.width())
                sh = float(sprite.height())
                aspect = sw / max(1.0, sh)
                target_box = draw_size * 1.12 * pulse
                if aspect >= 1.0:
                    sprite_w = target_box
                    sprite_h = target_box / aspect
                else:
                    sprite_h = target_box
                    sprite_w = target_box * aspect

                flicker_alpha = 0.65 if self._profile.reduced_motion else (0.72 + 0.25 * ((step * 7) % 3) / 2.0)
                painter.setOpacity(painter.opacity() * flicker_alpha)
                painter.drawPixmap(
                    QRectF(-sprite_w * 0.5, -sprite_h * 0.5, sprite_w, sprite_h),
                    sprite,
                    QRectF(sprite.rect()),
                )
                painter.restore()
                return

        if self._profile.reduced_motion:
            return
        painter.save()
        painter.translate(pos.x, pos.y)
        radius = draw_size * 0.48
        painter.setPen(QPen(QColor(150, 235, 255, 200), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for arc_idx in range(2):
            base_ang = (step * 1.9 + arc_idx * math.pi) % math.tau
            arc_path = QPainterPath()
            for seg in range(4):
                ang = base_ang + seg * 0.35
                r = radius * (0.72 + 0.28 * abs(self._lightning_jitter[(step + seg + arc_idx * 5) % len(self._lightning_jitter)]))
                pt = QPointF(math.cos(ang) * r, math.sin(ang) * r)
                if seg == 0:
                    arc_path.moveTo(pt)
                else:
                    arc_path.lineTo(pt)
            painter.drawPath(arc_path)
        painter.restore()

    def _paint_hammer(
        self,
        painter: QPainter,
        spin_progress: float,
        pos: Point2D,
        tangent: Point2D,
        scale_mult: float = 1.0,
    ) -> None:
        painter.save()
        painter.translate(pos.x, pos.y)

        flight_angle = math.degrees(math.atan2(tangent.y, tangent.x))
        spin = self._profile.start_rotation_deg + self._profile.rotation_delta_deg * spin_progress
        painter.rotate(flight_angle + 90.0 + spin)

        draw_size = self.BASE_HAMMER_PX * self._profile.base_scale * scale_mult

        if self._profile.lightning != LightningStyle.NONE:
            aura_r = draw_size * 0.58
            aura = QRadialGradient(0.0, 0.0, aura_r)
            aura.setColorAt(0.0, QColor(125, 225, 255, 75))
            aura.setColorAt(1.0, QColor(40, 140, 255, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(aura)
            painter.drawEllipse(QPointF(0.0, 0.0), aura_r, aura_r)

        if self._hammer_pixmap is not None and not self._hammer_pixmap.isNull():
            pw = float(self._hammer_pixmap.width())
            ph = float(self._hammer_pixmap.height())
            aspect = pw / max(1.0, ph)
            if aspect >= 1.0:
                target_w = draw_size
                target_h = draw_size / aspect
            else:
                target_h = draw_size
                target_w = draw_size * aspect
            painter.drawPixmap(
                QRectF(-target_w / 2.0, -target_h / 2.0, target_w, target_h),
                self._hammer_pixmap,
                QRectF(self._hammer_pixmap.rect()),
            )
        else:
            draw_fallback_mjolnir(painter, draw_size)

        painter.restore()

    def _paint_arrival_effect(self, painter: QPainter, pos: Point2D, settle_t: float) -> None:
        effect = self._profile.exit_effect
        if effect == ExitEffect.FADE:
            return

        painter.save()
        # Reset opacity for crisp impact burst independent of hammer fade-out
        painter.setOpacity(1.0)
        if effect == ExitEffect.FLASH:
            radius = 125.0 * (0.35 + settle_t * 0.9)
            alpha = int((1.0 - settle_t) * 130)
            grad = QRadialGradient(pos.x, pos.y, radius)
            grad.setColorAt(0.0, QColor(235, 250, 255, alpha))
            grad.setColorAt(0.45, QColor(90, 200, 255, int(alpha * 0.6)))
            grad.setColorAt(1.0, QColor(40, 120, 255, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(pos.x, pos.y), radius, radius)

        if effect in (ExitEffect.SPARKS, ExitEffect.FLASH):
            spark_alpha = int((1.0 - settle_t) * 235)
            pen = QPen(QColor(175, 240, 255, spark_alpha), 1.9)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            for spark in self._sparks:
                dist = spark.speed * settle_t
                x1 = pos.x + math.cos(spark.angle_rad) * dist
                y1 = pos.y + math.sin(spark.angle_rad) * dist
                x2 = x1 + math.cos(spark.angle_rad) * spark.length * (1.0 - settle_t * 0.5)
                y2 = y1 + math.sin(spark.angle_rad) * spark.length * (1.0 - settle_t * 0.5)
                painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        painter.restore()

    def _paint_cursor_lightning(self, painter: QPainter, pos: Point2D, settle_t: float) -> None:
        """Render a compact crackling lightning effect right at the paste cursor."""
        env = (
            math.sin(math.pi * 0.5 * (settle_t / 0.20))
            if settle_t < 0.20
            else max(0.0, 1.0 - (settle_t - 0.20) / 0.80)
        )
        if env <= 0.0:
            return

        painter.save()
        painter.setOpacity(1.0)

        glow_r = 32.0 + 16.0 * settle_t
        glow_alpha = int(165 * env)
        grad = QRadialGradient(pos.x, pos.y, glow_r)
        grad.setColorAt(0.0, QColor(240, 252, 255, glow_alpha))
        grad.setColorAt(0.45, QColor(95, 205, 255, int(glow_alpha * 0.55)))
        grad.setColorAt(1.0, QColor(30, 120, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawEllipse(QPointF(pos.x, pos.y), glow_r, glow_r)

        if not self._profile.reduced_motion:
            step = int(settle_t * 6.0)
            bolt_count = 4
            outer_pen = QPen(
                QColor(80, 200, 255, int(170 * env)),
                3.6,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            core_pen = QPen(
                QColor(240, 252, 255, int(245 * env)),
                1.4,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            max_reach = 26.0 + 16.0 * min(1.0, settle_t * 1.6)
            for b_idx in range(bolt_count):
                base_angle = (b_idx * math.tau / bolt_count) + (step * 0.55)
                bolt = QPainterPath(QPointF(pos.x, pos.y))
                for seg in range(1, 5):
                    frac = seg / 4.0
                    jit = self._lightning_jitter[(step + b_idx * 7 + seg) % len(self._lightning_jitter)]
                    ang = base_angle + jit * 0.42
                    dist = max_reach * frac
                    bolt.lineTo(pos.x + math.cos(ang) * dist, pos.y + math.sin(ang) * dist)
                painter.setPen(outer_pen)
                painter.drawPath(bolt)
                painter.setPen(core_pen)
                painter.drawPath(bolt)

        painter.restore()
