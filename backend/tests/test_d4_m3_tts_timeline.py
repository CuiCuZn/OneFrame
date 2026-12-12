"""Tests for D4 Phase 3 (M3): TTS engine (OpenAI speech + CosyVoice), shot/batch TTS, and Timeline A1 alignment."""

from __future__ import annotations

import io
import json
import wave
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.main import app


def _png_bytes(color=(60, 120, 200), size=(96, 54)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _wav_bytes(duration_sec: float = 2.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(round(duration_sec * rate)))
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _reset_tts_settings():
    yield
    with db.connect() as conn:
        for key, default in (
            ("tts_provider", "openai_speech"),
            ("tts_base_url", ""),
            ("tts_api_key", ""),
            ("tts_model", ""),
            ("tts_voice", ""),
        ):
            db.set_setting(conn, key, default)


def test_tts_settings_encryption_and_test_endpoint(monkeypatch):
    seen: list[dict[str, Any]] = []
    sample_wav = _wav_bytes(1.2, rate=16000)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization", ""),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, content=sample_wav, headers={"content-type": "audio/wav"})

    real_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr("app.core.tts.httpx.AsyncClient", patched_client)

    with TestClient(app) as client:
        saved = client.put(
            "/api/settings",
            json={
                "values": {
                    "tts_provider": "openai_speech",
                    "tts_base_url": "http://127.0.0.1:8000/v1/",
                    "tts_model": "cosyvoice-tts",
                    "tts_voice": "中文女",
                    "tts_api_key": "sk-tts-secret-4321",
                }
            },
        )
        assert saved.status_code == 200, saved.text
        sdata = saved.json()
        assert sdata["tts_base_url"] == "http://127.0.0.1:8000/v1"
        assert sdata["tts_api_key_configured"] == "1"
        assert "sk-tts-secret-4321" not in sdata["tts_api_key"]
        assert "•" in sdata["tts_api_key"]

        with db.connect() as conn:
            raw_key = db.scalar(conn, "SELECT v FROM settings WHERE k = 'tts_api_key'")
            assert raw_key and raw_key != "sk-tts-secret-4321"

        tested = client.post("/api/settings/tts/test", json={})
        assert tested.status_code == 200, tested.text
        tres = tested.json()
        assert tres["ok"] is True
        assert tres["duration_ms"] == 1200
        assert tres["audio_data_url"].startswith("data:audio/wav;base64,")
        assert seen[-1]["url"] == "http://127.0.0.1:8000/v1/audio/speech"
        assert seen[-1]["auth"] == "Bearer sk-tts-secret-4321"
        assert seen[-1]["body"]["model"] == "cosyvoice-tts"
        assert seen[-1]["body"]["voice"] == "中文女"


def test_shot_tts_openai_speech_uses_character_voice_and_syncs_duration(monkeypatch):
    captured: list[dict[str, Any]] = []
    wav_2600 = _wav_bytes(2.6, rate=16000)

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, content=wav_2600, headers={"content-type": "audio/wav"})

    real_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr("app.core.tts.httpx.AsyncClient", patched_client)

    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={
                "values": {
                    "tts_provider": "openai_speech",
                    "tts_base_url": "http://127.0.0.1:8000/v1",
                    "tts_model": "tts-1",
                    "tts_voice": "alloy",
                }
            },
        )
        pid = client.post("/api/projects", json={"name": "单镜配音测试"}).json()["id"]
        client.post(
            f"/api/projects/{pid}/characters",
            json={"name": "林舟", "appearance": "风衣侦探", "voice_preset": "deep_male"},
        )
        scene = client.post(f"/api/projects/{pid}/scenes", json={"heading": "INT. 办公室 - 夜"}).json()
        shot = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "发现线索", "speaker": "林舟", "dialogue": "这案子从一开始就不对劲。", "duration_ms": 4000},
        ).json()

        res = client.post(f"/api/projects/{pid}/shots/{shot['id']}/tts", json={"sync_duration": True})
        assert res.status_code == 200, res.text
        data = res.json()
        assert captured[0]["voice"] == "deep_male"
        assert captured[0]["input"] == "这案子从一开始就不对劲。"
        assert data["duration_ms"] == 2600
        # 2600 + 300 = 2900ms (audio-driven shot duration)
        assert data["synced_shot_duration_ms"] == 2900
        assert data["asset"]["kind"] == "audio"
        assert data["shot"]["audio_asset_id"] == data["asset"]["id"]
        assert data["shot"]["duration_ms"] == 2900


