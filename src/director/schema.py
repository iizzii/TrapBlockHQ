"""Strict Pydantic v2 contract for TrapBlock episode Director JSON storyboards.

The LLM MUST NEVER generate Three.js or rendering code. It outputs strictly
validated JSON conforming to :class:`EpisodeDirector` (exported to
``src/director/director_schema.json``), referencing pre-built modular sets,
characters, expressions, animations, camera moves, props, and CC0 SFX.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from src.audio.tts_guard import assert_no_placeholders, assert_tts_clean, find_placeholder_leaks
from src.director.archetypes import OutroStyle, ShortArchetype
from src.director.layout_guard import CompositionMode

EPISODE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
HEX_COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")
TITLE_COUNT_SPAM_PATTERN = re.compile(r"\(\+\d+\)")
LEADING_NUMERIC_TITLE_PATTERN = re.compile(r"^\d+\s+")
REPETITIVE_TRAPS_TITLE_PATTERN = re.compile(r"\b\d+\s+(?:traps?|scams?)\s+that\s+(?:steal|drain)\b", re.IGNORECASE)
BANNED_LITERAL_SUBSTRINGS: tuple[str, ...] = (
    "http://",
    "https://",
    "www.",
    "?at_medium",
    "traffic_source=rss",
    "news246",
    "246newsroom",
    "news247",
    "247newsroom",
)
BANNED_WORD_PATTERN = re.compile(r"\b(todo|fixme|placeholder)\b", re.IGNORECASE)
HASHTAG_SHORTS_PATTERN = re.compile(r"#shorts\b", re.IGNORECASE)
BANNED_META_SUBSTRINGS: tuple[str, ...] = (
    "loop warning",
    "app review loop",
    "seamless loop",
    "loop bridge",
    "pattern interrupt",
    "hook visual",
    "beat 1",
    "beat 2",
    "beat 3",
    "beat 4",
    "beat 5",
    "insert text",
    "cta here",
)


def find_meta_jargon(text: str) -> list[str]:
    """Return any internal prompt/production jargon phrases that must never appear on screen."""
    lowered = text.lower()
    return [phrase for phrase in BANNED_META_SUBSTRINGS if phrase in lowered]


def find_banned_terms(text: str, *, check_shorts_tag: bool = False) -> list[str]:
    """Return any policy-banned substrings, meta jargon, or placeholder tokens found in ``text``."""
    lowered = text.lower()
    hits = [token for token in BANNED_LITERAL_SUBSTRINGS if token in lowered]
    hits.extend(find_meta_jargon(text))
    word_match = BANNED_WORD_PATTERN.search(text)
    if word_match:
        hits.append(word_match.group(1))
    if check_shorts_tag and HASHTAG_SHORTS_PATTERN.search(text):
        hits.append("#Shorts")
    return hits


class SetId(StrEnum):
    """Seventeen distinct reusable low-poly 3D mini-sets."""

    LIVING_ROOM_NIGHT = "living_room_night"
    HACKER_DEN = "hacker_den"
    GIANT_PHONE_UI = "giant_phone_ui"
    BANK_VAULT = "bank_vault"
    SERVER_RACK_ROOM = "server_rack_room"
    CAFE_WIFI = "cafe_wifi"
    ATM_STREET = "atm_street"
    CRYPTO_TUNNEL = "crypto_tunnel"
    COURTROOM_JAIL = "courtroom_jail"
    OFFICE_HR_DESK = "office_hr_desk"
    FRONT_DOOR_DELIVERY = "front_door_delivery"
    SPLIT_SCREEN_CALL = "split_screen_call"
    GAMER_BEDROOM = "gamer_bedroom"
    CHECKOUT_COUNTER = "checkout_counter"
    PARKING_LOT_QR = "parking_lot_qr"
    CYBER_OPS_CENTER = "cyber_ops_center"
    HOST_STUDIO = "host_studio"


class VictimPersona(StrEnum):
    """Story-matched victim look (renderer casting: age, outfit, hair, build)."""

    TEEN = "teen"
    STUDENT = "student"
    YOUNG_ADULT = "young_adult"
    PARENT = "parent"
    OFFICE_WORKER = "office_worker"
    SHOP_OWNER = "shop_owner"
    SENIOR = "senior"
    GAMER = "gamer"
    HOMEOWNER = "homeowner"
    COMMUTER = "commuter"


class ScammerPersona(StrEnum):
    """Story-matched attacker look (renderer casting)."""

    HOODIE_HACKER = "hoodie_hacker"
    FAKE_AGENT = "fake_agent"
    CALL_CENTER = "call_center"
    FAKE_COURIER = "fake_courier"
    CATFISH = "catfish"
    FAKE_RECRUITER = "fake_recruiter"
    CYBER_GANG = "cyber_gang"
    SYNDICATE_OPERATOR = "syndicate_operator"
    # Brand style guide ATTACKER_POOL (matte black + crimson red). Legacy personas above are
    # mapped onto these four archetypes by src/director/style.py and renderer cast.js.
    PHISHING_NINJA = "phishing_ninja"
    SIM_BOX_OPERATOR = "sim_box_operator"
    OTP_INTERCEPTOR = "otp_interceptor"
    SYNDICATE_BOSS = "syndicate_boss"


class AuthorityPersona(StrEnum):
    """Story-matched authority / defender look (renderer casting)."""

    POLICE = "police"
    FEDERAL_AGENT = "federal_agent"
    BANK_FRAUD_TEAM = "bank_fraud_team"
    IT_SECURITY = "it_security"
    JUDGE = "judge"
    CONSUMER_ADVOCATE = "consumer_advocate"


class CameraMove(StrEnum):
    """Supported deterministic camera choreography presets."""

    STATIC = "static"
    WHIP_PAN = "whip_pan"
    DRAMATIC_ZOOM = "dramatic_zoom"
    PHONE_CLOSE_UP = "phone_close_up"
    ORBIT_REVEAL = "orbit_reveal"
    FREEZE_FRAME = "freeze_frame"
    SHAKE_IMPACT = "shake_impact"


class ActorRole(StrEnum):
    """Modular blocky character archetypes."""

    VICTIM = "victim"
    SCAMMER = "scammer"
    AUTHORITY = "authority"
    BYSTANDER = "bystander"
    HOST = "host"


class ActorSlot(StrEnum):
    """Horizontal stage slots inside a mini-set."""

    LEFT = "left"
    CENTER = "center"
    RIGHT = "right"


class FaceExpression(StrEnum):
    """Procedural 2D canvas face textures mapped to blocky heads."""

    CALM = "calm"
    SHOCKED = "shocked"
    SMUG = "smug"
    PANICKED = "panicked"
    SUSPICIOUS = "suspicious"
    EVIL_GRIN = "evil_grin"
    # Locked host (HOST_WHITE_INVESTIGATOR) presenter states.
    ALERT = "alert"
    EXPLAINING = "explaining"
    WARNING = "warning"
    CONFIDENT = "confident"


class ActorAnim(StrEnum):
    """Deterministic keyframe/sine animation library for blocky rigs."""

    IDLE = "idle"
    TYPING = "typing"
    STARING_AT_PHONE = "staring_at_phone"
    ANSWERING_CALL = "answering_call"
    PANIC_WAVE = "panic_wave"
    CASH_FLYING = "cash_flying"
    RUNNING = "running"
    POINTING = "pointing"
    DOOR_KICK = "door_kick"
    SMUG_NOD = "smug_nod"
    PRESENTING = "presenting"


class DeviceUIType(StrEnum):
    """Pillar 2 context-matched UI mockup categories dynamically selected per shot."""

    SMS_CHAT = "sms_chat"
    BROWSER_PHISH = "browser_phish"
    OS_SETTINGS = "os_settings"
    APP_STORE_CLONE = "app_store_clone"
    TERMINAL_CODE = "terminal_code"
    BANK_WALLET_ALERT = "bank_wallet_alert"


class ScreenUIType(StrEnum):
    """Dynamic 2D canvas UI templates rendered onto in-world 3D screens & device heroes."""

    SMS = "sms"
    WHATSAPP = "whatsapp"
    BANK_BALANCE = "bank_balance"
    PHISHING_URL = "phishing_url"
    CALLER_ID = "caller_id"
    OTP_ALERT = "otp_alert"
    CRYPTO_DRAIN = "crypto_drain"
    SAFE_VERIFIED_SITE = "safe_verified_site"
    APP_STORE_LISTING = "app_store_listing"
    COOKIE_HIJACK = "cookie_hijack"
    ALERT_REPORT = "alert_report"
    # Canonical Pillar 2 context-matched UI mockup types
    SMS_CHAT = "sms_chat"
    BROWSER_PHISH = "browser_phish"
    OS_SETTINGS = "os_settings"
    APP_STORE_CLONE = "app_store_clone"
    TERMINAL_CODE = "terminal_code"
    BANK_WALLET_ALERT = "bank_wallet_alert"


SCREEN_UI_TO_DEVICE_UI: dict[str, DeviceUIType] = {
    "sms": DeviceUIType.SMS_CHAT,
    "whatsapp": DeviceUIType.SMS_CHAT,
    "sms_chat": DeviceUIType.SMS_CHAT,
    "sms_thread": DeviceUIType.SMS_CHAT,
    "imessage_thread": DeviceUIType.SMS_CHAT,
    "phishing_url": DeviceUIType.BROWSER_PHISH,
    "safe_verified_site": DeviceUIType.BROWSER_PHISH,
    "browser_phish": DeviceUIType.BROWSER_PHISH,
    "phishing_webpage": DeviceUIType.BROWSER_PHISH,
    "os_settings": DeviceUIType.OS_SETTINGS,
    "defense_action": DeviceUIType.OS_SETTINGS,
    "alert_report": DeviceUIType.OS_SETTINGS,
    "app_store_listing": DeviceUIType.APP_STORE_CLONE,
    "app_store_clone": DeviceUIType.APP_STORE_CLONE,
    "cookie_hijack": DeviceUIType.TERMINAL_CODE,
    "terminal_code": DeviceUIType.TERMINAL_CODE,
    "bank_balance": DeviceUIType.BANK_WALLET_ALERT,
    "crypto_drain": DeviceUIType.BANK_WALLET_ALERT,
    "otp_alert": DeviceUIType.BANK_WALLET_ALERT,
    "bank_otp_alert": DeviceUIType.BANK_WALLET_ALERT,
    "bank_wallet_alert": DeviceUIType.BANK_WALLET_ALERT,
    "caller_id": DeviceUIType.SMS_CHAT,
}

_OS_SETTING_CONTEXT_RE = re.compile(
    r"\b(settings?\s+app|lockdown mode|ios update|android update|software update|mobilebackup|"
    r"icloud backup|toggle\b|permission prompt|usb restricted|unknown apps|passkey setting)\b",
    re.IGNORECASE,
)
_TERMINAL_DEVOPS_CONTEXT_RE = re.compile(
    r"\b(git clone|git repo|sqlite|powershell|bash script|npm install|pip install|"
    r"devops|api key|c2 server|command line|terminal command|reverse shell)\b",
    re.IGNORECASE,
)


def validate_ui_type_matches_exploit(
    ui_type: DeviceUIType | str | None,
    text_context: str,
    *,
    has_cvv_fields: bool = False,
) -> str | None:
    """Validate that ``ui_type`` matches the actual exploit mechanism (Pillar 2.3)."""
    if ui_type is None:
        return None
    norm = ui_type.value if isinstance(ui_type, DeviceUIType) else str(ui_type).strip().lower()
    if _OS_SETTING_CONTEXT_RE.search(text_context) and (norm == DeviceUIType.SMS_CHAT.value or has_cvv_fields):
        return (
            f"ui_type='{norm}' mismatches an OS settings/update exploit; "
            "use ui_type='os_settings' (never SMS bubbles or credit-card CVV forms)."
        )
    if _TERMINAL_DEVOPS_CONTEXT_RE.search(text_context) and (
        norm in (DeviceUIType.SMS_CHAT.value, DeviceUIType.BANK_WALLET_ALERT.value) or has_cvv_fields
    ):
        return (
            f"ui_type='{norm}' mismatches a terminal/DevOps/SQLite/Git exploit; "
            "use ui_type='terminal_code'."
        )
    return None


class PropId(StrEnum):
    """Reusable low-poly 3D storytelling metaphor props."""

    GLOWING_CABLE = "glowing_cable"
    CASH_STACKS = "cash_stacks"
    AI_VOICE_BOX = "ai_voice_box"
    RED_ARROW = "red_arrow"
    WARNING_STAMP = "warning_stamp"
    LOCK_ICON = "lock_icon"
    WIFI_WAVES = "wifi_waves"
    DATA_PACKETS = "data_packets"


class SfxId(StrEnum):
    """Procedural CC0 sound effects synthesized by ``generate_sfx_bank.py``."""

    NONE = "none"
    PHONE_BUZZ = "phone_buzz"
    POP_MSG = "pop_msg"
    TYPING_FAST = "typing_fast"
    CASH_DRAIN = "cash_drain"
    GLITCH_ZAP = "glitch_zap"
    RECORD_SCRATCH = "record_scratch"
    ALARM_PING = "alarm_ping"
    BASS_DROP = "bass_drop"
    WHOOSH = "whoosh"


class MusicMood(StrEnum):
    """Loopable CC0 underscore tension moods."""

    TENSE_PULSE = "tense_pulse"
    ESCALATION_DRIVE = "escalation_drive"
    FREEZE_CUT = "freeze_cut"
    DEFENSE_RESOLVE = "defense_resolve"


class BeatId(StrEnum):
    """Viral 5-beat pacing structure for 40–52 second Shorts."""

    HOOK = "hook"
    SETUP = "setup"
    ESCALATION = "escalation"
    TWIST_DEFENSE = "twist_defense"
    LOOP_ENDING = "loop_ending"


class ScreenUI(BaseModel):
    """Dynamic 2D canvas content mapped onto an in-world phone, monitor, or device hero."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: ScreenUIType
    header: str = Field(..., min_length=1, max_length=80)
    body: str = Field(..., min_length=1, max_length=280)
    highlight_red_text: str | None = Field(default=None, max_length=120)
    badge_text: str | None = Field(
        default=None,
        max_length=36,
        description="Optional story-accurate status pill/footer text shown on the screen card.",
    )
    amount_start: float | None = Field(default=None)
    amount_end: float | None = Field(default=None)
    payload_lines: list[str] = Field(
        default_factory=list,
        max_length=6,
        description="Topic-specific lines for terminal_code, os_settings toggles, or app_store_clone rows.",
    )
    toggle_state: bool | None = Field(
        default=None,
        description="For os_settings: visual state of the highlighted setting toggle (True=ON, False=OFF).",
    )
    developer_name: str | None = Field(
        default=None,
        max_length=64,
        description="For app_store_clone: explicit publisher/developer string shown under the app title.",
    )
    is_sponsored: bool | None = Field(
        default=None,
        description="For app_store_clone: whether the listing displays a Sponsored ad tag.",
    )
    clock_text: str | None = Field(
        default=None,
        max_length=16,
        description="Optional topic-specific device status clock (never hardcoded stock Apple clock).",
    )

    @field_validator("amount_start", "amount_end")
    @classmethod
    def _must_be_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("ScreenUI currency amounts must be finite numbers.")
        return value

    @field_validator("header", "body", "highlight_red_text", "badge_text", "developer_name", "clock_text")
    @classmethod
    def _no_meta_jargon(cls, value: str | None) -> str | None:
        if value is None:
            return None
        hits = find_meta_jargon(value)
        if hits:
            raise ValueError(f"ScreenUI text contains internal meta jargon: {hits}")
        assert_no_placeholders(value, context="screen_ui")
        return value

    @field_validator("payload_lines")
    @classmethod
    def _validate_payload_lines(cls, lines: list[str]) -> list[str]:
        cleaned: list[str] = []
        for line in lines:
            text = line.strip()
            if not text or len(text) > 120:
                raise ValueError("ScreenUI payload_lines entries must be 1-120 characters.")
            assert_no_placeholders(text, context="screen_ui.payload_lines")
            cleaned.append(text)
        return cleaned


