"""Comprehensive verification suite for the Pillars 0-4 TrapBlockHQ refactor.

Covers:
  - Pillar 0: Pre-TTS markup leak sanitizer + fail-fast validator; zero placeholder strings across repo.
  - Pillar 1: Screen-first hierarchy (>= 65% SCREEN_FULL_HERO, <= 20% CHARACTER_CUTAWAY, 0% bbox overlap,
    9:16 mobile safe zones top>=12%, bottom>=22%, right>=16%, auto-reframer).
  - Pillar 2: 5 Shorts archetypes, 4 Long-Form blueprints, 6 context-matched ui_type mockups,
    6 visual themes, 6 BGM tracks, de-templatized titles & platform-native IG captions.
  - Pillar 3: Consumer-first topic scoring, <10-word UI hook validation, Grade-6 jargon blocking,
    rotating high-share outros.
  - Pillar 4: Jitter-proof YouTube publishAt scheduling, 7-day cron/stagger validation,
    shared state/publish_history.json ledger 30-day dedupe + anti-repetition + dry-run safety,
    workflow YAML validation, and unified run_pipeline.py CLI.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from run_pipeline import (
    _DEMO_SHORT_TOPICS,
    _make_demo_longform_documentary,
    _make_demo_short_storyboard,
    validate_longform_gates,
    validate_short_gates,
)
from src.audio.pronunciation import PronunciationSanitizer
from src.audio.tts_guard import (
    PlaceholderScreenError,
    TTSMarkupLeakError,
    assert_no_placeholders,
    assert_tts_clean,
    extract_narration_text,
    find_placeholder_leaks,
    strip_stage_directions,
)
from src.director.archetypes import ShortArchetype, pick_next_archetype
from src.director.layout_guard import auto_reframe_shot, validate_storyboard_layout
from src.director.longform_schema import LongformDocumentary
from src.director.schema import (
    DeviceUIType,
    EpisodeDirector,
    ScreenUI,
    Shot,
    validate_ui_type_matches_exploit,
)
from src.director.themes import MUSIC_POOL_IDS, load_themes, pick_next_music_id, pick_next_theme
from src.ingest.feeds import compute_consumer_priority_score
from src.longform.generate_documentary import _normalize_chapter_blocks
from src.longform.structures import (
    LongformStructure,
    is_repetitive_title_formula,
    pick_next_longform_structure,
)
from src.publish.instagram_upload import build_instagram_caption
from src.publish.schedule import (
    build_schedule_preview,
    compute_publish_at,
    ensure_min_publish_lead,
    format_rfc3339_utc,
)
from src.publish.youtube_upload import build_youtube_metadata
from src.state.ledger import (
    LedgerEntry,
    append_ledger_entry,
    find_companion_longform,
    is_duplicate_topic,
    load_ledger,
    select_next_generation_plan,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# PILLAR 0: TTS Markup Leak Fail-Fast & Placeholder Purge
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_line",
    [
        "{'text': 'You are commuting to work.', 'sfx': 'phone_buzz'}",
        '{"text": "Watch this link.", "sfx": "pop_msg"}',
        "Watch closely sfx phone buzz now.",
        "sfx POP MSG You get a fake text.",
        "sfx none Everything looks fine.",
        "sfx whoosh Here is the real trap.",
        "sfx glitch zap Your session is gone.",
        "text: Check the sender right now.",
        "[phone buzz] Look at the URL bar.",
        "<break time='500ms'/> Never tap that link.",
        "Tap here phone_buzz and lose your login.",
    ],
)
def test_pillar0_tts_guard_fails_fast_on_markup_and_sfx_leaks(bad_line: str) -> None:
    sanitizer = PronunciationSanitizer.from_file(REPO_ROOT / "config/pronunciation.json")
    with pytest.raises(TTSMarkupLeakError):
        assert_tts_clean(bad_line)
    with pytest.raises(TTSMarkupLeakError):
        sanitizer.sanitize(bad_line)


def test_pillar0_extract_and_strip_unwraps_leaked_dict_narration() -> None:
    leaked_dict = {"text": "You tap the fake delivery alert.", "sfx": "phone_buzz"}
    clean, sfx = extract_narration_text(leaked_dict)
    assert clean == "You tap the fake delivery alert."
    assert sfx == "phone_buzz"
    assert assert_tts_clean(clean) == clean

    leaked_str = "{'text': 'The code arrives on screen.', 'sfx': 'pop_msg'}"
    clean2, sfx2 = extract_narration_text(leaked_str)
    assert clean2 == "The code arrives on screen."
    assert sfx2 == "pop_msg"

    # Long-form chapter normalizer must unwrap dict narration instead of stringifying it!
    normalized = _normalize_chapter_blocks(
        {
            "blocks": [
                {
                    "mood": "investigate",
                    "shots": [
                        {
                            "narration_text": leaked_str,
                            "set_id": "living_room_night",
                            "camera_move": "static",
                            "actors": [{"role": "victim", "slot": "center", "face": "calm", "anim": "idle"}],
                        }
                    ],
                }
            ]
        }
    )
    shot = normalized["blocks"][0]["shots"][0]
    assert shot["narration_text"] == "The code arrives on screen."
    assert shot["sfx"] == "pop_msg"

    stripped = strip_stage_directions("[whoosh] sfx phone buzz Check that link right now.")
    assert assert_tts_clean(stripped) == "Check that link right now."


def test_pillar0_placeholder_guard_rejects_recycled_tokens_and_repo_is_clean() -> None:
    # Construct banned tokens dynamically so the test file itself never embeds banned literals
    bad_samples = [
        {"header": "Lock", "body": "Wednesday, " + "December " + "10"},
        {"stamp": "Today " + "9" + ":41 AM"},
        {"payload_lines": ["session_id=" + "9f8e7" + "06c5b"]},
        {"payload_lines": ["session_id=" + "9f8e7" + "d6c5b"]},
        {"payload_lines": ["auth_token=" + "eyJhb" + "GciOi..."]},
        {"badge_text": "COPYING " + "LOGIN 100%"},
    ]
    for sample in bad_samples:
        with pytest.raises(PlaceholderScreenError):
            assert_no_placeholders(sample)

    with pytest.raises(ValidationError):
        ScreenUI.model_validate({"type": "terminal_code", "header": "CLI", "body": "session_id=" + "9f8e7" + "06c5b"})

    # Verify active repo renderer/src/fixtures/drafts contain ZERO hardcoded placeholder tokens
    for rel in ("renderer/three_stage/screen_ui.js", "renderer/three_stage/graphics.js", "src/longform/generate_documentary.py"):
        content = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert find_placeholder_leaks(content, path=rel) == [], f"Placeholder leaked in {rel}"


# ---------------------------------------------------------------------------
# PILLAR 1: Screen-First Visual Hierarchy, Zero Occlusion & Safe Zones
# ---------------------------------------------------------------------------


def test_pillar1_zero_occlusion_collision_guard_and_auto_reframe() -> None:
    # A SCREEN_FULL_HERO shot with an actor overlapping the screen must FAIL collision validation
    colliding_sb = {
        "shots": [
            {
                "shot_id": 1,
                "duration_sec": 2.0,
                "composition_mode": "SCREEN_FULL_HERO",
                "actors": [{"role": "victim", "slot": "center", "face": "shocked", "anim": "idle"}],
                "screen_ui": {"type": "browser_phish", "header": "Fake Bank", "body": "bad-bank.top"},
            }
        ]
    }
    rep = validate_storyboard_layout(colliding_sb, aspect="9x16", enforce_ratios=False)
    assert not rep.passed
    assert rep.collision_count >= 1

    reframed, notes = auto_reframe_shot(colliding_sb["shots"][0])
    assert reframed["actors"] == []
    assert notes
    rep_fixed = validate_storyboard_layout({"shots": [reframed]}, aspect="9x16", enforce_ratios=False)
    assert rep_fixed.passed and rep_fixed.collision_count == 0

    # CHARACTER_CUTAWAY with an active screen behind the character must FAIL
    bad_cutaway = {
        "shots": [
            {
                "shot_id": 1,
                "duration_sec": 2.0,
                "composition_mode": "CHARACTER_CUTAWAY",
                "actors": [{"role": "scammer", "slot": "center", "face": "smug", "anim": "typing"}],
                "screen_ui": {"type": "sms_chat", "header": "SMS", "body": "Tap here"},
            }
        ]
    }
    rep_cut = validate_storyboard_layout(bad_cutaway, aspect="9x16", enforce_ratios=False)
    assert not rep_cut.passed and rep_cut.collision_count >= 1


def test_pillar1_mobile_safe_zones_enforced() -> None:
    brand = json.loads((REPO_ROOT / "config/brand.json").read_text(encoding="utf-8"))
    sz = brand["video"]["safe_zone_9x16"]
    assert sz["top"] / 1920 >= 0.12
    assert sz["bottom"] / 1920 >= 0.22
    assert sz["right"] / 1080 >= 0.16
    assert sz["caption_y_max"] <= 1920 - sz["bottom"]


# ---------------------------------------------------------------------------
# PILLAR 2 & 3: Anti-Repetition Engine, Context-Matched UI, Themes & Consumer Scoring
# ---------------------------------------------------------------------------


def test_pillar2_archetypes_structures_themes_and_music_never_repeat_back_to_back() -> None:
    assert len(ShortArchetype) == 5
    assert len(LongformStructure) == 4
    assert len(load_themes()) >= 5
    assert len(MUSIC_POOL_IDS) >= 5

    # Simulate 5 consecutive Shorts -> no back-to-back repeats for archetype, theme, or music
    arch_hist: list[str] = []
    theme_hist: list[str] = []
    music_hist: list[str] = []
    for i in range(5):
        a = pick_next_archetype(arch_hist, seed_key=f"s{i}").id.value
        t = pick_next_theme(theme_hist, seed_key=f"s{i}")["theme_id"]
        m = pick_next_music_id(music_hist, seed_key=f"s{i}")
        if arch_hist:
            assert a != arch_hist[-1]
        if theme_hist:
            assert t not in theme_hist[-2:]
        if music_hist:
            assert m not in music_hist[-2:]
        arch_hist.append(a)
        theme_hist.append(t)
        music_hist.append(m)

    # Simulate 4 consecutive Long-Form documentaries -> no back-to-back structure repeats
    struct_hist: list[str] = []
    for i in range(4):
        s = pick_next_longform_structure(struct_hist, seed_key=f"lf{i}").id.value
        if struct_hist:
            assert s != struct_hist[-1]
        struct_hist.append(s)


def test_pillar2_context_matched_ui_type_and_title_bans() -> None:
    # OS settings exploit in SMS bubble must be rejected
    err = validate_ui_type_matches_exploit(
        DeviceUIType.SMS_CHAT,
        "Turn on Lockdown Mode in your iOS update Settings app immediately.",
    )
    assert err is not None and "os_settings" in err

    # DevOps / Git / SQLite exploit in SMS bubble must be rejected
    err2 = validate_ui_type_matches_exploit(
        DeviceUIType.SMS_CHAT,
        "Attackers hid a reverse shell inside a git clone npm install devops repo.",
    )
    assert err2 is not None and "terminal_code" in err2

    # Leading numeric title prefix and repetitive '5 Traps That Steal...' must be rejected
    assert is_repetitive_title_formula("1 Apple Backup Bug Lets Hackers Take Over")
    assert is_repetitive_title_formula("1 North Korean Scam Fake Job Ad")
    assert is_repetitive_title_formula("5 Traps That Steal Your Bank Account")
    assert not is_repetitive_title_formula("Why This Fake Wallet Alert Empties Cards in Seconds")

    with pytest.raises(ValidationError, match="TTS markup leak"):
        Shot.model_validate(
            {
                "shot_id": 1,
                "narration_text": "sfx phone buzz hello",
                "set_id": "living_room_night",
                "camera_move": "static",
            }
        )
    # EpisodeDirector rejects leading numeric title prefixes
    plan_check = select_next_generation_plan("short", [], seed_key="title_check")
    bad_sb = _make_demo_short_storyboard(_DEMO_SHORT_TOPICS[0], plan_check, date_str="2027-01-05")
    bad_sb["title"] = "1 Apple Backup Bug Lets Hackers Take Over!"
    with pytest.raises(ValidationError, match="numeric prefix"):
        EpisodeDirector.model_validate(bad_sb)


def test_pillar3_consumer_scoring_and_ig_native_metadata() -> None:
    consumer_score, is_ent = compute_consumer_priority_score(
        "Fake WhatsApp verification text draining iPhone banking apps",
        "Scammers target SMS and Apple Wallet users.",
    )
    ent_score, is_ent_cve = compute_consumer_priority_score(
        "Fortinet SSL VPN Appliance & Citrix Enterprise Firewall Patch CVE-2026-9999",
        "Administrators should patch BGP and Active Directory gateways.",
    )
    assert not is_ent and consumer_score >= 75
    assert is_ent_cve and ent_score <= 25

    # IG caption strips #shorts and YouTube subscribe boilerplate
    ig_cap = build_instagram_caption(
        {
            "title": "Why This Fake Wallet Alert Empties Cards",
            "description": "Spot the domain typo before typing your PIN. Sources: FTC",
            "tags": ["iphone scam", "apple wallet", "scam alert", "cybersecurity"],
        }
    )
    assert "#shorts" not in ig_cap.lower()
    assert "subscribe" not in ig_cap.lower()
    assert 3 <= ig_cap.count("#") <= 5


# ---------------------------------------------------------------------------
# PILLAR 4: Schedule, publishAt, Persistent Ledger, Workflows & Unified Dry-Run
# ---------------------------------------------------------------------------


def test_pillar4_schedule_7_shorts_2_longform_staggered_and_publish_at() -> None:
    # Fixed Monday UTC start -> exactly 7 Shorts + 2 Long-Form (Tue & Fri) staggered by 5.0h
    mon = datetime(2027, 1, 4, 0, 0, tzinfo=UTC)
    preview = build_schedule_preview(days=7, start_utc=mon)
    assert preview["valid"] is True
    assert preview["shorts_count"] == 7
    assert preview["longform_count"] == 2
    assert preview["stagger_violations"] == []

    lf_slots = [s for s in preview["slots"] if s["format"] == "longform"]
    assert [s["weekday"] for s in lf_slots] == ["Tue", "Fri"]
    assert all(s["stagger_hours_after_short"] >= 5.0 for s in lf_slots)

    # Late cron trigger -> auto-bumps publishAt to >= now + 30 min
    late_now = datetime(2027, 1, 5, 11, 50, tzinfo=UTC)
    bumped = compute_publish_at("short", now_utc=late_now)
    assert (bumped - late_now) >= timedelta(minutes=30)

    # YouTube metadata forces privacyStatus='private' + publishAt + selfDeclaredMadeForKids=False
    future_iso = format_rfc3339_utc(datetime.now(tz=UTC) + timedelta(hours=2))
    yt_meta = build_youtube_metadata(
        {
            "title": "Why This Fake Wallet Alert Empties Cards",
            "description": "Spot the domain typo before typing your PIN. Sources: FTC",
            "tags": ["iphone scam", "apple wallet", "cybersecurity"],
        },
        privacy_status="public",
        publish_at=future_iso,
    )
    assert yt_meta["status"]["privacyStatus"] == "private"
    assert yt_meta["status"]["publishAt"] == future_iso
    assert yt_meta["status"]["selfDeclaredMadeForKids"] is False
    assert "Subscribe to TrapBlock for one real scam" not in yt_meta["snippet"]["description"]

    # Too-soon publishAt auto-bumps >= 30m in future
    too_soon = format_rfc3339_utc(datetime.now(tz=UTC) + timedelta(minutes=5))
    bumped_iso = ensure_min_publish_lead(too_soon)
    bumped_dt = datetime.fromisoformat(bumped_iso.replace("Z", "+00:00"))
    assert bumped_dt >= datetime.now(tz=UTC) + timedelta(minutes=29)


def test_pillar4_ledger_30day_dedupe_companion_funnel_and_dry_run_immutability(tmp_path: Path) -> None:
    ledger_p = tmp_path / "publish_history.json"
    now = datetime(2027, 1, 6, 12, 0, tzinfo=UTC)
    lf_entry = LedgerEntry(
        id="2027_01_05_wallet_heist_doc",
        date_utc=(now - timedelta(hours=19)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        format="longform",
        topic_slug="mobile_wallet_hijack_heist",
        headline="Inside the Mobile Wallet Hijack That Emptied Cards",
        archetype_or_structure=LongformStructure.ANATOMY_OF_A_HEIST.value,
        theme_id="obsidian_amber",
        ui_types=["browser_phish", "bank_wallet_alert"],
        music_id="forensic_synth",
        youtube_video_id="YT_LONGFORM_123",
        status="published",
    )
    append_ledger_entry(lf_entry, ledger_p, dry_run=False)
    before_text = ledger_p.read_text(encoding="utf-8")

    # Dry-run append MUST NOT modify disk!
    append_ledger_entry(
        LedgerEntry(
            id="2027_01_06_dry_run_ep",
            date_utc=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            format="short",
            topic_slug="dry_run_topic",
            headline="Dry Run Topic",
            archetype_or_structure=ShortArchetype.SPOT_THE_RED_FLAG.value,
            theme_id="arctic_forensic",
            music_id="cyber_tension",
            status="dry_run",
        ),
        ledger_p,
        dry_run=True,
    )
    assert ledger_p.read_text(encoding="utf-8") == before_text

    entries = load_ledger(ledger_p)
    # 30-day duplicate topic check across Long-Form -> Short
    is_dup, match_id = is_duplicate_topic("mobile_wallet_hijack_heist", "Mobile Wallet Hijack", entries, now_utc=now)
    assert is_dup and match_id == "2027_01_05_wallet_heist_doc"

    # Companion funnel detected 19h after Long-Form drop
    companion = find_companion_longform(entries, now_utc=now)
    assert companion is not None and companion["youtube_video_id"] == "YT_LONGFORM_123"

    # Anti-repetition plan avoids last theme and music
    plan = select_next_generation_plan("short", entries, seed_key="test_short", now_utc=now)
    assert plan["theme_id"] != "obsidian_amber"
    assert plan["music_id"] != "forensic_synth"
    assert plan["companion_longform"]["youtube_video_id"] == "YT_LONGFORM_123"


def test_pillar4_consecutive_shorts_and_longform_dry_run_gates() -> None:
    entries = load_ledger(REPO_ROOT / "state/publish_history.json")
    publish_at = format_rfc3339_utc(datetime.now(tz=UTC) + timedelta(hours=2))

    # 2 consecutive Shorts must have DIFFERENT archetypes, themes, UI mockups, music beds, titles
    plan1 = select_next_generation_plan("short", entries, seed_key="short_run_1")
    sb1 = _make_demo_short_storyboard(_DEMO_SHORT_TOPICS[0], plan1, date_str="2027-01-05")
    rep1 = validate_short_gates(sb1, publish_at_iso=publish_at)
    assert rep1["passed"] is True
    assert rep1["layout"]["collision_count"] == 0
    assert rep1["layout"]["screen_hero_ratio"] >= 0.65
    assert rep1["layout"]["cutaway_ratio"] <= 0.20

    sim_entries = [
        *entries,
        LedgerEntry(
            id=sb1["episode_id"],
            date_utc=datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            format="short",
            topic_slug=_DEMO_SHORT_TOPICS[0]["topic_slug"],
            headline=sb1["title"],
            archetype_or_structure=sb1["archetype"],
            theme_id=sb1["theme_id"],
            ui_types=rep1["ui_types"],
            music_id=sb1["music_id"],
            status="published",
        ).to_dict(),
    ]
    plan2 = select_next_generation_plan("short", sim_entries, seed_key="short_run_2")
    sb2 = _make_demo_short_storyboard(_DEMO_SHORT_TOPICS[1], plan2, date_str="2027-01-06")
    rep2 = validate_short_gates(sb2, publish_at_iso=publish_at)
    assert rep2["passed"] is True
    assert rep2["archetype"] != rep1["archetype"]
    assert rep2["theme_id"] != rep1["theme_id"]
    assert rep2["music_id"] != rep1["music_id"]
    assert rep2["ui_types"] != rep1["ui_types"]
    assert rep2["title"] != rep1["title"]
    assert EpisodeDirector.model_validate(sb1) and EpisodeDirector.model_validate(sb2)

    # 1 Long-Form documentary passes strict schema + TTS sanitization + zero placeholders
    lf_plan = select_next_generation_plan("longform", entries, seed_key="lf_run_1")
    lf_sb = _make_demo_longform_documentary(lf_plan, date_str="2027-01-05")
    lf_rep = validate_longform_gates(lf_sb, publish_at_iso=publish_at)
    assert lf_rep["passed"] is True
    assert lf_rep["tts_leaks"] == []
    assert lf_rep["placeholder_leaks"] == []
    assert LongformDocumentary.model_validate(lf_sb)


def test_pillar4_github_workflows_configured_correctly() -> None:
    short_wf = (REPO_ROOT / ".github/workflows/publish-short-daily.yml").read_text(encoding="utf-8")
    lf_wf = (REPO_ROOT / ".github/workflows/publish-longform-biweekly.yml").read_text(encoding="utf-8")
    render_lf_wf = (REPO_ROOT / ".github/workflows/5_render_longform_episode.yml").read_text(encoding="utf-8")

    # ALL posting schedules are driven by Cloudflare Worker `gh-actions-dispatcher` (zero GitHub Actions crons)
    for wf_name, wf_text in (("publish-short-daily.yml", short_wf), ("publish-longform-biweekly.yml", lf_wf)):
        assert "\n  schedule:" not in wf_text, f"{wf_name} must not define GitHub Actions schedule crons (Cloudflare owns scheduling)"
        assert "\n    - cron:" not in wf_text, f"{wf_name} must not define GitHub Actions crons"
        assert "gh-actions-dispatcher" in wf_text

    for needle in ("workflow_dispatch:", "dry_run:", "topic_override:", "archetype_override:", "group: trapblock-shorts", "cancel-in-progress: false", "state/publish_history.json", "[skip ci]", "FACEBOOK_PAGE_ID"):
        assert needle in short_wf

    for needle in ("workflow_dispatch:", "dry_run:", "topic_override:", "structure_override:", "group: trapblock-longform", "cancel-in-progress: false", "state/publish_history.json", "[skip ci]", "5_render_longform_episode.yml", "publish_at"):
        assert needle in lf_wf

    assert "publish_at:" in render_lf_wf
    assert "state/publish_history.json" in render_lf_wf

    # Verify unified CLI schedule preview runs cleanly via subprocess
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "run_pipeline.py"), "--schedule-preview"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "7 Shorts + 2 Long-Form" in proc.stdout
    assert "Schedule valid=True" in proc.stdout


def test_gemini_director_and_scorer_timeout_and_failover_resilience(monkeypatch: pytest.MonkeyPatch) -> None:
    import types as _types

    from src.director import generate_director as gd
    from src.ingest import feeds

    assert gd.DIRECTOR_TIMEOUT_MS >= 180_000
    assert feeds.SCORING_TIMEOUT_MS >= 120_000
    for expected in ("gemini-3.8-flash", "gemini-3.5-flash", "gemini-flash-latest", "gemini-3.5-flash-lite"):
        assert expected in gd.DIRECTOR_FAILOVER_MODELS
        assert expected in feeds.SCORING_FAILOVER_MODELS
    assert "gemini-2.5-flash" not in gd.DIRECTOR_FAILOVER_MODELS
    assert "gemini-2.5-flash" not in feeds.SCORING_FAILOVER_MODELS
    assert gd.DIRECTOR_FAILOVER_MODELS.index("gemini-flash-latest") < gd.DIRECTOR_FAILOVER_MODELS.index(
        "gemini-3.5-flash-lite"
    )

    seen_models: list[str] = []
    seen_timeouts: list[int] = []

    class _FakeModels:
        def generate_content(self, *, model: str, contents: str, config: object) -> object:
            seen_models.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
            return _types.SimpleNamespace(text='{"ok": true, "model": "' + model + '"}')

    class _FakeClient:
        def __init__(self, *, api_key: str, http_options: object) -> None:
            seen_timeouts.append(getattr(http_options, "timeout", 0))
            self.models = _FakeModels()

    fake_types = _types.SimpleNamespace(
        HttpOptions=lambda *, timeout: _types.SimpleNamespace(timeout=timeout),
        GenerateContentConfig=lambda **kwargs: _types.SimpleNamespace(**kwargs),
    )
    fake_genai = _types.SimpleNamespace(Client=_FakeClient, types=fake_types)
    fake_google = _types.SimpleNamespace(genai=fake_genai)
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_types)
    gd._DEGRADED_DIRECTOR_MODELS.clear()

    data, used = gd._call_gemini_director("test prompt", primary_model="gemini-3.8-flash", api_key="fake-key-1")
    assert data == {"ok": True, "model": "gemini-3.5-flash"}
    assert used == "gemini-3.5-flash"
    assert "gemini-3.8-flash" in seen_models and "gemini-3.5-flash" in seen_models
    assert all(t >= 180_000 for t in seen_timeouts)


def test_normalize_candidate_payload_strips_url_schemes_and_fails_over_fast_on_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import types as _types

    from src.director import generate_director as gd

    raw = {
        "title": "Fake Cruise Payment Email",
        "description": "Watch how spoofed cruise payment links trick travelers.",
        "shots": [
            {
                "shot_id": 1,
                "beat": "hook",
                "narration_text": "Check this cruise link before paying.",
                "set_id": "giant_phone_ui",
                "hud_label": "OPEN https://fake-cruise.example/pay",
                "screen_ui": {
                    "type": "phishing_url",
                    "header": "https://login.fake-cruise.example",
                    "body": "Pay now at https://fake-cruise.example/pay or http://backup.fake-cruise.example",
                    "highlight_red_text": "https://fake-cruise.example",
                    "badge_text": "HTTP://UNSAFE",
                    "payload_lines": ["GET https://fake-cruise.example/steal", "Host: http://c2.example"],
                },
                "phone_ui": {
                    "template": "browser_phish",
                    "sender": "http://alerts.fake-cruise.example",
                    "body": "Confirm at https://fake-cruise.example/login",
                    "url": "https://fake-cruise.example/login",
                    "highlight": "https://fake-cruise.example",
                    "items": ["Visit http://one.example"],
                },
            }
        ],
    }
    norm = gd._normalize_candidate_payload(
        raw,
        episode_id="ep-scheme-test",
        source_url="https://example.com/advisory",
        source_name="ExampleFeed",
        published_date="2027-01-01",
        fallback_entity_tags=["cruise", "phishing"],
    )
    shot = norm["shots"][0]
    ui = shot["screen_ui"]
    assert "http://" not in shot["hud_label"].lower() and "https://" not in shot["hud_label"].lower()
    assert "fake-cruise.example/pay" in shot["hud_label"]
    for field in ("header", "body", "highlight_red_text", "badge_text"):
        val = ui[field]
        assert "http://" not in val.lower() and "https://" not in val.lower(), f"{field}={val!r}"
    assert "fake-cruise.example/pay" in ui["body"]
    assert "backup.fake-cruise.example" in ui["body"]
    assert all("http://" not in ln.lower() and "https://" not in ln.lower() for ln in ui["payload_lines"])
    assert "fake-cruise.example/steal" in ui["payload_lines"][0]
    pui = shot.get("phone_ui")
    if pui is not None:
        for field in ("sender", "body", "url", "highlight"):
            if field in pui:
                assert "http://" not in pui[field].lower() and "https://" not in pui[field].lower()
        assert all("http://" not in item.lower() and "https://" not in item.lower() for item in pui.get("items", []))

    calls: list[str] = []

    class _FakeModels503:
        def generate_content(self, *, model: str, contents: str, config: object) -> object:
            calls.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("503 UNAVAILABLE: overloaded")
            return _types.SimpleNamespace(text='{"ok": true}')

    class _FakeClient503:
        def __init__(self, *, api_key: str, http_options: object) -> None:
            self.models = _FakeModels503()

    fake_types = _types.SimpleNamespace(
        HttpOptions=lambda *, timeout: _types.SimpleNamespace(timeout=timeout),
        GenerateContentConfig=lambda **kwargs: _types.SimpleNamespace(**kwargs),
    )
    fake_genai = _types.SimpleNamespace(Client=_FakeClient503, types=fake_types)
    monkeypatch.setitem(sys.modules, "google", _types.SimpleNamespace(genai=fake_genai))
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_types)
    monkeypatch.setattr(gd, "get_gemini_api_keys", lambda _k: ["k1", "k2", "k3", "k4", "k5"])
    monkeypatch.setattr(gd.time, "sleep", lambda _s: None)
    gd._DEGRADED_DIRECTOR_MODELS.clear()

    data, used = gd._call_gemini_director("test", primary_model="gemini-3.8-flash", api_key="k1")
    assert data == {"ok": True}
    assert used == "gemini-3.5-flash"
    assert calls.count("gemini-3.8-flash") == 2

    # Alias screen_ui title/message -> header/body, normalize invalid sfx, coerce bool hook_visual_match_check
    alias_raw = {
        "title": "Fake Bank Alert",
        "description": "See how spoofed alerts trick victims.",
        "hook_visual_match_check": True,
        "shots": [
            {
                "shot_id": 1,
                "beat": "hook",
                "narration_text": "Spot this fake bank alert before tapping.",
                "set_id": "giant_phone_ui",
                "sfx": "notification_ping",
                "screen_ui": {"title": "Bank Security", "message": "Verify at https://fake-bank.example"},
            },
            {
                "shot_id": 2,
                "beat": "setup",
                "narration_text": "It sends you to a cloned portal.",
                "set_id": "giant_phone_ui",
                "sfx": "weird_noise",
                "screen_ui": {"type": "phishing_url", "header": "Fake Login", "body": "Enter password"},
            },
        ],
    }
    alias_norm = gd._normalize_candidate_payload(
        alias_raw,
        episode_id="ep-alias-test",
        source_url="https://example.com/bank",
        source_name="ExampleFeed",
        published_date="2027-01-01",
        fallback_entity_tags=["bank"],
    )
    assert isinstance(alias_norm["hook_visual_match_check"], str)
    assert len(alias_norm["hook_visual_match_check"]) >= 10
    s0, s1 = alias_norm["shots"][0], alias_norm["shots"][1]
    assert s0["sfx"] == "alarm_ping"
    assert s1["sfx"] == "none"
    assert s0["screen_ui"]["header"] == "Bank Security"
    assert s0["screen_ui"]["body"] == "Verify at fake-bank.example"
    assert s0["screen_ui"]["type"] == "alert_report"

    # 404 NOT_FOUND breaks after 1 call across 5 keys
    calls_404: list[str] = []

    class _FakeModels404:
        def generate_content(self, *, model: str, contents: str, config: object) -> object:
            calls_404.append(model)
            if model == "gemini-3.8-flash":
                raise RuntimeError("404 NOT_FOUND: model retired")
            return _types.SimpleNamespace(text='{"ok": true}')

    class _FakeClient404:
        def __init__(self, *, api_key: str, http_options: object) -> None:
            self.models = _FakeModels404()

    fake_genai_404 = _types.SimpleNamespace(Client=_FakeClient404, types=fake_types)
    monkeypatch.setitem(sys.modules, "google", _types.SimpleNamespace(genai=fake_genai_404))
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai_404)
    gd._DEGRADED_DIRECTOR_MODELS.clear()

    data, used = gd._call_gemini_director("test", primary_model="gemini-3.8-flash", api_key="k1")
    assert data == {"ok": True}
    assert used == "gemini-3.5-flash"
    assert calls_404.count("gemini-3.8-flash") == 1


def test_aac_headroom_cutaway_word_cap_and_publish_now_workflow() -> None:
    from run_pipeline import _DEMO_SHORT_TOPICS, _make_demo_short_storyboard
    from src.audio.pronunciation import PronunciationSanitizer
    from src.director import generate_director as gd
    from src.director.schema import EpisodeDirector

    brand = json.loads((REPO_ROOT / "config/brand.json").read_text(encoding="utf-8"))
    assert float(brand["audio"]["true_peak_dbtp"]) <= -2.0

    short_wf = (REPO_ROOT / ".github/workflows/publish-short-daily.yml").read_text(encoding="utf-8")
    assert "publish_now:" in short_wf
    assert "--publish-now" in short_wf

    plan = {
        "archetype_or_structure": "SPOT_THE_RED_FLAG",
        "theme_id": "obsidian_amber",
        "music_id": "forensic_synth",
        "sfx_pack": "tactile_ui",
        "outro_style": "share_cta",
    }
    raw_ep = _make_demo_short_storyboard(_DEMO_SHORT_TOPICS[0], plan, date_str="2027-01-01")
    # Mutate Shot 4 (CHARACTER_CUTAWAY) to 10 words and assert check_editorial_quality rejects it
    assert raw_ep["shots"][3]["composition_mode"] == "CHARACTER_CUTAWAY"
    raw_ep["shots"][3]["narration_text"] = "That split second of blind trust costs people real money."
    ep = EpisodeDirector.model_validate(raw_ep)
    sanitizer = PronunciationSanitizer.from_file(REPO_ROOT / "config/pronunciation.json")
    errs = gd.check_editorial_quality(ep, sanitizer)
    assert any("CHARACTER_CUTAWAY narration must be <= 6 words" in e for e in errs), errs
