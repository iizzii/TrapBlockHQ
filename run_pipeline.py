#!/usr/bin/env python3
"""Unified TrapBlock CLI entrypoint (Shorts/Reels + Long-Form + Schedule Validation).

Usage examples:
  python run_pipeline.py --format short --dry-run
  python run_pipeline.py --format short --dry-run --count 2
  python run_pipeline.py --format longform --dry-run
  python run_pipeline.py --schedule-preview

Guarantees:
  - Enforces Pillar 0 (strict pre-TTS markup leak fail-fast + zero hardcoded placeholders).
  - Enforces Pillar 1 (0% character-over-screen bbox overlap, SCREEN_FULL_HERO >= 65%,
    CHARACTER_CUTAWAY <= 20%, strict 9:16 mobile safe zones).
  - Enforces Pillar 2 (anti-repetition ledger rotation for archetypes/structures, themes,
    context-matched ui_type mockups, BGM music_id pool, de-templatized titles & IG-native captions).
  - Enforces Pillar 3 (consumer-first topics, <10-word UI hooks, Grade-6 conversational scripts).
  - Enforces Pillar 4 (jitter-proof YouTube publishAt scheduling, failure-safe dry-run mode that
    never mutates state/publish_history.json or consumes API upload quota).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.audio.pronunciation import PronunciationSanitizer
from src.audio.tts_guard import (
    assert_no_placeholders,
    assert_tts_clean,
    find_placeholder_leaks,
    find_tts_markup_leaks,
)
from src.director.archetypes import OutroStyle, ShortArchetype
from src.director.layout_guard import CompositionMode, validate_storyboard_layout
from src.director.longform_schema import LongformDocumentary, script_qa_report
from src.director.schema import EpisodeDirector
from src.director.style import style_qa_report
from src.gemini_keys import get_gemini_api_keys
from src.longform.narration import chapter_spoken_shots
from src.longform.structures import (
    LONGFORM_BLUEPRINTS,
    LongformStructure,
    is_repetitive_title_formula,
)
from src.publish.instagram_upload import build_instagram_caption
from src.publish.schedule import (
    build_schedule_preview,
    compute_publish_at,
    format_rfc3339_utc,
    format_schedule_table,
    load_schedule_config,
)
from src.publish.youtube_upload import build_youtube_metadata
from src.state.ledger import (
    DEFAULT_LEDGER_PATH,
    LedgerEntry,
    append_ledger_entry,
    is_duplicate_topic,
    load_ledger,
    select_next_generation_plan,
    slugify_topic,
)

# Realistic consumer-first offline demo blueprints for local dry-run verification without spending API quota
_DEMO_SHORT_TOPICS: tuple[dict[str, Any], ...] = (
    {
        "topic_slug": "fake_apple_wallet_pass_text_drain",
        "headline": "Spoofed Wallet Pass Text Draining Debit Cards",
        "title": "Why This Fake Wallet Alert Empties Cards in Seconds",
        "source_name": "FTC Consumer Advice",
        "source_url": "https://consumer.ftc.gov/articles/how-recognize-and-avoid-phishing-scams",
        "ui_primary": "browser_phish",
        "ui_secondary": "bank_wallet_alert",
        "ui_defense": "os_settings",
        "platform": "iPhone",
        "clue": "web address",
        "verified_facts": [
            "FTC reports text messages mimicking Apple Wallet and bank cards direct victims to typosquatted verification domains.",
            "Victims who type their card digits and one-time passcodes provision the attacker's mobile wallet on a remote device.",
            "Turning off SMS link previews and checking card alerts inside the real banking app stops wallet hijacks.",
        ],
        "tags": ["iphone scam", "apple wallet phishing", "bank card alert", "sms fraud", "cybersecurity"],
        "entity_tags": ["iphone", "apple_wallet", "bank_card", "phishing_url"],
        "description": (
            "A spoofed wallet text asks you to re-verify your debit card on a lookalike domain, then silently links "
            "your card to an attacker's phone. Always open your banking app directly instead of tapping texted links. "
            "Sources: FTC Consumer Advice"
        ),
        "instagram_caption": (
            "Spot the tiny typo in the wallet verification bar before you type your card digits.\n\n"
            "Send this to anyone who keeps cards in Apple Wallet so they never tap a spoofed link.\n\n"
            "#iphonesecurity #applewallet #scamalert #cybersecurity"
        ),
        "pinned_comment": "Did you spot the fake domain before the zoom? Yes or No",
        "thumbnail_text": "FAKE WALLET TEXT TRAP",
        "thumbnail_badge": "PHISHING SCAM",
        "thumbnail_subtext": "LOOKALIKE APPLE-PAY DOMAIN",
    },
    {
        "topic_slug": "sponsored_fake_authenticator_app_clone",
        "headline": "Sponsored Fake Authenticator App Stealing Login Codes",
        "title": "That Top App Store Search Result Could Be a Clone",
        "source_name": "BleepingComputer",
        "source_url": "https://www.bleepingcomputer.com/news/security/",
        "ui_primary": "app_store_clone",
        "ui_secondary": "terminal_code",
        "ui_defense": "os_settings",
        "platform": "Android or iPhone",
        "clue": "developer name",
        "verified_facts": [
            "Fraudulent authenticator apps buy sponsored search ads above official security apps in mobile stores.",
            "The clone app mirrors the genuine icon while sending every entered backup key to a remote command server.",
            "Checking the publisher name below the app title and installing passkeys blocks clone-app theft.",
        ],
        "tags": ["app store scam", "fake authenticator", "sponsored ad trap", "phone safety", "cybersecurity"],
        "entity_tags": ["app_store", "authenticator", "sponsored_ad", "credential_theft"],
        "description": (
            "Attackers pay for sponsored search slots above real authenticator apps so hasty downloads hand over every "
            "backup code automatically. Scroll past the Sponsored badge and inspect the developer line every time. "
            "Sources: BleepingComputer"
        ),
        "instagram_caption": (
            "Never tap the first Sponsored result when searching for a banking or 2FA app.\n\n"
            "Check the developer name right underneath the title before hitting Get.\n\n"
            "#appstorescam #phonesafety #2fa #scamalert"
        ),
        "pinned_comment": "Do you check the developer name before downloading an app? Yes or No",
        "thumbnail_text": "FAKE 2FA APP CLONE",
        "thumbnail_badge": "FAKE APP SCAM",
        "thumbnail_subtext": "SPONSORED AD STEALS CODES",
    },
    {
        "topic_slug": "whatsapp_screen_share_otp_hijack",
        "headline": "WhatsApp Screen Share Trick Hijacking Accounts",
        "title": "How One WhatsApp Screen Share Locks You Out",
        "source_name": "NCSC Consumer Alerts",
        "source_url": "https://www.ncsc.gov.uk/guidance/phishing",
        "ui_primary": "sms_chat",
        "ui_secondary": "bank_wallet_alert",
        "ui_defense": "os_settings",
        "platform": "WhatsApp",
        "clue": "screen share prompt",
        "verified_facts": [
            "Scammers impersonate friends or bank staff on WhatsApp video calls and ask victims to share their screen.",
            "While screen sharing is active, attackers trigger an account reset code and read the 6-digit banner live.",
            "Enabling two-step verification PIN inside WhatsApp Settings stops account takeovers even if a code leaks.",
        ],
        "tags": ["whatsapp scam", "screen share trap", "otp hijack", "account safety", "cybersecurity"],
        "entity_tags": ["whatsapp", "screen_share", "otp_hijack", "two_step_pin"],
        "description": (
            "Fraudsters trigger a real WhatsApp login code during a video call so it pops onto your shared screen "
            "in plain sight. Turn on Two-Step Verification inside WhatsApp Settings to block instant lockouts. "
            "Sources: NCSC Consumer Alerts"
        ),
        "instagram_caption": (
            "If a caller asks you to share your phone screen to verify an account, hang up immediately.\n\n"
            "Turn on WhatsApp's Two-Step PIN in Settings today.\n\n"
            "#whatsappscam #onlinesafety #scamalert #phonesecurity"
        ),
        "pinned_comment": "Have you turned on your WhatsApp Two-Step PIN yet? Yes or No",
        "thumbnail_text": "WHATSAPP OTP HIJACK",
        "thumbnail_badge": "OTP HIJACK SCAM",
        "thumbnail_subtext": "SCREEN SHARE READS YOUR CODE",
    },
)


def _make_demo_short_storyboard(
    topic: dict[str, Any],
    plan: dict[str, Any],
    *,
    date_str: str,
) -> dict[str, Any]:
    """Build a fully schema-valid Pillar 0-4 Short storyboard honoring the exact assigned archetype."""
    arch = ShortArchetype(plan["archetype_or_structure"])
    outro = OutroStyle(plan["outro_style"] or OutroStyle.SHARE_CTA.value)
    theme_id = str(plan["theme_id"])
    music_id = str(plan["music_id"])
    sfx_pack = str(plan["sfx_pack"])
    companion = plan.get("companion_longform")

    ep_id = f"{date_str.replace('-', '_')}_{slugify_topic(topic['topic_slug'], 40)}"
    ui1 = topic["ui_primary"]
    ui2 = topic["ui_secondary"]
    ui_def = topic["ui_defense"]

    def _screen_payload(ui_kind: str, phase: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if ui_kind == "browser_phish":
            return (
                {
                    "type": "browser_phish",
                    "header": "Wallet Card Verification",
                    "body": "Re-confirm your debit card to unlock contactless pay on apple-pay-check.top.",
                    "highlight_red_text": "apple-pay-check.top",
                    "badge_text": "LOOKALIKE DOMAIN",
                    "clock_text": "2:14",
                },
                {
                    "template": "browser_phish",
                    "mode": "takeover",
                    "sender": "Wallet Support",
                    "url": "apple-pay-check.top/verify",
                    "body": "Confirm debit card details to restore tap to pay.",
                    "amount": "$1,420.00",
                    "items": ["Card Number", "Expiry Date", "Security Code"],
                    "flag": "url",
                },
            )
        if ui_kind == "app_store_clone":
            return (
                {
                    "type": "app_store_clone",
                    "header": "App Store Search",
                    "body": "AuthGuard Pro 2FA",
                    "highlight_red_text": "QuickTools Dev LLC",
                    "developer_name": "QuickTools Dev LLC",
                    "is_sponsored": True,
                    "badge_text": "SPONSORED CLONE AD",
                    "clock_text": "11:42",
                },
                {
                    "template": "app_store_clone",
                    "mode": "takeover",
                    "sender": "QuickTools Dev LLC",
                    "body": "AuthGuard Pro 2FA — Sponsored Result",
                    "items": ["Ad · Ranked #1 above official app", "Unverified publisher account"],
                    "flag": "sender",
                },
            )
        if ui_kind == "terminal_code":
            return (
                {
                    "type": "terminal_code",
                    "header": "attacker-c2@relay:~",
                    "body": "POST /harvest -> seed_backup_captured",
                    "highlight_red_text": "POST /harvest",
                    "payload_lines": [
                        "$ watch --stream mobile_clone_events",
                        "GET /api/v2/backup-keys 200 OK",
                        "POST /harvest -> key_seed=captured",
                        "STATUS: remote_session_authorized",
                    ],
                    "badge_text": "LIVE HARVEST LOG",
                    "clock_text": "11:43",
                },
                {
                    "template": "terminal_code",
                    "mode": "takeover",
                    "sender": "attacker-c2@relay",
                    "body": "POST /harvest -> backup key captured",
                    "items": ["$ tail -f relay.log", "POST /harvest -> backup_seed_ok", "STATUS: account cloned"],
                    "highlight": "POST /harvest",
                    "flag": "body",
                },
            )
        if ui_kind == "bank_wallet_alert":
            return (
                {
                    "type": "bank_wallet_alert",
                    "header": "Bank Card Provisioning",
                    "body": "New device added your card. Code 649208 approves $1,420.00 transfer.",
                    "highlight_red_text": "649208",
                    "badge_text": "WALLET LINK ALERT",
                    "amount_start": 1420.0,
                    "amount_end": 0.0,
                    "clock_text": "2:16",
                },
                {
                    "template": "bank_wallet_alert",
                    "mode": "takeover",
                    "sender": "Chase Fraud Alert",
                    "body": "New Apple Pay device added. Code 649208 approves $1,420.00 transfer.",
                    "amount": "$1,420.00",
                    "highlight": "649208",
                    "flag": "body",
                },
            )
        if ui_kind == "os_settings":
            return (
                {
                    "type": "os_settings",
                    "header": "Settings · Privacy & Security",
                    "body": "Turn on Passkeys and Filter Unknown Senders before tapping any alert.",
                    "highlight_red_text": "Filter Unknown Senders",
                    "payload_lines": [
                        "Filter Unknown Senders",
                        "App-Based Passkeys & 2FA",
                        "Automatic Security Updates",
                    ],
                    "toggle_state": phase == "defense",
                    "badge_text": "SETTING ENABLED" if phase == "defense" else "TURN THIS ON NOW",
                    "clock_text": "4:36",
                },
                {
                    "template": "os_settings",
                    "mode": "takeover",
                    "sender": "Privacy & Security",
                    "body": "Enable Filter Unknown Senders and Passkeys to block hijack links.",
                    "items": ["Filter Unknown Senders: ON", "Passkeys & App 2FA: ON", "Auto Updates: ON"],
                },
            )
        return (
            {
                "type": "sms_chat",
                "header": "+1 (844) 555-0192",
                "body": "Wallet suspended. Verify card at apple-pay-check.top now.",
                "highlight_red_text": "apple-pay-check.top",
                "badge_text": "SPOOFED SENDER",
                "clock_text": "2:14",
            },
            {
                "template": "sms_chat",
                "mode": "takeover",
                "sender": "+1 (844) 555-0192",
                "body": "Wallet suspended. Tap to re-verify your card immediately.",
                "url": "apple-pay-check.top",
                "flag": "url",
            },
        )

    s1_screen, s1_phone = _screen_payload(ui_def if arch == ShortArchetype.DEFENSE_FIRST_HOOK else ui1, "hook")
    s2_screen, s2_phone = _screen_payload(ui1, "attack")
    s3_screen, s3_phone = _screen_payload(ui2, "escalate")
    def_screen, def_phone = _screen_payload(ui_def, "defense")

    hook_lines = {
        ShortArchetype.SPOT_THE_RED_FLAG: "Pause and spot the one detail that drains your card.",
        ShortArchetype.POV_LIVE_SCAM: "POV: You just tapped that fake wallet alert text.",
        ShortArchetype.DUAL_VIEW_ANATOMY: "Your phone looks normal while their terminal steals everything.",
        ShortArchetype.DEFENSE_FIRST_HOOK: "Turn this one phone setting on right now.",
        ShortArchetype.MYTH_VS_REALITY: "Think store search protects you? Watch this clone win.",
    }
    outro_lines = {
        OutroStyle.SHARE_CTA: f"Send this to someone who uses {topic['platform']} before they tap this.",
        OutroStyle.COMMENT_TRIGGER: f"Did you catch the fake {topic['clue']} before the zoom? Comment yes or no.",
        OutroStyle.SEAMLESS_LOOP: "Check that one screen detail first, before the next alert lands.",
    }

    is_dual = arch == ShortArchetype.DUAL_VIEW_ANATOMY
    # 16 brisk screen-first shots (~32s total, 81% SCREEN_FULL_HERO, 12.5% CHARACTER_CUTAWAY, 6.5% SPLIT_STACK_VERTICAL)
    # Uses 5 distinct set_ids (giant_phone_ui, living_room_night, hacker_den, bank_vault, cyber_ops_center)
    shot_specs: list[tuple[str, str, float, str, str, CompositionMode, str | None, str | None, list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None, str, str]] = [
        ("hook", hook_lines[arch], 2.0, "giant_phone_ui", "dramatic_zoom", CompositionMode.SCREEN_FULL_HERO, ui_def if arch == ShortArchetype.DEFENSE_FIRST_HOOK else ui1, "victim" if is_dual else None, [], s1_screen, s1_phone, "pop_msg", "tense_pulse"),
        ("setup", "Look closely at the top line on this screen.", 2.0, "giant_phone_ui", "phone_close_up", CompositionMode.SCREEN_FULL_HERO, ui1, "victim" if is_dual else None, [], s2_screen, s2_phone, "whoosh", "tense_pulse"),
        ("setup", "At first glance the logo and colors match perfectly.", 2.0, "giant_phone_ui", "orbit_reveal", CompositionMode.SCREEN_FULL_HERO, ui1, "victim" if is_dual else None, [], s2_screen, s2_phone, "none", "tense_pulse"),
        ("setup", "That split second traps almost everyone.", 1.9, "living_room_night", "whip_pan", CompositionMode.CHARACTER_CUTAWAY, None, None, [{"role": "victim", "slot": "center", "face": "suspicious", "anim": "staring_at_phone"}], None, None, "phone_buzz", "tense_pulse"),
        ("setup", "Now zoom straight into the highlighted detail here.", 2.0, "giant_phone_ui", "dramatic_zoom", CompositionMode.SCREEN_FULL_HERO, ui1, "victim" if is_dual else None, [], s2_screen, s2_phone, "alarm_ping", "escalation_drive"),
        ("escalation", "One tap sends your login straight to their server.", 2.0, "server_rack_room", "phone_close_up", CompositionMode.SCREEN_FULL_HERO, ui2, "hacker" if is_dual else None, [], s3_screen, s3_phone, "glitch_zap", "escalation_drive"),
        ("escalation", "Here is what fires silently under the hood.", 2.0, "hacker_den", "dramatic_zoom", CompositionMode.SCREEN_FULL_HERO, ui2, "hacker" if is_dual else None, [], s3_screen, s3_phone, "typing_fast", "escalation_drive"),
        ("escalation", "No physical phone access needed.", 1.9, "hacker_den", "whip_pan", CompositionMode.CHARACTER_CUTAWAY, None, None, [{"role": "scammer", "slot": "center", "face": "smug", "anim": "typing"}], None, None, "none", "escalation_drive"),
        ("escalation", "Every code you type unlocks their cloned device live.", 2.1, "bank_vault", "shake_impact", CompositionMode.SCREEN_FULL_HERO, ui2, "hacker" if is_dual else None, [], s3_screen, s3_phone, "bass_drop", "escalation_drive"),
        ("escalation", "Within seconds they trigger a real transfer alert.", 2.0, "bank_vault", "phone_close_up", CompositionMode.SCREEN_FULL_HERO, ui2, "victim" if is_dual else None, [], s3_screen, s3_phone, "cash_drain", "escalation_drive"),
        ("escalation", "That is why rushing past the header costs thousands.", 2.0, "living_room_night", "orbit_reveal", CompositionMode.SPLIT_STACK_VERTICAL, ui1, None, [{"role": "victim", "slot": "left", "face": "shocked", "anim": "panic_wave"}], s2_screen, {**s2_phone, "mode": "split_stack"}, "none", "escalation_drive"),
        ("twist_defense", "Here is the exact ten-second check that breaks it.", 2.0, "cyber_ops_center", "whip_pan", CompositionMode.SCREEN_FULL_HERO, ui_def, None, [], def_screen, def_phone, "whoosh", "defense_resolve"),
        ("twist_defense", "Open your Settings menu directly without tapping links.", 2.0, "giant_phone_ui", "dramatic_zoom", CompositionMode.SCREEN_FULL_HERO, ui_def, None, [], def_screen, def_phone, "pop_msg", "defense_resolve"),
        ("twist_defense", "Turn on passkeys and filter unknown senders right here.", 2.1, "giant_phone_ui", "phone_close_up", CompositionMode.SCREEN_FULL_HERO, ui_def, None, [], def_screen, def_phone, "none", "defense_resolve"),
        ("twist_defense", "Now spoofed alerts hit a brick wall every time.", 2.0, "cyber_ops_center", "orbit_reveal", CompositionMode.SCREEN_FULL_HERO, ui_def, None, [], def_screen, def_phone, "none", "defense_resolve"),
        ("loop_ending", outro_lines[outro], 2.2, "giant_phone_ui", "dramatic_zoom", CompositionMode.SCREEN_FULL_HERO, ui_def, None, [], def_screen, def_phone, "none", "defense_resolve"),
    ]

    shots: list[dict[str, Any]] = []
    for idx, (beat, nar, dur, set_id, cam, comp, ui_t, dual, actors, sui, pui, sfx, mood) in enumerate(shot_specs, start=1):
        shots.append(
            {
                "shot_id": idx,
                "beat": beat,
                "narration_text": nar,
                "duration_sec": dur,
                "set_id": set_id,
                "camera_move": cam,
                "composition_mode": comp.value,
                "ui_type": ui_t,
                "dual_view_role": dual,
                "actors": actors,
                "screen_ui": sui,
                "phone_ui": pui,
                "props": [],
                "sfx": sfx,
                "music_mood": mood,
                "hud_label": None,
            }
        )

    return {
        "schema_version": "1.0.0",
        "episode_id": ep_id,
        "source_url": topic["source_url"],
        "source_name": topic["source_name"],
        "published_date": date_str,
        "verified_facts": list(topic["verified_facts"]),
        "title": topic["title"],
        "description": topic["description"],
        "instagram_caption": topic["instagram_caption"],
        "pinned_comment": topic["pinned_comment"],
        "tags": list(topic["tags"]),
        "entity_tags": list(topic["entity_tags"]),
        "threat_level": 8,
        "hook_visual_match_check": f"Shot 1 opens on {ui1} full-hero UI matching the spoken hook.",
        "loop_bridge_note": f"Outro uses {outro.value} mechanic.",
        "victim_persona": "commuter",
        "scammer_persona": "phishing_ninja",
        "authority_persona": "it_security",
        "archetype": arch.value,
        "theme_id": theme_id,
        "music_id": music_id,
        "sfx_pack": sfx_pack,
        "outro_style": outro.value,
        "parent_longform_youtube_id": companion.get("youtube_video_id") if isinstance(companion, dict) else None,
        "thumbnail_text": topic.get("thumbnail_text"),
        "thumbnail_badge": topic.get("thumbnail_badge"),
        "thumbnail_subtext": topic.get("thumbnail_subtext"),
        "shots": shots,
    }


def _make_demo_longform_documentary(plan: dict[str, Any], *, topic_override: str = "", date_str: str = "") -> dict[str, Any]:
    """Build a fully validated Pillar 0-4 schema-2.x Long-Form documentary storyboard for dry-run verification."""
    struct = LongformStructure(plan["archetype_or_structure"])
    bp = LONGFORM_BLUEPRINTS[struct]
    theme_id = str(plan["theme_id"])
    music_id = str(plan["music_id"])
    sfx_pack = str(plan["sfx_pack"])
    today = date_str or datetime.now(tz=UTC).strftime("%Y-%m-%d")

    titles_by_struct = {
        LongformStructure.ANATOMY_OF_A_HEIST: "Inside the Mobile Wallet Hijack That Emptied an Account in Minutes",
        LongformStructure.EVOLUTION_TIMELINE: "How Fake Delivery Texts Evolved Into Automated Banking Heists",
        LongformStructure.LIVE_RED_FLAG_AUDIT: "Can You Spot the Fake Banking Screen Before It Drains You?",
        LongformStructure.MYTH_BUSTER_INVESTIGATION: "Why Everyday Security Habits Fail Against Modern Phone Scams",
    }
    title = topic_override.strip()[:95] if topic_override.strip() and not is_repetitive_title_formula(topic_override) else titles_by_struct[struct]
    doc_id = f"{today.replace('-', '_')}_{slugify_topic(title, 40)}"

    # Build 5 chapters (intro + 3 escalating investigation chapters + defense) totaling ~900 words (~8m+)
    chapter_defs = [
        ("ch00_cold_open", "intro", "Minute Zero of the Hijack", "CASE BRIEF", "How a single tap opens your wallet", None, None, "ch01_victim_screen", "the victim screen"),
        ("ch01_victim_screen", "trap", "The Lookalike Browser Trap", "STAGE ONE", "Typosquatted domain mimicking a real bank", 5, "ELEVATED", "ch02_attacker_relay", "the attacker relay"),
        ("ch02_attacker_relay", "trap", "Inside the Attacker Relay", "STAGE TWO", "Real-time token interception under the hood", 8, "CRITICAL", "ch03_forensic_trail", "the forensic trail"),
        ("ch03_forensic_trail", "trap", "Following the Forensic Trail", "STAGE THREE", "How investigators spotted the clone infrastructure", 10, "MAXIMUM", "ch04_defense_playbook", "your defense playbook"),
        ("ch04_defense_playbook", "defense", "The Phishing-Resistant Playbook", "DEFENSE", "Exact phone settings that break the chain", None, None, None, None),
    ]

    chapters: list[dict[str, Any]] = []
    for cid, kind, ctitle, kicker, sub, lvl, lbl, _nxt_id, nxt_hint in chapter_defs:
        if kind == "intro":
            blocks = [
                {
                    "mood": "cold_open",
                    "pause_after_sec": 0.3,
                    "shots": [
                        {
                            "narration_text": "One routine card alert hits a commuter's screen at lunchtime and drains fourteen hundred dollars before dinner.",
                            "hold_sec": 0.2,
                            "graphic": {
                                "type": "stat",
                                "count_to": 1420,
                                "prefix": "$",
                                "title": "Drained in under nine minutes from one spoofed link",
                                "source": "FTC Consumer Advice",
                                "accent": "danger",
                            },
                            "sfx": "bass_drop",
                        },
                        {
                            "narration_text": "There was no stolen plastic card, no skimmer at a gas pump, and no careless password reuse.",
                            "hold_sec": 0.0,
                            "set_id": "giant_phone_ui",
                            "camera_move": "dramatic_zoom",
                            "composition_mode": "SCREEN_FULL_HERO",
                            "ui_type": "browser_phish",
                            "screen_ui": {
                                "type": "browser_phish",
                                "header": "Card Verification Portal",
                                "body": "Verify your card on bank-card-check.top to keep mobile pay active.",
                                "highlight_red_text": "bank-card-check.top",
                                "badge_text": "SPOOFED DOMAIN",
                                "clock_text": "1:27",
                            },
                            "sfx": "pop_msg",
                        },
                        {
                            "narration_text": f"Today we break down the real screens step by step, starting right on {nxt_hint}.",
                            "hold_sec": 0.3,
                            "set_id": "host_studio",
                            "camera_move": "static",
                            "composition_mode": "CHARACTER_CUTAWAY",
                            "actors": [{"role": "host", "slot": "center", "face": "explaining", "anim": "pointing"}],
                            "sfx": "whoosh",
                        },
                    ],
                }
            ]
        elif kind == "trap":
            phone_tpl = "browser_phish" if lvl == 5 else ("terminal_code" if lvl == 8 else "app_store_clone")
            phone_graphic: dict[str, Any]
            if phone_tpl == "browser_phish":
                phone_graphic = {
                    "type": "phone",
                    "phone_template": "browser_phish",
                    "sender": "Card Alert Center",
                    "url": "bank-card-check.top/verify",
                    "body": "Confirm your debit card digits to prevent suspension.",
                    "amount": "$1,420",
                    "kicker": "RED FLAG: LOOKALIKE DOMAIN",
                    "flag": "url",
                }
            elif phone_tpl == "terminal_code":
                phone_graphic = {
                    "type": "phone",
                    "phone_template": "terminal_code",
                    "sender": "relay-node@ops",
                    "body": "POST /token -> session cookie captured live",
                    "items": ["$ listen --port 443", "POST /token -> session_ok", "FWD -> wallet_provision"],
                    "highlight": "POST /token",
                    "kicker": "RED FLAG: LIVE RELAY CAPTURE",
                    "flag": "body",
                }
            else:
                phone_graphic = {
                    "type": "phone",
                    "phone_template": "app_store_clone",
                    "sender": "QuickVerify Dev LLC",
                    "body": "BankShield Authenticator Clone",
                    "items": ["Sponsored Ad above real app", "Unverified publisher ID"],
                    "kicker": "RED FLAG: FAKE DEVELOPER",
                    "flag": "sender",
                }

            stage_tag = "Stage One" if lvl == 5 else ("Stage Two" if lvl == 8 else "Stage Three")
            blocks = [
                {
                    "mood": "investigate",
                    "pause_after_sec": 0.3,
                    "shots": [
                        {
                            "narration_text": f"In {ctitle.lower()}, everything starts with an ordinary alert that blends right into your daily routine.",
                            "hold_sec": 0.2,
                            "graphic": {
                                "type": "headline",
                                "kicker": f"FTC ADVISORY · {stage_tag.upper()}",
                                "title": f"{ctitle}: How attackers mirror real consumer interfaces",
                                "highlight": ctitle,
                            },
                            "sfx": "pop_msg",
                        },
                        {
                            "narration_text": f"During {stage_tag.lower()}, victims scan the logo and button color for less than two seconds before tapping on autopilot.",
                            "hold_sec": 0.0,
                            "set_id": "living_room_night",
                            "camera_move": "whip_pan",
                            "composition_mode": "CHARACTER_CUTAWAY",
                            "actors": [{"role": "victim", "slot": "center", "face": "suspicious", "anim": "staring_at_phone"}],
                            "sfx": "phone_buzz",
                        },
                        {
                            "narration_text": f"In {ctitle.lower()}, every visual cue feels urgent without the clunky spelling mistakes people expect from old spam.",
                            "hold_sec": 0.0,
                            "set_id": "server_rack_room",
                            "camera_move": "dramatic_zoom",
                            "composition_mode": "SCREEN_FULL_HERO",
                            "ui_type": "terminal_code",
                            "screen_ui": {
                                "type": "terminal_code",
                                "header": f"kit-panel-{lvl}@relay",
                                "body": f"Mirroring headers for {ctitle}.",
                                "payload_lines": [
                                    f"$ start proxy --stage={lvl}",
                                    "SYNC -> brand_css loaded",
                                    "HOOK -> capture_otp enabled",
                                ],
                                "highlight_red_text": "capture_otp",
                                "badge_text": "PROXY ACTIVE",
                                "clock_text": "2:18",
                            },
                            "sfx": "typing_fast",
                        },
                    ],
                },
                {
                    "mood": "tension",
                    "pause_after_sec": 0.3,
                    "shots": [
                        {
                            "narration_text": f"Behind the {stage_tag.lower()} screen, an automated relay proxies each keystroke straight to the attacker console.",
                            "hold_sec": 0.2,
                            "graphic": {
                                "type": "flow",
                                "title": f"{stage_tag} Interception Chain",
                                "items": ["Victim Phone", "Proxy Page", "Attacker C2", "Real Bank"],
                                "item_icons": ["phone", "globe", "hacker", "bank"],
                                "attacker_index": 2,
                            },
                            "sfx": "glitch_zap",
                        },
                        {
                            "narration_text": f"In {ctitle.lower()}, the live relay forwards your fresh six-digit code to the real service before it can expire.",
                            "hold_sec": 0.0,
                            "set_id": "hacker_den",
                            "camera_move": "orbit_reveal",
                            "composition_mode": "CHARACTER_CUTAWAY",
                            "actors": [{"role": "scammer", "slot": "center", "face": "evil_grin", "anim": "typing"}],
                            "sfx": "none",
                        },
                    ],
                },
                {
                    "mood": "freeze",
                    "pause_after_sec": 0.6,
                    "shots": [
                        {
                            "narration_text": f"Pause on {stage_tag.lower()} right here and inspect the victim's screen—the giveaway sits right at the top.",
                            "hold_sec": 0.4,
                            "graphic": phone_graphic,
                            "sfx": "alarm_ping",
                        },
                    ],
                },
                {
                    "mood": "defense",
                    "pause_after_sec": 0.3,
                    "shots": [
                        {
                            "narration_text": f"To defeat {ctitle.lower()}, close the link, open your real app directly, and verify every alert inside.",
                            "hold_sec": 0.0,
                            "set_id": "cyber_ops_center",
                            "camera_move": "dramatic_zoom",
                            "composition_mode": "SCREEN_FULL_HERO",
                            "ui_type": "os_settings",
                            "screen_ui": {
                                "type": "os_settings",
                                "header": "Settings · Security",
                                "body": f"Verify alerts directly to beat {ctitle}.",
                                "payload_lines": ["Passkey Login", "Unknown Sender Filter", "Instant Card Lock"],
                                "toggle_state": True,
                                "badge_text": "VERIFIED CHECK",
                                "clock_text": "4:36",
                            },
                            "sfx": "whoosh",
                        },
                        {
                            "narration_text": f"Once you recognize {stage_tag.lower()}, the next escalation becomes obvious in {nxt_hint}.",
                            "hold_sec": 0.2,
                            "set_id": "bank_vault",
                            "camera_move": "static",
                            "composition_mode": "SCREEN_FULL_HERO",
                            "ui_type": "bank_wallet_alert",
                            "screen_ui": {
                                "type": "bank_wallet_alert",
                                "header": "Account Protection",
                                "body": f"Unrecognized {stage_tag.lower()} transfer blocked.",
                                "highlight_red_text": "blocked",
                                "badge_text": "TRANSFER STOPPED",
                                "clock_text": "4:38",
                            },
                            "sfx": "none",
                        },
                    ],
                },
            ]
        else:
            blocks = [
                {
                    "mood": "defense",
                    "pause_after_sec": 0.3,
                    "shots": [
                        {
                            "narration_text": "Now let's lock down your phone in sixty seconds with three settings that stop automated phishing relays cold.",
                            "hold_sec": 0.2,
                            "graphic": {
                                "type": "checklist",
                                "title": "60-Second Anti-Phishing Playbook",
                                "items": [
                                    "Switch banking & email from SMS codes to Passkeys",
                                    "Enable Filter Unknown Senders in Messages settings",
                                    "Check publisher names before installing any store app",
                                    "Verify card alerts strictly inside your real bank app",
                                ],
                                "accent": "safe",
                            },
                            "sfx": "pop_msg",
                        },
                        {
                            "narration_text": "First, replace text-message login codes with hardware-backed passkeys so a lookalike domain can never replay your sign-in.",
                            "hold_sec": 0.2,
                            "graphic": {
                                "type": "phone",
                                "phone_template": "os_settings",
                                "sender": "Account Security",
                                "body": "Passkeys bind your sign-in strictly to the real domain.",
                                "items": ["Passkeys: Enabled", "SMS Fallback: Disabled", "Security Alerts: Push Only"],
                            },
                            "sfx": "none",
                        },
                        {
                            "narration_text": "Second, forward suspicious text alerts to seven-seven-two-six so carriers block the sender number across the network.",
                            "hold_sec": 0.2,
                            "graphic": {
                                "type": "phone",
                                "phone_template": "report_spam",
                                "sender": "7726",
                                "body": "Wallet suspended. Verify card at bank-card-check.top now.",
                            },
                            "sfx": "whoosh",
                        },
                    ],
                },
                {
                    "mood": "resolve",
                    "pause_after_sec": 0.4,
                    "shots": [
                        {
                            "narration_text": "Every trap we examined relies on speed and panic—slow down for three seconds, check the real screen header, and share this warning with family.",
                            "hold_sec": 0.4,
                            "set_id": "host_studio",
                            "camera_move": "static",
                            "composition_mode": "CHARACTER_CUTAWAY",
                            "actors": [{"role": "host", "slot": "center", "face": "confident", "anim": "idle"}],
                            "sfx": "none",
                        },
                    ],
                },
            ]

        chapters.append(
            {
                "chapter_id": cid,
                "kind": kind,
                "chapter_title": ctitle,
                "card_kicker": kicker,
                "card_subtitle": sub,
                "hud_chapter_label": ctitle[:44],
                "show_title_card": kind != "intro",
                "threat_level": lvl,
                "threat_label": lbl,
                "source_name": "FTC Consumer Advice",
                "source_url": "https://consumer.ftc.gov/articles/how-recognize-and-avoid-phishing-scams",
                "verified_facts": [
                    f"{ctitle}: documented pattern in FTC consumer phishing alerts.",
                    "Real-time relay kits forward one-time codes within seconds of entry.",
                    "Passkeys and direct app checks block spoofed domain capture.",
                ],
                "victim_persona": "commuter" if lvl == 5 else ("student" if lvl == 8 else "shop_owner"),
                "scammer_persona": "phishing_ninja" if lvl == 5 else ("otp_interceptor" if lvl == 8 else "syndicate_boss"),
                "authority_persona": "it_security",
                "blocks": blocks,
            }
        )

    # Unique chapter-specific forensic lines so each trap chapter has original narration (zero verbatim repeats)
    trap_chapters = [ch for ch in chapters if ch["kind"] == "trap"]
    chapter_unique_lines: list[list[str]] = [
        [
            "Look at how realistic the typography looks inside a mobile browser before you check the top address bar.",
            "Investigators inspecting fresh phishing infrastructure saw hundreds of identical domain clones spinning up every afternoon.",
            "Because those scam domains burn out within hours, automated browser filters often lag behind the very first wave of texts.",
            "Even careful shoppers get caught when a bogus delivery or card alert lands minutes after a legitimate purchase.",
            "By swapping a single character in the subdomain, attackers disguise their relay portal behind familiar bank colors.",
            "Every digit entered on that lookalike page goes straight to a live operator console instead of your actual bank.",
        ],
        [
            "Once your credentials pass through the relay server, the attacker mirrors your real banking session in real time.",
            "Security researchers call this adversary-in-the-middle interception because the proxy sits invisibly between both screens.",
            "When your bank texts a six-digit verification code, typing it into the fake window hands the live token straight over.",
            "Within twenty seconds, the remote operator provisions your debit card onto a burner handset thousands of miles away.",
            "Notice that changing your password the next morning does not always kick out an already authorized mobile wallet token.",
            "That speed gap is why automated proxy kits outperform old-school static phishing pages by a wide margin.",
        ],
        [
            "Forensic logs from recent takedowns revealed sponsored mobile store ads bidding directly on official security app keywords.",
            "Victims searching in a hurry tapped the top sponsored clone without checking the small publisher name underneath.",
            "Inside the cloned utility, every recovery key and login prompt quietly streamed out to an unverified cloud endpoint.",
            "Analysts traced repeated payout wallets linking the clone developers back to organized credential-harvesting groups.",
            "Because the fake interface copies official icons pixel for pixel, the developer line is often the only early warning.",
            "Catching that mismatch takes two seconds and completely breaks the attacker's foothold before any code leaves your phone.",
        ],
    ]
    for ch_idx, ch in enumerate(trap_chapters):
        for line_idx, extra in enumerate(chapter_unique_lines[ch_idx % len(chapter_unique_lines)]):
            ch["blocks"][0]["shots"].append(
                {
                    "narration_text": extra,
                    "hold_sec": 0.0,
                    "set_id": "giant_phone_ui",
                    "camera_move": "static",
                    "composition_mode": "SCREEN_FULL_HERO",
                    "ui_type": "terminal_code",
                    "screen_ui": {
                        "type": "terminal_code",
                        "header": f"forensic-trace-{ch_idx + 1}",
                        "body": extra[:160],
                        "payload_lines": [f"$ trace --stage={ch_idx + 1}.{line_idx + 1}", "TTL: 180s | relay_active=true"],
                        "highlight_red_text": "relay_active=true",
                        "badge_text": "FORENSIC TRACE",
                        "clock_text": "3:51",
                    },
                    "sfx": "none",
                }
            )

    # Ensure every trap chapter's final lines cleanly bridge to the next chapter's title vocabulary
    for idx in range(len(chapters) - 1):
        nxt_title = chapters[idx + 1]["chapter_title"]
        last_shot = chapters[idx]["blocks"][-1]["shots"][-1]
        if chapters[idx]["kind"] == "intro":
            last_shot["narration_text"] = f"Let's walk through the screens live, starting with {nxt_title}."
        elif chapters[idx + 1]["kind"] == "defense":
            last_shot["narration_text"] = f"Now let's lock everything down with {nxt_title}."
        else:
            last_shot["narration_text"] = f"Next, see how the attack escalates in {nxt_title}."

    return {
        "schema_version": "2.0.0",
        "documentary_id": doc_id,
        "published_date": today,
        "title": title,
        "description": (
            f"A screen-by-screen forensic breakdown ({bp.label}) exposing how modern phishing relays hijack consumer "
            "accounts and the exact OS settings that stop them cold. "
            "Educational consumer-security documentary. Sources: FTC Consumer Advice, FBI IC3"
        ),
        "pinned_comment": "Have you switched your main bank and email accounts to passkeys yet? Yes or No",
        "tags": ["cybersecurity", "phishing breakdown", "phone security", "passkeys", "online safety", "trapblock"],
        "entity_tags": ["phishing_relay", "mobile_wallet", "passkeys", "app_store_clone"],
        "thumbnail_path": None,
        "thumbnail_text": "CHECK THIS LINE",
        "narrator": {"engine": "kokoro", "kokoro_voice": "am_michael", "kokoro_speed": 1.1},
        "structure": struct.value,
        "theme_id": theme_id,
        "music_id": music_id,
        "sfx_pack": sfx_pack,
        "caption_mode": "cc_only",
        "title_card_sec": 3.0,
        "end_screen_sec": 10.0,
        "sources": [
            {"name": "FTC Consumer Advice", "url": "https://consumer.ftc.gov/"},
            {"name": "FBI IC3", "url": "https://www.ic3.gov/"},
        ],
        "chapters": chapters,
    }


def validate_short_gates(payload: dict[str, Any], *, publish_at_iso: str) -> dict[str, Any]:
    """Run ALL pre-publish Pillar 0-4 quality gates on a Short storyboard."""
    episode = EpisodeDirector.model_validate(payload)
    sanitizer = PronunciationSanitizer.from_file(Path("config/pronunciation.json"))

    tts_leaks: list[str] = []
    spoken_lines: list[str] = []
    for shot in episode.shots:
        tts_leaks.extend(find_tts_markup_leaks(shot.narration_text))
        spoken = sanitizer.sanitize(shot.narration_text)
        assert_tts_clean(spoken, context=f"short.shot_{shot.shot_id}")
        spoken_lines.append(spoken)

    placeholder_leaks = find_placeholder_leaks(payload, path="short")
    assert_no_placeholders(payload, context="short")

    layout_rep = validate_storyboard_layout(payload, aspect="9x16", enforce_ratios=True)
    style_issues = style_qa_report(payload, aspect="9x16")
    yt_meta = build_youtube_metadata(payload, privacy_status="private", publish_at=publish_at_iso)
    ig_caption = build_instagram_caption(payload)

    ui_types = sorted({s.ui_type.value for s in episode.shots if s.ui_type is not None})
    passed = (
        len(tts_leaks) == 0
        and len(placeholder_leaks) == 0
        and layout_rep.passed
        and layout_rep.collision_count == 0
        and len(style_issues) == 0
    )
    return {
        "passed": passed,
        "episode_id": episode.episode_id,
        "title": episode.title,
        "archetype": episode.archetype.value if episode.archetype else None,
        "theme_id": episode.theme_id,
        "music_id": episode.music_id,
        "sfx_pack": episode.sfx_pack,
        "outro_style": episode.outro_style.value if episode.outro_style else None,
        "ui_types": ui_types,
        "shot_count": len(episode.shots),
        "word_count": episode.total_word_count(),
        "estimated_duration_sec": episode.estimated_duration_sec(),
        "tts_leaks": tts_leaks,
        "placeholder_leaks": placeholder_leaks,
        "layout": {
            "passed": layout_rep.passed,
            "collision_count": layout_rep.collision_count,
            "screen_hero_ratio": layout_rep.screen_hero_ratio,
            "split_stack_ratio": layout_rep.split_stack_ratio,
            "cutaway_ratio": layout_rep.cutaway_ratio,
            "issues": layout_rep.issues,
        },
        "style_issues": style_issues,
        "youtube_status": yt_meta["status"],
        "youtube_description_preview": yt_meta["snippet"]["description"][:160],
        "instagram_caption": ig_caption,
    }


def validate_longform_gates(payload: dict[str, Any], *, publish_at_iso: str) -> dict[str, Any]:
    """Run ALL pre-publish Pillar 0-4 quality gates on a Long-Form documentary."""
    doc = LongformDocumentary.model_validate(payload)
    sanitizer = PronunciationSanitizer.from_file(Path("config/pronunciation.json"))

    tts_leaks: list[str] = []
    spoken_shot_count = 0
    for ch in doc.chapters:
        for shot in ch.all_shots():
            if shot.narration_text.strip():
                tts_leaks.extend(find_tts_markup_leaks(shot.narration_text))
        rows = chapter_spoken_shots(ch, "kokoro", sanitizer)
        spoken_shot_count += sum(1 for r in rows if r[3])

    placeholder_leaks = find_placeholder_leaks(payload, path="longform")
    assert_no_placeholders(payload, context="longform")
    qa_issues = script_qa_report(doc)
    yt_meta = build_youtube_metadata(payload, privacy_status="private", allow_long_title=True, publish_at=publish_at_iso)

    ui_types = sorted(
        {
            *(s.ui_type.value for ch in doc.chapters for s in ch.all_shots() if s.ui_type is not None),
            *(
                s.graphic.phone_template.value
                for ch in doc.chapters
                for s in ch.all_shots()
                if s.graphic and s.graphic.phone_template
            ),
        }
    )
    passed = len(tts_leaks) == 0 and len(placeholder_leaks) == 0 and len(qa_issues) == 0
    return {
        "passed": passed,
        "documentary_id": doc.documentary_id,
        "title": doc.title,
        "structure": doc.structure.value if doc.structure else None,
        "theme_id": doc.theme_id,
        "music_id": doc.music_id,
        "sfx_pack": doc.sfx_pack,
        "ui_types": ui_types,
        "chapter_count": len(doc.chapters),
        "shot_count": doc.total_shot_count(),
        "spoken_shot_count": spoken_shot_count,
        "word_count": doc.total_word_count(),
        "estimated_duration_sec": doc.estimated_total_duration_sec(),
        "tts_leaks": tts_leaks,
        "placeholder_leaks": placeholder_leaks,
        "script_qa_issues": qa_issues,
        "youtube_status": yt_meta["status"],
    }


def run_short_pipeline(args: argparse.Namespace) -> list[dict[str, Any]]:
    ledger_path = Path(args.ledger)
    entries = load_ledger(ledger_path)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now(tz=UTC).strftime("%Y-%m-%d")
    publish_at_iso = args.publish_at or format_rfc3339_utc(compute_publish_at("short"))

    reports: list[dict[str, Any]] = []
    sim_entries = list(entries)
    has_live_llm = bool(get_gemini_api_keys()) and not args.offline_demo

    for run_idx in range(args.count):
        seed_key = f"short_{today}_{run_idx}_{args.topic}"
        plan = select_next_generation_plan(
            "short",
            sim_entries,
            seed_key=seed_key,
            archetype_override=args.archetype if run_idx == 0 and args.archetype else None,
        )

        chosen_slug = ""
        if has_live_llm and not args.offline_demo:
            from src.director.generate_director import generate_director_episode
            from src.ingest.feeds import run_ingestion

            story_json = out_dir / f"selected_story_{run_idx + 1}.json"
            story_payload = run_ingestion(out_path=story_json, topic_hint=args.topic or "")
            if not story_payload:
                raise RuntimeError("No eligible fresh consumer security story found from primary feeds.")
            ep, ep_path, _model = generate_director_episode(
                story_payload,
                drafts_dir=out_dir,
                archetype_override=plan["archetype_or_structure"],
                theme_id=plan["theme_id"],
                music_id=plan["music_id"],
                sfx_pack=plan["sfx_pack"],
                outro_style=OutroStyle(plan["outro_style"]),
                companion_longform=plan.get("companion_longform"),
            )
            payload = ep.model_dump(mode="json")
            chosen_slug = slugify_topic(payload["title"])
        else:
            # Pick a non-duplicate consumer topic from the verified demo pool
            chosen_topic: dict[str, Any] | None = None
            for cand in _DEMO_SHORT_TOPICS:
                dup, _ = is_duplicate_topic(cand["topic_slug"], cand["headline"], sim_entries)
                if not dup:
                    chosen_topic = dict(cand)
                    break
            if chosen_topic is None:
                chosen_topic = dict(_DEMO_SHORT_TOPICS[run_idx % len(_DEMO_SHORT_TOPICS)])
                chosen_topic["topic_slug"] = f"{chosen_topic['topic_slug']}_{run_idx + 1}"
            if args.topic and run_idx == 0:
                chosen_topic["headline"] = args.topic
                chosen_topic["topic_slug"] = slugify_topic(args.topic)
            chosen_slug = str(chosen_topic["topic_slug"])
            payload = _make_demo_short_storyboard(chosen_topic, plan, date_str=today)
            ep_path = out_dir / f"short_{run_idx + 1}_{payload['episode_id']}.json"
            ep_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

        report = validate_short_gates(payload, publish_at_iso=publish_at_iso)
        report["storyboard_path"] = str(ep_path)
        report["dry_run"] = bool(args.dry_run)
        if not report["passed"]:
            raise RuntimeError(f"Short quality gate FAILED (refusing upload): {json.dumps(report, indent=2)}")

        # Optional full render when --render is explicitly requested
        mp4_path: Path | None = None
        thumb_path: Path | None = None
        thumb_info: dict[str, Any] | None = None
        if args.render:
            from scripts.render_episode import render_episode

            mp4_path = out_dir / f"{payload['episode_id']}.mp4"
            render_res = render_episode(
                episode_path=ep_path,
                output_path=mp4_path,
                work_dir=out_dir / f"work_{payload['episode_id']}",
                mode=args.render_mode,
                snapshot_dir=args.snapshot_dir,
            )
            report["video_path"] = str(mp4_path)
            report["qa_report_path"] = str(render_res.get("qa_report", ""))
            if render_res.get("thumbnail"):
                cand_thumb = Path(str(render_res["thumbnail"]))
                if cand_thumb.is_file():
                    thumb_path = cand_thumb
                    thumb_info = render_res.get("thumbnail_info") if isinstance(render_res.get("thumbnail_info"), dict) else None
                    report["thumbnail_path"] = str(thumb_path)
                    if thumb_info is not None:
                        report["thumbnail_info"] = thumb_info

        yt_video_id: str | None = None
        yt_url: str | None = None
        actual_yt_privacy: str | None = None
        immediate = bool(getattr(args, "publish_now", False))
        ig_media_id: str | None = None
        ig_permalink: str | None = None
        fb_video_id: str | None = None
        fb_permalink: str | None = None
        if args.publish and not args.dry_run:
            if mp4_path is None or not mp4_path.is_file():
                raise RuntimeError("Refusing live publish without a QA-verified rendered MP4 (--render).")
            from src.publish.youtube_upload import (
                exchange_refresh_token,
                post_top_level_comment,
                upload_thumbnail,
                upload_video_resumable,
                wait_for_video_processing,
            )

            yt_meta = (
                build_youtube_metadata(payload, privacy_status="public", publish_at=None)
                if immediate
                else build_youtube_metadata(payload, privacy_status="private", publish_at=publish_at_iso)
            )
            yt_token = exchange_refresh_token(
                os.environ["YOUTUBE_CLIENT_ID"],
                os.environ["YOUTUBE_CLIENT_SECRET"],
                os.environ["YOUTUBE_REFRESH_TOKEN"],
            )
            uploaded = upload_video_resumable(mp4_path, yt_meta, access_token=yt_token)
            yt_video_id = str(uploaded["id"])
            yt_url = f"https://www.youtube.com/shorts/{yt_video_id}"
            actual_yt_privacy = str(
                (uploaded.get("status") or {}).get("privacyStatus") or ("public" if immediate else "private")
            )
            report["youtube_video_id"] = yt_video_id
            report["youtube_url"] = yt_url
            report["youtube_privacy"] = actual_yt_privacy
            print(f"OK: Published YouTube Short id={yt_video_id} ({actual_yt_privacy}) -> {yt_url}")
            if thumb_path is not None:
                wait_for_video_processing(yt_video_id, access_token=yt_token)
                report["youtube_thumbnail_uploaded"] = upload_thumbnail(
                    yt_video_id, thumb_path, access_token=yt_token
                )
            pinned = str(payload.get("pinned_comment") or "").strip()
            if pinned:
                post_top_level_comment(yt_video_id, pinned, access_token=yt_token)

            if os.environ.get("INSTAGRAM_BUSINESS_ACCOUNT_ID") and os.environ.get("INSTAGRAM_ACCESS_TOKEN"):
                from src.publish.instagram_upload import publish_reel_with_staging

                ig_res = publish_reel_with_staging(
                    video_path=mp4_path,
                    episode=payload,
                    ig_user_id=os.environ["INSTAGRAM_BUSINESS_ACCOUNT_ID"],
                    access_token=os.environ["INSTAGRAM_ACCESS_TOKEN"],
                    github_repo=os.environ.get("GITHUB_REPOSITORY"),
                    github_token=os.environ.get("GITHUB_TOKEN"),
                    cover_path=thumb_path,
                )
                ig_media_id = str(ig_res["media_id"])
                ig_permalink = str(ig_res.get("permalink") or "") or None
                report["instagram_media_id"] = ig_media_id
                report["instagram_permalink"] = ig_permalink
                report["instagram_cover_uploaded"] = bool(ig_res.get("cover_uploaded"))
                print(f"OK: Published Instagram Reel media_id={ig_media_id} cover={report['instagram_cover_uploaded']} -> {ig_permalink or ig_media_id}")

            fb_page_id = os.environ.get("FACEBOOK_PAGE_ID", "").strip()
            fb_token = (
                os.environ.get("FACEBOOK_ACCESS_TOKEN", "").strip()
                or os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
            )
            if fb_page_id and fb_token:
                from src.publish.facebook_upload import publish_facebook_reel

                fb_res = publish_facebook_reel(
                    video_path=mp4_path,
                    episode=payload,
                    page_id=fb_page_id,
                    access_token=fb_token,
                    thumbnail_path=thumb_path,
                )
                fb_video_id = str(fb_res["video_id"])
                fb_permalink = str(fb_res.get("permalink") or "") or None
                report["facebook_video_id"] = fb_video_id
                report["facebook_permalink"] = fb_permalink
                report["facebook_thumbnail_uploaded"] = bool(fb_res.get("thumbnail_uploaded"))
                print(f"OK: Published Facebook Reel video_id={fb_video_id} thumb={report['facebook_thumbnail_uploaded']} -> {fb_permalink or fb_video_id}")

            # Keep published/ and legacy data/published_history.json in sync
            pub_dir = Path("published")
            pub_dir.mkdir(parents=True, exist_ok=True)
            (pub_dir / f"{payload['episode_id']}.json").write_text(
                json.dumps(payload, indent=2) + "\n",
                encoding="utf-8",
            )
            legacy_hist_p = Path("data/published_history.json")
            if legacy_hist_p.is_file():
                from datetime import timedelta, timezone

                from src.ingest.feeds import compute_topic_fingerprint

                ist_tz = timezone(timedelta(hours=5, minutes=30))
                now_u = datetime.now(tz=UTC)
                legacy_hist = json.loads(legacy_hist_p.read_text(encoding="utf-8"))
                eps = [e for e in legacy_hist.get("episodes", []) if e.get("episode_id") != payload["episode_id"]]
                platforms = [p for p, ok in (("youtube", yt_video_id), ("instagram", ig_media_id), ("facebook", fb_video_id)) if ok]
                target_lbl = "all" if len(platforms) == 3 else ("both" if platforms == ["youtube", "instagram"] else ",".join(platforms))
                eps.append(
                    {
                        "episode_id": payload["episode_id"],
                        "title": payload.get("title"),
                        "source_url": payload.get("source_url"),
                        "source_name": payload.get("source_name"),
                        "topic_fingerprint": compute_topic_fingerprint(str(payload.get("title") or payload["episode_id"])),
                        "entity_tags": payload.get("entity_tags") or [],
                        "published_at_utc": now_u.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "published_date_ist": now_u.astimezone(ist_tz).strftime("%Y-%m-%d"),
                        "publish_target": target_lbl,
                        "youtube_id": yt_video_id,
                        "youtube_url": yt_url,
                        "youtube_privacy": actual_yt_privacy or ("public" if immediate else "private"),
                        "youtube_publish_at": None if immediate else publish_at_iso,
                        "instagram_media_id": ig_media_id,
                        "instagram_permalink": ig_permalink,
                        "facebook_video_id": fb_video_id,
                        "facebook_permalink": fb_permalink,
                    }
                )
                legacy_hist["episodes"] = eps
                legacy_hist_p.write_text(json.dumps(legacy_hist, indent=2) + "\n", encoding="utf-8")

        entry = LedgerEntry(
            id=payload["episode_id"],
            date_utc=datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            format="short",
            topic_slug=chosen_slug or slugify_topic(payload["title"]),
            headline=payload["title"],
            archetype_or_structure=str(payload.get("archetype") or plan["archetype_or_structure"]),
            theme_id=str(payload.get("theme_id") or plan["theme_id"]),
            ui_types=report["ui_types"],
            music_id=str(payload.get("music_id") or plan["music_id"]),
            youtube_video_id=yt_video_id,
            instagram_media_id=ig_media_id,
            status="dry_run" if args.dry_run else ("published" if immediate else "scheduled"),
            parent_longform_youtube_id=payload.get("parent_longform_youtube_id"),
            outro_style=payload.get("outro_style"),
            sfx_pack=payload.get("sfx_pack"),
        )
        # Keep in-memory rotation & topic deduplication across --count N while NEVER touching disk on --dry-run!
        sim_rec = entry.to_dict()
        sim_rec["status"] = "simulated_published"
        sim_entries.append(sim_rec)
        # Persist ledger BEFORE optional Telegram notification so a transient Telegram timeout never loses state.
        if not args.dry_run:
            append_ledger_entry(entry, ledger_path, dry_run=False)

        if args.notify_telegram and mp4_path is not None and mp4_path.is_file():
            tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
            tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
            if tg_token and tg_chat:
                try:
                    from src.publish.telegram_bot import send_photo, send_video

                    is_hd = args.render_mode == "shorts"
                    mode_tag = "DRY-RUN SAMPLE" if args.dry_run else ("PUBLISHED LIVE" if immediate else "SCHEDULED LIVE")
                    lines = [
                        f"TrapBlock Short {mode_tag} ({'1080x1920 @ 30fps' if is_hd else args.render_mode})",
                        f"{report['title']}",
                        f"Archetype: {report['archetype']} | Theme: {report['theme_id']} | Music: {report['music_id']}",
                        f"UI: {', '.join(report['ui_types'])}",
                        f"Screen Hero: {int(round(report['layout']['screen_hero_ratio'] * 100))}% | "
                        f"Collisions: {report['layout']['collision_count']} | TTS Leaks: 0",
                    ]
                    if yt_url:
                        if immediate:
                            lines.append(f"YouTube ({actual_yt_privacy or 'public'}): {yt_url}")
                        else:
                            lines.append(f"YouTube (publishAt {publish_at_iso}): {yt_url}")
                    if ig_permalink or ig_media_id:
                        lines.append(f"Instagram: {ig_permalink or ig_media_id}")
                    if fb_permalink or fb_video_id:
                        lines.append(f"Facebook: {fb_permalink or fb_video_id}")
                    tg_res = send_video(
                        mp4_path,
                        "\n".join(lines),
                        token=tg_token,
                        chat_id=tg_chat,
                        width=1080 if is_hd else 360,
                        height=1920 if is_hd else 640,
                        duration=int(round(float(report["estimated_duration_sec"]))),
                    )
                    report["telegram_message_id"] = tg_res.get("result", {}).get("message_id")
                    if thumb_path is not None and thumb_path.is_file():
                        badge_lbl = str((thumb_info or {}).get("badge") or "FRAUD ALERT")
                        headline_lbl = " ".join((thumb_info or {}).get("text_lines") or [report["title"]])
                        sub_lbl = str((thumb_info or {}).get("subtext") or "")
                        thumb_caption = f"Thumbnail (1080x1920) · {badge_lbl}\n{headline_lbl}"
                        if sub_lbl:
                            thumb_caption += f"\n{sub_lbl}"
                        tg_thumb = send_photo(thumb_path, thumb_caption, token=tg_token, chat_id=tg_chat)
                        report["telegram_thumbnail_message_id"] = tg_thumb.get("result", {}).get("message_id")
                except Exception as exc:
                    report["telegram_error"] = str(exc)[:240]
                    print(f"  WARN: Telegram notification failed (non-fatal): {str(exc)[:240]}", file=sys.stderr)

        reports.append(report)
    return reports


def run_longform_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    ledger_path = Path(args.ledger)
    entries = load_ledger(ledger_path)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now(tz=UTC).strftime("%Y-%m-%d")
    publish_at_iso = args.publish_at or format_rfc3339_utc(compute_publish_at("longform"))

    plan = select_next_generation_plan(
        "longform",
        entries,
        seed_key=f"longform_{today}_{args.topic}",
        structure_override=args.structure or None,
    )

    has_live_llm = bool(get_gemini_api_keys()) and not args.offline_demo
    if has_live_llm and not args.offline_demo:
        from src.longform.generate_documentary import generate_documentary

        doc, doc_path = generate_documentary(
            topic=args.topic or None,
            drafts_dir=out_dir,
            structure_override=plan["archetype_or_structure"],
            theme_id=plan["theme_id"],
            music_id=plan["music_id"],
            sfx_pack=plan["sfx_pack"],
        )
        payload = doc.model_dump(mode="json")
    else:
        payload = _make_demo_longform_documentary(plan, topic_override=args.topic or "", date_str=today)
        doc_path = out_dir / f"{payload['documentary_id']}.json"
        doc_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    report = validate_longform_gates(payload, publish_at_iso=publish_at_iso)
    report["storyboard_path"] = str(doc_path)
    report["dry_run"] = bool(args.dry_run)
    if not report["passed"]:
        raise RuntimeError(f"Long-Form quality gate FAILED (refusing upload): {json.dumps(report, indent=2)}")

    if not args.dry_run:
        entry = LedgerEntry(
            id=payload["documentary_id"],
            date_utc=datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            format="longform",
            topic_slug=slugify_topic(payload["title"]),
            headline=payload["title"],
            archetype_or_structure=str(payload.get("structure") or plan["archetype_or_structure"]),
            theme_id=str(payload.get("theme_id") or plan["theme_id"]),
            ui_types=report["ui_types"],
            music_id=str(payload.get("music_id") or plan["music_id"]),
            youtube_video_id=None,
            instagram_media_id=None,
            status="rendering",
            sfx_pack=payload.get("sfx_pack"),
        )
        append_ledger_entry(entry, ledger_path, dry_run=False)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TrapBlock unified local & CI pipeline CLI.")
    parser.add_argument("--format", choices=("short", "longform"), default=None, help="Content format to run.")
    parser.add_argument("--dry-run", action="store_true", help="Run all generators & quality gates without uploading or mutating ledger.")
    parser.add_argument("--publish", action="store_true", help="Perform live scheduled publish (blocked on --dry-run or any QA failure).")
    parser.add_argument("--publish-now", action="store_true", help="Publish immediately public on YouTube instead of waiting for scheduled publishAt (requires --publish).")
    parser.add_argument("--render", action="store_true", help="Also run full TTS + Three.js video render + FFmpeg QA.")
    parser.add_argument("--render-mode", choices=("preview", "hd_preview", "shorts"), default="shorts", help="Render resolution preset when --render is enabled.")
    parser.add_argument("--snapshot-dir", type=Path, default=None, help="Optional directory for per-shot render snapshots.")
    parser.add_argument("--notify-telegram", action="store_true", help="Send rendered sample MP4 to Telegram if secrets are configured.")
    parser.add_argument("--offline-demo", action="store_true", help="Use deterministic local storyboards without calling Gemini API.")
    parser.add_argument("--count", type=int, default=1, help="Number of consecutive episodes to generate (useful for --dry-run anti-repetition proof).")
    parser.add_argument("--topic", type=str, default="", help="Optional topic override.")
    parser.add_argument("--archetype", type=str, default="", help="Optional ShortArchetype override.")
    parser.add_argument("--structure", type=str, default="", help="Optional LongformStructure override.")
    parser.add_argument("--publish-at", type=str, default="", help="Optional ISO-8601 UTC publishAt timestamp.")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    parser.add_argument("--out-dir", type=Path, default=Path("out/dry_run"))
    parser.add_argument("--report-out", type=Path, default=None, help="Optional JSON file path to write the clean structured report.")
    parser.add_argument("--schedule-preview", action="store_true", help="Print & validate next 7 days of UTC/IST publish slots.")
    args = parser.parse_args(argv)

    if args.schedule_preview:
        cfg = load_schedule_config()
        preview = build_schedule_preview(days=7, config=cfg)
        print(format_schedule_table(preview))
        print(
            f"\nSchedule valid={preview['valid']} | Shorts/7d={preview['shorts_count']} | "
            f"Long-Form/7d={preview['longform_count']} | Min stagger >= {preview['min_stagger_hours_required']}h"
        )
        if not preview["valid"]:
            return 1
        if not args.format:
            return 0

    if not args.format:
        parser.error("Specify --format short|longform or --schedule-preview.")

    if args.format == "short":
        reports = run_short_pipeline(args)
        out_payload = {"format": "short", "count": len(reports), "results": reports}
        if args.report_out is not None:
            args.report_out.parent.mkdir(parents=True, exist_ok=True)
            args.report_out.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(out_payload, indent=2))
        return 0

    report = run_longform_pipeline(args)
    out_payload = {"format": "longform", "result": report}
    if args.report_out is not None:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out_payload, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
