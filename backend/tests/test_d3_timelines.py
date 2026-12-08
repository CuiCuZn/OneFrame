from __future__ import annotations

import io
import sqlite3
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import storage
from app.main import app


def _png_bytes(color=(60, 120, 200), size=(160, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _wav_bytes(duration_sec: float = 1.0, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(duration_sec * rate))
    return buf.getvalue()


def test_timeline_from_storyboard_snapshots_restore_and_render():
    ffmpeg = storage.media_tool("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")

    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "时间线成片测试"}).json()
        pid = project["id"]

        # Upload 2 images + 1 audio
        up = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[
                ("files", ("shot1.png", _png_bytes((40, 80, 180)), "image/png")),
                ("files", ("shot2.png", _png_bytes((180, 80, 40)), "image/png")),
                ("files", ("bgm.wav", _wav_bytes(2.0), "audio/wav")),
            ],
        ).json()["items"]
        img1, img2, bgm = up

        # Build a 2-shot storyboard
        scene = client.post(
            f"/api/projects/{pid}/scenes",
            json={"heading": "INT. 实验室 - 夜"},
        ).json()
        sh1 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "开场", "duration_ms": 1000, "dialogue": "第一句台词", "hero_asset_id": img1["id"]},
        ).json()
        sh2 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "转场", "duration_ms": 1000, "dialogue": "第二句台词", "hero_asset_id": img2["id"]},
        ).json()
        assert sh1["hero_asset_id"] == img1["id"] and sh2["hero_asset_id"] == img2["id"]

        # Create timeline from storyboard
        tl = client.post(
            f"/api/projects/{pid}/timelines",
            json={"name": "初剪", "width": 426, "height": 240, "fps": 15, "from_storyboard": True},
        )
        assert tl.status_code == 200, tl.text
        tl_data = tl.json()
        tid = tl_data["id"]
        v_track = next(t for t in tl_data["tracks"] if t["kind"] == "video")
        s_track = next(t for t in tl_data["tracks"] if t["kind"] == "subtitle")
        assert len(v_track["clips"]) == 2
        assert len(s_track["clips"]) == 2
        assert len(tl_data["snapshots"]) == 1
        snap0_id = tl_data["snapshots"][0]["id"]

        # Add BGM audio clip & save with snapshot
        tracks = tl_data["tracks"]
        for t in tracks:
            if t["kind"] == "audio":
                t["clips"].append(
                    {
                        "id": "aud1",
                        "asset_id": bgm["id"],
                        "label": "BGM",
                        "start_ms": 0,
                        "duration_ms": 1500,
                        "trim_start_ms": 0,
                        "volume": 0.8,
                        "text": "",
                    }
                )
        updated = client.put(
            f"/api/projects/{pid}/timelines/{tid}",
            json={"tracks": tracks, "save_snapshot": True, "snapshot_label": "加入 BGM"},
        )
        assert updated.status_code == 200, updated.text
        assert len(updated.json()["snapshots"]) == 2

        # Render final MP4 + auto subtitle track
        rendered = client.post(f"/api/projects/{pid}/timelines/{tid}/render")
        assert rendered.status_code == 200, rendered.text
        r_payload = rendered.json()
        final_asset = r_payload["item"]
        assert final_asset["kind"] == "video"
        assert final_asset["origin"] == "rendered"
        assert final_asset["project_id"] == pid
        assert r_payload["subtitle_id"] is not None
        subs = client.get(f"/api/assets/{final_asset['id']}/subtitles").json()["items"]
        assert len(subs) == 1 and subs[0]["segment_count"] == 2

        # Restore back to initial snapshot (without BGM)
        restored = client.post(f"/api/projects/{pid}/timelines/{tid}/snapshots/{snap0_id}/restore")
        assert restored.status_code == 200
        a_track = next(t for t in restored.json()["tracks"] if t["kind"] == "audio")
        assert a_track["clips"] == []


def test_schema_v12_migration_from_v11_db(tmp_path: Path):
    db_file = tmp_path / "v11.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '11');
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        """
    )
    db._migrate_v12(conn, source=db_file)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"timelines", "timeline_snapshots"} <= tables
    assert (tmp_path / "v11.db.v11.bak").exists()
    conn.close()
