"""Tests for randomized flight profiles, guardrails, and cursor-targeted Bezier paths."""

from __future__ import annotations

import math
import random

from jonathan.animation.paths import (
    Point2D,
    ScreenBounds,
    apply_easing,
    compute_flight_path,
    evaluate_bezier,
)
from jonathan.animation.profiles import (
    EntryOrigin,
    ExitEffect,
    LightningStyle,
    TrajectoryType,
    generate_flight_profile,
)
from jonathan.settings import Settings


def test_random_profiles_always_rotate_and_curve_with_guardrails() -> None:
    rng = random.Random(12345)
    settings = Settings(animation_duration_ms=400)
    bounds = ScreenBounds(x=0, y=0, width=1920, height=1080)
    target = Point2D(x=960.0, y=540.0)
    seen_origins = set()
    seen_trajectories = set()
    for _ in range(120):
        profile = generate_flight_profile(settings, rng=rng)
        seen_origins.add(profile.entry_origin)
        seen_trajectories.add(profile.trajectory)
        assert 260 <= profile.duration_ms <= 650
        assert 0.5 <= profile.base_scale <= settings.max_hammer_scale
        assert 180.0 <= abs(profile.rotation_delta_deg) <= 540.0
        assert profile.trajectory in (TrajectoryType.ARC, TrajectoryType.CURVE)
        assert 0.05 <= abs(profile.arc_bend) <= 0.24

        # Verify the generated Bezier path actually curves away from the chord
        path = compute_flight_path(profile, bounds, target=target)
        sample_t = 0.5 if profile.trajectory == TrajectoryType.ARC else 0.25
        pt = evaluate_bezier(path, sample_t)
        dx = path.end.x - path.start.x
        dy = path.end.y - path.start.y
        chord_len = math.hypot(dx, dy) or 1.0
        perp_dist = abs((pt.x - path.start.x) * dy - (pt.y - path.start.y) * dx) / chord_len
        assert perp_dist > 5.0

    assert EntryOrigin.TOP_LEFT in seen_origins
    assert EntryOrigin.BOTTOM_RIGHT in seen_origins
    assert EntryOrigin.LEFT in seen_origins
    assert seen_trajectories == {TrajectoryType.ARC, TrajectoryType.CURVE}


def test_non_random_rotation_still_spins_when_not_reduced() -> None:
    profile = generate_flight_profile(
        Settings(random_rotation=False, reduced_motion=False),
        rng=random.Random(42),
    )
    assert profile.start_rotation_deg == 0.0
    assert profile.rotation_delta_deg == 360.0


def test_reduced_motion_disables_spin_and_flash() -> None:
    rng = random.Random(99)
    settings = Settings(reduced_motion=True)
    for _ in range(25):
        profile = generate_flight_profile(settings, rng=rng)
        assert profile.rotation_delta_deg == 0.0
        assert profile.arc_bend == 0.0
        assert profile.trajectory == TrajectoryType.STRAIGHT
        assert profile.exit_effect == ExitEffect.FADE
        assert profile.lightning == LightningStyle.SUBTLE


def test_compute_flight_path_stops_at_cursor_with_minimum_flight_distance() -> None:
    rng = random.Random(2026)
    settings = Settings()
    bounds = ScreenBounds(x=-1920, y=120, width=1920, height=1080)
    # Cursor tucked right near top-left corner of that monitor
    target = Point2D(x=-1900.0, y=140.0)

    for _ in range(40):
        profile = generate_flight_profile(settings, rng=rng)
        path = compute_flight_path(profile, bounds, target=target, hammer_radius_px=80.0)

        p0 = evaluate_bezier(path, 0.0)
        p1 = evaluate_bezier(path, 1.0)
        assert abs(p0.x - path.start.x) < 1e-6
        assert abs(p0.y - path.start.y) < 1e-6
        assert abs(p1.x - target.x) < 1e-6
        assert abs(p1.y - target.y) < 1e-6

        flight_len = math.hypot(path.end.x - path.start.x, path.end.y - path.start.y)
        assert flight_len >= 0.32 * min(bounds.width, bounds.height)


def test_apply_easing_boundaries() -> None:
    for mode in ("linear", "out_quad", "out_cubic", "out_quart", "in_out", "burst"):
        assert apply_easing(0.0, mode) == 0.0
        assert apply_easing(1.0, mode) == 1.0
        assert 0.0 <= apply_easing(0.5, mode) <= 1.0
