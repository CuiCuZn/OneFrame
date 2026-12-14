"""Tests for D4 Phase 4 (M4): FFmpeg subtitles burn-in, xfade transitions, Ken Burns zoompan, V1 audio & BGM ducking."""

from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import storage, timeline as tl_engine
from app.main import app


def _png_bytes(color=(70, 120, 200), size=(160, 90)) -> bytes:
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


def test_ffmpeg_filter_builders_windows_escaping_xfade_ken_burns_and_ducking(tmp_path: Path):
    # 1. Subtitles path escaping (Windows colon + backslash + quote)
    srt_path = tmp_path / "sub's.srt"
    srt_path.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好世界\n", encoding="utf-8")
    escaped = tl_engine.escape_ffmpeg_subtitles_path(srt_path)
    assert "\\" not in escaped.replace(r"\:", "").replace(r"\'", "")
    if ":" in str(srt_path.resolve()):
        assert r"\:" in escaped
    assert r"\'" in escaped
    sub_vf = tl_engine.build_subtitles_filter(srt_path)
    assert "subtitles='" in sub_vf
    assert "FontName=Microsoft YaHei" in sub_vf

    # 2. Ken Burns zoompan filter
    kb = tl_engine.build_ken_burns_vf(1280, 720, 24, 3.0)
    assert "zoompan=" in kb
    assert "d=72" in kb
    assert "s=1280x720:fps=24" in kb

    # 3. xfade filter across 3 segments + short-clip safety clamp
    xf_graph, xf_total = tl_engine.build_xfade_filter([3.0, 2.0, 0.4], 24, transition="fade", transition_ms=500)
    assert "xfade=transition=fade:duration=0.500:offset=2.500[xf1]" in xf_graph
    # Third segment is 0.4s -> clamped to 0.4 * 0.45 = 0.180s!
    assert "xfade=transition=fade:duration=0.180:offset=4.320[vout]" in xf_graph
    assert round(xf_total, 2) == 4.72

    # 4. Audio mix with BGM ducking uses sidechaincompress
    fg = [(tmp_path / "voice.wav", {"start_ms": 0, "duration_ms": 2000, "trim_start_ms": 0, "volume": 1.0})]
    bg = [(tmp_path / "bgm.wav", {"start_ms": 0, "duration_ms": 4000, "trim_start_ms": 0, "volume": 0.3})]
    graph, ordered = tl_engine.build_audio_mix_filter(fg, bg, 4.0, bgm_ducking=True)
    assert len(ordered) == 2
    assert "asplit=2[fg_mix][fg_sc]" in graph
    assert "sidechaincompress=" in graph
    assert "[fg_mix][bg_duck]amix=inputs=2" in graph
    assert "[aout]" in graph

    # Without ducking -> standard amix
    graph_plain, _ = tl_engine.build_audio_mix_filter(fg, bg, 4.0, bgm_ducking=False)
    assert "sidechaincompress" not in graph_plain
    assert "amix=inputs=2" in graph_plain


