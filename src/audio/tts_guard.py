"""Strict pre-TTS markup leak sanitizer, fail-fast validator, and placeholder screen detector.

Pillar 0 guardrails:
  1. Never allow raw script markup cues (``text:``, ``sfx``, ``sfx phone buzz``,
     ``sfx POP MSG``, ``sfx none``, ``sfx whoosh``, ``sfx glitch zap``, ``[...]``,
     ``{...}``, ``<...>``, or snake_case SFX IDs) to reach any TTS engine.
  2. Reject hardcoded placeholder screen strings and recycled tokens across
     storyboards, device screens, and drafts.
"""

from __future__ import annotations

import ast
import json
import re
from typing import Any


class TTSMarkupLeakError(ValueError):
    """Raised immediately before TTS if any markup, JSON key, or SFX cue remains in spoken text."""


class PlaceholderScreenError(ValueError):
    """Raised when a storyboard or device UI contains hardcoded placeholder screen data."""


# Known procedural SFX IDs and cue tokens that must NEVER be spoken aloud.
SFX_CUE_IDS: tuple[str, ...] = (
    "phone_buzz",
    "pop_msg",
    "typing_fast",
    "cash_drain",
    "glitch_zap",
    "record_scratch",
    "alarm_ping",
    "bass_drop",
    "whoosh_sfx",
    "sfx_none",
)

_SFX_WORD_RE = re.compile(r"\bsfx\b", re.IGNORECASE)
_JSON_KEY_PREFIX_RE = re.compile(
    r"(?:(?:^|[\s,{(\['\"])(?:sfx|narration_text|narration|stage_direction|sound_effect|audio_cue)\s*:|"
    r"(?:^|[,;{|(\['\"])\s*text\s*:|"
    r"\btext\s*:\s*['\"])",
    re.IGNORECASE,
)
_BRACKET_RE = re.compile(r"\[[^\]]*\]|[\[\]]")
_BRACE_RE = re.compile(r"\{[^}]*\}|[{}]")
_ANGLE_RE = re.compile(r"<[^>]*>|[<>]")
_SNAKE_SFX_RE = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in SFX_CUE_IDS) + r")\b", re.IGNORECASE)
_UPPER_SFX_CUE_RE = re.compile(
    r"\b(?:POP\s+MSG|PHONE\s+BUZZ|GLITCH\s+ZAP|RECORD\s+SCRATCH|BASS\s+DROP|ALARM\s+PING|CASH\s+DRAIN|TYPING\s+FAST|SFX\s+NONE|SFX\s+WHOOSH)\b"
)
_STRIP_SFX_PHRASE_RE = re.compile(
    r"(?:\bsfx\s*[:=\-]?\s*(?:none|whoosh|pop[\s_]+msg|phone[\s_]+buzz|glitch[\s_]+zap|"
    r"record[\s_]+scratch|bass[\s_]+drop|alarm[\s_]+ping|cash[\s_]+drain|typing[\s_]+fast|[a-z0-9_]+)?)",
    re.IGNORECASE,
)
_STRIP_LEADING_TEXT_KEY_RE = re.compile(
    r"^\s*['\"]?(?:text|narration_text|narration|spoken)['\"]?\s*:\s*",
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")

# Banned hardcoded placeholder screen strings & recycled tokens (compiled as patterns so
# the banned literals never appear verbatim as UI defaults anywhere in the repo).
_PLACEHOLDER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hardcoded_lockscreen_date", re.compile(r"\b(?:wednesday,?\s+)?dec(?:ember)?\s+10\b", re.IGNORECASE)),
    ("hardcoded_apple_clock", re.compile(r"(?<!\d)9\x3a41(?!\d)")),
    ("recycled_session_id", re.compile(r"9f8e7[0d]6c5b", re.IGNORECASE)),
    ("recycled_jwt_token", re.compile(r"eyJhbG" + r"ciOi", re.IGNORECASE)),
    ("recycled_copying_login", re.compile(r"\bcopying\s+login\b", re.IGNORECASE)),
    ("recycled_meta_cookie", re.compile(r"c_user\s*=\s*10008492014", re.IGNORECASE)),
)


