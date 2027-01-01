"""Viral 5-beat Director JSON generator using ``gemini-3.8-flash`` (``google-genai`` SDK).

CRITICAL ARCHITECTURE RULE:
  The LLM NEVER generates Three.js, JavaScript, or HTML code. It outputs strictly
  validated JSON matching :class:`src.director.schema.EpisodeDirector`, with
  up to 3 automatic self-correction retries feeding exact Pydantic v2 and
  editorial pacing/compliance validation errors back to Gemini.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from src.audio.pronunciation import PronunciationSanitizer
from src.audio.tts_guard import extract_narration_text, strip_stage_directions
from src.director.archetypes import (
    ARCHETYPE_SPECS,
    OUTRO_INSTRUCTIONS,
    OutroStyle,
    ShortArchetype,
    pick_next_archetype,
    pick_next_outro_style,
)
from src.director.layout_guard import CompositionMode, auto_reframe_shot, validate_storyboard_layout
from src.director.schema import (
    ActorAnim,
    ActorRole,
    ActorSlot,
    AuthorityPersona,
    BeatId,
    CameraMove,
    DeviceUIType,
    EpisodeDirector,
    FaceExpression,
    MusicMood,
    PhoneUI,
    PhoneUIMode,
    PhoneUITemplate,
    PropId,
    ScammerPersona,
    ScreenUIType,
    SetId,
    SfxId,
    VictimPersona,
)
from src.director.style import ATTACKER_POOL_IDS, apply_brand_style, style_qa_report
from src.director.themes import get_theme, pick_next_music_id, pick_next_sfx_pack, pick_next_theme
from src.gemini_keys import get_gemini_api_keys, is_quota_exhausted_error, redact_secrets
from src.ingest.feeds import strip_tracking_params

DEFAULT_DIRECTOR_MODEL = "gemini-3.8-flash"
DIRECTOR_FAILOVER_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-3.5-flash-lite",
)
# google-genai forwards this as the server-side deadline; expanded Pillar 1-3 JSON needs > 45s.
DIRECTOR_TIMEOUT_MS = 180_000
# Calibrated for Kokoro am_michael @ 1.12x (target 28-38s Shorts -> ~75-112 raw words; hard upper bound 142)
MIN_RAW_WORDS = 68
MAX_RAW_WORDS = 142
MAX_SPOKEN_WORDS = 162
MIN_DISTINCT_SETS = 4
MAX_GIANT_PHONE_SHOTS = 14
RECENT_EPISODES_WINDOW = 4

# Rotating narrative formats mapped to Pillar 2 Shorts Storytelling Archetypes
STORY_FORMATS: tuple[str, ...] = tuple(
    f"{spec.id.value}: {spec.hook_rule} | {spec.beat_outline}" for spec in ARCHETYPE_SPECS.values()
)

WEAK_HOOK_PREFIXES: tuple[str, ...] = (
    "today we",
    "today i",
    "according to",
    "in this video",
    "hey guys",
    "welcome back",
    "have you ever wondered",
    "breaking news",
    "hackers deployed",
    "a new report reveals",
    "a new report",
    "security researchers discovered",
    "researchers discovered",
    "cybercriminals have",
)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_URL_STRIP_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_OTP_DIGITS_RE = re.compile(r"\b\d{4,8}\b")
_OFFICIAL_SITE_RE = re.compile(
    r"\b(official website|official site|official domain|official url|verified link|verified site|legitimate site|real site)\b",
    re.IGNORECASE,
)
_FAKE_SITE_RE = re.compile(
    r"\b(fake|spoof|spoofed|clone|cloned|lookalike|phish|phishing|scam|malicious|fraud|imposter|impostor)\b",
    re.IGNORECASE,
)
_COOKIE_TOKEN_RE = re.compile(
    r"\b(cookie|cookies|session|c_user|xs|token|tokens|credential|credentials|password|login|hijack|takeover|account)\b",
    re.IGNORECASE,
)
_CALL_CONTEXT_SETS = frozenset({"split_screen_call"})
_CALL_CONTEXT_ANIMS = frozenset({"answering_call"})
_WIFI_STORY_RE = re.compile(r"\b(wi-?fi|hotspot|wireless|evil twin|router|public network)\b", re.IGNORECASE)
_CALL_STORY_RE = re.compile(
    r"\b(phone call|spoofed call|scam call|bank call|incoming call|caller id|robocall|voicemail|vishing|voice clone|ai voice|hang up|telemarketer)\b",
    re.IGNORECASE,
)
_DARK_FALLBACK_SETS: tuple[str, ...] = (
    "bank_vault",
    "crypto_tunnel",
    "server_rack_room",
    "hacker_den",
    "living_room_night",
)
CORPORATE_JARGON_PHRASES: tuple[str, ...] = (
    "ad utilities",
    "sponsored search result",
    "confidential account login",
    "webview container",
    "malicious webview",
    "verified vendor site",
    "automated store review",
    "browser storage",
    "business analytics tool",
    "threat actor",
    "malicious actor",
    "unauthorized third party",
    "exfiltrat",
    "discontinue unpatched backups",
    "verify domains through independent channels",
    "remediate",
    "mitigate",
    "cyber hygiene",
    "malicious payload delivery",
)
KNOWN_CONSUMER_BRANDS: tuple[str, ...] = (
    "Meta",
    "Facebook",
    "Instagram",
    "WhatsApp",
    "Apple",
    "App Store",
    "iPhone",
    "Google",
    "Gmail",
    "Play Store",
    "Chrome",
    "Android",
    "Microsoft",
    "Windows",
    "Outlook",
    "Amazon",
    "PayPal",
    "Venmo",
    "Zelle",
    "Cash App",
    "Coinbase",
    "Netflix",
    "Spotify",
    "TikTok",
    "LinkedIn",
    "Discord",
    "Telegram",
    "Snapchat",
    "USPS",
    "UPS",
    "FedEx",
    "DHL",
    "Chase",
    "Bank of America",
    "Wells Fargo",
    "IRS",
    "DMV",
    "DocuSign",
    "Dropbox",
    "OpenAI",
    "ChatGPT",
)


def extract_story_brands(headline: str) -> list[str]:
    """Return recognizable consumer brands/platforms mentioned in ``headline`` (order preserved)."""
    found: list[str] = []
    lowered = str(headline or "").lower()
    for brand in KNOWN_CONSUMER_BRANDS:
        if re.search(rf"\b{re.escape(brand.lower())}\b", lowered):
            found.append(brand)
    return found


def make_safe_episode_id(title: str, date_str: str | None = None) -> str:
    """Build a deterministic, path-safe episode_id matching ^[a-z0-9][a-z0-9_-]{2,63}$."""
    prefix = (date_str or datetime.now(tz=UTC).strftime("%Y-%m-%d")).replace("-", "_")
    if not re.match(r"^\d{4}_\d{2}_\d{2}$", prefix):
        prefix = datetime.now(tz=UTC).strftime("%Y_%m_%d")
    slug = _SLUG_RE.sub("_", title.lower()).strip("_")
    slug = slug[:42].rstrip("_") or "scam_alert"
    ep_id = f"{prefix}_{slug}"
    return ep_id[:63].rstrip("_")


def load_recent_set_history(
    drafts_dir: Path,
    published_dir: Path,
) -> tuple[str | None, list[str]]:
    """Return opening set_id and top sets of the most recent episode to avoid visual repetition."""
    recent = load_recent_visual_history(drafts_dir, published_dir, window=1)
    return recent["opening_set"], recent["top_sets"]


def load_recent_visual_history(
    drafts_dir: Path,
    published_dir: Path,
    *,
    window: int = RECENT_EPISODES_WINDOW,
) -> dict[str, Any]:
    """Summarize the last ``window`` episodes: opening set, overused sets and personas already cast."""
    files: list[Path] = []
    for folder in (drafts_dir, published_dir):
        if folder.is_dir():
            files.extend(folder.glob("*.json"))
    latest = sorted(files, key=lambda p: p.name, reverse=True)[: max(1, window)]
    opening_set: str | None = None
    counts: dict[str, int] = {}
    latest_counts: dict[str, int] = {}
    personas: dict[str, list[str]] = {"victim": [], "scammer": [], "authority": []}
    for idx, path in enumerate(latest):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        shots = data.get("shots") or []
        if idx == 0 and shots:
            opening_set = str(shots[0].get("set_id") or "") or None
        for s in shots:
            sid = str(s.get("set_id") or "")
            if sid:
                counts[sid] = counts.get(sid, 0) + 1
                if idx == 0:
                    latest_counts[sid] = latest_counts.get(sid, 0) + 1
        for role in personas:
            val = data.get(f"{role}_persona")
            if isinstance(val, str) and val and val not in personas[role]:
                personas[role].append(val)
    top_sets = [k for k, _ in sorted(latest_counts.items(), key=lambda kv: kv[1], reverse=True)[:3]]
    overused = [k for k, v in sorted(counts.items(), key=lambda kv: kv[1], reverse=True) if v >= 2 * len(latest)][:4]
    fresh = [s.value for s in SetId if s.value not in counts and s.value != "giant_phone_ui"]
    return {
        "opening_set": opening_set,
        "top_sets": top_sets,
        "overused_sets": overused,
        "fresh_sets": fresh,
        "recent_personas": personas,
    }


def pick_story_format(episode_id: str) -> str:
    """Deterministic per-episode narrative format (stable across processes, unlike hash())."""
    return STORY_FORMATS[sum(episode_id.encode("utf-8")) % len(STORY_FORMATS)]


def _build_director_prompt(
    story: dict[str, Any],
    *,
    episode_id: str,
    avoid_opening_set: str | None,
    recent_top_sets: list[str],
    feedback_errors: list[str] | None = None,
    recent_history: dict[str, Any] | None = None,
    archetype: ShortArchetype | None = None,
    theme_id: str | None = None,
    music_id: str | None = None,
    sfx_pack: str | None = None,
    outro_style: OutroStyle | None = None,
    companion_longform: dict[str, Any] | None = None,
) -> str:
    chosen_arch = ARCHETYPE_SPECS[archetype] if archetype else pick_next_archetype([], seed_key=episode_id)
    chosen_outro = outro_style or pick_next_outro_style([], seed_key=episode_id)
    chosen_theme = theme_id or pick_next_theme([], seed_key=episode_id)["theme_id"]
    chosen_music = music_id or pick_next_music_id([], seed_key=episode_id)
    chosen_sfx_pack = sfx_pack or pick_next_sfx_pack([], seed_key=episode_id)

    enum_block = (
        f"- set_id ({len(SetId)} exact values): {[e.value for e in SetId]}\n"
        f"- composition_mode (3 exact values — Pillar 1 screen-first hierarchy): {[e.value for e in CompositionMode]}\n"
        f"- ui_type (6 context-matched device mockups): {[e.value for e in DeviceUIType]}\n"
        f"- camera_move (7 exact values): {[e.value for e in CameraMove]}\n"
        f"- beat (5 exact values): {[e.value for e in BeatId]}\n"
        f"- actor.role ({len(ActorRole)} exact values): {[e.value for e in ActorRole]}\n"
        f"- actor.slot (3 exact values, UNIQUE per shot): {[e.value for e in ActorSlot]}\n"
        f"- actor.face ({len(FaceExpression)} exact values): {[e.value for e in FaceExpression]}\n"
        f"- actor.anim ({len(ActorAnim)} exact values): {[e.value for e in ActorAnim]}\n"
        '- actor.accessory (optional, usually omit): ["none", "hoodie", "glasses", "cap", "badge", "headset"] or null\n'
        f"- victim_persona: {[e.value for e in VictimPersona]}\n"
        f"- scammer_persona (pick ONE of the 4 brand attacker archetypes): {list(ATTACKER_POOL_IDS)}\n"
        f"- authority_persona: {[e.value for e in AuthorityPersona]}\n"
        f"- screen_ui.type: {[e.value for e in ScreenUIType]}\n"
        f"- phone_ui.template: {[e.value for e in PhoneUITemplate]}; "
        f"phone_ui.mode: {[e.value for e in PhoneUIMode]}; phone_ui.flag: ['sender', 'url', 'amount', 'body'] or null\n"
        f"- props (0-4 items): {[e.value for e in PropId]}\n"
        f"- sfx (10 exact values — NEVER put sfx tokens inside narration_text!): {[e.value for e in SfxId]}\n"
        f"- music_mood (4 exact values): {[e.value for e in MusicMood]}\n"
    )

    variety_note = ""
    if avoid_opening_set:
        variety_note = (
            f"\nANTI-REPETITION RULE: The previous episode opened on set_id='{avoid_opening_set}' "
            f"(heavy sets: {recent_top_sets}). Vary your visual framing and sets.\n"
        )
    if recent_history:
        overused = recent_history.get("overused_sets") or []
        fresh = recent_history.get("fresh_sets") or []
        if overused:
            variety_note += f"- OVERUSED LATELY: {overused}. Minimize reuse unless essential.\n"
        if fresh:
            variety_note += f"- FRESH SETS available: {fresh}.\n"

    companion_note = ""
    if companion_longform and companion_longform.get("youtube_video_id"):
        companion_note = (
            f"\nCOMPANION FUNNEL ANGLE: Cover a fresh standalone sub-angle connected to our recent deep dive "
            f"'{companion_longform.get('headline', '')}' (full episode ID: {companion_longform['youtube_video_id']}). "
            "Write a completely fresh standalone hook and script — never recycle lines.\n"
        )

    retry_block = ""
    if feedback_errors:
        joined = "\n".join(f"  * {err}" for err in feedback_errors[:12])
        retry_block = (
            "\nCRITICAL — YOUR PREVIOUS JSON FAILED VALIDATION. FIX EVERY SINGLE ISSUE BELOW:\n"
            f"{joined}\n"
        )

    article_excerpt = str(story.get("article_text") or story.get("summary") or "")[:3600]
    source_name = str(story.get("source_name") or "Primary Security Alert")
    source_url = str(story.get("url") or "")
    pub_date = str(story.get("published_date") or datetime.now(tz=UTC).strftime("%Y-%m-%d"))[:10]
    headline = str(story.get("title") or "")
    required_brands = extract_story_brands(headline)
    brand_rule = ""
    if required_brands:
        brand_rule = (
            f"- MANDATORY REAL BRAND NAMES: Name the recognizable consumer brands out loud — {required_brands}! "
            "Say at least one in Shots 1-3 and name the real app/setting in the defense beat.\n"
        )

    return (
        "You are the showrunner and visual director for TrapBlock — a screen-first, high-retention "
        "consumer cybersecurity Shorts & Reels channel.\n"
        "NEVER write Three.js, JavaScript, HTML, or CSS code. Output ONLY ONE strict JSON object.\n\n"
        "=== PILLAR 0: STRICT TTS HYGIENE & REAL PAYLOADS (CRITICAL) ===\n"
        "- narration_text MUST contain ONLY clean spoken English words! NEVER put 'sfx', 'text:', '[...]', "
        "'{...}', '<...>', or sound-cue tokens (like phone_buzz, pop_msg, whoosh) inside narration_text.\n"
        "- EVERY device screen MUST contain real, topic-specific payload text, domains, settings, or terminal lines. "
        "NEVER use generic lockscreens, stock Apple clocks, or recycled fake session tokens.\n\n"
        "=== PILLAR 1: SCREEN-FIRST VISUAL HIERARCHY (80% SCREEN HERO / 20% CHARACTER) ===\n"
        "- ZERO OCCLUSION: NEVER place any 3D character in front of, overlapping, or obstructing a phone/laptop screen. "
        "NEVER place a readable phone screen behind a character.\n"
        "- SCREEN_FULL_HERO (MINIMUM 65-75% of total runtime): actors=[] ALWAYS, with active topic-specific phone_ui or screen_ui "
        "filling 75-85% of the mobile safe viewport (animated zoom, spotlight dim, highlight boxes on the real red flag).\n"
        "- SPLIT_STACK_VERTICAL (optional): top 70% crisp device UI, bottom 30% non-overlapping corner character badge (max 1 actor).\n"
        "- CHARACTER_CUTAWAY (MAX 20% of total duration, STRICTLY <= 2.5s per cut, MAX 6 spoken words): brief reaction/transition ONLY with "
        "screen_ui=null and phone_ui=null.\n"
        "- Do NOT force the white-suit host onto the ending — end on the clearest visual fix or screen payoff!\n\n"
        "=== PILLAR 2: STORYTELLING ARCHETYPE & CONTEXT-MATCHED UI ===\n"
        f"- ASSIGNED ARCHETYPE: {chosen_arch.id.value} ({chosen_arch.label})\n"
        f"  Hook Rule: {chosen_arch.hook_rule}\n"
        f"  Beat Arc: {chosen_arch.beat_outline}\n"
        f"  Visual Direction: {chosen_arch.visual_direction}\n"
        f"  Preferred ui_type values: {list(chosen_arch.preferred_ui_types)}\n"
        f"- ASSIGNED THEME / AUDIO: theme_id='{chosen_theme}', music_id='{chosen_music}', sfx_pack='{chosen_sfx_pack}'.\n"
        f"- ASSIGNED OUTRO MECHANIC ({chosen_outro.value}): {OUTRO_INSTRUCTIONS[chosen_outro]}\n"
        "- DO NOT use the tired 'Freeze!' + record_scratch cliché at second 31.\n"
        "- CONTEXT-MATCHED ui_type (STRICT): Match ui_type to the ACTUAL exploit:\n"
        "  * sms_chat -> iMessage / Android SMS / WhatsApp phishing\n"
        "  * browser_phish -> mobile/desktop browser with zoomed typosquatted URL bar + fake login/checkout\n"
        "  * os_settings -> iOS/Android Settings menus, toggles, update alerts, permission prompts (NEVER put OS settings in SMS/CVV bubbles!)\n"
        "  * app_store_clone -> App Store / Play Store listing highlighting Sponsored fake ad & developer mismatch\n"
        "  * terminal_code -> dark CLI / Git repo / SQLite / API leak with syntax-highlighted malicious line in payload_lines\n"
        "  * bank_wallet_alert -> realistic transfer alert / card freeze / wallet approval notification\n\n"
        "=== PILLAR 3: VIRAL RETENTION, GRADE-6 VOICE & NON-TEMPLATED METADATA ===\n"
        f"{brand_rule}"
        "- 0-3 SECOND VISUAL HOOK: Shot 1 MUST display a recognizable real-world UI trigger (SCREEN_FULL_HERO) paired with a "
        "<10-word spoken curiosity-gap hook. BANNED news-anchor intros: 'Hackers deployed...', 'A new report reveals...', "
        "'Security researchers discovered...', 'Today we...', 'According to...', 'In this video...'.\n"
        "- CONVERSATIONAL GRADE-6 SCRIPT: Active voice, 6-12 word average sentences, write like a sharp security engineer "
        "warning a friend. BANNED corporate/compliance jargon: 'discontinue unpatched backups', 'verify domains through "
        "independent channels', 'remediate', 'mitigate', 'threat actor', 'exfiltrate', 'webview container', 'ad utilities'.\n"
        "- TARGET 28-38 SECONDS: 16 to 19 brisk shots (1.5-2.5s visual state changes), 75 to 108 total narration words.\n"
        "- DE-TEMPLATIZED TITLE (<= 58 chars): NEVER start with a number (BAN '1 Apple Backup Bug...', '1 North Korean Scam...'), "
        "NEVER use 'X Traps That Steal...', NO '#Shorts', NO '(+4)', NO URLs.\n"
        "- UNIQUE NATURAL DESCRIPTION (250-700 chars, ZERO URLs): Write a fresh, natural 2-3 sentence summary tailored to THIS "
        "exact threat (NEVER use copy-pasted 'How it worked: 1. 2. 3.' or 'Subscribe to TrapBlock...' boilerplate!), "
        f"ending with plain-text 'Sources: {source_name}'.\n"
        "- PLATFORM-NATIVE INSTAGRAM CAPTION ('instagram_caption'): Punchy IG Reels caption written natively for Instagram "
        "(ZERO '#shorts', ZERO YouTube CTAs like 'subscribe' or 'link in description'), ending with 3-5 targeted hashtags.\n"
        f"{variety_note}{companion_note}\n"
        "=== EXACT ALLOWED ENUMS (extra='forbid') ===\n"
        f"{enum_block}\n"
        "=== REQUIRED TOP-LEVEL JSON KEYS ===\n"
        "schema_version ('1.0.0'), episode_id, source_url, source_name, published_date (YYYY-MM-DD), "
        "verified_facts (EXACTLY 3 strings), title (<= 58 chars, NO leading digit), description (with 'Sources: ...' and ZERO URLs), "
        "instagram_caption, pinned_comment, tags (8-14 lowercase search terms, NO '#Shorts'), entity_tags, threat_level (1-10), "
        "thumbnail_text (2-5 punchy words naming the exact fraud, e.g. 'FAKE CRUISE EMAIL', 'SPOOFED BANK OTP' — NEVER generic 'SCAM ALERT'), "
        "thumbnail_badge (2-3 word fraud type pill, e.g. 'PHISHING SCAM', 'OTP FRAUD', 'FAKE APP SCAM'), "
        "thumbnail_subtext (3-7 word specific giveaway/red flag, e.g. 'STOLEN BOOKING DATA TRAP', bare domains only, NO http:// or https://), "
        "hook_visual_match_check, loop_bridge_note, victim_persona, scammer_persona, authority_persona, "
        f"archetype ('{chosen_arch.id.value}'), theme_id ('{chosen_theme}'), music_id ('{chosen_music}'), "
        f"sfx_pack ('{chosen_sfx_pack}'), outro_style ('{chosen_outro.value}'), shots[].\n"
        "Each shot keys: shot_id, beat, narration_text, duration_sec, set_id, camera_move, composition_mode, ui_type, "
        "dual_view_role (optional: 'victim'|'hacker'), actors, screen_ui, phone_ui, props, sfx, music_mood, hud_label.\n"
        "Exact screen_ui keys (use bare domains with NO http:// or https://): "
        "type (from screen_ui.type), header (REQUIRED 1-80 chars), body (REQUIRED 1-280 chars), "
        "highlight_red_text (opt), badge_text (opt), payload_lines (opt list of <=6 lines), "
        "amount_start (opt), amount_end (opt).\n"
        "Exact phone_ui keys (use bare domains with NO http:// or https://): "
        "template (from phone_ui.template), mode, sender, body, url, amount, stamp, highlight, flag, items (<=4).\n"
        "hook_visual_match_check MUST be a descriptive string (10+ chars explaining Shot 1 UI vs hook, NOT a boolean).\n"
        f"Use exact episode_id='{episode_id}', source_url='{source_url}', source_name='{source_name}', published_date='{pub_date}'.\n"
        f"{retry_block}\n"
        "=== VERIFIED PRIMARY SOURCE ARTICLE ===\n"
        f"Source: {source_name}\n"
        f"Date: {pub_date}\n"
        f"Headline: {headline}\n"
        f"Consumer Reframe: {story.get('consumer_impact_reframe', '')}\n"
        f"Suggested Hook Angle: {story.get('suggested_hook_angle', '')}\n"
        f"Article Content:\n{article_excerpt}\n"
    )


def _strip_json_fences(raw_text: str) -> dict[str, Any]:
    cleaned = str(raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object from Gemini director, got {type(parsed).__name__}")
    return parsed


def _repair_short_cast(set_id: str, actors: list[Any]) -> list[dict[str, Any]]:
    """Host only in host_studio (alone, centred); split screens always bind both halves."""
    clean = [dict(a) for a in actors if isinstance(a, dict)]
    if set_id == "giant_phone_ui":
        return []
    if set_id == "host_studio":
        src = next((a for a in clean if a.get("role") == "host"), {})
        return [{"role": "host", "slot": "center", "face": src.get("face") or "calm", "anim": src.get("anim") or "pointing"}]
    for a in clean:
        if a.get("role") == "host":
            a["role"] = "authority"
    if set_id == "split_screen_call":
        by_slot = {a.get("slot"): a for a in clean}
        center = by_slot.pop("center", None)
        if center is not None:
            want = "right" if center.get("role") == "scammer" else "left"
            if want in by_slot:
                want = "left" if want == "right" else "right"
            if want not in by_slot:
                by_slot[want] = {**center, "slot": want}
        by_slot.setdefault("left", {"role": "victim", "slot": "left", "face": "suspicious", "anim": "answering_call"})
        by_slot.setdefault("right", {"role": "scammer", "slot": "right", "face": "evil_grin", "anim": "answering_call"})
        clean = [by_slot["left"], by_slot["right"]]
    return clean


_SFX_ALIAS_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("ping", "alert", "notif"), "alarm_ping"),
    (("buzz", "vibrate", "ring"), "phone_buzz"),
    (("pop", "msg", "message", "click", "tap", "chime"), "pop_msg"),
    (("type", "typing", "key"), "typing_fast"),
    (("cash", "coin", "money", "drain"), "cash_drain"),
    (("glitch", "zap", "error", "static"), "glitch_zap"),
    (("scratch", "record"), "record_scratch"),
    (("boom", "impact", "thud", "drop", "hit"), "bass_drop"),
    (("whoosh", "swoosh", "swipe", "zoom"), "whoosh"),
)


def _normalize_sfx(raw_sfx: Any, valid_sfx: set[str]) -> str:
    """Coerce LLM-invented SFX names into valid SfxId values (or 'none')."""
    if raw_sfx is None:
        return "none"
    slug = str(raw_sfx).strip().lower().replace("-", "_").replace(" ", "_")
    if slug in valid_sfx:
        return slug
    for needles, target in _SFX_ALIAS_RULES:
        if any(needle in slug for needle in needles):
            return target
    return "none"


def _strip_url_scheme(text: str) -> str:
    """Remove literal http(s):// schemes while preserving bare domains for on-screen UI."""
    return re.sub(r"https?://", "", text, flags=re.IGNORECASE).strip()