class PhoneUITemplate(StrEnum):
    """Data-driven 2D device screens drawn by the reusable UI mockup library."""

    SMS_THREAD = "sms_thread"
    IMESSAGE_THREAD = "imessage_thread"
    PHISHING_WEBPAGE = "phishing_webpage"
    BANK_OTP_ALERT = "bank_otp_alert"
    DEFENSE_ACTION = "defense_action"
    # Pillar 2 context-matched UI mockup templates
    SMS_CHAT = "sms_chat"
    BROWSER_PHISH = "browser_phish"
    OS_SETTINGS = "os_settings"
    APP_STORE_CLONE = "app_store_clone"
    TERMINAL_CODE = "terminal_code"
    BANK_WALLET_ALERT = "bank_wallet_alert"


class PhoneUIMode(StrEnum):
    """Presentation mode of the 2D smartphone component."""

    PIP = "pip"
    TAKEOVER = "takeover"
    SPLIT_STACK = "split_stack"


PHONE_UI_FLAGS: tuple[str, ...] = ("sender", "url", "amount", "body")


class PhoneUI(BaseModel):
    """Readable 2D smartphone screen with an optional red-flag arrow and bracket callout."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    template: PhoneUITemplate
    mode: PhoneUIMode = PhoneUIMode.PIP
    sender: str | None = Field(default=None, max_length=48)
    body: str | None = Field(default=None, max_length=220)
    url: str | None = Field(default=None, max_length=60)
    amount: str | None = Field(default=None, max_length=20)
    stamp: str | None = Field(default=None, max_length=18)
    items: list[str] = Field(default_factory=list, max_length=4)
    highlight: str | None = Field(default=None, max_length=60)
    flag: Literal["sender", "url", "amount", "body"] | None = None

    @field_validator("sender", "body", "url", "amount", "stamp", "highlight")
    @classmethod
    def _text_clean(cls, value: str | None) -> str | None:
        if not value:
            return None
        hits = find_meta_jargon(value)
        if hits or BANNED_WORD_PATTERN.search(value):
            raise ValueError(f"PhoneUI text contains internal meta jargon or placeholder tokens: {value!r}")
        assert_no_placeholders(value, context="phone_ui")
        return value

    @field_validator("items")
    @classmethod
    def _items_clean(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for item in values:
            text = item.strip()
            if not text or len(text) > 80:
                raise ValueError("PhoneUI items must be 1-80 characters.")
            assert_no_placeholders(text, context="phone_ui.items")
            out.append(text)
        return out

    @model_validator(mode="after")
    def _template_requirements(self) -> PhoneUI:
        tpl = self.template
        if tpl in (
            PhoneUITemplate.SMS_THREAD,
            PhoneUITemplate.SMS_CHAT,
            PhoneUITemplate.IMESSAGE_THREAD,
            PhoneUITemplate.BANK_OTP_ALERT,
            PhoneUITemplate.BANK_WALLET_ALERT,
        ) and not (self.sender and self.body):
            raise ValueError(f"phone_ui '{tpl.value}' requires sender and body (the visible message text).")
        if tpl == PhoneUITemplate.IMESSAGE_THREAD and self.sender and "@" not in self.sender:
            raise ValueError("phone_ui 'imessage_thread' sender must be the attacker's email address.")
        if tpl in (PhoneUITemplate.PHISHING_WEBPAGE, PhoneUITemplate.BROWSER_PHISH) and not (self.url and self.sender):
            raise ValueError(f"phone_ui '{tpl.value}' requires url (address bar) and sender (site header).")
        if tpl in (PhoneUITemplate.DEFENSE_ACTION, PhoneUITemplate.OS_SETTINGS) and not (self.body or self.items):
            raise ValueError(f"phone_ui '{tpl.value}' requires body or items (the OS setting / action shown on screen).")
        if tpl == PhoneUITemplate.APP_STORE_CLONE and not (self.sender and self.body):
            raise ValueError("phone_ui 'app_store_clone' requires sender (developer name) and body (app listing).")
        if tpl == PhoneUITemplate.TERMINAL_CODE and not (self.body or self.items):
            raise ValueError("phone_ui 'terminal_code' requires body or items (real command / code lines).")
        if self.flag:
            if tpl == PhoneUITemplate.DEFENSE_ACTION:
                raise ValueError("defense_action is a defense screen; it cannot carry a red flag.")
            present = {
                "sender": bool(self.sender),
                "url": bool(self.url),
                "amount": bool(self.amount),
                "body": bool(self.highlight and self.body and self.highlight.lower() in self.body.lower()),
            }
            if not present[self.flag]:
                raise ValueError(
                    f"phone_ui flag '{self.flag}' must point at visible content"
                    + (" (set highlight to a phrase that appears verbatim in body)." if self.flag == "body" else ".")
                )
        return self


class Actor(BaseModel):
    """Single blocky character placed inside a shot."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: ActorRole
    slot: ActorSlot
    face: FaceExpression
    anim: ActorAnim
    accessory: Literal["none", "hoodie", "glasses", "cap", "badge", "headset"] | None = None
    color_hex: str | None = Field(default=None, description="Optional #RRGGBB torso tint.")

    @field_validator("color_hex")
    @classmethod
    def _validate_hex(cls, value: str | None) -> str | None:
        if value is not None and not HEX_COLOR_PATTERN.match(value):
            raise ValueError("color_hex must match #RRGGBB.")
        return value


