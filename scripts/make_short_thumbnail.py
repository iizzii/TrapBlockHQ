"""Auto-generate a high-CTR 1080x1920 fraud-focused thumbnail for a TrapBlock Short / Reel.

Mirrors ``scripts/make_longform_thumbnail.py`` using pure FFmpeg + vendored OFL Montserrat fonts
(zero extra Python dependencies), tuned for screen-first 9:16 vertical video:
  - Prefers the sharpest fraud-evidence frame (hook/setup/escalation ``SCREEN_FULL_HERO`` with
    active ``screen_ui``/``phone_ui`` red flag), extracted before kinetic ASS captions are burned.
  - Keeps ALL text inside ``y = 250..1620`` so headlines, fraud badge, and red-flag clue card stay
    visible across YouTube Shorts 9:16 AND Instagram Reels 4:5 / 3:4 profile grid center crops,
    while leaving the center device screen (``y ~ 720..1380``) clean and readable.
  - Colors adapt dynamically to the episode's ``theme_id`` from ``config/themes.json``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from src.director.themes import get_theme

THUMB_W, THUMB_H = 1080, 1920
MAX_THUMB_BYTES = 2 * 1024 * 1024
FONT_EXTRA_BOLD = Path("assets/fonts/Montserrat-ExtraBold.ttf")
FONT_BOLD = Path("assets/fonts/Montserrat-Bold.ttf")

STOP_WORDS = frozenset(
    {
        "the", "a", "an", "of", "to", "in", "on", "and", "or", "how", "your", "you",
        "for", "with", "that", "this", "is", "are", "be", "can", "could", "one", "just",
        "it", "from", "into", "when", "why", "what", "who", "will", "not", "by", "at",
        "as", "if", "so", "but", "they", "them", "their", "before", "after",
    }
)

_SCHEME_RE = re.compile(r"https?://", re.IGNORECASE)
_HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{6})$")
_FRAUD_UI_TYPES = frozenset(
    {
        "phishing_url", "browser_phish", "phishing_webpage", "sms", "whatsapp", "sms_chat",
        "sms_thread", "imessage_thread", "app_store_listing", "app_store_clone", "otp_alert",
        "bank_otp_alert", "bank_balance", "bank_wallet_alert", "crypto_drain", "cookie_hijack",
        "terminal_code", "caller_id",
    }
)


def _strip_scheme(text: str) -> str:
    return _SCHEME_RE.sub("", text).strip()


def _hex_to_ffmpeg(value: str | None, default: str) -> str:
    raw = str(value or "").strip()
    m = _HEX_COLOR_RE.match(raw)
    if m:
        return f"0x{m.group(1).upper()}"
    return default


def _escape_filter_path(path: Path) -> str:
    """Escape path characters for FFmpeg libavfilter option parsing."""
    s = path.resolve().as_posix() if path.is_absolute() else path.as_posix()
    return s.replace("\\", r"\\").replace(":", r"\:").replace("'", r"\'")


def wrap_words(text: str, max_chars: int = 12, max_lines: int = 3) -> list[str]:
    """Greedy word wrap for huge ALL-CAPS thumbnail headlines (never splits a word)."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        cand = f"{cur} {word}".strip()
        if cur and len(cand) > max_chars:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = [*lines[: max_lines - 1], " ".join(lines[max_lines - 1 :])]
    return lines or ["FRAUD ALERT"]


def font_size_for_short(lines: list[str]) -> int:
    """Pick Montserrat ExtraBold font size fitting inside 940px width x 310px height."""
    longest = max((len(ln) for ln in lines), default=8)
    size_w = int(940 / (0.72 * max(5, longest)))
    size_h = int(310 / (1.08 * max(1, len(lines))))
    return max(68, min(124, min(size_w, size_h)))


def _context_blob(episode: dict[str, Any]) -> str:
    parts: list[str] = [str(episode.get("title") or "")]
    for key in ("tags", "entity_tags"):
        vals = episode.get(key)
        if isinstance(vals, list):
            parts.extend(str(v) for v in vals)
    for shot in episode.get("shots") or []:
        if isinstance(shot, dict) and shot.get("ui_type"):
            parts.append(str(shot["ui_type"]))
    return " ".join(parts).lower()


