"""Tests for D4 Phase 2 (M2): configurable LLM, Schema v14, AI breakdown, characters, batch generate & tail relay."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import storage, worker
from app.main import app


@pytest.fixture(autouse=True)
def _reset_llm_settings():
    yield
    with db.connect() as conn:
        for key in ("llm_base_url", "llm_model", "llm_api_key"):
            db.set_setting(conn, key, "")


def _png_bytes(color=(70, 130, 190), size=(96, 54)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_llm_settings_encryption_masking_test_and_rewrite_priority(monkeypatch):
    seen_requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization", ""),
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        user_msg = seen_requests[-1]["body"]["messages"][-1]["content"]
        if "只回复 OK" in user_msg:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "OK"}}]},
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "<think>plan</think>\n电影级中景，雨夜街角女孩撑着透明雨伞回眸。"
                        }
                    }
                ]
            },
        )

    real_async_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("app.core.llm.httpx.AsyncClient", patched_client)

    with TestClient(app) as client:
        # Save custom LLM settings; key must be encrypted in DB and masked in response.
        saved = client.put(
            "/api/settings",
            json={
                "values": {
                    "llm_base_url": "http://127.0.0.1:11434/v1/",
                    "llm_model": "qwen2.5:14b",
                    "llm_api_key": "sk-secret-llm-key-9876",
                }
            },
        )
        assert saved.status_code == 200, saved.text
        sdata = saved.json()
        assert sdata["llm_base_url"] == "http://127.0.0.1:11434/v1"
        assert sdata["llm_model"] == "qwen2.5:14b"
        assert sdata["llm_api_key_configured"] == "1"
        assert "sk-secret-llm-key-9876" not in sdata["llm_api_key"]
        assert "•" in sdata["llm_api_key"]

        # Verify raw DB value is Fernet ciphertext, not plaintext.
        with db.connect() as conn:
            raw_db_key = db.scalar(conn, "SELECT v FROM settings WHERE k = 'llm_api_key'")
            assert raw_db_key and raw_db_key != "sk-secret-llm-key-9876"

        # Re-saving with masked value must NOT overwrite encrypted key.
        resaved = client.put(
            "/api/settings",
            json={"values": {"llm_api_key": sdata["llm_api_key"]}},
        )
        assert resaved.status_code == 200
        assert resaved.json()["llm_api_key_configured"] == "1"

        # Test LLM connection uses decrypted key.
        tested = client.post("/api/settings/llm/test", json={})
        assert tested.status_code == 200, tested.text
        tres = tested.json()
        assert tres["ok"] is True
        assert tres["model"] == "qwen2.5:14b"
        assert seen_requests[-1]["auth"] == "Bearer sk-secret-llm-key-9876"
        assert seen_requests[-1]["url"] == "http://127.0.0.1:11434/v1/chat/completions"

        # Prompt enhance (mode=llm) prioritizes custom LLM over Pollinations.
        enhanced = client.post(
            "/api/prompt/enhance",
            json={
                "prompt": "雨夜女孩撑伞",
                "style": "cinematic",
                "modality": "image",
                "language": "zh",
                "mode": "llm",
            },
        )
        assert enhanced.status_code == 200, enhanced.text
        edata = enhanced.json()
        assert edata["source"] == "llm"
        assert edata["model"] == "qwen2.5:14b"
        assert "透明雨伞" in edata["prompt"]
        assert "<think>" not in edata["prompt"]

        # Clearing key works cleanly.
        cleared = client.put("/api/settings", json={"values": {"llm_api_key": ""}})
        assert cleared.status_code == 200
        assert cleared.json()["llm_api_key_configured"] == "0"
        assert cleared.json()["llm_api_key"] == ""


def test_schema_v14_migration_from_v13_db(tmp_path: Path):
    db_file = tmp_path / "v13.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '13');
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE story_scenes (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, heading TEXT NOT NULL);
        CREATE TABLE storyboard_shots (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          scene_id TEXT NOT NULL,
          title TEXT NOT NULL DEFAULT '',
          prompt TEXT NOT NULL DEFAULT '',
          dialogue TEXT NOT NULL DEFAULT ''
        );
        """
    )
    db._migrate_v14(conn, source=db_file)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "story_characters" in tables
    shot_cols = set(db._table_columns(conn, "storyboard_shots"))
    assert {"video_prompt", "speaker", "audio_asset_id"} <= shot_cols
    assert (tmp_path / "v13.db.v13.bak").exists()
    # Idempotent second run
    db._migrate_v14(conn, source=db_file)
    conn.close()