class Shot(BaseModel):
    """Atomic 1.2s–3.0s visual beat directed inside a 3D mini-set."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    shot_id: int = Field(..., ge=1)
    beat: BeatId | None = None
    narration_text: str = Field(..., min_length=2, max_length=260)
    duration_sec: float = Field(default=2.2, ge=1.2, le=3.0)
    actual_duration_sec: float | None = Field(
        default=None,
        gt=0.2,
        le=8.0,
        description="Measured spoken duration populated after kokoro-onnx synthesis.",
    )
    set_id: SetId
    camera_move: CameraMove
    composition_mode: CompositionMode | None = Field(
        default=None,
        description="Pillar 1 composition mode: SCREEN_FULL_HERO, SPLIT_STACK_VERTICAL, or CHARACTER_CUTAWAY.",
    )
    ui_type: DeviceUIType | None = Field(
        default=None,
        description="Pillar 2 context-matched UI mockup category for active device screens.",
    )
    dual_view_role: Literal["victim", "hacker"] | None = Field(
        default=None,
        description="For DUAL_VIEW_ANATOMY: labels shot as 'WHAT YOU SEE' (victim) or 'WHAT THE HACKER SEES' (hacker).",
    )
    actors: list[Actor] = Field(default_factory=list, max_length=3)
    screen_ui: ScreenUI | None = None
    phone_ui: PhoneUI | None = None
    props: list[PropId] = Field(default_factory=list, max_length=6)
    sfx: SfxId = SfxId.NONE
    music_mood: MusicMood = MusicMood.TENSE_PULSE
    hud_label: str | None = Field(
        default=None,
        max_length=48,
        description="Optional short safe-zone badge (e.g., 'RED FLAG', '-$4,500').",
    )

    @field_validator("narration_text")
    @classmethod
    def _check_narration_clean(cls, value: str) -> str:
        assert_tts_clean(value, context="shot.narration_text")
        hits = find_banned_terms(value, check_shorts_tag=True)
        if hits:
            raise ValueError(f"narration_text contains banned terms: {hits}")
        return value

    @model_validator(mode="after")
    def _validate_screen_and_composition(self) -> Shot:
        if self.set_id == SetId.GIANT_PHONE_UI and self.screen_ui is None and self.phone_ui is None:
            raise ValueError(
                "giant_phone_ui shot requires topic-specific screen_ui or phone_ui payload (never a blank lockscreen)."
            )
        if self.composition_mode == CompositionMode.SCREEN_FULL_HERO:
            if self.actors:
                raise ValueError("SCREEN_FULL_HERO shot must have actors=[] (zero character occlusion).")
            if self.screen_ui is None and self.phone_ui is None:
                raise ValueError("SCREEN_FULL_HERO shot requires topic-specific screen_ui or phone_ui payload.")
        if self.composition_mode == CompositionMode.CHARACTER_CUTAWAY:
            if self.screen_ui is not None or self.phone_ui is not None:
                raise ValueError("CHARACTER_CUTAWAY must not place active screen_ui/phone_ui behind characters.")
            if self.duration_sec > 2.5:
                raise ValueError(f"CHARACTER_CUTAWAY duration_sec {self.duration_sec} exceeds 2.5s cap.")
        if self.ui_type is not None:
            has_cvv = bool(
                self.phone_ui
                and any(re.search(r"\b(cvv|card number|mm\s*/\s*yy)\b", item, re.I) for item in self.phone_ui.items)
            )
            ctx = " ".join(
                part
                for part in (
                    self.narration_text,
                    self.screen_ui.header if self.screen_ui else "",
                    self.screen_ui.body if self.screen_ui else "",
                    self.phone_ui.body if self.phone_ui and self.phone_ui.body else "",
                )
                if part
            )
            mismatch = validate_ui_type_matches_exploit(self.ui_type, ctx, has_cvv_fields=has_cvv)
            if mismatch:
                raise ValueError(mismatch)
        return self

    @field_validator("hud_label")
    @classmethod
    def _check_hud_clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        hits = find_banned_terms(value, check_shorts_tag=True)
        if hits:
            raise ValueError(f"hud_label contains banned terms: {hits}")
        return value

    @field_validator("actors")
    @classmethod
    def _unique_actor_slots(cls, actors: list[Actor]) -> list[Actor]:
        seen: set[ActorSlot] = set()
        for actor in actors:
            if actor.slot in seen:
                raise ValueError(f"Duplicate actor slot '{actor.slot}' in the same shot.")
            seen.add(actor.slot)
        return actors


class _BaseStoryboard(BaseModel):
    """Shared metadata and validation helpers for full episodes and smoke fixtures."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: str = Field(default="1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    episode_id: str = Field(
        ...,
        description="Safe lowercase slug used in file paths and temporary release tags.",
    )
    source_url: HttpUrl = Field(
        ...,
        description="Verified primary source URL (stored for Telegram review; never published in YouTube description).",
    )
    source_name: str = Field(..., min_length=2, max_length=80)
    published_date: str | None = Field(
        default=None,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="Optional ISO-8601 source date (YYYY-MM-DD).",
    )
    verified_facts: list[str] = Field(..., min_length=3, max_length=3)
    title: str = Field(..., min_length=8, max_length=58)
    description: str = Field(..., min_length=20, max_length=1000)
    pinned_comment: str | None = Field(
        default=None,
        max_length=280,
        description="Optional 1-line debate question posted with the episode.",
    )
    tags: list[str] = Field(..., min_length=3, max_length=20)
    entity_tags: list[str] = Field(default_factory=list, max_length=15)
    threat_level: int | None = Field(default=None, ge=1, le=10)
    hook_visual_match_check: str = Field(..., min_length=10, max_length=300)
    loop_bridge_note: str | None = Field(default=None, max_length=200)
    victim_persona: VictimPersona | None = None
    scammer_persona: ScammerPersona | None = None
    authority_persona: AuthorityPersona | None = None
    archetype: ShortArchetype | None = Field(
        default=None,
        description="Pillar 2 Shorts storytelling archetype (rotated daily; never repeated back-to-back).",
    )
    theme_id: str | None = Field(
        default=None,
        max_length=40,
        description="Pillar 2 visual theme ID from config/themes.json.",
    )
    music_id: str | None = Field(
        default=None,
        max_length=40,
        description="Pillar 2 rotating BGM track ID from the audio pool.",
    )
    sfx_pack: str | None = Field(
        default=None,
        max_length=40,
        description="Pillar 2 SFX timbre pack ID.",
    )
    outro_style: OutroStyle | None = Field(
        default=None,
        description="Pillar 3 rotating high-share outro / loop mechanic.",
    )
    instagram_caption: str | None = Field(
        default=None,
        max_length=2200,
        description="Platform-native Instagram Reels caption (no #shorts, no YouTube CTAs).",
    )
    parent_longform_youtube_id: str | None = Field(
        default=None,
        max_length=32,
        description="Optional companion funnel reference to this week's Long-Form episode.",
    )
    thumbnail_text: str | None = Field(
        default=None,
        max_length=32,
        description="2-5 punchy words naming the specific fraud on the 9:16 thumbnail (e.g., 'FAKE CRUISE EMAIL').",
    )
    thumbnail_badge: str | None = Field(
        default=None,
        max_length=22,
        description="Short 2-3 word fraud category pill (e.g., 'PHISHING SCAM', 'BANK FRAUD').",
    )
    thumbnail_subtext: str | None = Field(
        default=None,
        max_length=48,
        description="Concise 1-line red-flag giveaway shown at the bottom of the thumbnail.",
    )

    @field_validator("episode_id")
    @classmethod
    def _validate_episode_id(cls, value: str) -> str:
        if not EPISODE_ID_PATTERN.match(value):
            raise ValueError(
                "episode_id must match ^[a-z0-9][a-z0-9_-]{2,63}$ (no path traversal or spaces)."
            )
        return value

    @field_validator("verified_facts")
    @classmethod
    def _validate_facts(cls, facts: list[str]) -> list[str]:
        for idx, fact in enumerate(facts, start=1):
            cleaned = fact.strip()
            if len(cleaned) < 10 or len(cleaned) > 280:
                raise ValueError(f"verified_facts[{idx}] must be 10–280 characters.")
        return [f.strip() for f in facts]

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        hits = find_banned_terms(value, check_shorts_tag=True)
        if hits:
            raise ValueError(f"title contains banned terms: {hits}")
        if TITLE_COUNT_SPAM_PATTERN.search(value):
            raise ValueError("title must not contain aggregator count spam like '(+4)'.")
        if LEADING_NUMERIC_TITLE_PATTERN.match(value):
            raise ValueError("title must not start with a numeric prefix like '1 Apple Bug...' (Pillar 2.5).")
        if REPETITIVE_TRAPS_TITLE_PATTERN.search(value):
            raise ValueError("title must not use repetitive 'X Traps That Steal...' formula (Pillar 2.5).")
        if find_placeholder_leaks(value):
            raise ValueError(f"title contains placeholder text: {value!r}")
        return value

    @field_validator("thumbnail_text", "thumbnail_badge", "thumbnail_subtext")
    @classmethod
    def _validate_thumbnail_copy(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        hits = find_banned_terms(cleaned, check_shorts_tag=True)
        if hits:
            raise ValueError(f"thumbnail text contains banned terms: {hits}")
        if find_placeholder_leaks(cleaned):
            raise ValueError(f"thumbnail text contains placeholder text: {cleaned!r}")
        return cleaned

    @field_validator("description")
    @classmethod
    def _validate_description(cls, value: str) -> str:
        hits = find_banned_terms(value, check_shorts_tag=True)
        if hits:
            raise ValueError(f"description contains banned terms: {hits}")
        if "Sources:" not in value:
            raise ValueError("description must include a plain-text 'Sources:' credit line.")
        return value

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, tags: list[str]) -> list[str]:
        cleaned: list[str] = []
        for tag in tags:
            item = tag.strip()
            if not item or len(item) > 40:
                raise ValueError("Each tag must be 1–40 non-whitespace characters.")
            hits = find_banned_terms(item, check_shorts_tag=True)
            if hits:
                raise ValueError(f"tag '{item}' contains banned terms: {hits}")
            cleaned.append(item)
        return cleaned