def infer_fraud_badge(episode: dict[str, Any]) -> str:
    """Return an explicit 2-3 word fraud category pill (never blank)."""
    explicit = str(episode.get("thumbnail_badge") or "").strip()
    if explicit:
        return _strip_scheme(explicit).upper()[:22]

    blob = _context_blob(episode)
    rules: tuple[tuple[tuple[str, ...], str], ...] = (
        (("qr code", "qr_code", "quishing", "parking meter"), "QR CODE SCAM"),
        (("otp", "one-time", "2fa", "verification code", "passcode", "screen share"), "OTP HIJACK SCAM"),
        (("app store", "play store", "app_store_clone", "fake app", "authenticator", "clone app"), "FAKE APP SCAM"),
        (("crypto", "seed phrase", "wallet drain", "drainer"), "WALLET DRAIN SCAM"),
        (("bank", "debit card", "credit card", "zelle", "venmo", "paypal", "wire transfer"), "BANK FRAUD ALERT"),
        (("phish", "browser_phish", "spoof", "lookalike", "typosquat", "fake email", "login"), "PHISHING SCAM"),
        (("sms", "text message", "imessage", "whatsapp", "toll", "delivery", "usps"), "TEXT SCAM ALERT"),
        (("malware", "trojan", "spyware", "infostealer", "terminal_code"), "MALWARE TRAP"),
        (("iphone", "android", "ios", "zero-day", "device", "hack"), "DEVICE HACK ALERT"),
    )
    for keywords, badge in rules:
        if any(kw in blob for kw in keywords):
            return badge
    return "FRAUD ALERT"


def fallback_short_text(episode: dict[str, Any]) -> str:
    """Extract 3-4 high-signal uppercase words from the episode title."""
    title = _strip_scheme(str(episode.get("title") or ""))
    words = [w.strip(":!?,.()'\"-").upper() for w in title.split()]
    picked = [w for w in words if w and w.lower() not in STOP_WORDS][:4]
    return " ".join(picked) or "REAL FRAUD ALERT"


def _truncate_clean(text: str, max_len: int) -> str:
    cleaned = re.sub(r"\s+", " ", _strip_scheme(text)).strip(" .,:;-|")
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[:max_len].rsplit(" ", 1)[0].strip(" .,:;-|")
    return cut or cleaned[:max_len].strip()


def _extract_shot_clue(shot: dict[str, Any]) -> str:
    sui = shot.get("screen_ui") if isinstance(shot.get("screen_ui"), dict) else {}
    pui = shot.get("phone_ui") if isinstance(shot.get("phone_ui"), dict) else {}
    candidates = [
        sui.get("highlight_red_text"),
        pui.get("url"),
        pui.get("highlight"),
        pui.get("amount"),
        sui.get("badge_text"),
        sui.get("header"),
    ]
    for raw in candidates:
        if isinstance(raw, str) and raw.strip():
            clue = _truncate_clean(raw, 34)
            if len(clue) >= 4:
                return clue
    return ""


def infer_fraud_subtext(episode: dict[str, Any], chosen_shot: dict[str, Any] | None = None) -> str:
    """Return a concise uppercase red-flag clue (<= 42 chars) for the bottom card."""
    explicit = str(episode.get("thumbnail_subtext") or "").strip()
    if explicit:
        return _truncate_clean(explicit, 42).upper()

    clue = _extract_shot_clue(chosen_shot) if isinstance(chosen_shot, dict) else ""
    if not clue:
        for shot in episode.get("shots") or []:
            if isinstance(shot, dict):
                clue = _extract_shot_clue(shot)
                if clue:
                    break
    if not clue:
        facts = episode.get("verified_facts") or []
        if facts and isinstance(facts[0], str):
            clue = _truncate_clean(facts[0], 38)
    if not clue:
        clue = "VERIFY BEFORE YOU TAP"

    upper = clue.upper()
    if not upper.startswith(("RED FLAG", "WARNING", "WATCH OUT", "SPOT")) and len(upper) <= 30:
        prefixed = f"RED FLAG: {upper}"
        if len(prefixed) <= 42:
            return prefixed
    return _truncate_clean(upper, 42)


