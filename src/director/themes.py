"""Visual Theme Registry (6 rotating palettes, lighting profiles, caption styles & transitions).

Replaces the single static neon wireframe grid + red pill header so consecutive Shorts,
Reels, and Long-Form episodes have distinct visual fingerprints.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
THEMES_PATH = REPO_ROOT / "config" / "themes.json"

MUSIC_POOL_IDS: tuple[str, ...] = (
    "pulse_minimal",
    "forensic_synth",
    "cyber_tension",
    "clockwork_probe",
    "deep_sub_thriller",
    "clean_tech_drive",
)

SFX_PACK_IDS: tuple[str, ...] = (
    "tactile_ui",
    "forensic_digital",
    "cinematic_punch",
)


@lru_cache(maxsize=4)
def _load_themes_raw(path_str: str) -> dict[str, Any]:
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


def load_themes(path: Path | None = None) -> list[dict[str, Any]]:
    """Return the full list of visual themes from ``config/themes.json``."""
    data = _load_themes_raw(str(path or THEMES_PATH))
    themes = list(data.get("themes") or [])
    if len(themes) < 5:
        raise ValueError(f"Theme registry must define >= 5 distinct themes (got {len(themes)}).")
    return themes


def theme_ids(path: Path | None = None) -> tuple[str, ...]:
    """Return ordered tuple of valid ``theme_id`` values."""
    return tuple(str(t["theme_id"]) for t in load_themes(path))


def get_theme(theme_id: str, path: Path | None = None) -> dict[str, Any]:
    """Look up a single theme dict by ``theme_id``."""
    for theme in load_themes(path):
        if theme.get("theme_id") == theme_id:
            return dict(theme)
    valid = list(theme_ids(path))
    raise KeyError(f"Unknown theme_id {theme_id!r}; expected one of {valid}.")


def pick_next_theme(
    recent_theme_ids: list[str] | tuple[str, ...],
    *,
    seed_key: str = "",
    path: Path | None = None,
) -> dict[str, Any]:
    """Pick a visual theme that does NOT repeat any of the last 2 themes."""
    themes = load_themes(path)
    blocked = set(recent_theme_ids[-2:]) if recent_theme_ids else set()
    eligible = [t for t in themes if t["theme_id"] not in blocked]
    if not eligible:
        eligible = themes
    idx = sum(seed_key.encode("utf-8")) % len(eligible) if seed_key else 0
    return dict(eligible[idx])


def pick_next_music_id(
    recent_music_ids: list[str] | tuple[str, ...],
    *,
    seed_key: str = "",
) -> str:
    """Pick a BGM ``music_id`` avoiding the last 2 published tracks."""
    blocked = set(recent_music_ids[-2:]) if recent_music_ids else set()
    eligible = [m for m in MUSIC_POOL_IDS if m not in blocked]
    if not eligible:
        eligible = list(MUSIC_POOL_IDS)
    idx = sum(seed_key.encode("utf-8")) % len(eligible) if seed_key else 0
    return eligible[idx]


def pick_next_sfx_pack(
    recent_packs: list[str] | tuple[str, ...],
    *,
    seed_key: str = "",
) -> str:
    """Pick an SFX pack style avoiding back-to-back repeats."""
    blocked = set(recent_packs[-1:]) if recent_packs else set()
    eligible = [p for p in SFX_PACK_IDS if p not in blocked]
    if not eligible:
        eligible = list(SFX_PACK_IDS)
    idx = sum(seed_key.encode("utf-8")) % len(eligible) if seed_key else 0
    return eligible[idx]