def test_ai_breakdown_characters_crud_and_shot_fields(monkeypatch):
    llm_payload = {
        "characters": [
            {
                "name": "林舟",
                "appearance": "28岁男性侦探，微乱黑短发，深褐色旧风衣，左眉尾有一道浅疤",
            },
            {
                "name": "苏晚",
                "appearance": "25岁女性，及肩黑直发，酒红色羊绒大衣，手持透明长柄伞",
            },
        ],
        "scenes": [
            {
                "chapter": "第一章 雨夜",
                "heading": "EXT. 霓虹街角 - 夜",
                "location": "霓虹街角",
                "time_of_day": "夜",
                "summary": "雨夜街头，林舟在霓虹灯下等待苏晚到来。",
                "body": "大雨倾盆，林舟立于屋檐下，苏晚撑着透明伞走来。",
                "shots": [
                    {
                        "title": "街角建立镜头",
                        "shot_size": "全景",
                        "camera_angle": "低角度",
                        "camera_move": "推镜",
                        "duration_ms": 3500,
                        "prompt": "雨夜霓虹街角，湿润地面倒映粉蓝光影，28岁男性侦探林舟（微乱黑短发，深褐色旧风衣）站在屋檐下",
                        "video_prompt": "镜头缓慢向前推进，雨丝在霓虹光中斜落，林舟微微抬头望向街口",
                        "speaker": "旁白",
                        "dialogue": "那场雨从午夜一直下到了天亮。",
                    },
                    {
                        "title": "苏晚撑伞靠近",
                        "shot_size": "近景",
                        "camera_angle": "平视",
                        "camera_move": "跟拍",
                        "duration_ms": 4000,
                        "prompt": "25岁女性苏晚，及肩黑直发，酒红色羊绒大衣，手持透明长柄伞，雨夜街灯虚化背景",
                        "video_prompt": "苏晚收起目光抬起雨伞，发丝随夜风微动，镜头平滑跟拍",
                        "speaker": "苏晚",
                        "dialogue": "你比约定的早到了十分钟。",
                    },
                ],
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": f"<think>breaking down</think>\n```json\n{json.dumps(llm_payload, ensure_ascii=False)}\n```"
                        }
                    }
                ]
            },
        )

    real_async_client = httpx.AsyncClient

    def patched_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("app.core.llm.httpx.AsyncClient", patched_client)

    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={"values": {"llm_base_url": "http://127.0.0.1:11434/v1", "llm_model": "deepseek-chat"}},
        )
        pid = client.post("/api/projects", json={"name": "霓虹雨夜"}).json()["id"]

        res = client.post(
            f"/api/projects/{pid}/storyboard/ai-breakdown",
            json={
                "text": "雨夜的霓虹街角，穿着旧风衣的侦探林舟在屋檐下等苏晚。苏晚撑着透明伞走过来。",
                "style": "cinematic",
                "target_shot_duration_s": 3.5,
                "replace_existing": True,
                "max_scenes": 4,
            },
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["imported_characters"] == 2
        assert data["imported_scenes"] == 1
        assert data["imported_shots"] == 2
        assert data["model"] == "deepseek-chat"

        board = data["storyboard"]
        assert board["character_count"] == 2
        shot2 = board["scenes"][0]["shots"][1]
        assert shot2["speaker"] == "苏晚"
        assert "抬起雨伞" in shot2["video_prompt"]
        assert shot2["dialogue"] == "你比约定的早到了十分钟。"

        # Patch shot video_prompt & speaker
        patched = client.patch(
            f"/api/projects/{pid}/shots/{shot2['id']}",
            json={"video_prompt": "缓慢推镜，雨滴滑落伞沿", "speaker": "林舟"},
        )
        assert patched.status_code == 200
        assert patched.json()["video_prompt"] == "缓慢推镜，雨滴滑落伞沿"
        assert patched.json()["speaker"] == "林舟"

        # Character CRUD + ref asset binding & cleanup on asset delete
        img = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("char.png", _png_bytes(), "image/png"))],
        ).json()["items"][0]
        created_char = client.post(
            f"/api/projects/{pid}/characters",
            json={
                "name": "陈警官",
                "appearance": "40岁寸头便衣警官",
                "voice_preset": "沉稳男声",
                "ref_asset_id": img["id"],
            },
        )
        assert created_char.status_code == 200, created_char.text
        cid = created_char.json()["id"]
        assert created_char.json()["ref_asset_id"] == img["id"]

        upd = client.patch(
            f"/api/projects/{pid}/characters/{cid}",
            json={"voice_preset": "低沉男中音"},
        )
        assert upd.status_code == 200
        assert upd.json()["voice_preset"] == "低沉男中音"

        # Deleting bound asset clears character.ref_asset_id
        assert client.delete(f"/api/assets/{img['id']}").status_code == 200
        chars_after = client.get(f"/api/projects/{pid}/characters").json()["items"]
        ch_row = next(c for c in chars_after if c["id"] == cid)
        assert ch_row["ref_asset_id"] is None

        assert client.delete(f"/api/projects/{pid}/characters/{cid}").status_code == 200


