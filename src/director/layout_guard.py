"""Pillar 1: Screen-First Visual Hierarchy, Mobile Safe Zones & Zero-Occlusion Collision Guardrail.

Enforces hard layout invariants across Shorts (9:16) and Long-Form (16:9):
  1. ZERO Occlusion Rule:
     - Never render a 3D/2D character in front of, overlapping, or obstructing a phone/laptop screen.
     - Never place a readable phone screen behind a character's body or head.
  2. Enforced Composition Modes (80% Screen Hero / 20% Character):
     - ``SCREEN_FULL_HERO`` (>= 65% of total runtime): High-DPI device UI occupying 75-85% of safe
       viewport with NO character on screen.
     - ``SPLIT_STACK_VERTICAL``: Strictly non-overlapping layout — top ~70% crisp device UI/payload,
       bottom ~30% (or circular corner PiP badge <= 22% width in a verified empty corner) for character.
     - ``CHARACTER_CUTAWAY`` (capped <= 2.5s per cut, <= 20% of total duration): Brief reaction/transition
       cut ONLY; zero active payload/UI screens behind characters.
  3. 9:16 Mobile Safe Zones (Shorts & Reels):
     - Top margin >= 12% clear (y >= 0.12)
     - Bottom margin >= 22% clear (y <= 0.78)
     - Right margin >= 16% clear (x <= 0.84)
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class CompositionMode(StrEnum):
    """Pillar 1 hard composition modes enforcing screen-first visual hierarchy."""

    SCREEN_FULL_HERO = "SCREEN_FULL_HERO"
    SPLIT_STACK_VERTICAL = "SPLIT_STACK_VERTICAL"
    CHARACTER_CUTAWAY = "CHARACTER_CUTAWAY"


# Mobile 9:16 safe zone in normalized [0..1] viewport coordinates:
#   Top >= 12% clear  -> y0 >= 0.120  (231px on 1920h)
#   Bottom >= 22%     -> y1 <= 0.780  (1497px on 1920h)
#   Right >= 16%      -> x1 <= 0.840  (907px on 1080w)
#   Left >= 5%        -> x0 >= 0.050  (54px on 1080w)
SAFE_ZONE_9X16_NORM: dict[str, float] = {
    "x0": 0.050,
    "x1": 0.840,
    "y0": 0.120,
    "y1": 0.780,
}

SAFE_ZONE_16X9_NORM: dict[str, float] = {
    "x0": 0.040,
    "x1": 0.960,
    "y0": 0.060,
    "y1": 0.920,
}

# Canonical non-overlapping viewport rectangles (normalized [x0, y0, x1, y1])
LAYOUT_BOXES_9X16: dict[str, dict[str, tuple[float, float, float, float]]] = {
    CompositionMode.SCREEN_FULL_HERO.value: {
        # High-DPI device UI occupying ~78% of safe width inside mobile safe zone (zero actors)
        "screen": (0.060, 0.125, 0.835, 0.710),
    },
    CompositionMode.SPLIT_STACK_VERTICAL.value: {
        # Strictly non-overlapping vertical stack: top ~70% of safe vertical band = Device UI,
        # bottom ~30% (or circular corner PiP badge <= 22% width) = character reaction.
        "screen": (0.060, 0.125, 0.835, 0.560),
        "character_pip": (0.065, 0.585, 0.280, 0.710),  # width = 0.215 <= 0.22 max!
        "character_band": (0.060, 0.585, 0.835, 0.710),
    },
    CompositionMode.CHARACTER_CUTAWAY.value: {
        # Brief reaction/transition cut ONLY — NO active screen allowed behind character.
        "character": (0.140, 0.180, 0.780, 0.710),
    },
}

LAYOUT_BOXES_16X9: dict[str, dict[str, tuple[float, float, float, float]]] = {
    CompositionMode.SCREEN_FULL_HERO.value: {
        "screen": (0.120, 0.080, 0.880, 0.880),
    },
    CompositionMode.SPLIT_STACK_VERTICAL.value: {
        # In 16:9 widescreen, keep strict non-overlapping left/right split with clear gutter.
        "screen": (0.060, 0.080, 0.680, 0.880),
        "character_pip": (0.710, 0.160, 0.920, 0.840),
        "character_band": (0.710, 0.160, 0.920, 0.840),
    },
    CompositionMode.CHARACTER_CUTAWAY.value: {
        "character": (0.280, 0.100, 0.720, 0.880),
    },
}

MIN_SCREEN_HERO_SHARE = 0.65
MAX_CUTAWAY_SHARE = 0.20
MAX_CUTAWAY_SHOT_SEC = 2.5
MAX_PIP_WIDTH_FRAC = 0.22


@dataclass(frozen=True)
class BBox:
    x0: float
    y0: float
    x1: float
    y1: float
    label: str = ""

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class LayoutValidationReport:
    passed: bool
    screen_hero_ratio: float
    split_stack_ratio: float
    cutaway_ratio: float
    collision_count: int
    issues: list[str] = field(default_factory=list)
    shot_boxes: list[dict[str, Any]] = field(default_factory=list)


def bbox_intersection_area(a: BBox, b: BBox) -> float:
    """Return overlapping area between two normalized bounding boxes (0.0 == zero overlap)."""
    ix0 = max(a.x0, b.x0)
    iy0 = max(a.y0, b.y0)
    ix1 = min(a.x1, b.x1)
    iy1 = min(a.y1, b.y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def bbox_overlap_ratio(a: BBox, b: BBox) -> float:
    """Return fraction of the smaller box overlapped by the other (0.0..1.0)."""
    inter = bbox_intersection_area(a, b)
    if inter <= 0.0:
        return 0.0
    denom = min(a.area, b.area)
    return 0.0 if denom <= 1e-9 else round(inter / denom, 6)


def infer_composition_mode(shot: dict[str, Any]) -> CompositionMode:
    """Resolve a shot's effective Pillar 1 CompositionMode (explicit field or inferred)."""
    explicit = str(shot.get("composition_mode") or "").strip().upper()
    for mode in CompositionMode:
        if mode.value == explicit:
            return mode

    has_screen = bool(shot.get("screen_ui") or shot.get("phone_ui") or shot.get("graphic"))
    actors = [a for a in (shot.get("actors") or []) if isinstance(a, dict)]
    if has_screen and not actors:
        return CompositionMode.SCREEN_FULL_HERO
    if has_screen and actors:
        return CompositionMode.SPLIT_STACK_VERTICAL
    if actors:
        return CompositionMode.CHARACTER_CUTAWAY
    return CompositionMode.SCREEN_FULL_HERO