def test_shot_tts_cosyvoice_zero_shot_and_sft_with_pcm_wrap(monkeypatch):
    calls: list[tuple[str, bytes]] = []
    # Raw 16-bit mono PCM @ 22050Hz for 2.0 seconds (no RIFF header, matching stock CosyVoice server)
    raw_pcm_2s = b"\x01\x00" * (22050 * 2)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, request.content))
        return httpx.Response(
            200,
            content=raw_pcm_2s,
            headers={"content-type": "application/octet-stream"},
        )

    real_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr("app.core.tts.httpx.AsyncClient", patched_client)

    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={
                "values": {
                    "tts_provider": "cosyvoice",
                    "tts_base_url": "http://127.0.0.1:50000",
                    "tts_voice": "中文女",
                }
            },
        )
        pid = client.post("/api/projects", json={"name": "CosyVoice测试"}).json()["id"]
        ref_wav = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("ref_voice.wav", _wav_bytes(1.0), "audio/wav"))],
        ).json()["items"][0]
        client.post(
            f"/api/projects/{pid}/characters",
            json={"name": "苏晚", "voice_preset": "温柔女声", "voice_ref_asset_id": ref_wav["id"]},
        )
        scene = client.post(f"/api/projects/{pid}/scenes", json={"heading": "EXT. 街角 - 夜"}).json()
        s_clone = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "零样本克隆", "speaker": "苏晚", "dialogue": "伞给你，别淋湿了。"},
        ).json()
        s_sft = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "旁白SFT", "speaker": "旁白", "dialogue": "夜雨渐大。"},
        ).json()

        r1 = client.post(
            f"/api/projects/{pid}/shots/{s_clone['id']}/tts",
            json={"prompt_text": "这是参考音色文本。", "sync_duration": True},
        )
        assert r1.status_code == 200, r1.text
        assert calls[0][0] == "/inference_zero_shot"
        assert b'name="prompt_wav"' in calls[0][1]
        assert r1.json()["duration_ms"] == 2000
        assert r1.json()["synced_shot_duration_ms"] == 2300

        # Saved file must be wrapped into a valid WAV header
        audio_file = client.get(f"/api/assets/{r1.json()['asset']['id']}/file")
        assert audio_file.status_code == 200
        assert audio_file.content[:4] == b"RIFF"
        assert audio_file.content[8:12] == b"WAVE"

        r2 = client.post(f"/api/projects/{pid}/shots/{s_sft['id']}/tts", json={"sync_duration": True})
        assert r2.status_code == 200, r2.text
        assert calls[1][0] == "/inference_sft"