def test_storyboard_batch_generate_keyframes_and_videos(monkeypatch):
    async def noop_tick(self):
        return None

    # Keep queued jobs intact in DB so we can inspect exact request payloads and skip counts.
    monkeypatch.setattr(worker.JobRunner, "_tick", noop_tick)

    with TestClient(app) as client:
        # Onboard local ComfyUI models (image + video with first_frame support)
        comfy = client.post("/api/channels/preset", json={"preset_id": "comfyui_local", "keys": []}).json()
        img_model = next(m for m in comfy["models"] if m["modality"] == "image")
        vid_model = next(m for m in comfy["models"] if m["modality"] == "video")

        pid = client.post("/api/projects", json={"name": "批量生产测试"}).json()["id"]
        scene = client.post(f"/api/projects/{pid}/scenes", json={"heading": "EXT. 海岸 - 黄昏"}).json()

        s1 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={
                "title": "镜1",
                "prompt": "海岸悬崖与红色跑车首帧",
                "video_prompt": "跑车沿海岸公路高速疾驰，无人机侧拍跟随",
                "duration_ms": 3000,
            },
        ).json()
        s2 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={
                "title": "镜2",
                "prompt": "夕阳海浪拍打礁石",
                "video_prompt": "海浪翻涌拍击礁石溅起水花",
                "duration_ms": 4000,
            },
        ).json()

        # Upload a hero keyframe for s1 only
        kf1 = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("kf1.png", _png_bytes(), "image/png"))],
        ).json()["items"][0]
        client.post(
            f"/api/projects/{pid}/shots/{s1['id']}/assets",
            json={"asset_id": kf1["id"], "role": "keyframe", "set_hero": True},
        )

        # Modality mismatch should return 409
        bad = client.post(
            f"/api/projects/{pid}/storyboard/batch-generate",
            json={"mode": "keyframes", "model_id": vid_model["id"]},
        )
        assert bad.status_code == 409

        # Batch keyframes with skip_existing=True: s1 skipped (has hero), s2 queued!
        b_img = client.post(
            f"/api/projects/{pid}/storyboard/batch-generate",
            json={"mode": "keyframes", "model_id": img_model["id"], "skip_existing": True},
        )
        assert b_img.status_code == 200, b_img.text
        bi = b_img.json()
        assert bi["queued"] == 1
        assert bi["skipped"] == 1
        assert bi["items"][0]["shot_id"] == s2["id"]

        # Batch videos: s1 has keyframe -> queued with first_frame + video_prompt; s2 missing keyframe -> skipped!
        b_vid = client.post(
            f"/api/projects/{pid}/storyboard/batch-generate",
            json={
                "mode": "videos",
                "model_id": vid_model["id"],
                "aspect_ratio": "16:9",
                "resolution": "480p",
                "skip_existing": True,
            },
        )
        assert b_vid.status_code == 200, b_vid.text
        bv = b_vid.json()
        assert bv["queued"] == 1
        assert bv["skipped"] == 1
        assert bv["items"][0]["shot_id"] == s1["id"]
        assert bv["skipped_items"][0]["reason"] == "缺少首帧图"

        # Inspect queued video job payload: uses video_prompt + first_frame ref + 480p + duration 3!
        vid_job = client.get(f"/api/jobs/{bv['job_ids'][0]}").json()
        req = vid_job["request"]
        assert "跑车沿海岸公路高速疾驰" in req["prompt"]
        assert req["params"]["resolution"] == "480p"
        assert req["params"]["duration"] == "3"
        assert len(req["refs"]) == 1
        assert req["refs"][0]["asset_id"] == kf1["id"]
        assert req["refs"][0]["role"] == "first_frame"


