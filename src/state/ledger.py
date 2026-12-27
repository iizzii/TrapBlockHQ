"""Shared persistent publishing & anti-repetition ledger (``state/publish_history.json``).

Pillar 4.3 invariants:
  - Single persistent JSON history shared across Shorts/Reels and Long-Form YouTube runs.
  - Entry schema:
      ``{ id, date_utc, format ("short"|"longform"), topic_slug, headline,
          archetype_or_structure, theme_id, ui_types, music_id,
          youtube_video_id, instagram_media_id, status, parent_longform_youtube_id }``
  - Zero duplicate topics within the last 30 days across Shorts AND Long-Form.
  - Zero consecutive repeats for ``archetype_or_structure`` (check last 1-2 of same format),
    ``theme_id`` (last 2 across all formats), and ``music_id`` (last 2 across all formats).
  - Optional Companion Funnel: 1-2 days/week (day after a Tue/Fri Long-Form drop), allows a
    standalone fresh Short sub-angle linked via ``parent_longform_youtube_id``.
  - Dry-run safe: NEVER writes to ``state/publish_history.json`` when ``dry_run=True``.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from src.director.archetypes import pick_next_archetype, pick_next_outro_style
from src.director.themes import pick_next_music_id, pick_next_sfx_pack, pick_next_theme
from src.longform.structures import pick_next_longform_structure

DEFAULT_LEDGER_PATH = Path("state/publish_history.json")
TOPIC_DEDUPE_DAYS = 30
TOPIC_JACCARD_THRESHOLD = 0.55

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "you", "your", "how", "why", "what", "when", "who", "scam", "scams",
        "hack", "hackers", "trap", "traps", "steal", "steals", "fake", "real",
        "alert", "warning", "new", "now", "into", "over", "via",
    }
)


@dataclass
class LedgerEntry:
    id: str
    date_utc: str
    format: Literal["short", "longform"]
    topic_slug: str
    headline: str
    archetype_or_structure: str
    theme_id: str
    ui_types: list[str] = field(default_factory=list)
    music_id: str = "pulse_minimal"
    youtube_video_id: str | None = None
    instagram_media_id: str | None = None
    status: str = "published"
    parent_longform_youtube_id: str | None = None
    outro_style: str | None = None
    sfx_pack: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def slugify_topic(text: str, max_len: int = 48) -> str:
    slug = _SLUG_RE.sub("_", str(text or "").lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    return (slug[:max_len].strip("_")) or "security_alert"


def _salient_tokens(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(str(text or "").lower()) if tok not in _STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = str(raw).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def load_ledger(path: Path = DEFAULT_LEDGER_PATH) -> list[dict[str, Any]]:
    """Load publish history entries from ``state/publish_history.json``."""
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict)]
    entries = data.get("entries") or []
    return [e for e in entries if isinstance(e, dict)]


def save_ledger(
    entries: list[dict[str, Any]],
    path: Path = DEFAULT_LEDGER_PATH,
    *,
    dry_run: bool = False,
) -> Path | None:
    """Persist publish history to disk. Strictly a no-op when ``dry_run=True``."""
    if dry_run:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "2.0.0",
        "description": "Shared persistent anti-repetition and publishing ledger for TrapBlock Shorts & Long-Form.",
        "updated_at_utc": datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entries": entries,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def append_ledger_entry(
    entry: LedgerEntry | dict[str, Any],
    path: Path = DEFAULT_LEDGER_PATH,
    *,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Append a new entry (updating in-place if ID matches). Untouched on ``dry_run=True``."""
    rec = entry.to_dict() if isinstance(entry, LedgerEntry) else dict(entry)
    entries = load_ledger(path)
    existing_idx = next((i for i, e in enumerate(entries) if e.get("id") == rec.get("id")), None)
    if existing_idx is not None:
        entries[existing_idx] = rec
    else:
        entries.append(rec)
    save_ledger(entries, path, dry_run=dry_run)
    return entries


def is_duplicate_topic(
    topic_slug: str,
    headline: str,
    entries: list[dict[str, Any]],
    *,
    window_days: int = TOPIC_DEDUPE_DAYS,
    now_utc: datetime | None = None,
) -> tuple[bool, str | None]:
    """Return ``(is_dup, matching_entry_id)`` checking the last ``window_days`` across BOTH formats."""
    ref_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    cutoff = ref_now - timedelta(days=window_days)
    cand_slug = slugify_topic(topic_slug or headline)
    cand_tokens = _salient_tokens(f"{topic_slug.replace('_', ' ')} {headline}")

    for entry in entries:
        if entry.get("status") == "dry_run":
            continue
        dt = _parse_iso_utc(entry.get("date_utc"))
        if dt is not None and dt < cutoff:
            continue
        prev_slug = slugify_topic(str(entry.get("topic_slug") or entry.get("headline") or ""))
        if prev_slug and prev_slug == cand_slug:
            return True, str(entry.get("id") or prev_slug)
        prev_tokens = _salient_tokens(f"{prev_slug.replace('_', ' ')} {entry.get('headline', '')}")
        if cand_tokens and prev_tokens and _jaccard(cand_tokens, prev_tokens) >= TOPIC_JACCARD_THRESHOLD:
            return True, str(entry.get("id") or prev_slug)
    return False, None