def test_batch_tts_and_timeline_a1_alignment_preserves_manual_bgm(monkeypatch):
    durations = [1.5, 3.0]  # shot 1 -> 1500ms (clamped to 2000ms), shot 2 -> 3000ms (synced to 3300ms)
    idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        sec = durations[idx["n"] % len(durations)]
        idx["n"] += 1
        return httpx.Response(200, content=_wav_bytes(sec, rate=16000), headers={"content-type": "audio/wav"})

    real_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr("app.core.tts.httpx.AsyncClient", patched_client)

    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={
                "values": {
                    "tts_provider": "openai_speech",
                    "tts_base_url": "http://127.0.0.1:8000/v1",
                    "tts_model": "tts-1",
                    "tts_voice": "alloy",
                }
            },
        )
        pid = client.post("/api/projects", json={"name": "三轨对齐测试"}).json()["id"]
        up = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[
                ("files", ("s1.png", _png_bytes((40, 80, 180)), "image/png")),
                ("files", ("s2.png", _png_bytes((180, 80, 40)), "image/png")),
                ("files", ("bgm.wav", _wav_bytes(5.0), "audio/wav")),
            ],
        ).json()["items"]
        img1, img2, bgm = up

        scene = client.post(f"/api/projects/{pid}/scenes", json={"heading": "EXT. 车站 - 黄昏"}).json()
        sh1 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "镜1", "speaker": "旁白", "dialogue": "第一句台词", "hero_asset_id": img1["id"]},
        ).json()
        sh2 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "镜2", "speaker": "主角", "dialogue": "第二句更长的台词内容", "hero_asset_id": img2["id"]},
        ).json()
        client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "镜3空镜", "dialogue": "", "duration_ms": 2500},
        )

        batch = client.post(
            f"/api/projects/{pid}/storyboard/batch-tts",
            json={"skip_existing": True, "sync_duration": True},
        )
        assert batch.status_code == 200, batch.text
        bdata = batch.json()
        assert bdata["generated"] == 2
        assert bdata["skipped"] == 1
        assert bdata["failed"] == 0
        assert bdata["items"][0]["synced_shot_duration_ms"] == 2000  # max(2000, 1500+300)
        assert bdata["items"][1]["synced_shot_duration_ms"] == 3300  # 3000+300

        # Repeat with skip_existing=True -> skips all
        repeat = client.post(
            f"/api/projects/{pid}/storyboard/batch-tts",
            json={"skip_existing": True, "sync_duration": True},
        )
        assert repeat.status_code == 200
        assert repeat.json()["generated"] == 0
        assert repeat.json()["skipped"] == 3

        # Build timeline from storyboard -> V1, A1, S1 must align at exact same start_ms!
        tl = client.post(
            f"/api/projects/{pid}/timelines",
            json={"name": "自动对齐时间线", "from_storyboard": True},
        )
        assert tl.status_code == 200, tl.text
        tl_data = tl.json()
        tid = tl_data["id"]
        v1 = next(t for t in tl_data["tracks"] if t["id"] == "v1")
        a1 = next(t for t in tl_data["tracks"] if t["id"] == "a1")
        s1 = next(t for t in tl_data["tracks"] if t["id"] == "s1")
        assert len(v1["clips"]) == 2
        assert len(a1["clips"]) == 2
        assert len(s1["clips"]) == 2
        assert [c["start_ms"] for c in v1["clips"]] == [0, 2000]
        assert [c["start_ms"] for c in a1["clips"]] == [0, 2000]
        assert [c["start_ms"] for c in s1["clips"]] == [0, 2000]
        assert a1["clips"][0]["duration_ms"] == 1500
        assert a1["clips"][1]["duration_ms"] == 3000
        assert a1["clips"][0]["asset_id"] in tl_data["asset_map"]
        assert a1["clips"][1]["asset_id"] in tl_data["asset_map"]

        # Add manual BGM clip to audio track, then sync-storyboard -> A1 keeps TTS & BGM is preserved in A2!
        tracks = tl_data["tracks"]
        tracks.append(
            {
                "id": "a2",
                "kind": "audio",
                "name": "背景音乐 A2",
                "muted": False,
                "clips": [
                    {
                        "id": "bgm1",
                        "asset_id": bgm["id"],
                        "shot_id": None,
                        "label": "BGM",
                        "start_ms": 0,
                        "duration_ms": 5000,
                        "trim_start_ms": 0,
                        "volume": 0.25,
                        "text": "",
                    }
                ],
            }
        )
        assert client.put(f"/api/projects/{pid}/timelines/{tid}", json={"tracks": tracks}).status_code == 200
        synced = client.post(f"/api/projects/{pid}/timelines/{tid}/sync-storyboard")
        assert synced.status_code == 200, synced.text
        audio_tracks = [t for t in synced.json()["tracks"] if t["kind"] == "audio"]
        assert len(audio_tracks) == 2
        assert len(audio_tracks[0]["clips"]) == 2  # A1 storyboard TTS
        assert len(audio_tracks[1]["clips"]) == 1  # A2 manual BGM preserved
        assert audio_tracks[1]["clips"][0]["asset_id"] == bgm["id"]
        assert sh1["id"] and sh2["id"]