def compute_shot_boxes(
    shot: dict[str, Any],
    *,
    aspect: str = "9x16",
) -> tuple[list[BBox], list[BBox], CompositionMode]:
    """Compute active ``(screen_boxes, actor_boxes, mode)`` in normalized viewport coords."""
    mode = infer_composition_mode(shot)
    table = LAYOUT_BOXES_9X16 if aspect == "9x16" else LAYOUT_BOXES_16X9
    has_screen = bool(shot.get("screen_ui") or shot.get("phone_ui") or shot.get("graphic"))
    actors = [a for a in (shot.get("actors") or []) if isinstance(a, dict)]

    screen_boxes: list[BBox] = []
    actor_boxes: list[BBox] = []

    if mode == CompositionMode.SCREEN_FULL_HERO:
        if has_screen:
            x0, y0, x1, y1 = table[mode.value]["screen"]
            screen_boxes.append(BBox(x0, y0, x1, y1, label="DeviceScreen"))
        # If an un-reframed shot mistakenly placed actors inside SCREEN_FULL_HERO,
        # place them at center so the collision detector catches and rejects/reframes it!
        for actor in actors:
            slot = str(actor.get("slot") or "center")
            cx = 0.25 if slot == "left" else (0.72 if slot == "right" else 0.45)
            actor_boxes.append(BBox(cx - 0.16, 0.25, cx + 0.16, 0.72, label=f"Actor:{actor.get('role', 'actor')}"))
    elif mode == CompositionMode.SPLIT_STACK_VERTICAL:
        if has_screen:
            x0, y0, x1, y1 = table[mode.value]["screen"]
            screen_boxes.append(BBox(x0, y0, x1, y1, label="DeviceScreen"))
        if actors:
            # Verify whether legacy PIP/side-by-side layout was requested without split-stack bounds
            phone = shot.get("phone_ui") if isinstance(shot.get("phone_ui"), dict) else None
            if phone and phone.get("mode") == "takeover":
                # Takeover phone fills screen; placing an actor behind it causes occlusion!
                sx0, sy0, sx1, sy1 = table[CompositionMode.SCREEN_FULL_HERO.value]["screen"]
                screen_boxes = [BBox(sx0, sy0, sx1, sy1, label="DeviceScreen")]
                actor_boxes.append(BBox(0.20, 0.26, 0.72, 0.72, label=f"Actor:{actors[0].get('role', 'actor')}"))
            else:
                cx0, cy0, cx1, cy1 = table[mode.value]["character_pip"]
                actor_boxes.append(BBox(cx0, cy0, cx1, cy1, label=f"ActorBadge:{actors[0].get('role', 'actor')}"))
    else:  # CHARACTER_CUTAWAY
        if actors:
            cx0, cy0, cx1, cy1 = table[mode.value]["character"]
            actor_boxes.append(BBox(cx0, cy0, cx1, cy1, label=f"Actor:{actors[0].get('role', 'actor')}"))
        if has_screen:
            # Forbidden: an active readable screen behind a character in a cutaway -> overlap!
            sx0, sy0, sx1, sy1 = table[CompositionMode.SCREEN_FULL_HERO.value]["screen"]
            screen_boxes.append(BBox(sx0, sy0, sx1, sy1, label="OccludedScreen"))

    return screen_boxes, actor_boxes, mode