class EpisodeDirector(_BaseStoryboard):
    """Production Shorts episode storyboard (16–28 shots, >= 4 distinct 3D sets)."""

    shots: list[Shot] = Field(..., min_length=16, max_length=28)

    @model_validator(mode="after")
    def _validate_shot_sequence(self) -> EpisodeDirector:
        expected_ids = list(range(1, len(self.shots) + 1))
        actual_ids = [shot.shot_id for shot in self.shots]
        if actual_ids != expected_ids:
            raise ValueError(
                f"shot_id values must be strictly sequential 1..{len(self.shots)}, got {actual_ids}."
            )
        distinct_sets = {shot.set_id for shot in self.shots}
        if len(distinct_sets) < 4:
            raise ValueError(
                f"Episode must use at least 4 distinct set_id values to avoid repetitive visuals; got {len(distinct_sets)}."
            )
        for prev, curr in zip(self.shots, self.shots[1:], strict=False):
            if prev.narration_text.lower() == curr.narration_text.lower():
                raise ValueError(
                    f"Adjacent shots {prev.shot_id} and {curr.shot_id} have identical narration_text."
                )
        return self

    def total_word_count(self) -> int:
        """Return total whitespace-delimited narration word count."""
        return sum(len(shot.narration_text.split()) for shot in self.shots)

    def estimated_duration_sec(self) -> float:
        """Return summed actual durations when present, otherwise planned durations."""
        return round(
            sum(
                shot.actual_duration_sec if shot.actual_duration_sec is not None else shot.duration_sec
                for shot in self.shots
            ),
            3,
        )

    def distinct_sets(self) -> list[str]:
        """Return sorted unique set IDs referenced by this episode."""
        return sorted({shot.set_id.value for shot in self.shots})