def find_companion_longform(
    entries: list[dict[str, Any]],
    *,
    now_utc: datetime | None = None,
) -> dict[str, Any] | None:
    """Return a recent Long-Form episode (published 12-48h ago) for optional Companion Funnel synergy.

    Ensures a companion Short is only suggested once per parent Long-Form (1-2 days/week max).
    """
    ref_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    linked_parents = {
        str(e.get("parent_longform_youtube_id"))
        for e in entries
        if e.get("format") == "short" and e.get("parent_longform_youtube_id")
    }
    for entry in reversed(entries):
        if entry.get("format") != "longform":
            continue
        yt_id = str(entry.get("youtube_video_id") or "").strip()
        if not yt_id or yt_id in linked_parents:
            continue
        dt = _parse_iso_utc(entry.get("date_utc"))
        if dt is None:
            continue
        age_hours = (ref_now - dt).total_seconds() / 3600.0
        if 12.0 <= age_hours <= 48.0:
            return {
                "youtube_video_id": yt_id,
                "headline": str(entry.get("headline") or ""),
                "topic_slug": str(entry.get("topic_slug") or ""),
            }
    return None


def select_next_generation_plan(
    fmt: Literal["short", "longform"],
    entries: list[dict[str, Any]],
    *,
    seed_key: str = "",
    archetype_override: str | None = None,
    structure_override: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Choose non-repeating archetype/structure, theme, music track, SFX pack & outro from ledger."""
    same_fmt = [e for e in entries if e.get("format") == fmt]
    recent_arch_or_struct = [str(e.get("archetype_or_structure") or "") for e in same_fmt if e.get("archetype_or_structure")]
    recent_themes = [str(e.get("theme_id") or "") for e in entries if e.get("theme_id")]
    recent_music = [str(e.get("music_id") or "") for e in entries if e.get("music_id")]
    recent_packs = [str(e.get("sfx_pack") or "") for e in entries if e.get("sfx_pack")]
    recent_outros = [str(e.get("outro_style") or "") for e in same_fmt if e.get("outro_style")]

    theme = pick_next_theme(recent_themes, seed_key=seed_key)
    music_id = pick_next_music_id(recent_music, seed_key=seed_key)
    sfx_pack = pick_next_sfx_pack(recent_packs, seed_key=seed_key)

    if fmt == "short":
        arch = pick_next_archetype(recent_arch_or_struct, seed_key=seed_key, override=archetype_override)
        outro = pick_next_outro_style(recent_outros, seed_key=seed_key)
        companion = find_companion_longform(entries, now_utc=now_utc)
        return {
            "format": "short",
            "archetype_or_structure": arch.id.value,
            "archetype_label": arch.label,
            "theme_id": theme["theme_id"],
            "theme": theme,
            "music_id": music_id,
            "sfx_pack": sfx_pack,
            "outro_style": outro.value,
            "companion_longform": companion,
        }

    struct = pick_next_longform_structure(recent_arch_or_struct, seed_key=seed_key, override=structure_override)
    return {
        "format": "longform",
        "archetype_or_structure": struct.id.value,
        "structure_label": struct.label,
        "theme_id": theme["theme_id"],
        "theme": theme,
        "music_id": music_id,
        "sfx_pack": sfx_pack,
        "outro_style": None,
        "companion_longform": None,
    }


def seed_ledger_from_legacy(
    *,
    published_history_path: Path = Path("data/published_history.json"),
    compilations_history_path: Path = Path("data/compilations_history.json"),
    out_path: Path = DEFAULT_LEDGER_PATH,
) -> list[dict[str, Any]]:
    """Seed ``state/publish_history.json`` from legacy ledgers (idempotent)."""
    entries: list[dict[str, Any]] = []
    if published_history_path.is_file():
        raw = json.loads(published_history_path.read_text(encoding="utf-8"))
        for ep in raw.get("episodes") or []:
            ep_id = str(ep.get("episode_id") or "")
            title = str(ep.get("title") or ep_id)
            entries.append(
                LedgerEntry(
                    id=ep_id,
                    date_utc=str(ep.get("published_at_utc") or ""),
                    format="short",
                    topic_slug=slugify_topic(title),
                    headline=title,
                    archetype_or_structure="LEGACY_SHORT",
                    theme_id="crimson_terminal",
                    ui_types=["sms_chat"],
                    music_id="pulse_minimal",
                    youtube_video_id=ep.get("youtube_id"),
                    instagram_media_id=ep.get("instagram_media_id"),
                    status="published",
                ).to_dict()
            )
    if compilations_history_path.is_file():
        raw = json.loads(compilations_history_path.read_text(encoding="utf-8"))
        for doc in raw.get("documentaries") or []:
            doc_id = str(doc.get("documentary_id") or "")
            title = str(doc.get("title") or doc_id)
            entries.append(
                LedgerEntry(
                    id=doc_id,
                    date_utc=str(doc.get("published_at_utc") or ""),
                    format="longform",
                    topic_slug=slugify_topic(title),
                    headline=title,
                    archetype_or_structure="LEGACY_LISTICLE",
                    theme_id="crimson_terminal",
                    ui_types=["sms_chat", "browser_phish"],
                    music_id="forensic_synth",
                    youtube_video_id=doc.get("youtube_id"),
                    instagram_media_id=None,
                    status="published",
                ).to_dict()
            )
    entries.sort(key=lambda e: str(e.get("date_utc") or ""))
    save_ledger(entries, out_path, dry_run=False)
    return entries