def _score_short_shot(shot: dict[str, Any]) -> float:
    score = 0.0
    beat = str(shot.get("beat") or "").lower()
    if beat == "hook":
        score += 4.5
    elif beat in ("setup", "escalation"):
        score += 3.5
    elif beat in ("twist_defense", "loop_ending"):
        score -= 1.5

    if str(shot.get("composition_mode") or "") == "SCREEN_FULL_HERO":
        score += 2.5
    elif str(shot.get("composition_mode") or "") == "CHARACTER_CUTAWAY":
        score -= 3.0

    sui = shot.get("screen_ui") if isinstance(shot.get("screen_ui"), dict) else None
    pui = shot.get("phone_ui") if isinstance(shot.get("phone_ui"), dict) else None
    if sui:
        score += 2.0
        if sui.get("highlight_red_text"):
            score += 2.5
        if str(sui.get("type") or "").lower() in _FRAUD_UI_TYPES:
            score += 1.5
    if pui:
        score += 1.5
        if pui.get("flag"):
            score += 2.0
        if str(pui.get("mode") or "") == "takeover":
            score += 1.5

    cam = str(shot.get("camera_move") or "").lower()
    if cam in ("phone_close_up", "dramatic_zoom", "shake_impact"):
        score += 1.2
    elif cam == "freeze_frame":
        score += 0.6

    if str(shot.get("set_id") or "") == "giant_phone_ui":
        score += 0.8
    return score


def pick_short_frame_time(episode: dict[str, Any]) -> tuple[float, int, str, dict[str, Any] | None]:
    """Return ``(time_sec, shot_id, set_id, shot_dict)`` for the sharpest fraud-evidence frame."""
    shots = [s for s in (episode.get("shots") or []) if isinstance(s, dict)]
    if not shots:
        return 1.2, 0, "", None

    cursor = 0.0
    best: tuple[float, float, int, str, dict[str, Any]] | None = None
    for idx, shot in enumerate(shots, start=1):
        dur = float(shot.get("actual_duration_sec") or shot.get("duration_sec") or 2.2)
        dur = max(0.4, dur)
        t = cursor + 0.60 * dur
        s = _score_short_shot(shot)
        if best is None or s > best[0]:
            best = (s, t, int(shot.get("shot_id") or idx), str(shot.get("set_id") or ""), shot)
        cursor += dur

    assert best is not None
    clamped_t = max(0.4, min(best[1], max(0.4, cursor - 0.4)))
    return clamped_t, best[2], best[3], best[4]


def build_short_filter(
    work_dir: Path,
    lines: list[str],
    badge: str,
    subtext: str,
    *,
    theme_id: str | None = None,
) -> str:
    """Build theme-aware 1080x1920 vertical FFmpeg filter keeping text in y=250..1620."""
    theme = get_theme(theme_id)
    danger_col = _hex_to_ffmpeg(theme.get("danger_hex"), "0xFF2E4C")
    accent_col = _hex_to_ffmpeg(theme.get("caption_active"), "0xFFE600")
    primary_col = _hex_to_ffmpeg(theme.get("primary_accent"), "0x38BDF8")

    font_xb = _escape_filter_path(FONT_EXTRA_BOLD)
    font_b = _escape_filter_path(FONT_BOLD)

    headline_size = font_size_for_short(lines)
    line_h = int(headline_size * 1.08)
    y0 = 342
    pill_w = min(940, max(280, 56 + 32 * len(badge)))
    sub_size = max(24, min(38, int(870 / (0.68 * max(12, len(subtext))))))

    badge_file = work_dir / "short_thumb_badge.txt"
    badge_file.write_text(badge, encoding="utf-8")
    sub_file = work_dir / "short_thumb_sub.txt"
    sub_file.write_text(subtext, encoding="utf-8")

    parts = [
        f"scale={THUMB_W}:{THUMB_H}:force_original_aspect_ratio=increase:flags=lanczos",
        f"crop={THUMB_W}:{THUMB_H}",
        "eq=contrast=1.18:saturation=1.42:brightness=0.02",
        "unsharp=5:5:0.8",
        # Smooth top scrim (y=0..770) keeping headline readable without covering center UI
        "drawbox=x=0:y=0:w=iw:h=520:color=black@0.80:t=fill",
        "drawbox=x=0:y=520:w=iw:h=100:color=black@0.58:t=fill",
        "drawbox=x=0:y=620:w=iw:h=80:color=black@0.32:t=fill",
        "drawbox=x=0:y=700:w=iw:h=70:color=black@0.14:t=fill",
        # Smooth bottom scrim (y=1370..1920)
        "drawbox=x=0:y=1370:w=iw:h=90:color=black@0.20:t=fill",
        "drawbox=x=0:y=1460:w=iw:h=130:color=black@0.55:t=fill",
        "drawbox=x=0:y=1590:w=iw:h=330:color=black@0.78:t=fill",
        # Centered top fraud category pill (y=252, h=68)
        f"drawbox=x=(iw-{pill_w})/2:y=252:w={pill_w}:h=68:color={danger_col}@1.0:t=fill",
        (
            f"drawtext=fontfile='{font_xb}':textfile='{_escape_filter_path(badge_file)}':expansion=none:"
            "fontsize=42:fontcolor=white:x=(w-text_w)/2:y=265"
        ),
    ]

    colors = [accent_col, "white", accent_col]
    for i, line in enumerate(lines):
        tf = work_dir / f"short_thumb_line_{i}.txt"
        tf.write_text(line, encoding="utf-8")
        parts.append(
            f"drawtext=fontfile='{font_xb}':textfile='{_escape_filter_path(tf)}':expansion=none:"
            f"fontsize={headline_size}:fontcolor={colors[i % len(colors)]}:"
            f"borderw={max(6, headline_size // 14)}:bordercolor=black:"
            f"shadowx=5:shadowy=5:shadowcolor=black@0.75:x=(w-text_w)/2:y={y0 + i * line_h}"
        )

    # Bottom red-flag clue card (strictly inside y <= 1551 for 9:16 + 4:5/3:4 safe crop)
    parts.extend(
        [
            "drawbox=x=70:y=1465:w=940:h=86:color=0x0B0F17@0.90:t=fill",
            f"drawbox=x=70:y=1465:w=940:h=86:color={primary_col}@0.95:t=3",
            f"drawbox=x=70:y=1465:w=14:h=86:color={danger_col}@1.0:t=fill",
            (
                f"drawtext=fontfile='{font_b}':textfile='{_escape_filter_path(sub_file)}':expansion=none:"
                f"fontsize={sub_size}:fontcolor=white:x=84+(926-text_w)/2:y={1465 + (86 - sub_size) // 2}"
            ),
            # Outer high-contrast danger border
            f"drawbox=x=0:y=0:w=iw:h=ih:color={danger_col}@1.0:t=12",
        ]
    )
    return ",".join(parts)