def _clean_phone_ui(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Sanitize an LLM-authored phone_ui object; returns None when it cannot be made valid."""
    limits = {"sender": 48, "body": 220, "url": 60, "amount": 20, "stamp": 18, "highlight": 60}
    ui: dict[str, Any] = {}
    template = str(raw.get("template") or "").strip().lower()
    if template not in {e.value for e in PhoneUITemplate}:
        return None
    ui["template"] = template
    mode = str(raw.get("mode") or "pip").strip().lower()
    ui["mode"] = mode if mode in {e.value for e in PhoneUIMode} else "pip"
    for key, limit in limits.items():
        val = raw.get(key)
        if isinstance(val, int | float) and not isinstance(val, bool):
            val = str(val)
        if isinstance(val, str) and val.strip():
            text = val.strip()
            if key in ("url", "sender", "body", "highlight"):
                text = _strip_url_scheme(text)
            if text:
                ui[key] = text[:limit]
    if isinstance(raw.get("items"), list):
        ui["items"] = [cleaned[:40] for i in raw["items"] if (cleaned := _strip_url_scheme(str(i)))][:4]
    flag = str(raw.get("flag") or "").strip().lower()
    if flag in ("sender", "url", "amount", "body") and template != "defense_action":
        present = {
            "sender": bool(ui.get("sender")),
            "url": bool(ui.get("url")),
            "amount": bool(ui.get("amount")),
            "body": bool(ui.get("highlight") and ui.get("body") and ui["highlight"].lower() in ui["body"].lower()),
        }
        if present[flag]:
            ui["flag"] = flag
    try:
        return PhoneUI.model_validate(ui).model_dump(mode="json")
    except ValidationError:
        return None


def _normalize_candidate_payload(
    raw: dict[str, Any],
    *,
    episode_id: str,
    source_url: str,
    source_name: str,
    published_date: str,
    fallback_entity_tags: list[str],
    story_context: str = "",
) -> dict[str, Any]:
    """Enforce ground-truth citation metadata and scrub accidental tracking URLs/extra keys."""
    allowed_top = {
        "schema_version",
        "episode_id",
        "source_url",
        "source_name",
        "published_date",
        "verified_facts",
        "title",
        "description",
        "pinned_comment",
        "tags",
        "entity_tags",
        "threat_level",
        "hook_visual_match_check",
        "loop_bridge_note",
        "victim_persona",
        "scammer_persona",
        "authority_persona",
        "archetype",
        "theme_id",
        "music_id",
        "sfx_pack",
        "outro_style",
        "instagram_caption",
        "parent_longform_youtube_id",
        "thumbnail_text",
        "thumbnail_badge",
        "thumbnail_subtext",
        "shots",
    }
    data = {k: v for k, v in raw.items() if k in allowed_top}
    for key, enum_cls in (
        ("victim_persona", VictimPersona),
        ("scammer_persona", ScammerPersona),
        ("authority_persona", AuthorityPersona),
    ):
        val = data.get(key)
        norm_val = str(val).strip().lower().replace(" ", "_").replace("-", "_") if isinstance(val, str) else None
        data[key] = norm_val if norm_val in {e.value for e in enum_cls} else None
    data["schema_version"] = "1.0.0"
    data["episode_id"] = episode_id
    data["source_url"] = strip_tracking_params(source_url)
    data["source_name"] = source_name.strip()[:80]
    if re.match(r"^\d{4}-\d{2}-\d{2}$", published_date):
        data["published_date"] = published_date

    # Sanitize description strictly: strip any accidental URL and guarantee plain-text Sources credit
    desc = _URL_STRIP_RE.sub("", str(data.get("description") or "")).strip()
    desc = re.sub(r"\s{2,}", " ", desc)
    if "Sources:" not in desc:
        desc = f"{desc.rstrip('.')}." if desc else "Dramatized real-world consumer security warning."
        desc = f"{desc} Sources: {data['source_name']}"
    data["description"] = desc[:980]

    hv = data.get("hook_visual_match_check")
    if not isinstance(hv, str) or len(hv.strip()) < 10:
        data["hook_visual_match_check"] = (
            "Shot 1 displays the topic-specific red-flag UI matching the opening spoken hook."
        )

    for thumb_key, limit in (("thumbnail_text", 32), ("thumbnail_badge", 22), ("thumbnail_subtext", 48)):
        raw_t = data.get(thumb_key)
        if isinstance(raw_t, str):
            cleaned_t = _strip_url_scheme(raw_t).lstrip("#").strip()[:limit].strip()
            data[thumb_key] = cleaned_t or None
        elif raw_t is not None:
            data[thumb_key] = None

    # Trim accidental #Shorts from tags
    if isinstance(data.get("tags"), list):
        cleaned_tags = [
            str(t).strip().lstrip("#")[:40]
            for t in data["tags"]
            if str(t).strip() and "shorts" not in str(t).lower()
        ]
        if len(cleaned_tags) < 3:
            cleaned_tags.extend(["scam alert", "cybersecurity", "consumer warning"])
        data["tags"] = cleaned_tags[:15]

    if not data.get("entity_tags") and fallback_entity_tags:
        data["entity_tags"] = fallback_entity_tags[:10]

    # Clamp shot numeric defaults and strip unknown keys inside shots/actors/screen_ui
    allowed_shot = {
        "shot_id", "beat", "narration_text", "duration_sec", "actual_duration_sec",
        "set_id", "camera_move", "composition_mode", "ui_type", "dual_view_role",
        "actors", "screen_ui", "phone_ui", "props", "sfx", "music_mood", "hud_label",
    }
    allowed_actor = {"role", "slot", "face", "anim", "accessory", "color_hex"}
    allowed_ui = {
        "type", "header", "body", "highlight_red_text", "badge_text", "amount_start", "amount_end",
        "payload_lines", "toggle_state", "developer_name", "is_sponsored", "clock_text",
    }
    if isinstance(data.get("shots"), list):
        norm_shots = []
        valid_sfx = {e.value for e in SfxId}
        for idx, shot in enumerate(data["shots"], start=1):
            if not isinstance(shot, dict):
                continue
            s = {k: v for k, v in shot.items() if k in allowed_shot}
            s["shot_id"] = idx
            # Pillar 0: unwrap dict/JSON narration and strip any stray stage directions or SFX cues
            raw_nar = shot.get("narration_text") if "narration_text" in shot else (shot.get("narration") or shot.get("text"))
            clean_nar, extracted_sfx = extract_narration_text(raw_nar)
            s["narration_text"] = strip_stage_directions(clean_nar)
            if extracted_sfx and extracted_sfx in valid_sfx and (not s.get("sfx") or s.get("sfx") == "none"):
                s["sfx"] = extracted_sfx
            elif "sfx" in s:
                s["sfx"] = _normalize_sfx(s.get("sfx"), valid_sfx)
            if isinstance(s.get("duration_sec"), int | float):
                s["duration_sec"] = max(1.2, min(3.0, round(float(s["duration_sec"]), 2)))
            else:
                s["duration_sec"] = 2.2
            if isinstance(s.get("hud_label"), str):
                trimmed_hud = _strip_url_scheme(s["hud_label"])[:48]
                s["hud_label"] = trimmed_hud or None
            if isinstance(s.get("actors"), list):
                s["actors"] = [
                    {k: v for k, v in a.items() if k in allowed_actor}
                    for a in s["actors"][:3]
                    if isinstance(a, dict)
                ]
            if isinstance(s.get("screen_ui"), dict):
                raw_ui = s["screen_ui"]
                ui = {k: v for k, v in raw_ui.items() if k in allowed_ui}
                if not isinstance(ui.get("header"), str) or not ui["header"].strip():
                    for alias in ("title", "sender", "subject", "heading", "app_name", "domain", "url"):
                        val = raw_ui.get(alias)
                        if isinstance(val, str) and val.strip():
                            ui["header"] = val
                            break
                if not isinstance(ui.get("body"), str) or not ui["body"].strip():
                    for alias in ("text", "message", "content", "description", "subtitle", "url"):
                        val = raw_ui.get(alias)
                        if isinstance(val, str) and val.strip():
                            ui["body"] = val
                            break
                    if (not isinstance(ui.get("body"), str) or not ui["body"].strip()) and isinstance(
                        raw_ui.get("payload_lines"), list
                    ):
                        joined_lines = " | ".join(
                            str(x).strip() for x in raw_ui["payload_lines"][:2] if str(x).strip()
                        )
                        if joined_lines:
                            ui["body"] = joined_lines
                    if (
                        (not isinstance(ui.get("body"), str) or not ui["body"].strip())
                        and isinstance(ui.get("highlight_red_text"), str)
                        and ui["highlight_red_text"].strip()
                    ):
                        ui["body"] = ui["highlight_red_text"]
                if (not isinstance(ui.get("header"), str) or not ui["header"].strip()) and any(
                    bool(ui.get(k)) for k in ("body", "payload_lines", "highlight_red_text")
                ):
                    fallback_hdr = s.get("hud_label") or data.get("title")
                    if isinstance(fallback_hdr, str) and fallback_hdr.strip():
                        ui["header"] = fallback_hdr
                valid_screen_ui_types = {e.value for e in ScreenUIType}
                if str(ui.get("type") or "").strip().lower() not in valid_screen_ui_types:
                    shot_ui_type = str(s.get("ui_type") or "").strip().lower()
                    ui["type"] = shot_ui_type if shot_ui_type in valid_screen_ui_types else "alert_report"
                if isinstance(ui.get("header"), str):
                    ui["header"] = _strip_url_scheme(ui["header"])[:80]
                if isinstance(ui.get("body"), str):
                    ui["body"] = _strip_url_scheme(ui["body"])[:280]
                if isinstance(ui.get("highlight_red_text"), str):
                    ui["highlight_red_text"] = _strip_url_scheme(ui["highlight_red_text"])[:120] or None
                if isinstance(ui.get("badge_text"), str):
                    ui["badge_text"] = _strip_url_scheme(ui["badge_text"])[:36] or None
                if isinstance(ui.get("payload_lines"), list):
                    cleaned_lines: list[Any] = []
                    for line in ui["payload_lines"]:
                        if isinstance(line, str):
                            stripped_line = _strip_url_scheme(line)[:120]
                            if stripped_line:
                                cleaned_lines.append(stripped_line)
                        else:
                            cleaned_lines.append(line)
                    ui["payload_lines"] = cleaned_lines
                for amt_key in ("amount_start", "amount_end"):
                    raw_amt = ui.get(amt_key)
                    if isinstance(raw_amt, str):
                        cleaned_num = re.sub(r"[^0-9.-]+", "", raw_amt)
                        try:
                            ui[amt_key] = float(cleaned_num) if cleaned_num else None
                        except ValueError:
                            ui[amt_key] = None

                # Semantic ScreenUI self-healing for known template mismatches
                ui_type = str(ui.get("type") or "")
                combined_ui = " ".join(
                    str(v)
                    for v in (
                        ui.get("header"),
                        ui.get("body"),
                        ui.get("highlight_red_text"),
                        ui.get("badge_text"),
                        s.get("hud_label"),
                    )
                    if v
                )
                if (
                    ui_type == "phishing_url"
                    and _OFFICIAL_SITE_RE.search(combined_ui)
                    and not _FAKE_SITE_RE.search(combined_ui)
                ):
                    ui["type"] = "safe_verified_site"
                    ui.setdefault("badge_text", "OFFICIAL VERIFIED SITE")
                elif ui_type == "otp_alert" and not _OTP_DIGITS_RE.search(
                    f"{ui.get('highlight_red_text') or ''} {ui.get('body') or ''}"
                ):
                    ui["type"] = "alert_report"
                elif ui_type == "crypto_drain":
                    amt_s = ui.get("amount_start")
                    if not isinstance(amt_s, int | float) or amt_s < 10.0:
                        ui["type"] = "cookie_hijack" if _COOKIE_TOKEN_RE.search(combined_ui) else "alert_report"
                        ui["amount_start"] = None
                        ui["amount_end"] = None
                elif ui_type == "bank_balance":
                    amt_s = ui.get("amount_start")
                    amt_e = ui.get("amount_end")
                    if (
                        isinstance(amt_s, int | float)
                        and 0.0 < amt_s < 10.0
                        and amt_e == 0.0
                        and _COOKIE_TOKEN_RE.search(combined_ui)
                    ):
                        ui["type"] = "cookie_hijack"
                        ui["amount_start"] = None
                        ui["amount_end"] = None
                if (not ui.get("header") or not ui.get("body")) and isinstance(s.get("phone_ui"), dict):
                    s["screen_ui"] = None
                else:
                    s["screen_ui"] = ui

            if isinstance(s.get("phone_ui"), dict):
                s["phone_ui"] = _clean_phone_ui(s["phone_ui"])
            else:
                s.pop("phone_ui", None)

            # Never use phone_close_up when no screen_ui exists (avoids zooming into actor foreheads)
            if s.get("camera_move") == "phone_close_up" and not s.get("screen_ui"):
                s["camera_move"] = "dramatic_zoom"

            # Keep giant_phone_ui unobstructed and decluttered
            if s.get("set_id") == "giant_phone_ui":
                s["actors"] = []
                if isinstance(s.get("props"), list):
                    s["props"] = s["props"][:2]
            elif isinstance(s.get("props"), list):
                s["props"] = s["props"][:4]
            s["actors"] = _repair_short_cast(str(s.get("set_id") or ""), s.get("actors") or [])
            if s.get("composition_mode") in {m.value for m in CompositionMode}:
                s, _ = auto_reframe_shot(s)
            norm_shots.append(s)

        # Strip unrelated call/Wi-Fi templates, scam lock_icon, and cute calm scammer face
        narration_blob = " ".join(
            str(item.get("narration_text") or "") for item in norm_shots
        )
        full_context = f"{story_context} {data.get('description', '')} {narration_blob}"
        story_has_wifi = bool(_WIFI_STORY_RE.search(full_context))
        story_has_call = bool(_CALL_STORY_RE.search(full_context))
        used_sets = {str(item.get("set_id") or "") for item in norm_shots}
        fallback_set = next(
            (cand for cand in _DARK_FALLBACK_SETS if cand not in used_sets),
            "bank_vault",
        )
        for s in norm_shots:
            props = s.get("props")
            if isinstance(props, list):
                if not story_has_wifi and "wifi_waves" in props:
                    props = [p for p in props if p != "wifi_waves"]
                ui_obj = s.get("screen_ui")
                if isinstance(ui_obj, dict) and "lock_icon" in props:
                    ui_t = str(ui_obj.get("type") or "")
                    ui_txt = " ".join(
                        str(v)
                        for v in (ui_obj.get("header"), ui_obj.get("body"), ui_obj.get("badge_text"))
                        if v
                    )
                    is_scam_card = (
                        ui_t in ("phishing_url", "cookie_hijack")
                        or (
                            ui_t == "app_store_listing"
                            and (s.get("beat") != "twist_defense" or bool(_FAKE_SITE_RE.search(ui_txt)))
                        )
                    )
                    if is_scam_card:
                        props = ["warning_stamp" if p == "lock_icon" else p for p in props]
                # Deduplicate while preserving order
                dedup_props: list[str] = []
                for p in props:
                    if p not in dedup_props:
                        dedup_props.append(p)
                s["props"] = dedup_props
            if not story_has_call:
                if s.get("set_id") == "split_screen_call":
                    s["set_id"] = fallback_set
                    used_sets.add(fallback_set)
                    fallback_set = next(
                        (cand for cand in _DARK_FALLBACK_SETS if cand not in used_sets),
                        "server_rack_room",
                    )
                for a in s.get("actors") or []:
                    if a.get("anim") == "answering_call":
                        a["anim"] = "staring_at_phone"
            for a in s.get("actors") or []:
                if a.get("role") == "scammer" and a.get("face") == "calm":
                    a["face"] = "evil_grin"

        # Lock role accessory & color_hex continuity so glasses/hoodies never vanish mid-episode
        role_primary_acc: dict[str, str] = {}
        role_primary_color: dict[str, str] = {}
        for s in norm_shots:
            is_call_shot = s.get("set_id") in _CALL_CONTEXT_SETS
            for a in s.get("actors") or []:
                role = a.get("role")
                if not isinstance(role, str):
                    continue
                acc = a.get("accessory")
                is_call_actor = is_call_shot or a.get("anim") in _CALL_CONTEXT_ANIMS
                if (
                    role not in role_primary_acc
                    and isinstance(acc, str)
                    and acc not in ("", "none")
                    and not (acc == "headset" and is_call_actor)
                ):
                    role_primary_acc[role] = acc
                color = a.get("color_hex")
                if role not in role_primary_color and isinstance(color, str) and color:
                    role_primary_color[role] = color

        for s in norm_shots:
            is_call_shot = s.get("set_id") in _CALL_CONTEXT_SETS
            for a in s.get("actors") or []:
                role = a.get("role")
                if not isinstance(role, str):
                    continue
                if role in role_primary_acc:
                    acc = a.get("accessory")
                    is_call_actor = is_call_shot or a.get("anim") in _CALL_CONTEXT_ANIMS
                    if not (acc == "headset" and is_call_actor):
                        a["accessory"] = role_primary_acc[role]
                if role in role_primary_color and not a.get("color_hex"):
                    a["color_hex"] = role_primary_color[role]

        data["shots"] = norm_shots

    if isinstance(data.get("loop_bridge_note"), str):
        data["loop_bridge_note"] = data["loop_bridge_note"].strip()[:200] or None
    if isinstance(data.get("hook_visual_match_check"), str):
        data["hook_visual_match_check"] = data["hook_visual_match_check"].strip()[:300]
    if isinstance(data.get("pinned_comment"), str):
        data["pinned_comment"] = data["pinned_comment"].strip()[:280] or None

    return data


def check_editorial_quality(
    episode: EpisodeDirector,
    sanitizer: PronunciationSanitizer,
    *,
    avoid_opening_set: str | None = None,
    required_brands: list[str] | None = None,
) -> list[str]:
    """Return editorial pacing/variety issues beyond core Pydantic v2 schema checks."""
    errors: list[str] = []
    raw_words = episode.total_word_count()
    if raw_words < MIN_RAW_WORDS:
        errors.append(
            f"Total narration too short ({raw_words} words < {MIN_RAW_WORDS}); expand slightly to hit 42-48s."
        )
    if raw_words > MAX_RAW_WORDS:
        errors.append(
            f"Total narration too long ({raw_words} words > {MAX_RAW_WORDS}); tighten each shot to 6-8 words so TTS stays under 55s."
        )

    spoken_words = sum(len(sanitizer.sanitize(s.narration_text).split()) for s in episode.shots)
    if spoken_words > MAX_SPOKEN_WORDS:
        errors.append(
            f"Expanded TTS spoken word count too long ({spoken_words} > {MAX_SPOKEN_WORDS}); shorten acronyms/numbers or trim a few filler words."
        )

    distinct_sets = episode.distinct_sets()
    if len(distinct_sets) < MIN_DISTINCT_SETS:
        errors.append(
            f"Use at least {MIN_DISTINCT_SETS} distinct set_id values for strong visual variety (got {len(distinct_sets)})."
        )

    if avoid_opening_set and episode.shots[0].set_id.value == avoid_opening_set:
        errors.append(
            f"Shot 1 repeated previous episode's opening set_id '{avoid_opening_set}'; choose a different set_id for Shot 1."
        )

    if episode.shots[0].set_id == SetId.OFFICE_HR_DESK and episode.shots[0].screen_ui is None:
        errors.append(
            "Shot 1 opens on plain bright 'office_hr_desk' with screen_ui=null; open on 'giant_phone_ui' or a high-contrast dark set instead."
        )

    phone_hero_shots = sum(1 for s in episode.shots if s.set_id == SetId.GIANT_PHONE_UI)
    if phone_hero_shots > MAX_GIANT_PHONE_SHOTS:
        errors.append(
            f"Too many giant_phone_ui shots ({phone_hero_shots} > {MAX_GIANT_PHONE_SHOTS}); every episode looks the same. "
            "Move some screen moments into story sets (actor staring_at_phone with screen_ui, or monitors in hacker_den/office_hr_desk/cyber_ops_center)."
        )

    hook_lower = episode.shots[0].narration_text.strip().lower()
    for weak in WEAK_HOOK_PREFIXES:
        if hook_lower.startswith(weak):
            errors.append(
                f"Shot 1 opens with weak phrase '{weak}...'; start mid-action with concrete stakes instead."
            )

    all_narration_lower = " ".join(s.narration_text for s in episode.shots).lower()
    jargon_hits = [phrase for phrase in CORPORATE_JARGON_PHRASES if phrase in all_narration_lower]
    if jargon_hits:
        errors.append(
            f"Narration contains robotic corporate jargon ({jargon_hits}); rewrite in plain everyday spoken English."
        )

    if required_brands:
        matched_brands = [
            b for b in required_brands if re.search(rf"\b{re.escape(b.lower())}\b", all_narration_lower)
        ]
        opening_text = " ".join(s.narration_text for s in episode.shots[:3]).lower()
        opening_has_brand = any(
            re.search(rf"\b{re.escape(b.lower())}\b", opening_text) for b in required_brands
        )
        needed_total = min(2, len(required_brands))
        if len(matched_brands) < needed_total or not opening_has_brand:
            errors.append(
                f"Narration omits the real headline brand/platform names {required_brands} (found {matched_brands}); "
                "name at least one right in Shots 1-3 and mention the real brand/site out loud."
            )

    # Pillar 2.1: record_scratch is NO LONGER mandatory on every Short!
    # Pillar 1: validate zero-occlusion & screen-first ratios when composition_mode is populated.
    if any(s.composition_mode is not None for s in episode.shots):
        layout_rep = validate_storyboard_layout(episode.model_dump(mode="json"), aspect="9x16", enforce_ratios=True)
        errors.extend(layout_rep.issues)
        if episode.shots[0].screen_ui is None and episode.shots[0].phone_ui is None:
            errors.append("Pillar 3 hook rule: Shot 1 must display a recognizable real-world UI trigger (screen_ui or phone_ui).")
        if len(episode.shots[0].narration_text.split()) > 10:
            errors.append(
                f"Pillar 3 hook rule: Shot 1 spoken hook must be <= 10 words (got {len(episode.shots[0].narration_text.split())})."
            )
        for s in episode.shots:
            if s.composition_mode == CompositionMode.CHARACTER_CUTAWAY:
                cw_words = len(s.narration_text.split())
                if cw_words > 6:
                    errors.append(
                        f"Shot {s.shot_id}: CHARACTER_CUTAWAY narration must be <= 6 words to stay <= 2.5s after TTS (got {cw_words})."
                    )

    # Prevent baked-in double loops where the final shot replays Shot 1's opening line verbatim
    first_words = set(re.findall(r"[a-z0-9]+", episode.shots[0].narration_text.lower()))
    last_words = set(re.findall(r"[a-z0-9]+", episode.shots[-1].narration_text.lower()))
    if len(first_words) >= 4 and len(last_words) >= 4:
        overlap_ratio = len(first_words & last_words) / len(first_words)
        if overlap_ratio >= 0.6:
            errors.append(
                "Final shot repeats Shot 1's opening line (baked-in double loop); end the final shot on its own "
                "complete closing sentence so platform auto-loop supplies Shot 1."
            )

    snake_tokens = re.findall(r"\b[a-z]{1,8}_[a-z0-9_]{2,16}\b", " ".join(s.narration_text for s in episode.shots))
    if snake_tokens:
        errors.append(
            f"Narration contains raw snake_case code tokens ({snake_tokens[:4]}); keep technical tokens on screen_ui only and speak plain English."
        )

    if re.search(r"\blet\s+us\b(?!\s+know\b)", all_narration_lower):
        errors.append("Narration uses stiff 'Let us ...'; use the natural contraction \"Let's\" like a real narrator.")

    role_acc_seen: dict[str, set[str]] = {}
    for s in episode.shots:
        if s.camera_move == CameraMove.PHONE_CLOSE_UP and s.screen_ui is None:
            errors.append(
                f"Shot {s.shot_id} uses camera_move='phone_close_up' with screen_ui=null; attach a screen_ui or use another camera move."
            )
        for actor in s.actors:
            role_acc_seen.setdefault(actor.role.value, set()).add(actor.accessory or "none")
        ui = s.screen_ui
        if ui is not None:
            combined = " ".join(
                part
                for part in (ui.header, ui.body, ui.highlight_red_text or "", ui.badge_text or "", s.hud_label or "")
                if part
            )
            if ui.type == ScreenUIType.OTP_ALERT and not _OTP_DIGITS_RE.search(
                f"{ui.highlight_red_text or ''} {ui.body}"
            ):
                errors.append(
                    f"Shot {s.shot_id} uses screen_ui.type='otp_alert' without a 4-8 digit numeric code; use 'alert_report' instead."
                )
            if ui.type == ScreenUIType.CRYPTO_DRAIN and (ui.amount_start is None or ui.amount_start < 10.0):
                errors.append(
                    f"Shot {s.shot_id} uses screen_ui.type='crypto_drain' without real amount_start >= 10; use 'cookie_hijack' or 'alert_report'."
                )
            if (
                ui.type == ScreenUIType.PHISHING_URL
                and _OFFICIAL_SITE_RE.search(combined)
                and not _FAKE_SITE_RE.search(combined)
            ):
                errors.append(
                    f"Shot {s.shot_id} uses screen_ui.type='phishing_url' for an official website; use 'safe_verified_site'."
                )

    for role_name, accs in role_acc_seen.items():
        if {a for a in accs if a != "none"} and "none" in accs:
            errors.append(
                f"Role '{role_name}' drops accessory mid-episode ({sorted(accs)}); keep accessories consistent across all shots."
            )

    return errors


def _is_retryable_api_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(
        needle in text
        for needle in ("404", "not found", "503", "unavailable", "504", "deadline", "429", "resource_exhausted", "overloaded")
    )


_DEGRADED_DIRECTOR_MODELS: set[str] = set()


def _call_gemini_director(
    prompt: str,
    *,
    primary_model: str,
    api_key: str,
) -> tuple[dict[str, Any], str]:
    from google import genai
    from google.genai import types

    deduped: list[str] = []
    for m in (primary_model, *DIRECTOR_FAILOVER_MODELS):
        if m and m not in deduped:
            deduped.append(m)
    models_to_try = [m for m in deduped if m not in _DEGRADED_DIRECTOR_MODELS] + [
        m for m in deduped if m in _DEGRADED_DIRECTOR_MODELS
    ]

    keys = get_gemini_api_keys(api_key)
    if not keys:
        raise RuntimeError("GEMINI_API_KEY, GEMINI_API_KEY1, or GEMINI_API_KEY2 is required.")

    wave_delays = (15.0, 35.0)
    last_err: Exception | None = None
    for wave in range(len(wave_delays) + 1):
        saw_transient = False
        for model_name in models_to_try:
            server_failures = 0
            model_not_found = False
            for key_idx, key in enumerate(keys, start=1):
                client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=DIRECTOR_TIMEOUT_MS))
                for attempt in range(2):
                    try:
                        resp = client.models.generate_content(
                            model=model_name,
                            contents=prompt,
                            config=types.GenerateContentConfig(
                                temperature=0.55,
                                response_mime_type="application/json",
                            ),
                        )
                        return _strip_json_fences(resp.text or ""), model_name
                    except Exception as exc:
                        last_err = exc
                        msg = redact_secrets(f"{type(exc).__name__}: {str(exc)[:240]}", keys)
                        print(
                            f"  WARN: wave={wave + 1} director model={model_name} key#{key_idx} attempt={attempt + 1} failed: {msg}",
                            file=sys.stderr,
                        )
                        if is_quota_exhausted_error(exc):
                            break
                        exc_upper = str(exc).upper()
                        if "404" in exc_upper or "NOT_FOUND" in exc_upper:
                            model_not_found = True
                            _DEGRADED_DIRECTOR_MODELS.add(model_name)
                            break
                        if _is_retryable_api_error(exc):
                            saw_transient = True
                            _DEGRADED_DIRECTOR_MODELS.add(model_name)
                            if any(tok in exc_upper for tok in ("503", "504", "DEADLINE_EXCEEDED", "UNAVAILABLE")):
                                server_failures += 1
                                if server_failures >= 2:
                                    break
                            if attempt == 0 and "404" not in str(exc) and "504" not in str(exc):
                                time.sleep(2.5)
                                continue
                        break
                if server_failures >= 2 or model_not_found:
                    break
        if saw_transient and wave < len(wave_delays):
            wait_s = wave_delays[wave]
            print(
                f"  WARN: transient Gemini director outage (wave {wave + 1}); backing off {wait_s:.0f}s before retry...",
                file=sys.stderr,
            )
            time.sleep(wait_s)

    raise RuntimeError(
        f"All Gemini director models failed ({models_to_try}) across {len(keys)} key(s). Last error: {last_err}"
    )


def generate_director_episode(
    story_payload: dict[str, Any],
    *,
    drafts_dir: Path = Path("drafts"),
    published_dir: Path = Path("published"),
    brand_path: Path = Path("config/brand.json"),
    pronunciation_path: Path = Path("config/pronunciation.json"),
    api_key: str | None = None,
    llm_caller: Callable[[str], tuple[dict[str, Any], str]] | None = None,
    archetype_override: str | None = None,
    theme_id: str | None = None,
    music_id: str | None = None,
    sfx_pack: str | None = None,
    outro_style: OutroStyle | None = None,
    recent_archetypes: list[str] | None = None,
    recent_themes: list[str] | None = None,
    recent_music: list[str] | None = None,
    companion_longform: dict[str, Any] | None = None,
) -> tuple[EpisodeDirector, Path, str]:
    """Generate, validate (up to 3 retries), and write ``drafts/<episode_id>.json``."""
    story = story_payload.get("story", story_payload)
    brand = json.loads(brand_path.read_text(encoding="utf-8"))
    llm_cfg = brand.get("llm", {})
    primary_model = str(llm_cfg.get("director_model", DEFAULT_DIRECTOR_MODEL))
    max_retries = max(1, int(llm_cfg.get("max_validation_retries", 3)))

    if llm_caller is None:
        keys = get_gemini_api_keys(api_key)
        if not keys:
            raise RuntimeError("GEMINI_API_KEY, GEMINI_API_KEY1, or GEMINI_API_KEY2 environment variable is required to generate Director JSON.")
        key = keys[0]

        def _default_caller(prompt_text: str) -> tuple[dict[str, Any], str]:
            return _call_gemini_director(prompt_text, primary_model=primary_model, api_key=key)

        caller = _default_caller
    else:
        caller = llm_caller

    pub_date = str(story.get("published_date") or datetime.now(tz=UTC).strftime("%Y-%m-%d"))[:10]
    base_ep_id = make_safe_episode_id(str(story.get("title") or "scam_alert"), pub_date)
    episode_id = base_ep_id
    suffix = 2
    while (drafts_dir / f"{episode_id}.json").exists() or (published_dir / f"{episode_id}.json").exists():
        episode_id = f"{base_ep_id[:58]}_{suffix}"
        suffix += 1

    avoid_open, recent_top = load_recent_set_history(drafts_dir, published_dir)
    recent_history = load_recent_visual_history(drafts_dir, published_dir)
    sanitizer = PronunciationSanitizer.from_file(pronunciation_path)
    source_url = str(story["url"])
    source_name = str(story.get("source_name") or "Primary Security Alert")
    fallback_tags = list(story.get("entity_tags") or [])
    story_title = str(story.get("title") or "")
    story_context = f"{story_title} {story.get('summary') or ''} {str(story.get('article_text') or '')[:1200]}"
    required_brands = extract_story_brands(story_title)

    chosen_arch = pick_next_archetype(recent_archetypes or [], seed_key=episode_id, override=archetype_override)
    chosen_theme_id = theme_id or pick_next_theme(recent_themes or [], seed_key=episode_id)["theme_id"]
    _ = get_theme(chosen_theme_id)
    chosen_music_id = music_id or pick_next_music_id(recent_music or [], seed_key=episode_id)
    chosen_sfx_pack = sfx_pack or pick_next_sfx_pack([], seed_key=episode_id)
    chosen_outro = outro_style or pick_next_outro_style([], seed_key=episode_id)

    feedback: list[str] = []
    used_model = primary_model
    episode: EpisodeDirector | None = None

    for attempt in range(1, max_retries + 1):
        prompt = _build_director_prompt(
            story,
            episode_id=episode_id,
            avoid_opening_set=avoid_open,
            recent_top_sets=recent_top,
            feedback_errors=feedback or None,
            recent_history=recent_history,
            archetype=chosen_arch.id,
            theme_id=chosen_theme_id,
            music_id=chosen_music_id,
            sfx_pack=chosen_sfx_pack,
            outro_style=chosen_outro,
            companion_longform=companion_longform,
        )
        raw_obj, used_model = caller(prompt)
        normalized = _normalize_candidate_payload(
            raw_obj,
            episode_id=episode_id,
            source_url=source_url,
            source_name=source_name,
            published_date=pub_date,
            fallback_entity_tags=fallback_tags,
            story_context=story_context,
        )
        normalized.setdefault("archetype", chosen_arch.id.value)
        normalized.setdefault("theme_id", chosen_theme_id)
        normalized.setdefault("music_id", chosen_music_id)
        normalized.setdefault("sfx_pack", chosen_sfx_pack)
        normalized.setdefault("outro_style", chosen_outro.value)
        if companion_longform and companion_longform.get("youtube_video_id"):
            normalized.setdefault("parent_longform_youtube_id", str(companion_longform["youtube_video_id"]))
        # Deterministic brand style: pick attacker archetype, enforce zero-occlusion & complete outro
        normalized, _style_notes = apply_brand_style(normalized, ensure_host_outro=False)
        try:
            candidate = EpisodeDirector.model_validate(normalized)
        except ValidationError as exc:
            feedback = [
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                for err in exc.errors()
            ]
            print(
                f"  WARN: Director schema attempt {attempt}/{max_retries} failed ({len(feedback)} errors): "
                f"{feedback[:3]}",
                file=sys.stderr,
            )
            continue

        editorial_errors = check_editorial_quality(
            candidate,
            sanitizer,
            avoid_opening_set=avoid_open,
            required_brands=required_brands,
        )
        editorial_errors.extend(
            f"Brand style gate: {issue}" for issue in style_qa_report(candidate.model_dump(mode="json"))
        )
        if editorial_errors:
            feedback = editorial_errors
            print(
                f"  WARN: Director editorial attempt {attempt}/{max_retries} failed: {editorial_errors}",
                file=sys.stderr,
            )
            continue

        episode = candidate
        break

    if episode is None:
        raise RuntimeError(
            f"Gemini director failed Pydantic/editorial validation after {max_retries} attempts. "
            f"Last issues: {feedback}"
        )

    drafts_dir.mkdir(parents=True, exist_ok=True)
    safe_name = os.path.basename(f"{episode.episode_id}.json")
    root_res = drafts_dir.resolve()
    dest = (root_res / safe_name).resolve()
    if not str(dest).startswith(str(root_res) + os.sep):
        raise ValueError(f"Refusing path outside drafts directory: {dest}")

    dest.write_text(json.dumps(episode.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8")
    spoken_count = sum(len(sanitizer.sanitize(s.narration_text).split()) for s in episode.shots)
    print(
        f"OK: Generated validated draft {dest} (model={used_model}, {len(episode.shots)} shots, "
        f"{len(episode.distinct_sets())} sets, {episode.total_word_count()} raw / {spoken_count} spoken words, "
        f"title={episode.title!r})"
    )
    return episode, dest, used_model


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate strict Pydantic v2 Director JSON using Gemini.")
    parser.add_argument("--story", type=Path, required=True, help="Path to selected_story.json from feeds.py.")
    parser.add_argument("--drafts-dir", type=Path, default=Path("drafts"))
    parser.add_argument("--published-dir", type=Path, default=Path("published"))
    parser.add_argument("--brand", type=Path, default=Path("config/brand.json"))
    parser.add_argument("--pronunciation", type=Path, default=Path("config/pronunciation.json"))
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args(argv)

    story_payload = json.loads(args.story.read_text(encoding="utf-8"))
    episode, dest, used_model = generate_director_episode(
        story_payload,
        drafts_dir=args.drafts_dir,
        published_dir=args.published_dir,
        brand_path=args.brand,
        pronunciation_path=args.pronunciation,
    )
    if args.github_output and os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as fh:
            fh.write(f"episode_id={episode.episode_id}\n")
            fh.write(f"draft_path={dest}\n")
            fh.write(f"director_model={used_model}\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
