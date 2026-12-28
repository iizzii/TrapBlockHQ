"""Shorts Storytelling Archetype Engine (5 distinct formats + 3 rotating outros).

Breaks YouTube "Inauthentic Content" and Instagram originality filters by ensuring
consecutive Shorts never share the same narrative structure, hook framing, or outro.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ShortArchetype(StrEnum):
    """5 distinct Shorts storytelling archetypes — NEVER repeat back-to-back."""

    SPOT_THE_RED_FLAG = "SPOT_THE_RED_FLAG"
    POV_LIVE_SCAM = "POV_LIVE_SCAM"
    DUAL_VIEW_ANATOMY = "DUAL_VIEW_ANATOMY"
    DEFENSE_FIRST_HOOK = "DEFENSE_FIRST_HOOK"
    MYTH_VS_REALITY = "MYTH_VS_REALITY"


class OutroStyle(StrEnum):
    """3 rotating high-share outro / loop mechanics for Shorts & Reels."""

    SHARE_CTA = "share_cta"
    COMMENT_TRIGGER = "comment_trigger"
    SEAMLESS_LOOP = "seamless_loop"


@dataclass(frozen=True)
class ArchetypeSpec:
    id: ShortArchetype
    label: str
    hook_rule: str
    beat_outline: str
    visual_direction: str
    preferred_ui_types: tuple[str, ...]
    allow_record_scratch: bool = False


ARCHETYPE_SPECS: dict[ShortArchetype, ArchetypeSpec] = {
    ShortArchetype.SPOT_THE_RED_FLAG: ArchetypeSpec(
        id=ShortArchetype.SPOT_THE_RED_FLAG,
        label="Spot The Red Flag",
        hook_rule=(
            "Frame 1 opens directly on a deceptive UI screen (SCREEN_FULL_HERO). "
            "Spoken hook (<10 words): challenge the viewer to spot the 1 giveaway detail right now."
        ),
        beat_outline=(
            "1) Visual trap UI challenge (<10-word hook) -> 2) Animated zoom + spotlight on the red flag -> "
            "3) 2-step breakdown of what happens if you tap -> 4) Exact 1-tap fix on screen."
        ),
        visual_direction=(
            "Lead with SCREEN_FULL_HERO (75-85% viewport) showing the spoofed URL, fake developer, or prompt. "
            "Zero character over the screen. Optional 1 brief <=2.0s CHARACTER_CUTAWAY reaction only."
        ),
        preferred_ui_types=("browser_phish", "app_store_clone", "sms_chat"),
    ),
    ShortArchetype.POV_LIVE_SCAM: ArchetypeSpec(
        id=ShortArchetype.POV_LIVE_SCAM,
        label="POV Live Scam Walkthrough",
        hook_rule=(
            "First-person real-time screen walkthrough starting mid-tap "
            "('POV: You just tapped that fake delivery text...')."
        ),
        beat_outline=(
            "1) Incoming lure on phone screen -> 2) Tap-by-tap screen progression showing the fake page/prompt -> "
            "3) What silently fires under the hood (code/token/transfer) -> 4) How to stop it immediately."
        ),
        visual_direction=(
            "Keep viewer glued to the device screen (SCREEN_FULL_HERO) with tap ripples and screen transitions "
            "every 1.5-2.5 seconds; optionally 1 SPLIT_STACK_VERTICAL beat pairing top UI with bottom reaction."
        ),
        preferred_ui_types=("sms_chat", "browser_phish", "bank_wallet_alert"),
    ),
    ShortArchetype.DUAL_VIEW_ANATOMY: ArchetypeSpec(
        id=ShortArchetype.DUAL_VIEW_ANATOMY,
        label="Dual-View Anatomy (Victim vs Hacker)",
        hook_rule=(
            "Open with immediate contrast between what looks normal on your phone and what fires on the attacker's terminal."
        ),
        beat_outline=(
            "1) 'WHAT YOU SEE' innocent UI trigger -> 2) Cut to 'WHAT THE HACKER SEES' dark terminal/C2 log -> "
            "3) Alternate 2-3 rapid cross-cuts exposing the hidden steal -> 4) Shut the attacker out on OS settings."
        ),
        visual_direction=(
            "Use SCREEN_FULL_HERO shots alternating dual_view_role='victim' ('WHAT YOU SEE', clean light UI) and "
            "dual_view_role='hacker' ('WHAT THE HACKER SEES', dark terminal_code/C2 UI)."
        ),
        preferred_ui_types=("sms_chat", "terminal_code", "browser_phish", "os_settings"),
    ),
    ShortArchetype.DEFENSE_FIRST_HOOK: ArchetypeSpec(
        id=ShortArchetype.DEFENSE_FIRST_HOOK,
        label="Defense-First Hook",
        hook_rule=(
            "Open directly on the exact OS setting toggle ('Turn this 1 iPhone setting on right now — here's why')."
        ),
        beat_outline=(
            "1) OS Settings toggle highlighted on Frame 1 -> 2) Flashback to the live exploit it blocks -> "
            "3) Show the damage to an unpatched/default device -> 4) Return to toggle ON state confirming protection."
        ),
        visual_direction=(
            "Frame 1 MUST use ui_type='os_settings' in SCREEN_FULL_HERO showing the exact toggle/setting menu. "
            "Contrast with the real attack screen in the middle, then close on the protected setting."
        ),
        preferred_ui_types=("os_settings", "terminal_code", "browser_phish"),
    ),
    ShortArchetype.MYTH_VS_REALITY: ArchetypeSpec(
        id=ShortArchetype.MYTH_VS_REALITY,
        label="Myth vs Reality",
        hook_rule=(
            "Challenge an everyday security assumption in <10 words "
            "('Think SMS codes protect you? Watch one break live.')."
        ),
        beat_outline=(
            "1) Shatter the everyday myth on screen -> 2) Live UI demonstration of the real bypass payload -> "
            "3) Real-world consequence on bank/account screen -> 4) Phishing-resistant replacement (Passkey/App 2FA/setting)."
        ),
        visual_direction=(
            "SCREEN_FULL_HERO throughout the myth breakdown and bypass demonstration; show concrete payload "
            "lines or bank alert UI, never generic filler lockscreens."
        ),
        preferred_ui_types=("bank_wallet_alert", "browser_phish", "terminal_code", "os_settings"),
    ),
}

OUTRO_INSTRUCTIONS: dict[OutroStyle, str] = {
    OutroStyle.SHARE_CTA: (
        "End with a sharp, natural share warning naming the exact everyday platform, e.g. "
        "'Send this to someone who uses iPhone before they tap this.' Complete sentence with '.', '!' or '?'."
    ),
    OutroStyle.COMMENT_TRIGGER: (
        "End with a fast binary comment trigger tied directly to the red flag shown on screen, e.g. "
        "'Did you catch the fake URL before the zoom? Comment yes or no.' Complete sentence."
    ),
    OutroStyle.SEAMLESS_LOOP: (
        "End with a clean complete closing clause that tees up the opening hook smoothly on replay "
        "WITHOUT repeating Shot 1's words verbatim, e.g. 'Check that one line first—or watch how fast it starts.'"
    ),
}


def pick_next_archetype(
    recent_archetypes: list[str] | tuple[str, ...],
    *,
    seed_key: str = "",
    override: str | None = None,
) -> ArchetypeSpec:
    """Select a Shorts archetype that NEVER repeats the previous 1-2 published Shorts."""
    if override:
        normalized = override.strip().upper()
        for arch in ShortArchetype:
            if arch.value == normalized:
                return ARCHETYPE_SPECS[arch]
        raise ValueError(
            f"Unknown ShortArchetype {override!r}; expected one of {[a.value for a in ShortArchetype]}."
        )

    blocked = {str(x).upper() for x in recent_archetypes[-2:]} if recent_archetypes else set()
    all_specs = list(ARCHETYPE_SPECS.values())
    eligible = [spec for spec in all_specs if spec.id.value not in blocked]
    if not eligible:
        last_one = str(recent_archetypes[-1]).upper() if recent_archetypes else ""
        eligible = [spec for spec in all_specs if spec.id.value != last_one] or all_specs
    idx = sum(seed_key.encode("utf-8")) % len(eligible) if seed_key else 0
    return eligible[idx]


def pick_next_outro_style(
    recent_outros: list[str] | tuple[str, ...],
    *,
    seed_key: str = "",
) -> OutroStyle:
    """Rotate between share_cta, comment_trigger, and seamless_loop."""
    blocked = {str(x).lower() for x in recent_outros[-1:]} if recent_outros else set()
    eligible = [o for o in OutroStyle if o.value not in blocked] or list(OutroStyle)
    idx = sum(seed_key.encode("utf-8")) % len(eligible) if seed_key else 0
    return eligible[idx]