class SmokeStoryboard(_BaseStoryboard):
    """Relaxed storyboard schema strictly for short CI smoke-render fixtures (1–15 shots)."""

    shots: list[Shot] = Field(..., min_length=1, max_length=28)

    @model_validator(mode="after")
    def _validate_smoke_ids(self) -> SmokeStoryboard:
        expected_ids = list(range(1, len(self.shots) + 1))
        actual_ids = [shot.shot_id for shot in self.shots]
        if actual_ids != expected_ids:
            raise ValueError(
                f"shot_id values must be strictly sequential 1..{len(self.shots)}, got {actual_ids}."
            )
        return self


def build_json_schema() -> dict[str, Any]:
    """Build deterministic Draft 2020-12 JSON Schema for :class:`EpisodeDirector`."""
    schema = EpisodeDirector.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "https://github.com/iizzii/CyberSecurity_Channel/blob/main/src/director/director_schema.json"
    return schema


def serialize_json_schema() -> str:
    """Return canonical formatted JSON string of the Director JSON Schema."""
    return json.dumps(build_json_schema(), indent=2, sort_keys=True) + "\n"


def export_json_schema(output_path: Path) -> Path:
    """Write the canonical Pydantic v2 JSON Schema to ``output_path``."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(serialize_json_schema(), encoding="utf-8")
    return output_path


def check_json_schema(schema_path: Path) -> bool:
    """Return True iff ``schema_path`` matches the live Pydantic v2 JSON Schema."""
    if not schema_path.is_file():
        return False
    existing = json.loads(schema_path.read_text(encoding="utf-8"))
    return existing == build_json_schema()


def validate_episode_file(path: Path, *, smoke: bool = False) -> EpisodeDirector | SmokeStoryboard:
    """Load and validate an episode JSON file against the strict Director contract."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    model_cls = SmokeStoryboard if smoke else EpisodeDirector
    return model_cls.model_validate(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export, verify, or validate TrapBlock Director JSON schema.")
    parser.add_argument("--export", type=Path, help="Write canonical director_schema.json to this path.")
    parser.add_argument("--check", type=Path, help="Verify director_schema.json matches Pydantic v2 model.")
    parser.add_argument("--validate", type=Path, help="Validate an episode JSON file.")
    parser.add_argument("--smoke", action="store_true", help="Use relaxed SmokeStoryboard bounds with --validate.")
    args = parser.parse_args(argv)

    if not any((args.export, args.check, args.validate)):
        parser.error("Specify at least one of --export, --check, or --validate.")

    if args.export:
        out = export_json_schema(args.export)
        print(f"Exported Director JSON Schema to {out}")

    if args.check:
        if not check_json_schema(args.check):
            print(
                f"ERROR: {args.check} is missing or out of sync with src/director/schema.py. "
                "Re-export via `python -m src.director.schema --export src/director/director_schema.json`.",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {args.check} matches Pydantic v2 EpisodeDirector schema.")

    if args.validate:
        episode = validate_episode_file(args.validate, smoke=args.smoke)
        print(
            f"OK: {args.validate} valid ({len(episode.shots)} shots, episode_id={episode.episode_id})."
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
