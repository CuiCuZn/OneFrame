from __future__ import annotations

import io
import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import storyboard as sb
from app.main import app


def _png_bytes(color=(80, 120, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (96, 54), color).save(buf, "PNG")
    return buf.getvalue()


def test_fountain_and_novel_parser_and_export_roundtrip():
    fountain = (
        "Title: 霓虹侦探\n\n"
        "# 第一章 雨夜\n\n"
        "INT. 霓虹侦探事务所 - 夜\n"
        "雨滴敲打百叶窗，台灯照亮桌上的旧照片。\n\n"
        "林舟：这案子不对劲。\n\n"
        "EXT. 潮湿小巷 - 夜\n"
        "积水倒映着红色霓虹。\n"
    )
    scenes = sb.parse_fountain(fountain)
    assert len(scenes) == 2
    assert scenes[0]["chapter"] == "第一章 雨夜"
    assert scenes[0]["location"] == "霓虹侦探事务所"
    assert scenes[0]["time_of_day"] == "夜"
    assert "旧照片" in scenes[0]["body"]
    assert scenes[1]["location"] == "潮湿小巷"

    novel = "第一章 初遇\n\n雨夜站台，女孩撑着透明伞。\n\n列车缓缓驶入站台。"
    n_scenes = sb.parse_story_text(novel)
    assert len(n_scenes) == 2
    assert n_scenes[0]["chapter"] == "第一章 初遇"

    exported = sb.export_fountain(
        "霓虹侦探",
        [{"id": "s1", "scene_no": 1, **scenes[0]}],
        {
            "s1": [
                {
                    "shot_no": 1,
                    "shot_size": "特写",
                    "camera_angle": "平视",
                    "camera_move": "推镜",
                    "duration_ms": 3500,
                    "prompt": "台灯下的旧照片",
                }
            ]
        },
    )
    assert "Title: 霓虹侦探" in exported
    assert "INT. 霓虹侦探事务所 - 夜" in exported
    assert "[[镜头 1 · 特写 · 平视 · 推镜 · 3.5s | 台灯下的旧照片]]" in exported


def test_storyboard_import_crud_reorder_bind_and_export():
    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "雨夜短片"}).json()
        pid = project["id"]

        imp = client.post(
            f"/api/projects/{pid}/storyboard/import",
            json={
                "mode": "fountain",
                "text": (
                    "# 第一幕\n\n"
                    "INT. 咖啡馆 - 日\n"
                    "阳光洒在木桌上。\n\n"
                    "女孩抬头看向窗外。\n\n"
                    "EXT. 街道 - 黄昏\n"
                    "人群匆匆走过。\n"
                ),
                "auto_shots": True,
            },
        )
        assert imp.status_code == 200, imp.text
        data = imp.json()
        assert data["imported_scenes"] == 2
        assert data["imported_shots"] == 3
        scene1 = data["storyboard"]["scenes"][0]
        assert len(scene1["shots"]) == 2
        s1_id, s2_id = scene1["shots"][0]["id"], scene1["shots"][1]["id"]

        # Reorder shots
        reordered = client.post(
            f"/api/projects/{pid}/shots/reorder",
            json={"scene_id": scene1["id"], "shot_ids": [s2_id, s1_id]},
        )
        assert reordered.status_code == 200
        assert [s["id"] for s in reordered.json()["shots"]] == [s2_id, s1_id]

        # Bind uploaded asset to shot and set hero
        asset = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("frame.png", _png_bytes(), "image/png"))],
        ).json()["items"][0]
        bound = client.post(
            f"/api/projects/{pid}/shots/{s2_id}/assets",
            json={"asset_id": asset["id"], "role": "keyframe", "set_hero": True},
        )
        assert bound.status_code == 200
        assert bound.json()["hero_asset_id"] == asset["id"]
        assert len(bound.json()["candidates"]) == 1

        # Export .fountain
        exp = client.get(f"/api/projects/{pid}/storyboard/export.fountain")
        assert exp.status_code == 200
        assert "Title: 雨夜短片" in exp.text
        assert "INT. 咖啡馆 - 日" in exp.text

        # Deleting hero asset clears hero_asset_id gracefully
        assert client.delete(f"/api/assets/{asset['id']}").status_code == 200
        board_after = client.get(f"/api/projects/{pid}/storyboard").json()
        shot_after = next(s for s in board_after["scenes"][0]["shots"] if s["id"] == s2_id)
        assert shot_after["hero_asset_id"] is None


def test_shot_generate_auto_binds_to_shot_and_hero():
    with TestClient(app) as client:
        models = client.get("/api/models").json()
        mock_img = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "image")

        project = client.post("/api/projects", json={"name": "导演台直出测试"}).json()
        pid = project["id"]
        scene = client.post(
            f"/api/projects/{pid}/scenes",
            json={"heading": "EXT. 山顶灯塔 - 黎明", "location": "山顶灯塔", "time_of_day": "黎明"},
        ).json()
        shot = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots",
            json={
                "title": "灯塔全景",
                "shot_size": "远景",
                "camera_angle": "低角度",
                "camera_move": "推镜",
                "prompt": "海雾中的白色灯塔缓缓点亮",
            },
        ).json()

        gen = client.post(
            f"/api/projects/{pid}/shots/{shot['id']}/generate",
            json={"model_id": mock_img["id"], "aspect_ratio": "16:9"},
        )
        assert gen.status_code == 200, gen.text
        job_id = gen.json()["job_id"]

        job = None
        for _ in range(40):
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.1)
        assert job and job["status"] == "succeeded", job
        created_asset_id = job["assets"][0]["id"]

        # Verify worker automatically linked asset to shot & set hero_asset_id
        board = client.get(f"/api/projects/{pid}/storyboard").json()
        updated_shot = board["scenes"][0]["shots"][0]
        assert updated_shot["hero_asset_id"] == created_asset_id
        assert any(c["id"] == created_asset_id and c["role"] == "keyframe" for c in updated_shot["candidates"])


def test_schema_v11_migration_from_v10_db(tmp_path: Path):
    db_file = tmp_path / "v10.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '10');
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE assets (id TEXT PRIMARY KEY, kind TEXT NOT NULL);
        """
    )
    db._migrate_v11(conn, source=db_file)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"story_scenes", "storyboard_shots", "shot_assets"} <= tables
    assert (tmp_path / "v10.db.v10.bak").exists()
    conn.close()
