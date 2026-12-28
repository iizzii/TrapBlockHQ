"""Long-Form Narrative Structure Rotation (4 distinct documentary blueprints).

Eliminates consecutive "5 Traps That Steal..." formula repetition by rotating
between 4 structurally different investigative blueprints tracked in ``state/publish_history.json``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class LongformStructure(StrEnum):
    """4 distinct long-form narrative blueprints — NEVER repeat consecutively."""

    ANATOMY_OF_A_HEIST = "ANATOMY_OF_A_HEIST"
    EVOLUTION_TIMELINE = "EVOLUTION_TIMELINE"
    LIVE_RED_FLAG_AUDIT = "LIVE_RED_FLAG_AUDIT"
    MYTH_BUSTER_INVESTIGATION = "MYTH_BUSTER_INVESTIGATION"


# Banned repetitive title formulas (Pillar 2.2 & 2.5)
REPETITIVE_LISTICLE_TITLE_RE = re.compile(
    r"(?:^\d+\s+|(?:\b\d+\s+(?:traps?|scams?)\s+that\s+(?:steal|drain)\b))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LongformBlueprintSpec:
    id: LongformStructure
    label: str
    title_style_guide: str
    chapter_plan: tuple[tuple[str, str, str], ...]  # (chapter_role, kind, purpose)
    pacing_rules: str


LONGFORM_BLUEPRINTS: dict[LongformStructure, LongformBlueprintSpec] = {
    LongformStructure.ANATOMY_OF_A_HEIST: LongformBlueprintSpec(
        id=LongformStructure.ANATOMY_OF_A_HEIST,
        label="Anatomy of a Heist",
        title_style_guide=(
            "Single investigative case-study title naming the real target/platform and concrete stakes "
            "(e.g. 'Inside the SIM Hijack That Emptied a Bank Account in 9 Minutes'). "
            "NEVER start with a number or use 'X Traps That Steal...'."
        ),
        chapter_plan=(
            ("cold_open", "intro", "Drop into minute zero of the breach with concrete stakes and verified numbers."),
            ("victim_pov", "trap", "Minute-by-minute reconstruction of what appeared on the victim's screen."),
            ("attack_chain", "trap", "Under the hood: exact attacker commands, proxy/spoof mechanics, and token theft."),
            ("forensic_breakdown", "trap", "Forensic trail: how investigators traced the exploit and the 2 missed red flags."),
            ("defense_playbook", "defense", "Exact 3-step consumer defense checklist + OS settings to block this attack chain."),
        ),
        pacing_rules="Pattern interrupt every 20-30s (screen zoom, forensic timeline, terminal reveal, or stat shock).",
    ),
    LongformStructure.EVOLUTION_TIMELINE: LongformBlueprintSpec(
        id=LongformStructure.EVOLUTION_TIMELINE,
        label="Evolution Timeline",
        title_style_guide=(
            "Transformation arc title showing how an everyday scam upgraded over time "
            "(e.g. 'How Fake Delivery Texts Evolved Into Automated Mobile Wallet Heists'). "
            "NEVER start with a number or use 'X Traps That Steal...'."
        ),
        chapter_plan=(
            ("cold_open", "intro", "Contrast an obvious old scam with today's nearly invisible automated version."),
            ("gen_1_amateur", "trap", "Era 1: Crude mass phishing / obvious typos and why it still hooked early victims."),
            ("gen_2_kit_scale", "trap", "Era 2: Phishing kits, SIM-boxes, and real-time 2FA proxy relays at scale."),
            ("gen_3_ai_automated", "trap", "Era 3: Modern AI voice cloning, sponsored app-store clones, or silent session theft."),
            ("future_proof_defense", "defense", "Modern defenses that stay resilient even as scammers automate further."),
        ),
        pacing_rules="Use escalating timeline graphics + side-by-side UI comparisons every 25s.",
    ),
    LongformStructure.LIVE_RED_FLAG_AUDIT: LongformBlueprintSpec(
        id=LongformStructure.LIVE_RED_FLAG_AUDIT,
        label="Live Red-Flag Audit",
        title_style_guide=(
            "Interactive viewer-challenge forensic title "
            "(e.g. 'Can You Spot the Fake Banking Screen? Real Scam Forensics'). "
            "NEVER start with a number or use 'X Traps That Steal...'."
        ),
        chapter_plan=(
            ("cold_open", "intro", "Put a deceptive real-world screen on display immediately and challenge viewers to audit 4 real traps."),
            ("audit_case_1", "trap", "Case 1 Audit: Full-screen UI inspection -> 3-second spot check -> zoom reveal + exploit trace."),
            ("audit_case_2", "trap", "Case 2 Audit: Browser/App Store clone audit -> highlight developer/domain mismatch -> impact."),
            ("audit_case_3", "trap", "Case 3 Audit: Account/Wallet alert audit -> hidden payload behind the button -> impact."),
            ("audit_case_4", "trap", "Case 4 Audit: Advanced OS/Permission prompt audit -> how stealth permissions hijack devices."),
            ("audit_checklist", "defense", "Rapid-fire 4-point visual verification playbook viewers can run in 5 seconds."),
        ),
        pacing_rules="Every audit chapter includes a crisp visual pause + zoomed spotlight reveal inside 20-30s loops.",
    ),
    LongformStructure.MYTH_BUSTER_INVESTIGATION: LongformBlueprintSpec(
        id=LongformStructure.MYTH_BUSTER_INVESTIGATION,
        label="Myth-Buster Investigation",
        title_style_guide=(
            "Counter-intuitive myth-breaking title challenging trusted habits "
            "(e.g. 'Why Your Favorite Security Habits Fail Against Modern Scams'). "
            "NEVER start with a number or use 'X Traps That Steal...'."
        ),
        chapter_plan=(
            ("cold_open", "intro", "Name the comfortable safety habit millions trust — then show the real breach that broke it."),
            ("myth_1", "trap", "Habit #1 Tested: e.g. 'The padlock icon / official app store means it is safe' — real bypass proof."),
            ("myth_2", "trap", "Habit #2 Tested: e.g. 'SMS 2FA codes stop hackers' — real-time relay / SIM-swap breakdown."),
            ("myth_3", "trap", "Habit #3 Tested: e.g. 'I would recognize a fake call or update' — AI clone / zero-day proof."),
            ("modern_upgrade_playbook", "defense", "Replace each broken habit 1-for-1 with modern phishing-resistant settings."),
        ),
        pacing_rules="Clear myth claim -> live screen proof of failure -> immediate modern upgrade.",
    ),
}


def pick_next_longform_structure(
    recent_structures: list[str] | tuple[str, ...],
    *,
    seed_key: str = "",
    override: str | None = None,
) -> LongformBlueprintSpec:
    """Pick a long-form narrative blueprint that NEVER repeats the previous 1-2 documentaries."""
    if override:
        normalized = override.strip().upper()
        for item in LongformStructure:
            if item.value == normalized:
                return LONGFORM_BLUEPRINTS[item]
        raise ValueError(
            f"Unknown LongformStructure {override!r}; expected one of {[s.value for s in LongformStructure]}."
        )

    blocked = {str(x).upper() for x in recent_structures[-2:]} if recent_structures else set()
    all_specs = list(LONGFORM_BLUEPRINTS.values())
    eligible = [spec for spec in all_specs if spec.id.value not in blocked]
    if not eligible:
        last_one = str(recent_structures[-1]).upper() if recent_structures else ""
        eligible = [spec for spec in all_specs if spec.id.value != last_one] or all_specs
    idx = sum(seed_key.encode("utf-8")) % len(eligible) if seed_key else 0
    return eligible[idx]


def is_repetitive_title_formula(title: str) -> bool:
    """True if title uses banned leading numeric prefix or 'X Traps That Steal...' cliché."""
    return bool(REPETITIVE_LISTICLE_TITLE_RE.search(str(title or "").strip()))
