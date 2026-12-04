"""Randomized flight profiles, path geometry, and transparent overlay rendering."""

from .manager import AnimationManager
from .paths import FlightPath, Point2D, ScreenBounds, apply_easing, compute_flight_path, evaluate_bezier
from .profiles import (
    EntryOrigin,
    ExitEffect,
    FlightProfile,
    LightningStyle,
    TrajectoryType,
    generate_flight_profile,
)

__all__ = [
    "AnimationManager",
    "EntryOrigin",
    "ExitEffect",
    "FlightPath",
    "FlightProfile",
    "LightningStyle",
    "Point2D",
    "ScreenBounds",
    "TrajectoryType",
    "apply_easing",
    "compute_flight_path",
    "evaluate_bezier",
    "generate_flight_profile",
]
