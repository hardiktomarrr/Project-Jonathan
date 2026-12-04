"""Flight path geometry and Bezier evaluation for cursor-targeted Mjolnir strikes."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .profiles import EntryOrigin, FlightProfile, TrajectoryType


@dataclass(frozen=True)
class Point2D:
    x: float
    y: float


@dataclass(frozen=True)
class ScreenBounds:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class FlightPath:
    """Cubic Bezier flight path ending at the target paste location."""

    start: Point2D
    control1: Point2D
    control2: Point2D
    end: Point2D


def _origin_point(
    origin: EntryOrigin,
    ratio: float,
    bounds: ScreenBounds,
    margin: float,
) -> Point2D:
    r = max(0.05, min(0.95, ratio))
    left = bounds.x - margin
    right = bounds.x + bounds.width + margin
    top = bounds.y - margin
    bottom = bounds.y + bounds.height + margin

    if origin == EntryOrigin.LEFT:
        return Point2D(left, bounds.y + r * bounds.height)
    if origin == EntryOrigin.RIGHT:
        return Point2D(right, bounds.y + r * bounds.height)
    if origin == EntryOrigin.TOP:
        return Point2D(bounds.x + r * bounds.width, top)
    if origin == EntryOrigin.BOTTOM:
        return Point2D(bounds.x + r * bounds.width, bottom)
    if origin == EntryOrigin.TOP_LEFT:
        return Point2D(left, top)
    if origin == EntryOrigin.TOP_RIGHT:
        return Point2D(right, top)
    if origin == EntryOrigin.BOTTOM_LEFT:
        return Point2D(left, bottom)
    return Point2D(right, bottom)


def _clamp_control(pt: Point2D, bounds: ScreenBounds) -> Point2D:
    """Keep Bezier control points inside the visible display area."""
    pad_x = bounds.width * 0.06
    pad_y = bounds.height * 0.06
    cx = max(bounds.x + pad_x, min(bounds.x + bounds.width - pad_x, pt.x))
    cy = max(bounds.y + pad_y, min(bounds.y + bounds.height - pad_y, pt.y))
    return Point2D(cx, cy)


def compute_flight_path(
    profile: FlightProfile,
    bounds: ScreenBounds,
    target: Point2D | None = None,
    hammer_radius_px: float = 96.0,
) -> FlightPath:
    """Compute a cubic Bezier path from a screen edge/corner to the target cursor."""
    margin = max(28.0, hammer_radius_px * 0.9)
    if target is None:
        dest = Point2D(bounds.x + bounds.width * 0.5, bounds.y + bounds.height * 0.5)
    else:
        dest = Point2D(
            x=max(float(bounds.x), min(float(bounds.x + bounds.width), target.x)),
            y=max(float(bounds.y), min(float(bounds.y + bounds.height), target.y)),
        )

    start = _origin_point(profile.entry_origin, profile.entry_ratio, bounds, margin)

    # Guardrail: if the random edge/corner is very close to the cursor, pick the farthest corner
    # so the flight remains visible and dramatic.
    min_flight = 0.32 * min(bounds.width, bounds.height)
    if math.hypot(dest.x - start.x, dest.y - start.y) < min_flight:
        corners = [
            _origin_point(EntryOrigin.TOP_LEFT, 0.0, bounds, margin),
            _origin_point(EntryOrigin.TOP_RIGHT, 0.0, bounds, margin),
            _origin_point(EntryOrigin.BOTTOM_LEFT, 0.0, bounds, margin),
            _origin_point(EntryOrigin.BOTTOM_RIGHT, 0.0, bounds, margin),
        ]
        start = max(corners, key=lambda c: math.hypot(dest.x - c.x, dest.y - c.y))

    dx = dest.x - start.x
    dy = dest.y - start.y
    length = math.hypot(dx, dy) or 1.0

    # Unit perpendicular normal
    nx = -dy / length
    ny = dx / length

    p1 = Point2D(start.x + dx / 3.0, start.y + dy / 3.0)
    p2 = Point2D(start.x + (2.0 * dx) / 3.0, start.y + (2.0 * dy) / 3.0)

    if profile.trajectory == TrajectoryType.ARC and profile.arc_bend != 0.0:
        offset = profile.arc_bend * min(length * 0.65, min(bounds.width, bounds.height) * 0.45)
        c1 = _clamp_control(Point2D(p1.x + nx * offset, p1.y + ny * offset), bounds)
        c2 = _clamp_control(Point2D(p2.x + nx * offset, p2.y + ny * offset), bounds)
    elif profile.trajectory == TrajectoryType.CURVE and profile.arc_bend != 0.0:
        offset = profile.arc_bend * min(length * 0.65, min(bounds.width, bounds.height) * 0.45)
        c1 = _clamp_control(Point2D(p1.x + nx * offset, p1.y + ny * offset), bounds)
        c2 = _clamp_control(Point2D(p2.x - nx * offset, p2.y - ny * offset), bounds)
    else:
        c1 = p1
        c2 = p2

    return FlightPath(start=start, control1=c1, control2=c2, end=dest)


def apply_easing(t: float, speed_ease: str) -> float:
    """Map linear progress t in [0, 1] to eased progress in [0, 1]."""
    u = max(0.0, min(1.0, t))
    if speed_ease == "out_quad":
        return 1.0 - (1.0 - u) ** 2
    if speed_ease == "out_cubic":
        return 1.0 - (1.0 - u) ** 3
    if speed_ease == "out_quart":
        return 1.0 - (1.0 - u) ** 4
    if speed_ease == "in_out":
        return 2.0 * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 2) / 2.0
    if speed_ease == "burst":
        return 1.0 - (1.0 - u) ** 2.4
    return u


def evaluate_bezier(path: FlightPath, t: float) -> Point2D:
    """Evaluate cubic Bezier point at normalized parameter t in [0, 1]."""
    u = max(0.0, min(1.0, t))
    inv = 1.0 - u
    b0 = inv * inv * inv
    b1 = 3.0 * inv * inv * u
    b2 = 3.0 * inv * u * u
    b3 = u * u * u
    return Point2D(
        x=b0 * path.start.x + b1 * path.control1.x + b2 * path.control2.x + b3 * path.end.x,
        y=b0 * path.start.y + b1 * path.control1.y + b2 * path.control2.y + b3 * path.end.y,
    )


def evaluate_tangent(path: FlightPath, t: float) -> Point2D:
    """Evaluate normalized tangent vector along the Bezier path at t."""
    u = max(0.0, min(1.0, t))
    inv = 1.0 - u
    dx = (
        3.0 * inv * inv * (path.control1.x - path.start.x)
        + 6.0 * inv * u * (path.control2.x - path.control1.x)
        + 3.0 * u * u * (path.end.x - path.control2.x)
    )
    dy = (
        3.0 * inv * inv * (path.control1.y - path.start.y)
        + 6.0 * inv * u * (path.control2.y - path.control1.y)
        + 3.0 * u * u * (path.end.y - path.control2.y)
    )
    mag = math.hypot(dx, dy) or 1.0
    return Point2D(dx / mag, dy / mag)
