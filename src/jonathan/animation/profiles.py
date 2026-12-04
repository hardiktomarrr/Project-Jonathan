"""Randomized animation profile generation with readability guardrails."""

from __future__ import annotations

import random
from dataclasses import dataclass
from enum import Enum

from jonathan.settings import Settings


class EntryOrigin(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"
    TOP_LEFT = "top_left"
    TOP_RIGHT = "top_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_RIGHT = "bottom_right"


class TrajectoryType(str, Enum):
    STRAIGHT = "straight"
    ARC = "arc"
    CURVE = "curve"


class LightningStyle(str, Enum):
    NONE = "none"
    SUBTLE = "subtle"
    TRAIL = "trail"
    INTENSE = "intense"


class ExitEffect(str, Enum):
    FADE = "fade"
    FLASH = "flash"
    SPARKS = "sparks"


@dataclass(frozen=True)
class FlightProfile:
    """Parameters describing a Mjolnir strike from edge/corner to target cursor."""

    entry_origin: EntryOrigin
    entry_ratio: float
    trajectory: TrajectoryType
    arc_bend: float
    duration_ms: int
    arrival_fraction: float
    speed_ease: str
    base_scale: float
    start_rotation_deg: float
    rotation_delta_deg: float
    lightning: LightningStyle
    exit_effect: ExitEffect
    reduced_motion: bool


def generate_flight_profile(
    settings: Settings,
    rng: random.Random | None = None,
) -> FlightProfile:
    """Build a bounded, readable randomized FlightProfile from user settings."""
    gen = rng or random.Random()
    reduced = settings.reduced_motion

    # 1. Entry edge or corner
    if settings.random_flight_paths:
        origins = list(EntryOrigin)
        # ~64% edges, ~36% corners
        weights = [0.16, 0.16, 0.16, 0.16, 0.09, 0.09, 0.09, 0.09]
        entry_origin = gen.choices(origins, weights=weights, k=1)[0]
        entry_ratio = gen.uniform(0.05, 0.95)
    else:
        entry_origin = EntryOrigin.TOP_LEFT
        entry_ratio = 0.0

    # 2. Trajectory & bend (always apply at least a slight random curve unless reduced/disabled)
    if reduced or not settings.random_flight_paths:
        trajectory = TrajectoryType.STRAIGHT
        arc_bend = 0.0
    else:
        trajectory = gen.choices(
            [TrajectoryType.ARC, TrajectoryType.CURVE],
            weights=[0.75, 0.25],
            k=1,
        )[0]
        bend_dir = gen.choice((-1.0, 1.0))
        if trajectory == TrajectoryType.ARC:
            if gen.random() < 0.60:
                arc_bend = gen.uniform(0.05, 0.12) * bend_dir
            else:
                arc_bend = gen.uniform(0.12, 0.22) * bend_dir
        else:
            arc_bend = gen.uniform(0.12, 0.24) * bend_dir

    # 3. Timing: fast arrival (~72% of duration), then brief stop & vanish (~28%)
    base_dur = settings.animation_duration_ms
    if reduced:
        duration_ms = int(max(260, min(550, base_dur)))
        arrival_fraction = 0.72
        speed_ease = "out_cubic"
    else:
        duration_ms = int(max(300, min(650, base_dur * gen.uniform(0.92, 1.15))))
        arrival_fraction = 0.72
        speed_ease = gen.choice(["out_cubic", "out_quart"])

    # 4. Scale with guardrails
    max_scale = max(0.6, min(2.5, settings.max_hammer_scale))
    min_scale = min(0.75, max_scale)
    base_scale = (
        gen.uniform(min_scale, max_scale)
        if (settings.random_flight_paths and not reduced)
        else min(1.0, max_scale)
    )

    # 5. Rotation (decelerates and stops with Mjolnir at the cursor)
    start_rotation_deg = gen.uniform(-25.0, 25.0) if (settings.random_rotation and not reduced) else 0.0
    if reduced:
        rotation_delta_deg = 0.0
    elif not settings.random_rotation:
        rotation_delta_deg = 360.0
    else:
        spin_kind = gen.choices(["partial", "full"], weights=[0.35, 0.65], k=1)[0]
        direction = gen.choice((-1.0, 1.0))
        if spin_kind == "partial":
            rotation_delta_deg = direction * gen.uniform(180.0, 300.0)
        else:
            rotation_delta_deg = direction * gen.uniform(340.0, 540.0)

    # 6. Lightning & vanish effects
    if not settings.lightning_effects:
        lightning = LightningStyle.NONE
    elif reduced:
        lightning = LightningStyle.SUBTLE
    else:
        lightning = gen.choices(
            [LightningStyle.SUBTLE, LightningStyle.TRAIL, LightningStyle.INTENSE],
            weights=[0.30, 0.50, 0.20],
            k=1,
        )[0]

    if reduced:
        exit_effect = ExitEffect.FADE
    else:
        exit_effect = gen.choices(
            [ExitEffect.SPARKS, ExitEffect.FLASH, ExitEffect.FADE],
            weights=[0.48, 0.34, 0.18],
            k=1,
        )[0]

    return FlightProfile(
        entry_origin=entry_origin,
        entry_ratio=entry_ratio,
        trajectory=trajectory,
        arc_bend=arc_bend,
        duration_ms=duration_ms,
        arrival_fraction=arrival_fraction,
        speed_ease=speed_ease,
        base_scale=base_scale,
        start_rotation_deg=start_rotation_deg,
        rotation_delta_deg=rotation_delta_deg,
        lightning=lightning,
        exit_effect=exit_effect,
        reduced_motion=reduced,
    )