def make_short_thumbnail(
    *,
    episode_path: Path,
    video: Path,
    output: Path,
    work_dir: Path,
) -> dict[str, Any]:
    """Generate a 1080x1920 JPEG fraud thumbnail (<= 2 MiB) from ``video`` + ``episode_path``."""
    episode = json.loads(episode_path.read_text(encoding="utf-8"))
    raw_text = str(episode.get("thumbnail_text") or "").strip()
    headline = _strip_scheme(raw_text).upper() if raw_text else fallback_short_text(episode)
    lines = wrap_words(headline)
    badge = infer_fraud_badge(episode)
    t, shot_id, set_id, chosen_shot = pick_short_frame_time(episode)
    subtext = infer_fraud_subtext(episode, chosen_shot)
    theme_id = str(episode.get("theme_id") or "") or None

    work_dir.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    base = work_dir / "short_thumb_base.png"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", str(base)],
        check=True,
    )
    vf = build_short_filter(work_dir, lines, badge, subtext, theme_id=theme_id)
    for q in (2, 4, 6, 8):
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-i", str(base),
                "-vf", vf, "-frames:v", "1", "-q:v", str(q), str(output),
            ],
            check=True,
        )
        if output.stat().st_size <= MAX_THUMB_BYTES:
            break

    size = output.stat().st_size
    if size <= 0 or size > MAX_THUMB_BYTES:
        raise RuntimeError(f"Short thumbnail size out of range (1..{MAX_THUMB_BYTES}): {size} bytes")

    info: dict[str, Any] = {
        "thumbnail_path": output.as_posix(),
        "width": THUMB_W,
        "height": THUMB_H,
        "bytes": size,
        "badge": badge,
        "text_lines": lines,
        "subtext": subtext,
        "frame_time_sec": round(t, 3),
        "shot_id": shot_id,
        "set_id": set_id,
        "theme_id": theme_id or get_theme(None).get("theme_id"),
    }
    print(
        f"OK: Short thumbnail {output} ({size:,} bytes, {THUMB_W}x{THUMB_H}) "
        f"badge={badge!r} text={lines} sub={subtext!r} frame={t:.2f}s [shot={shot_id} / {set_id}]"
    )
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a 1080x1920 fraud-focused Short/Reel thumbnail.")
    parser.add_argument("--input", type=Path, required=True, help="Episode Director JSON path.")
    parser.add_argument("--video", type=Path, required=True, help="Clean pre-caption (or final) 9:16 MP4.")
    parser.add_argument("--output", type=Path, required=True, help="Output JPEG thumbnail path.")
    parser.add_argument("--work-dir", type=Path, default=Path("out/short_thumb_work"))
    args = parser.parse_args(argv)
    make_short_thumbnail(
        episode_path=args.input,
        video=args.video,
        output=args.output,
        work_dir=args.work_dir,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