def test_relay_prev_shot_tail_frame(monkeypatch):
    tail_png = _png_bytes((220, 120, 40), size=(128, 72))

    def fake_extract_last_frame(source: Path, duration_ms: int | None = None) -> bytes:
        assert source.exists()
        return tail_png

    monkeypatch.setattr(storage, "extract_last_frame", fake_extract_last_frame)

    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "尾帧接力测试"}).json()["id"]
        scene = client.post(f"/api/projects/{pid}/scenes", json={"heading": "EXT. 走廊 - 夜"}).json()
        s1 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "镜头1", "prompt": "推门进入"},
        ).json()
        s2 = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={"title": "镜头2", "prompt": "继续前进"},
        ).json()

        # First shot cannot relay previous tail
        r_first = client.post(f"/api/projects/{pid}/shots/{s1['id']}/relay-prev-tail")
        assert r_first.status_code == 409

        # Shot 2 before Shot 1 has a video -> 409
        r_no_vid = client.post(f"/api/projects/{pid}/shots/{s2['id']}/relay-prev-tail")
        assert r_no_vid.status_code == 409

        # Insert a real video asset file on disk and bind as Shot 1 hero
        rec = storage.save_output(b"\x00\x00\x00\x18ftypmp42fake", "video", "video/mp4")
        vid_asset_id = db.new_id()
        stamp = db.now()
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO assets
                  (id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes,
                   job_id, prompt, negative, model_id, model_name, channel_name, params, origin, meta,
                   parent_id, root_id, tool, version, project_id, folder_id, created_at)
                VALUES (?, 'video', ?, NULL, NULL, 832, 480, 3000, ?, NULL, 's1', '', NULL, '', '', '{}',
                        'generated', '{}', NULL, ?, '', 1, ?, NULL, ?)
                """,
                (vid_asset_id, rec["path"], rec["bytes"], vid_asset_id, pid, stamp),
            )
            conn.execute(
                "INSERT INTO shot_assets(shot_id, asset_id, role, created_at) VALUES (?, ?, 'video', ?)",
                (s1["id"], vid_asset_id, stamp),
            )
            conn.execute(
                "UPDATE storyboard_shots SET hero_asset_id = ? WHERE id = ?",
                (vid_asset_id, s1["id"]),
            )

        relayed = client.post(f"/api/projects/{pid}/shots/{s2['id']}/relay-prev-tail")
        assert relayed.status_code == 200, relayed.text
        rdata = relayed.json()
        assert rdata["prev_shot_id"] == s1["id"]
        assert rdata["asset"]["kind"] == "image"
        assert rdata["shot"]["hero_asset_id"] == rdata["asset"]["id"]
        assert any(
            c["id"] == rdata["asset"]["id"] and c["role"] == "keyframe"
            for c in rdata["shot"]["candidates"]
        )
