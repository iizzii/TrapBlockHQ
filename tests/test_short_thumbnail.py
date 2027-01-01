"""Unit and end-to-end FFmpeg tests for 9:16 fraud-focused Short/Reel thumbnails."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from run_pipeline import _DEMO_SHORT_TOPICS, _make_demo_short_storyboard
from scripts.make_short_thumbnail import (
    MAX_THUMB_BYTES,
    THUMB_H,
    THUMB_W,
    fallback_short_text,
    infer_fraud_badge,
    infer_fraud_subtext,
    make_short_thumbnail,
    pick_short_frame_time,
)
from src.director.generate_director import _normalize_candidate_payload
from src.director.schema import EpisodeDirector
from src.publish import facebook_upload, instagram_upload, youtube_upload


def _sample_short_dict(**overrides: Any) -> dict[str, Any]:
    plan = {
        "archetype_or_structure": "SPOT_THE_RED_FLAG",
        "theme_id": "obsidian_amber",
        "music_id": "forensic_synth",
        "sfx_pack": "tactile_ui",
        "outro_style": "share_cta",
    }
    ep = _make_demo_short_storyboard(_DEMO_SHORT_TOPICS[0], plan, date_str="2027-01-01")
    ep.update(overrides)
    return ep


def test_schema_thumbnail_fields_valid_optional_and_reject_banned_or_placeholders() -> None:
    # Backwards-compatible None
    ep_none = EpisodeDirector.model_validate(
        _sample_short_dict(thumbnail_text=None, thumbnail_badge=None, thumbnail_subtext=None)
    )
    assert ep_none.thumbnail_text is None
    assert ep_none.thumbnail_badge is None
    assert ep_none.thumbnail_subtext is None

    # Valid fraud-focused copy (blank -> None after stripping)
    ep_ok = EpisodeDirector.model_validate(
        _sample_short_dict(
            thumbnail_text="FAKE CRUISE EMAIL",
            thumbnail_badge="PHISHING SCAM",
            thumbnail_subtext="   ",
        )
    )
    assert ep_ok.thumbnail_text == "FAKE CRUISE EMAIL"
    assert ep_ok.thumbnail_badge == "PHISHING SCAM"
    assert ep_ok.thumbnail_subtext is None

    # Rejects banned terms (#Shorts / URLs) and placeholder strings
    with pytest.raises(ValidationError):
        EpisodeDirector.model_validate(_sample_short_dict(thumbnail_text="Fake Bank #Shorts"))
    with pytest.raises(ValidationError):
        EpisodeDirector.model_validate(_sample_short_dict(thumbnail_subtext="Visit https://scam.example"))
    with pytest.raises(ValidationError):
        EpisodeDirector.model_validate(_sample_short_dict(thumbnail_subtext="session_id=9f8e706c5b"))


def test_normalize_candidate_payload_cleans_and_clamps_thumbnail_fields() -> None:
    raw = {
        "title": "Fake Cruise Payment Email",
        "description": "Scammers send fake cruise payment emails using stolen reservations.",
        "thumbnail_text": "#https://FAKE CRUISE BOOKING EMAIL TRAP EXTRA",
        "thumbnail_badge": "https://PHISHING SCAM EXTRA LONG BADGE",
        "thumbnail_subtext": "Check https://fake-cruise.example/pay for the spoofed link now",
        "shots": [
            {
                "shot_id": 1,
                "beat": "hook",
                "narration_text": "Spot this fake cruise link first.",
                "set_id": "giant_phone_ui",
                "screen_ui": {"type": "phishing_url", "header": "Cruise Pay", "body": "Pay now"},
            }
        ],
    }
    norm = _normalize_candidate_payload(
        raw,
        episode_id="ep-thumb-norm",
        source_url="https://example.com/advisory",
        source_name="ExampleFeed",
        published_date="2027-01-01",
        fallback_entity_tags=["phishing"],
    )
    assert "http" not in norm["thumbnail_text"].lower()
    assert not norm["thumbnail_text"].startswith("#")
    assert len(norm["thumbnail_text"]) <= 32
    assert len(norm["thumbnail_badge"]) <= 22
    assert "https://" not in norm["thumbnail_subtext"].lower()
    assert len(norm["thumbnail_subtext"]) <= 48


def test_fraud_helpers_and_frame_picker_prefer_hero_fraud_shot() -> None:
    ep_app = {"title": "Fake Authenticator App Clone", "tags": ["app store scam"], "shots": []}
    assert infer_fraud_badge(ep_app) == "FAKE APP SCAM"
    assert fallback_short_text({"title": "The Cruise Scammers Know Your Cabin Number!"}) == "CRUISE SCAMMERS KNOW CABIN"

    ep_explicit = {"thumbnail_badge": "otp fraud", "thumbnail_subtext": "check https://bank-login.top now"}
    assert infer_fraud_badge(ep_explicit) == "OTP FRAUD"
    assert "HTTPS://" not in infer_fraud_subtext(ep_explicit)
    assert "BANK-LOGIN.TOP" in infer_fraud_subtext(ep_explicit)

    ep_shots = {
        "title": "Wallet Drain Scam",
        "verified_facts": ["Scammers clone wallet login pages."],
        "shots": [
            {
                "shot_id": 1,
                "beat": "twist_defense",
                "actual_duration_sec": 1.5,
                "composition_mode": "SCREEN_FULL_HERO",
                "set_id": "cyber_ops_center",
                "screen_ui": {"type": "os_settings", "header": "Settings", "body": "Turn on 2FA"},
            },
            {
                "shot_id": 2,
                "beat": "escalation",
                "actual_duration_sec": 2.0,
                "composition_mode": "SCREEN_FULL_HERO",
                "camera_move": "phone_close_up",
                "set_id": "giant_phone_ui",
                "screen_ui": {
                    "type": "phishing_url",
                    "header": "Bank Login",
                    "body": "Verify card",
                    "highlight_red_text": "bank-verify.top",
                },
                "phone_ui": {"template": "browser_phish", "mode": "takeover", "flag": "url", "url": "bank-verify.top"},
            },
            {
                "shot_id": 3,
                "beat": "loop_ending",
                "actual_duration_sec": 2.0,
                "composition_mode": "CHARACTER_CUTAWAY",
                "set_id": "host_studio",
            },
        ],
    }
    t, shot_id, set_id, chosen = pick_short_frame_time(ep_shots)
    assert shot_id == 2
    assert set_id == "giant_phone_ui"
    assert t == pytest.approx(1.5 + 0.60 * 2.0, abs=0.01)
    assert infer_fraud_subtext(ep_shots, chosen) == "RED FLAG: BANK-VERIFY.TOP"


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg required")
def test_make_short_thumbnail_end_to_end_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    full_bin = Path("/opt/homebrew/opt/ffmpeg-full/bin")
    if (full_bin / "ffmpeg").is_file():
        monkeypatch.setenv("PATH", f"{full_bin}:{os.environ.get('PATH', '')}")
    video = tmp_path / "sample_short.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1080x1920:rate=30:duration=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
    )
    ep = _sample_short_dict(
        thumbnail_text="FAKE WALLET TEXT TRAP",
        thumbnail_badge="PHISHING SCAM",
        thumbnail_subtext="RED FLAG: APPLE-PAY-CHECK.TOP $1,420",
    )
    ep["shots"][0]["actual_duration_sec"] = 2.0
    ep_path = tmp_path / "ep.json"
    ep_path.write_text(json.dumps(ep), encoding="utf-8")

    out_jpg = tmp_path / "sample_short_thumbnail.jpg"
    info = make_short_thumbnail(
        episode_path=ep_path,
        video=video,
        output=out_jpg,
        work_dir=tmp_path / "thumb_work",
    )
    assert out_jpg.is_file()
    assert 1024 < info["bytes"] <= MAX_THUMB_BYTES
    assert info["width"] == THUMB_W and info["height"] == THUMB_H
    assert info["badge"] == "PHISHING SCAM"

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,codec_name",
            "-of",
            "json",
            str(out_jpg),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert stream["width"] == THUMB_W
    assert stream["height"] == THUMB_H
    assert stream["codec_name"] == "mjpeg"

    # Confirm non-blank rendered output via FFmpeg signalstats (no binary image reading)
    stats = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(out_jpg),
            "-vf",
            "signalstats,metadata=print:file=-",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    kv = {}
    for line in stats.stdout.splitlines():
        if "lavfi.signalstats." in line and "=" in line:
            k, v = line.split("=", 1)
            kv[k.split(".")[-1]] = float(v)
    assert kv.get("YMAX", 0) - kv.get("YMIN", 255) > 100


class _FakeResp:
    def __init__(self, status_code: int, body: dict[str, Any], text: str = "") -> None:
        self.status_code = status_code
        self._body = body
        self.text = text or json.dumps(body)

    def json(self) -> dict[str, Any]:
        return self._body


def test_youtube_wait_for_processing_and_thumbnail_upload(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    statuses = ["processing", "succeeded"]
    calls: list[str] = []

    def _fake_get(url: str, **kwargs: Any) -> _FakeResp:
        calls.append(url)
        st = statuses.pop(0)
        return _FakeResp(
            200,
            {"items": [{"processingDetails": {"processingStatus": st}, "status": {"uploadStatus": "uploaded"}}]},
        )

    def _fake_post(url: str, **kwargs: Any) -> _FakeResp:
        calls.append(url)
        return _FakeResp(200, {"items": [{"default": {"url": "https://i.ytimg.com/vi/abc/default.jpg"}}]})

    monkeypatch.setattr(youtube_upload.requests, "get", _fake_get)
    monkeypatch.setattr(youtube_upload.requests, "post", _fake_post)
    monkeypatch.setattr(youtube_upload.time, "sleep", lambda _s: None)

    thumb = tmp_path / "short_thumb.jpg"
    thumb.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 512)

    assert youtube_upload.wait_for_video_processing("vid123", access_token="tok-1234", max_wait_sec=20.0) == "succeeded"
    assert youtube_upload.upload_thumbnail("vid123", thumb, access_token="tok-1234") is True
    assert len(calls) == 3
    assert calls[2] == youtube_upload.YOUTUBE_THUMBNAIL_URL


def test_instagram_publish_stages_cover_and_cleans_release(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"mp4bytes")
    cover = tmp_path / "reel_thumbnail.jpg"
    cover.write_bytes(b"\xff\xd8\xff\xe0cover")

    uploaded_assets: list[str] = []
    container_payload: dict[str, str] = {}
    deleted_urls: list[str] = []

    def _fake_post(url: str, **kwargs: Any) -> _FakeResp:
        if url.endswith("/releases"):
            return _FakeResp(201, {"id": 99, "upload_url": "https://uploads.github.com/repos/a/b/releases/99/assets{?name}"})
        if "uploads.github.com" in url:
            name = kwargs["params"]["name"]
            uploaded_assets.append(name)
            return _FakeResp(201, {"browser_download_url": f"https://github.com/a/b/releases/download/t/{name}"})
        if url.endswith("/media"):
            container_payload.update(kwargs["data"])
            return _FakeResp(200, {"id": "cont_1"})
        if url.endswith("/media_publish"):
            return _FakeResp(200, {"id": "media_1"})
        raise AssertionError(f"Unexpected POST {url}")

    def _fake_get(url: str, **kwargs: Any) -> _FakeResp:
        if url.endswith("/cont_1"):
            return _FakeResp(200, {"status_code": "FINISHED"})
        if url.endswith("/media_1"):
            return _FakeResp(200, {"permalink": "https://www.instagram.com/reel/abc/"})
        raise AssertionError(f"Unexpected GET {url}")

    def _fake_delete(url: str, **kwargs: Any) -> _FakeResp:
        deleted_urls.append(url)
        return _FakeResp(204, {})

    def _fake_request(method: str, url: str, **kwargs: Any) -> _FakeResp:
        if method.upper() == "POST":
            return _fake_post(url, **kwargs)
        if method.upper() == "GET":
            return _fake_get(url, **kwargs)
        raise AssertionError(f"Unexpected {method} {url}")

    monkeypatch.setattr(instagram_upload.requests, "post", _fake_post)
    monkeypatch.setattr(instagram_upload.requests, "get", _fake_get)
    monkeypatch.setattr(instagram_upload.requests, "request", _fake_request)
    monkeypatch.setattr(instagram_upload.requests, "delete", _fake_delete)

    res = instagram_upload.publish_reel_with_staging(
        video_path=video,
        cover_path=cover,
        episode=_sample_short_dict(),
        ig_user_id="1234567890",
        access_token="ig-tok-secret",
        github_repo="iizzii/TrapBlockHQ",
        github_token="gh-tok-secret",
    )
    assert uploaded_assets == ["reel.mp4", "reel_thumbnail.jpg"]
    assert container_payload["cover_url"].endswith("/reel_thumbnail.jpg")
    assert "thumb_offset" not in container_payload
    assert res["cover_uploaded"] is True
    assert res["thumb_offset_ms"] == 0
    assert len(deleted_urls) == 2


def test_facebook_publish_reel_thumbnail_success_and_non_fatal_400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"mp4bytes")
    thumb = tmp_path / "reel_thumbnail.jpg"
    thumb.write_bytes(b"\xff\xd8\xff\xe0thumb")

    monkeypatch.setattr(facebook_upload, "resolve_page_access_token", lambda _p, _t: ("page-tok", "TrapBlock"))
    monkeypatch.setattr(facebook_upload, "_start_reel_upload", lambda _p, _t: ("fbvid1", "https://rupload.facebook.com/x"))
    monkeypatch.setattr(facebook_upload, "_upload_reel_binary", lambda _u, _v, _t: None)
    monkeypatch.setattr(facebook_upload, "_finish_reel_upload", lambda *_a: {"success": True})
    monkeypatch.setattr(facebook_upload, "_fetch_reel_permalink", lambda vid, _t: f"https://www.facebook.com/reel/{vid}/")

    seen: dict[str, Any] = {}

    def _ok_post(url: str, **kwargs: Any) -> _FakeResp:
        seen["url"] = url
        seen["data"] = kwargs["data"]
        seen["has_source"] = "source" in kwargs["files"]
        return _FakeResp(200, {"success": True})

    monkeypatch.setattr(facebook_upload.requests, "post", _ok_post)
    ok_res = facebook_upload.publish_facebook_reel(
        video_path=video,
        episode=_sample_short_dict(),
        page_id="1234567890",
        access_token="user-tok",
        thumbnail_path=thumb,
    )
    assert ok_res["thumbnail_uploaded"] is True
    assert seen["url"].endswith("/fbvid1/thumbnails")
    assert seen["data"] == {"is_preferred": "true"}
    assert seen["has_source"] is True

    monkeypatch.setattr(facebook_upload.requests, "post", lambda *_a, **_kw: _FakeResp(400, {"error": "unsupported"}))
    fail_res = facebook_upload.publish_facebook_reel(
        video_path=video,
        episode=_sample_short_dict(),
        page_id="1234567890",
        access_token="user-tok",
        thumbnail_path=thumb,
    )
    assert fail_res["video_id"] == "fbvid1"
    assert fail_res["thumbnail_uploaded"] is False