def auto_reframe_shot(shot: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Deterministically reframe a shot so it has 0% character-over-screen occlusion."""
    fixed = copy.deepcopy(shot)
    notes: list[str] = []
    mode = infer_composition_mode(fixed)
    has_screen = bool(fixed.get("screen_ui") or fixed.get("phone_ui") or fixed.get("graphic"))
    actors = [a for a in (fixed.get("actors") or []) if isinstance(a, dict)]

    if mode == CompositionMode.SCREEN_FULL_HERO:
        if actors:
            fixed["actors"] = []
            notes.append(f"shot {fixed.get('shot_id')}: removed {len(actors)} actor(s) from SCREEN_FULL_HERO to prevent screen occlusion")
        if isinstance(fixed.get("phone_ui"), dict):
            fixed["phone_ui"]["mode"] = "takeover"
        fixed["composition_mode"] = CompositionMode.SCREEN_FULL_HERO.value
    elif mode == CompositionMode.SPLIT_STACK_VERTICAL:
        if not has_screen:
            fixed["composition_mode"] = CompositionMode.CHARACTER_CUTAWAY.value
            notes.append(f"shot {fixed.get('shot_id')}: no active screen in SPLIT_STACK_VERTICAL -> CHARACTER_CUTAWAY")
        else:
            if len(actors) > 1:
                fixed["actors"] = actors[:1]
                notes.append(f"shot {fixed.get('shot_id')}: trimmed SPLIT_STACK_VERTICAL to 1 corner badge actor")
            if isinstance(fixed.get("phone_ui"), dict) and fixed["phone_ui"].get("mode") == "takeover":
                fixed["phone_ui"]["mode"] = "pip"
            fixed["composition_mode"] = CompositionMode.SPLIT_STACK_VERTICAL.value
    else:  # CHARACTER_CUTAWAY
        if has_screen:
            fixed["screen_ui"] = None
            fixed["phone_ui"] = None
            notes.append(f"shot {fixed.get('shot_id')}: cleared background screen behind CHARACTER_CUTAWAY actor")
        dur = float(fixed.get("duration_sec") or 2.0)
        if dur > MAX_CUTAWAY_SHOT_SEC:
            fixed["duration_sec"] = MAX_CUTAWAY_SHOT_SEC
            notes.append(f"shot {fixed.get('shot_id')}: clamped CHARACTER_CUTAWAY duration to {MAX_CUTAWAY_SHOT_SEC}s")
        fixed["composition_mode"] = CompositionMode.CHARACTER_CUTAWAY.value

    return fixed, notes


def validate_storyboard_layout(
    storyboard: dict[str, Any],
    *,
    aspect: str = "9x16",
    enforce_ratios: bool = True,
) -> LayoutValidationReport:
    """Validate Pillar 1 layout rules across all shots in a storyboard.

    Checks:
      - Zero character-over-screen bounding-box collisions (>0% overlap fails).
      - Active DeviceScreen / UIOverlay boxes strictly inside mobile safe zones.
      - SPLIT_STACK_VERTICAL character PiP badge width <= 22% of frame.
      - CHARACTER_CUTAWAY shots <= 2.5s each, zero active screens behind characters, and
        <= 20% total runtime.
      - SCREEN_FULL_HERO >= 65% total runtime (when ``enforce_ratios=True``).
    """
    safe = SAFE_ZONE_9X16_NORM if aspect == "9x16" else SAFE_ZONE_16X9_NORM
    shots = [s for s in (storyboard.get("shots") or []) if isinstance(s, dict)]
    issues: list[str] = []
    shot_boxes: list[dict[str, Any]] = []

    total_dur = 0.0
    hero_dur = 0.0
    split_dur = 0.0
    cutaway_dur = 0.0
    collision_count = 0

    for idx, shot in enumerate(shots, start=1):
        sid = shot.get("shot_id", idx)
        dur = float(shot.get("actual_duration_sec") or shot.get("duration_sec") or 2.0)
        total_dur += dur

        s_boxes, a_boxes, mode = compute_shot_boxes(shot, aspect=aspect)

        if mode == CompositionMode.SCREEN_FULL_HERO:
            hero_dur += dur
            if a_boxes:
                issues.append(f"Shot {sid}: SCREEN_FULL_HERO must not render any character on screen.")
        elif mode == CompositionMode.SPLIT_STACK_VERTICAL:
            split_dur += dur
            if aspect == "9x16":
                for ab in a_boxes:
                    if ab.width > MAX_PIP_WIDTH_FRAC + 1e-6 and ab.y0 < 0.56:
                        issues.append(
                            f"Shot {sid}: SPLIT_STACK_VERTICAL character badge width {ab.width:.2f} exceeds 0.22."
                        )
        else:
            cutaway_dur += dur
            if dur > MAX_CUTAWAY_SHOT_SEC + 1e-6 and enforce_ratios:
                issues.append(
                    f"Shot {sid}: CHARACTER_CUTAWAY duration {dur:.2f}s exceeds {MAX_CUTAWAY_SHOT_SEC:.1f}s cap."
                )
            if s_boxes:
                issues.append(
                    f"Shot {sid}: CHARACTER_CUTAWAY must not place an active payload/UI screen behind a character."
                )

        # Bounding-box collision check (0% overlap rule)
        for sb in s_boxes:
            if sb.x0 < safe["x0"] - 1e-6 or sb.x1 > safe["x1"] + 1e-6 or sb.y0 < safe["y0"] - 1e-6 or sb.y1 > safe["y1"] + 1e-6:
                issues.append(
                    f"Shot {sid}: {sb.label} box ({sb.x0:.3f},{sb.y0:.3f},{sb.x1:.3f},{sb.y1:.3f}) "
                    f"violates {aspect} safe zone ({safe['x0']},{safe['y0']},{safe['x1']},{safe['y1']})."
                )
            for ab in a_boxes:
                overlap = bbox_overlap_ratio(sb, ab)
                if overlap > 0.0:
                    collision_count += 1
                    issues.append(
                        f"Shot {sid}: Zero-occlusion violation — {ab.label} overlaps {sb.label} by {overlap * 100:.1f}%."
                    )

        shot_boxes.append(
            {
                "shot_id": sid,
                "composition_mode": mode.value,
                "duration_sec": round(dur, 3),
                "screens": [{"x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1, "label": b.label} for b in s_boxes],
                "actors": [{"x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1, "label": b.label} for b in a_boxes],
            }
        )

    hero_ratio = round(hero_dur / total_dur, 4) if total_dur > 0 else 0.0
    split_ratio = round(split_dur / total_dur, 4) if total_dur > 0 else 0.0
    cutaway_ratio = round(cutaway_dur / total_dur, 4) if total_dur > 0 else 0.0

    if enforce_ratios and shots:
        if hero_ratio < MIN_SCREEN_HERO_SHARE - 1e-6:
            issues.append(
                f"Screen-first hierarchy violation: SCREEN_FULL_HERO is {hero_ratio * 100:.1f}% of runtime "
                f"(minimum required >= {MIN_SCREEN_HERO_SHARE * 100:.0f}%)."
            )
        if cutaway_ratio > MAX_CUTAWAY_SHARE + 1e-6:
            issues.append(
                f"Character cutaway cap exceeded: CHARACTER_CUTAWAY is {cutaway_ratio * 100:.1f}% of runtime "
                f"(maximum allowed <= {MAX_CUTAWAY_SHARE * 100:.0f}%)."
            )

    return LayoutValidationReport(
        passed=len(issues) == 0,
        screen_hero_ratio=hero_ratio,
        split_stack_ratio=split_ratio,
        cutaway_ratio=cutaway_ratio,
        collision_count=collision_count,
        issues=issues,
        shot_boxes=shot_boxes,
    )