def test_render_timeline_endpoint_with_all_m4_options(monkeypatch):
    commands: list[list[str]] = []
    captured_srt: dict[str, str] = {}

    def fake_media_tool(name: str) -> str:
        return f"fake-{name}"

    def fake_run_media(cmd: list[str], timeout: float, label: str) -> None:
        commands.append(list(cmd))
        out_path = Path(cmd[-1])
        # Inspect any temporary burn.srt before workdir cleanup
        for candidate in out_path.parent.glob("*.srt"):
            captured_srt[candidate.name] = candidate.read_text(encoding="utf-8")
        out_path.write_bytes(b"\x00\x00\x00\x18ftypmp42rendered-mp4")

    def fake_probe_audio(source: Path) -> dict[str, Any]:
        return {"duration_ms": 2000, "has_audio": True}

    def fake_probe_video(source: Path) -> dict[str, Any]:
        return {"width": 1280, "height": 720, "duration_ms": 4500}

    monkeypatch.setattr(storage, "media_tool", fake_media_tool)
    monkeypatch.setattr(storage, "_run_media", fake_run_media)
    monkeypatch.setattr(storage, "probe_audio", fake_probe_audio)
    monkeypatch.setattr(storage, "probe_video", fake_probe_video)
    monkeypatch.setattr(storage, "video_poster", lambda _p: None)

    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "M4 质感导出测试"}).json()["id"]
        up = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[
                ("files", ("still.png", _png_bytes(), "image/png")),
                ("files", ("voice.wav", _wav_bytes(2.0), "audio/wav")),
                ("files", ("bgm.wav", _wav_bytes(4.0), "audio/wav")),
            ],
        ).json()["items"]
        still_img, voice_wav, bgm_wav = up

        # Insert a video asset on disk (representing a sound-enabled generated video clip)
        vid_rec = storage.save_output(b"\x00\x00\x00\x18ftypmp42clip-with-sound", "video", "video/mp4")
        vid_asset_id = db.new_id()
        stamp = db.now()
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO assets
                  (id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes,
                   job_id, prompt, negative, model_id, model_name, channel_name, params, origin, meta,
                   parent_id, root_id, tool, version, project_id, folder_id, created_at)
                VALUES (?, 'video', ?, NULL, NULL, 1280, 720, 2500, ?, NULL, '有声片段', '', NULL, '', '', '{}',
                        'generated', '{}', NULL, ?, '', 1, ?, NULL, ?)
                """,
                (vid_asset_id, vid_rec["path"], vid_rec["bytes"], vid_asset_id, pid, stamp),
            )

        # Create timeline with V1 (still image + sound video), A1 (voice), A2 (BGM), S1 (Chinese subtitle)
        tl = client.post(
            f"/api/projects/{pid}/timelines",
            json={"name": "M4 成片", "width": 1280, "height": 720, "fps": 24, "from_storyboard": False},
        ).json()
        tid = tl["id"]
        tracks = [
            {
                "id": "v1",
                "kind": "video",
                "name": "主画面轨 V1",
                "muted": False,
                "clips": [
                    {
                        "id": "c1",
                        "asset_id": still_img["id"],
                        "shot_id": "sh1",
                        "label": "静图首镜",
                        "start_ms": 0,
                        "duration_ms": 2000,
                        "trim_start_ms": 0,
                        "volume": 1.0,
                        "text": "",
                    },
                    {
                        "id": "c2",
                        "asset_id": vid_asset_id,
                        "shot_id": "sh2",
                        "label": "有声视频镜",
                        "start_ms": 2000,
                        "duration_ms": 2500,
                        "trim_start_ms": 0,
                        "volume": 0.9,
                        "text": "",
                    },
                ],
            },
            {
                "id": "a1",
                "kind": "audio",
                "name": "配音轨 A1",
                "muted": False,
                "clips": [
                    {
                        "id": "ca1",
                        "asset_id": voice_wav["id"],
                        "shot_id": "sh1",
                        "label": "旁白",
                        "start_ms": 0,
                        "duration_ms": 2000,
                        "trim_start_ms": 0,
                        "volume": 1.0,
                        "text": "",
                    }
                ],
            },
            {
                "id": "a2",
                "kind": "audio",
                "name": "背景音乐 A2",
                "muted": False,
                "clips": [
                    {
                        "id": "ca2",
                        "asset_id": bgm_wav["id"],
                        "shot_id": None,
                        "label": "BGM",
                        "start_ms": 0,
                        "duration_ms": 4000,
                        "trim_start_ms": 0,
                        "volume": 0.25,
                        "text": "",
                    }
                ],
            },
            {
                "id": "s1",
                "kind": "subtitle",
                "name": "字幕轨 S1",
                "muted": False,
                "clips": [
                    {
                        "id": "cs1",
                        "asset_id": None,
                        "shot_id": "sh1",
                        "label": "字幕1",
                        "start_ms": 0,
                        "duration_ms": 2000,
                        "trim_start_ms": 0,
                        "volume": 1.0,
                        "text": "那场雨从午夜一直下到天亮。",
                    }
                ],
            },
        ]
        assert client.put(f"/api/projects/{pid}/timelines/{tid}", json={"tracks": tracks}).status_code == 200

        # 1. Backward-compatible render with NO request body
        commands.clear()
        r_plain = client.post(f"/api/projects/{pid}/timelines/{tid}/render")
        assert r_plain.status_code == 200, r_plain.text
        plain_str = "\n".join(" ".join(c) for c in commands)
        assert "-loop 1" in plain_str
        assert "-f concat" in plain_str
        assert "xfade=" not in plain_str
        assert "subtitles=" not in plain_str
        assert "sidechaincompress" not in plain_str

        # 2. Full M4 render with all options enabled
        commands.clear()
        captured_srt.clear()
        r_pro = client.post(
            f"/api/projects/{pid}/timelines/{tid}/render",
            json={
                "burn_subtitles": True,
                "transition": "fade",
                "transition_ms": 400,
                "ken_burns": True,
                "keep_video_audio": True,
                "bgm_ducking": True,
            },
        )
        assert r_pro.status_code == 200, r_pro.text
        pro_data = r_pro.json()
        assert pro_data["item"]["origin"] == "rendered"
        assert pro_data["item"]["meta"]["render_options"]["burn_subtitles"] is True
        assert pro_data["item"]["meta"]["render_options"]["transition"] == "fade"

        # Verify each stage's FFmpeg arguments:
        # Stage 1: static image uses zoompan without -loop 1
        img_cmd = " ".join(commands[0])
        assert "zoompan=" in img_cmd
        assert "-loop 1" not in img_cmd

        # Stage 3: xfade transition used instead of concat
        xf_cmd = " ".join(commands[2])
        assert "xfade=transition=fade:duration=0.400" in xf_cmd

        # Stage 4: final mux burns Chinese SRT + keeps V1 audio + mixes A1 voice & ducked A2 BGM!
        final_cmd = commands[-1]
        final_str = " ".join(final_cmd)
        assert "burn.srt" in captured_srt
        assert "那场雨从午夜一直下到天亮。" in captured_srt["burn.srt"]
        assert "subtitles='" in final_str
        assert "Microsoft YaHei" in final_str
        assert "sidechaincompress=" in final_str
        # Inputs: 1 video_only + 3 audio inputs (V1 native video audio + A1 voice + A2 BGM) = 4 "-i" flags!
        assert final_cmd.count("-i") == 4
