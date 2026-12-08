from __future__ import annotations

import io
import sqlite3
import subprocess
import wave
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db
from app.api import subtitles as subtitles_api
from app.core import storage, subtitles as sub_engine
from app.main import app


def _wav_bytes(duration_sec: float = 0.5, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(duration_sec * rate))
    return buf.getvalue()


def test_srt_and_vtt_parse_format_roundtrip():
    srt_in = (
        "1\n"
        "00:00:00,500 --> 00:00:02,250\n"
        "你好，<b>一格</b>！\n\n"
        "2\n"
        "00:00:03,000 --> 00:00:05,100\n"
        "第二句字幕\n"
    )
    parsed = sub_engine.parse_subtitle_text(srt_in)
    assert parsed == [
        {"start_ms": 500, "end_ms": 2250, "text": "你好，一格！"},
        {"start_ms": 3000, "end_ms": 5100, "text": "第二句字幕"},
    ]

    vtt = sub_engine.format_vtt(parsed)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:00.500 --> 00:00:02.250" in vtt
    assert sub_engine.parse_subtitle_text(vtt) == parsed

    srt_out = sub_engine.format_srt(parsed)
    assert "00:00:00,500 --> 00:00:02,250" in srt_out
    assert sub_engine.parse_subtitle_text(srt_out) == parsed


def test_audio_upload_and_subtitle_crud_export():
    with TestClient(app) as client:
        up = client.post(
            "/api/assets/upload",
            files=[("files", ("voice.wav", _wav_bytes(), "audio/wav"))],
        )
        assert up.status_code == 200, up.text
        audio = up.json()["items"][0]
        assert audio["kind"] == "audio"
        assert client.get(f"/api/assets/{audio['id']}/file").status_code == 200

        # Filter by kind=audio
        listed = client.get("/api/assets?kind=audio").json()
        assert [item["id"] for item in listed["items"]] == [audio["id"]]

        # Import SRT track
        created = client.post(
            f"/api/assets/{audio['id']}/subtitles",
            json={
                "label": "中文字幕",
                "language": "zh",
                "raw_text": "1\n00:00:00,000 --> 00:00:01,500\n开场白\n",
            },
        )
        assert created.status_code == 200, created.text
        track = created.json()
        assert track["source"] == "import"
        assert track["segment_count"] == 1

        # Update segments
        updated = client.put(
            f"/api/assets/{audio['id']}/subtitles/{track['id']}",
            json={
                "label": "修订字幕",
                "segments": [
                    {"start_ms": 0, "end_ms": 1500, "text": "修订开场白"},
                    {"start_ms": 1600, "end_ms": 3000, "text": "第二句"},
                ],
            },
        )
        assert updated.status_code == 200
        assert updated.json()["segment_count"] == 2
        assert updated.json()["label"] == "修订字幕"

        # Export VTT & SRT
        vtt_resp = client.get(f"/api/assets/{audio['id']}/subtitles/{track['id']}/export?format=vtt")
        assert vtt_resp.status_code == 200
        assert "text/vtt" in vtt_resp.headers["content-type"]
        assert "WEBVTT" in vtt_resp.text and "修订开场白" in vtt_resp.text

        srt_resp = client.get(f"/api/assets/{audio['id']}/subtitles/{track['id']}/export?format=srt&dl=1")
        assert srt_resp.status_code == 200
        assert "attachment;" in srt_resp.headers.get("content-disposition", "")
        assert "00:00:01,600 --> 00:00:03,000" in srt_resp.text

        # Delete track
        assert client.delete(f"/api/assets/{audio['id']}/subtitles/{track['id']}").status_code == 200
        assert client.get(f"/api/assets/{audio['id']}/subtitles").json()["items"] == []


def test_extract_audio_from_video_with_and_without_track(tmp_path: Path):
    ffmpeg = storage.media_tool("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")

    with_audio = tmp_path / "with_audio.mp4"
    silent_video = tmp_path / "silent.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=160x120:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(with_audio),
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=red:s=160x120:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(silent_video),
        ],
        check=True,
        capture_output=True,
    )

    with TestClient(app) as client:
        proj = client.post("/api/projects", json={"name": "音频测试项目"}).json()
        up_ok = client.post(
            f"/api/assets/upload?project_id={proj['id']}",
            files=[("files", ("with_audio.mp4", with_audio.read_bytes(), "video/mp4"))],
        ).json()["items"][0]
        up_silent = client.post(
            "/api/assets/upload",
            files=[("files", ("silent.mp4", silent_video.read_bytes(), "video/mp4"))],
        ).json()["items"][0]

        ext = client.post(f"/api/assets/{up_ok['id']}/extract-audio", json={"format": "wav"})
        assert ext.status_code == 200, ext.text
        audio = ext.json()["item"]
        assert audio["kind"] == "audio"
        assert audio["tool"] == "extract_audio"
        assert audio["parent_id"] == up_ok["id"]
        assert audio["project_id"] == proj["id"]

        # Silent video should fail clearly with 409
        bad = client.post(f"/api/assets/{up_silent['id']}/extract-audio", json={"format": "mp3"})
        assert bad.status_code == 409
        assert "音轨" in bad.json()["detail"]


def test_transcribe_endpoint_mocked_and_missing_channel(monkeypatch):
    with TestClient(app) as client:
        audio = client.post(
            "/api/assets/upload",
            files=[("files", ("speech.wav", _wav_bytes(1.0), "audio/wav"))],
        ).json()["items"][0]

        # Without any configured OpenAI-compatible key, transcribe returns 409 clearly.
        no_ch = client.post(f"/api/assets/{audio['id']}/transcribe", json={"model": "whisper-1"})
        assert no_ch.status_code == 409

        # Create an OpenAI-compatible channel with a test key.
        ch = client.post(
            "/api/channels",
            json={
                "name": "Whisper 测试渠道",
                "protocol": "openai_image",
                "base_url": "https://whisper.example.test/v1",
                "keys": [{"label": "k1", "secret": "sk-whisper-test"}],
            },
        ).json()

        captured: dict = {}

        def fake_handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["auth"] = request.headers.get("authorization")
            return httpx.Response(
                200,
                json={
                    "text": "你好世界 欢迎使用一格",
                    "segments": [
                        {"start": 0.0, "end": 1.2, "text": "你好世界"},
                        {"start": 1.3, "end": 2.8, "text": "欢迎使用一格"},
                    ],
                },
            )

        real_client = httpx.AsyncClient

        def patched_async_client(*args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(fake_handler)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(subtitles_api.httpx, "AsyncClient", patched_async_client)

        tx = client.post(
            f"/api/assets/{audio['id']}/transcribe",
            json={"channel_id": ch["id"], "model": "whisper-1", "language": "zh"},
        )
        assert tx.status_code == 200, tx.text
        track = tx.json()
        assert captured["url"] == "https://whisper.example.test/v1/audio/transcriptions"
        assert captured["auth"] == "Bearer sk-whisper-test"
        assert track["source"] == "transcribe"
        assert track["segment_count"] == 2
        assert track["segments"][0]["text"] == "你好世界"
        assert track["segments"][1]["start_ms"] == 1300


def test_schema_v9_migration_from_v8_db(tmp_path: Path):
    db_file = tmp_path / "v8.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '8');
        CREATE TABLE assets (id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL);
        """
    )
    db._migrate_v9(conn, source=db_file)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "asset_subtitles" in tables
    assert (tmp_path / "v8.db.v8.bak").exists()
    conn.close()
