"""Jitter-proof automated publishing schedule & YouTube ``publishAt`` calculator (Pillar 4).

Default cadence (configurable via ``config/brand.json`` or environment variables):
  - **Daily Shorts / Reels (7x/week):**
      GitHub Actions cron: ``30 10 * * *`` UTC (~90 min lead)
      Scheduled live slot: ``12:00 UTC`` (``17:30 IST`` / ``07:00-08:00 EST``)
  - **Bi-Weekly Long-Form YouTube (2x/week — Tuesday & Friday):**
      GitHub Actions cron: ``0 15 * * 2,5`` UTC (~120 min lead)
      Scheduled live slot: ``17:00 UTC`` (``22:30 IST`` / ``12:00-13:00 EST``)
      Staggered **5.0 hours after** the daily Short on Tuesday/Friday so the two uploads
      never compete in subscriber feeds or trigger notification fatigue.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

IST_TZ = timezone(timedelta(hours=5, minutes=30))
EST_TZ = timezone(timedelta(hours=-5))

DEFAULT_SHORTS_PUBLISH_UTC = "12:00"
DEFAULT_LONGFORM_PUBLISH_UTC = "17:00"
# Cron weekday convention: 0=Sun, 1=Mon, 2=Tue, 3=Wed, 4=Thu, 5=Fri, 6=Sat
DEFAULT_LONGFORM_CRON_DAYS: tuple[int, ...] = (2, 5)  # Tuesday & Friday
MIN_PUBLISH_LEAD_MINUTES = 30
MIN_STAGGER_HOURS = 5.0

CRON_TO_PY_WEEKDAY = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 0: 6, 7: 6}


@dataclass(frozen=True)
class ScheduleConfig:
    shorts_cron_utc: str = "30 10 * * *"
    shorts_publish_utc: str = DEFAULT_SHORTS_PUBLISH_UTC
    longform_cron_utc: str = "0 15 * * 2,5"
    longform_publish_utc: str = DEFAULT_LONGFORM_PUBLISH_UTC
    longform_cron_weekdays: tuple[int, ...] = DEFAULT_LONGFORM_CRON_DAYS
    min_lead_minutes: int = MIN_PUBLISH_LEAD_MINUTES
    min_stagger_hours: float = MIN_STAGGER_HOURS


def _parse_hhmm(raw: str) -> tuple[int, int]:
    parts = str(raw).strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Expected HH:MM UTC time, got {raw!r}")
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"Invalid HH:MM UTC time: {raw!r}")
    return hh, mm


def load_schedule_config(brand_path: Path = Path("config/brand.json")) -> ScheduleConfig:
    """Load schedule settings from ``config/brand.json`` with optional env var overrides."""
    raw: dict[str, Any] = {}
    if brand_path.is_file():
        raw = json.loads(brand_path.read_text(encoding="utf-8")).get("schedule") or {}

    shorts_utc = os.environ.get("TRAPBLOCK_SHORTS_PUBLISH_UTC") or str(
        raw.get("shorts_publish_time_utc") or DEFAULT_SHORTS_PUBLISH_UTC
    )
    lf_utc = os.environ.get("TRAPBLOCK_LONGFORM_PUBLISH_UTC") or str(
        raw.get("longform_publish_time_utc") or DEFAULT_LONGFORM_PUBLISH_UTC
    )
    env_days = os.environ.get("TRAPBLOCK_LONGFORM_WEEKDAYS", "").strip()
    if env_days:
        cron_days = tuple(int(d.strip()) for d in env_days.split(",") if d.strip())
    else:
        cron_days = tuple(int(d) for d in (raw.get("longform_weekdays") or DEFAULT_LONGFORM_CRON_DAYS))

    return ScheduleConfig(
        shorts_cron_utc=str(raw.get("shorts_daily_cron_utc") or "30 10 * * *"),
        shorts_publish_utc=shorts_utc,
        longform_cron_utc=str(raw.get("longform_biweekly_cron_utc") or "0 15 * * 2,5"),
        longform_publish_utc=lf_utc,
        longform_cron_weekdays=cron_days,
        min_lead_minutes=int(raw.get("min_publish_lead_minutes") or MIN_PUBLISH_LEAD_MINUTES),
        min_stagger_hours=float(raw.get("min_stagger_hours") or MIN_STAGGER_HOURS),
    )


def format_rfc3339_utc(dt: datetime) -> str:
    """Format a timezone-aware datetime as canonical YouTube API ISO-8601 UTC string."""
    return dt.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_min_publish_lead(
    publish_at_iso: str,
    *,
    now_utc: datetime | None = None,
    min_lead_minutes: int = MIN_PUBLISH_LEAD_MINUTES,
) -> str:
    """Ensure ``publish_at_iso`` is at least ``min_lead_minutes`` in the future; auto-bump if late."""
    ref_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    parsed = datetime.fromisoformat(str(publish_at_iso).strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    parsed = parsed.astimezone(UTC)
    min_target = (ref_now + timedelta(minutes=min_lead_minutes)).replace(second=0, microsecond=0) + timedelta(minutes=1)
    if parsed < min_target:
        return format_rfc3339_utc(min_target)
    return format_rfc3339_utc(parsed)


def compute_publish_at(
    fmt: Literal["short", "longform"],
    *,
    now_utc: datetime | None = None,
    config: ScheduleConfig | None = None,
) -> datetime:
    """Compute exact jitter-proof UTC ``publishAt`` timestamp for today's slot.

    Always guarantees at least ``config.min_lead_minutes`` (30 min) lead time in the future;
    automatically bumps to ``now + 30 min`` if a GitHub Actions cron ran late.
    """
    cfg = config or load_schedule_config()
    ref_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    hh, mm = _parse_hhmm(cfg.shorts_publish_utc if fmt == "short" else cfg.longform_publish_utc)
    target = ref_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    min_allowed = ref_now + timedelta(minutes=cfg.min_lead_minutes)
    if target < min_allowed:
        # Workflow ran late or manual dispatch after today's target slot -> auto-bump >= 30m ahead
        bumped = (min_allowed + timedelta(minutes=1)).replace(second=0, microsecond=0)
        return bumped
    return target


@dataclass(frozen=True)
class ScheduledSlot:
    date_utc: str
    weekday: str
    format: Literal["short", "longform"]
    cron_utc: str
    publish_at_utc: str
    publish_at_ist: str
    publish_at_est: str
    stagger_hours_after_short: float | None = None


def build_schedule_preview(
    *,
    days: int = 7,
    start_utc: datetime | None = None,
    config: ScheduleConfig | None = None,
) -> dict[str, Any]:
    """Generate and validate the next ``days`` days of scheduled UTC/IST/EST publishing slots."""
    cfg = config or load_schedule_config()
    start_day = (start_utc or datetime.now(tz=UTC)).astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    s_hh, s_mm = _parse_hhmm(cfg.shorts_publish_utc)
    l_hh, l_mm = _parse_hhmm(cfg.longform_publish_utc)
    lf_py_weekdays = {CRON_TO_PY_WEEKDAY[d] for d in cfg.longform_cron_weekdays if d in CRON_TO_PY_WEEKDAY}

    slots: list[ScheduledSlot] = []
    stagger_violations: list[str] = []

    for offset in range(days):
        day = start_day + timedelta(days=offset)
        wd_name = day.strftime("%a")
        short_dt = day.replace(hour=s_hh, minute=s_mm)
        slots.append(
            ScheduledSlot(
                date_utc=day.strftime("%Y-%m-%d"),
                weekday=wd_name,
                format="short",
                cron_utc=cfg.shorts_cron_utc,
                publish_at_utc=format_rfc3339_utc(short_dt),
                publish_at_ist=short_dt.astimezone(IST_TZ).strftime("%Y-%m-%d %H:%M IST"),
                publish_at_est=short_dt.astimezone(EST_TZ).strftime("%Y-%m-%d %H:%M EST"),
            )
        )
        if day.weekday() in lf_py_weekdays:
            lf_dt = day.replace(hour=l_hh, minute=l_mm)
            stagger_h = round((lf_dt - short_dt).total_seconds() / 3600.0, 2)
            if stagger_h < cfg.min_stagger_hours:
                stagger_violations.append(
                    f"{day.strftime('%Y-%m-%d')} ({wd_name}): Long-Form stagger {stagger_h}h < {cfg.min_stagger_hours}h."
                )
            slots.append(
                ScheduledSlot(
                    date_utc=day.strftime("%Y-%m-%d"),
                    weekday=wd_name,
                    format="longform",
                    cron_utc=cfg.longform_cron_utc,
                    publish_at_utc=format_rfc3339_utc(lf_dt),
                    publish_at_ist=lf_dt.astimezone(IST_TZ).strftime("%Y-%m-%d %H:%M IST"),
                    publish_at_est=lf_dt.astimezone(EST_TZ).strftime("%Y-%m-%d %H:%M EST"),
                    stagger_hours_after_short=stagger_h,
                )
            )

    shorts_count = sum(1 for s in slots if s.format == "short")
    longform_count = sum(1 for s in slots if s.format == "longform")
    return {
        "days": days,
        "shorts_count": shorts_count,
        "longform_count": longform_count,
        "min_stagger_hours_required": cfg.min_stagger_hours,
        "stagger_violations": stagger_violations,
        "valid": len(stagger_violations) == 0 and (days != 7 or (shorts_count == 7 and longform_count == 2)),
        "slots": [asdict(s) for s in slots],
    }


def format_schedule_table(preview: dict[str, Any]) -> str:
    """Render a clean human-readable schedule summary table."""
    lines = [
        f"Next {preview['days']}-Day Schedule ({preview['shorts_count']} Shorts + {preview['longform_count']} Long-Form):",
        f"{'Date (UTC)':<12} {'Day':<4} {'Format':<10} {'Publish UTC':<22} {'Publish IST':<22} {'Stagger':<8}",
        "-" * 84,
    ]
    for slot in preview["slots"]:
        stag = f"+{slot['stagger_hours_after_short']:.1f}h" if slot["stagger_hours_after_short"] is not None else "-"
        lines.append(
            f"{slot['date_utc']:<12} {slot['weekday']:<4} {slot['format']:<10} "
            f"{slot['publish_at_utc']:<22} {slot['publish_at_ist']:<22} {stag:<8}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TrapBlock publishing schedule preview & publishAt calculator.")
    parser.add_argument("--preview", type=int, default=0, help="Print next N days of scheduled slots (e.g. 7).")
    parser.add_argument("--compute-publish-at", choices=("short", "longform"), default=None)
    parser.add_argument("--brand", type=Path, default=Path("config/brand.json"))
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args(argv)

    cfg = load_schedule_config(args.brand)
    if args.compute_publish_at:
        dt = compute_publish_at(args.compute_publish_at, config=cfg)
        iso = format_rfc3339_utc(dt)
        if args.json:
            print(json.dumps({"format": args.compute_publish_at, "publish_at_utc": iso}))
        else:
            print(iso)
        return 0

    days = args.preview or 7
    preview = build_schedule_preview(days=days, config=cfg)
    if args.json:
        print(json.dumps(preview, indent=2))
    else:
        print(format_schedule_table(preview))
    return 0 if preview["valid"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