def extract_narration_text(raw: Any) -> tuple[str, str | None]:
    """Safely unwrap narration that an LLM returned as a dict or stringified dict.

    Handles:
      - Plain string: ``"You tap the link."`` -> ``("You tap the link.", None)``
      - Dict: ``{"text": "You tap the link.", "sfx": "phone_buzz"}`` -> ``("You tap the link.", "phone_buzz")``
      - Stringified JSON/Python dict: ``"{'text': '...', 'sfx': 'pop_msg'}"`` -> ``("...", "pop_msg")``
    """
    extracted_sfx: str | None = None
    cur: Any = raw

    for _ in range(3):
        if isinstance(cur, dict):
            sfx_val = cur.get("sfx")
            if isinstance(sfx_val, str) and sfx_val.strip():
                extracted_sfx = sfx_val.strip().lower()
            cur = cur.get("narration_text") or cur.get("narration") or cur.get("text") or ""
            continue
        if isinstance(cur, str):
            stripped = cur.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                parsed: Any = None
                try:
                    parsed = json.loads(stripped)
                except Exception:
                    try:
                        parsed = ast.literal_eval(stripped)
                    except Exception:
                        parsed = None
                if isinstance(parsed, dict):
                    cur = parsed
                    continue
        break

    text = str(cur or "").strip()
    return text, extracted_sfx


def strip_stage_directions(raw: Any) -> str:
    """Strip LLM stage cues, dict wrappers, bracketed notes, and SFX labels at ingestion time.

    Always follow with :func:`assert_tts_clean` before passing text to any TTS synthesizer.
    """
    text, _sfx = extract_narration_text(raw)
    if not text:
        return ""
    out = _STRIP_LEADING_TEXT_KEY_RE.sub("", text)
    out = re.sub(r"\[[^\]]*\]", " ", out)
    out = re.sub(r"\{[^}]*\}", " ", out)
    out = re.sub(r"<[^>]*>", " ", out)
    out = _STRIP_SFX_PHRASE_RE.sub(" ", out)
    out = _SNAKE_SFX_RE.sub(" ", out)
    out = _UPPER_SFX_CUE_RE.sub(" ", out)
    out = _JSON_KEY_PREFIX_RE.sub(" ", out)
    out = re.sub(r"[\[\]{}<>]", " ", out)
    out = _MULTI_SPACE_RE.sub(" ", out).strip()
    return out


def find_tts_markup_leaks(text: str) -> list[str]:
    """Return all detected script markup, JSON keys, brackets, or SFX cue leaks in ``text``."""
    if not isinstance(text, str):
        return [f"non-string narration type ({type(text).__name__})"]
    leaks: list[str] = []
    for label, pattern in (
        ("sfx_token", _SFX_WORD_RE),
        ("json_key_prefix", _JSON_KEY_PREFIX_RE),
        ("square_brackets", _BRACKET_RE),
        ("curly_braces", _BRACE_RE),
        ("angle_brackets", _ANGLE_RE),
        ("sfx_id_token", _SNAKE_SFX_RE),
        ("uppercase_sfx_cue", _UPPER_SFX_CUE_RE),
    ):
        for match in pattern.finditer(text):
            snippet = match.group(0).strip()
            leaks.append(f"{label}:{snippet!r}")
    return leaks


def assert_tts_clean(text: str, *, context: str = "") -> str:
    """Fail fast if ``text`` contains ANY script markup or sound-cue token before TTS."""
    leaks = find_tts_markup_leaks(text)
    if leaks:
        ctx = f" [{context}]" if context else ""
        raise TTSMarkupLeakError(
            f"TTS markup leak detected{ctx}: {', '.join(leaks[:6])} in {text[:160]!r}"
        )
    return text


def find_placeholder_leaks(obj: Any, *, path: str = "root") -> list[str]:
    """Recursively scan a storyboard/screen dict, list, or string for banned placeholder tokens."""
    hits: list[str] = []
    if isinstance(obj, str):
        for label, pattern in _PLACEHOLDER_PATTERNS:
            m = pattern.search(obj)
            if m:
                hits.append(f"{path}: {label} ({m.group(0)!r})")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            child = f"{path}.{k}" if path else str(k)
            hits.extend(find_placeholder_leaks(v, path=child))
    elif isinstance(obj, list | tuple):
        for idx, item in enumerate(obj):
            hits.extend(find_placeholder_leaks(item, path=f"{path}[{idx}]"))
    return hits


def assert_no_placeholders(obj: Any, *, context: str = "") -> None:
    """Raise :class:`PlaceholderScreenError` if any hardcoded placeholder token is present."""
    hits = find_placeholder_leaks(obj, path=context or "storyboard")
    if hits:
        raise PlaceholderScreenError(
            f"Hardcoded placeholder screen/token detected ({len(hits)}): {'; '.join(hits[:6])}"
        )
