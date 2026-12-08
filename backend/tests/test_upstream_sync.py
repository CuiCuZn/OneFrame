from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, db
from app.core import library, storage, tools
from app.errors import Unsupported
from app.main import app
from app.providers.base import ASPECT_RATIOS, image_size


def _png_bytes(color=(60, 120, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 96), color).save(buf, "PNG")
    return buf.getvalue()


def _write_img(path: Path, color=(60, 120, 180)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png_bytes(color))


def test_import_open_pose_costume_variants_depth_nsfw_and_rebuild(tmp_path: Path):
    repo = tmp_path / "open-pose-costume"
    custom = repo / "data" / "custom"
    custom.mkdir(parents=True)

    _write_img(repo / "public/custom/pose/originals/p1_front.png", (20, 40, 60))
    _write_img(repo / "public/custom/pose/thumbnails/p1_front.webp", (20, 40, 60))
    _write_img(repo / "public/custom/pose/originals/p1_front_depth.png", (10, 10, 10))
    _write_img(repo / "public/custom/pose/thumbnails/p1_front_depth.webp", (10, 10, 10))
    _write_img(repo / "public/custom/pose/originals/p1_side.png", (30, 50, 70))
    _write_img(repo / "public/custom/costume/originals/c1.png", (100, 60, 40))
    _write_img(repo / "public/custom/costume/originals/c2.png", (140, 40, 80))
    _write_img(repo / "public/custom/character/originals/u1.png", (80, 100, 120))

    (custom / "pose.json").write_text(
        json.dumps(
            [
                {
                    "id": "pose_set_1",
                    "kind": "pose",
                    "code": "FP-001",
                    "title": {"zh": "侧倾并膝站姿", "en": "Standing tilt"},
                    "category": {"zh": "站姿", "en": "Standing"},
                    "series": {"zh": "十八组姿势提取 · 五视角", "en": "18 poses"},
                    "extended": False,
                    "keywords": {"zh": "女性 结构线稿", "en": "female line art"},
                    "tags": [{"zh": "女性"}, {"zh": "结构线稿"}],
                    "variants": [
                        {
                            "id": "p1_front",
                            "label": {"zh": "正面", "en": "Front"},
                            "original": "custom/pose/originals/p1_front.png",
                            "thumbnail": "custom/pose/thumbnails/p1_front.webp",
                            "provenance": {"width": 1024, "height": 1536},
                            "depth": {
                                "original": "custom/pose/originals/p1_front_depth.png",
                                "thumbnail": "custom/pose/thumbnails/p1_front_depth.webp",
                            },
                        },
                        {
                            "id": "p1_side",
                            "label": {"zh": "侧面", "en": "Side"},
                            "original": "custom/pose/originals/p1_side.png",
                            "provenance": {"width": 1024, "height": 1536},
                        },
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (custom / "costume.json").write_text(
        json.dumps(
            [
                {
                    "id": "costume_1",
                    "kind": "costume",
                    "code": "MC-001",
                    "title": {"zh": "米色休闲西装套装", "en": "Beige suit"},
                    "category": {"zh": "西装穿搭", "en": "Suits"},
                    "series": {"zh": "男士服饰提取", "en": "Male outfits"},
                    "extended": False,
                    "keywords": {"zh": "男性 写实 西装", "en": "male suit"},
                    "tags": [{"zh": "男性"}, {"zh": "写实"}],
                    "variants": [
                        {
                            "id": "c1",
                            "label": {"zh": "正面"},
                            "original": "custom/costume/originals/c1.png",
                        }
                    ],
                },
                {
                    "id": "costume_2",
                    "kind": "costume",
                    "code": "IN-001",
                    "title": {"zh": "蕾丝家居睡衣", "en": "Lace sleepwear"},
                    "category": {"zh": "内衣", "en": "Lingerie"},
                    "series": {"zh": "扩展测试", "en": "Extended"},
                    "extended": True,
                    "keywords": {"zh": "蕾丝", "en": "lace"},
                    "tags": [{"zh": "女性"}],
                    "variants": [
                        {
                            "id": "c2",
                            "label": {"zh": "正面"},
                            "original": "custom/costume/originals/c2.png",
                        }
                    ],
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (custom / "character.json").write_text(
        json.dumps(
            [
                {
                    "id": "char_1",
                    "kind": "character",
                    "code": "UCM-004",
                    "title": {"zh": "柔和提亮的男士肖像", "en": "Male portrait"},
                    "category": {"zh": "人脸", "en": "Face"},
                    "series": {"zh": "用户导入男性人物参考", "en": "Male refs"},
                    "extended": False,
                    "portrait": {"section": "face", "hair": "short"},
                    "keywords": {"zh": "男性 短发 微笑", "en": "male short hair smile"},
                    "tags": [{"zh": "男性"}, {"zh": "写实"}],
                    "variants": [
                        {
                            "id": "u1",
                            "label": {"zh": "正面人像"},
                            "original": "custom/character/originals/u1.png",
                        }
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    with db.connect() as conn:
        conn.execute("DELETE FROM library_items")
        conn.execute("DELETE FROM library_facets")
        db.set_setting(conn, "library_roots", str(repo))
        db.set_setting(conn, "library_nsfw", "0")

    with TestClient(app) as client:
        first = client.post(
            "/api/library/import",
            json={"mode": "open_pose_costume", "path": str(repo), "kind": "other"},
        )
        assert first.status_code == 200, first.text
        report = first.json()
        assert report["added"] == 5
        assert report["depth_added"] == 1
        assert report["skipped_missing"] == 0

        # Idempotent re-import
        second = client.post(
            "/api/library/import",
            json={"mode": "open_pose_costume", "path": str(repo), "kind": "other"},
        )
        assert second.status_code == 200
        assert second.json()["added"] == 0
        assert second.json()["updated"] == 5

        # NSFW hidden by default: 4 visible out of 5
        listed = client.get("/api/library?limit=20").json()
        assert listed["total"] == 4

        # Pose variants share group_key and depth file serves cleanly
        poses = client.get("/api/library?kind=pose").json()["items"]
        assert len(poses) == 2
        with_depth = next(p for p in poses if p["has_depth"])
        variants = client.get(f"/api/library/{with_depth['id']}/variants").json()
        assert variants["group_key"] == "opc:pose:pose_set_1"
        assert len(variants["items"]) == 2
        depth_resp = client.get(with_depth["depth_url"])
        assert depth_resp.status_code == 200

        # Bilingual/tag search finds male suit & male portrait
        male_hits = client.get("/api/library?q=男性").json()["items"]
        assert len(male_hits) == 2
        suit_hits = client.get("/api/library?q=suit").json()["items"]
        assert len(suit_hits) == 1

        # Reclassify preserves taxonomy & NSFW flag
        rebuilt = client.post("/api/library/reclassify")
        assert rebuilt.status_code == 200
        after = client.get("/api/library?limit=20").json()
        assert after["total"] == 4


def test_character_sheet_presets_and_3_2_aspect_ratio():
    assert "3:2" in ASPECT_RATIOS and "2:3" in ASPECT_RATIOS
    assert image_size("3:2", "1K") == "1024x680"
    assert image_size("2:3", "1K") == "680x1024"

    char_sheet = tools.character_prompt({"mode": "sheet", "preset": "character"})
    assert "five-view" in char_sheet.lower()
    assert "head-and-shoulders" in char_sheet.lower()
    assert "left profile" in char_sheet.lower() and "right profile" in char_sheet.lower()

    # Backward compatibility for legacy preset="front"
    assert tools.character_prompt({"mode": "sheet", "preset": "front"}) == char_sheet

    prop_sheet = tools.character_prompt({"mode": "sheet", "preset": "prop"})
    assert "prop" in prop_sheet.lower()

    loc_sheet = tools.character_prompt({"mode": "sheet", "preset": "location"})
    assert "location" in loc_sheet.lower()

    with pytest.raises(Unsupported):
        tools.character_prompt({"mode": "sheet", "preset": "unknown"})


def test_patch_asset_backfills_missing_video_metadata_without_overwriting():
    record = storage.save_output(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, "video", "video/mp4")
    asset_id = db.new_id()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO assets
              (id, kind, path, width, height, duration_ms, bytes, prompt, model_name,
               origin, meta, root_id, version, created_at)
            VALUES (?, 'video', ?, NULL, NULL, NULL, 88, 'clip', 'demo', 'upload', '{}', ?, 1, ?)
            """,
            (asset_id, record["path"], asset_id, db.now()),
        )

    with TestClient(app) as client:
        first = client.patch(
            f"/api/assets/{asset_id}",
            json={"width": 1280, "height": 720, "duration_ms": 4200},
        )
        assert first.status_code == 200, first.text
        data = first.json()
        assert data["width"] == 1280
        assert data["height"] == 720
        assert data["duration_ms"] == 4200

        # Subsequent patch must not overwrite already-populated dimensions/duration
        second = client.patch(
            f"/api/assets/{asset_id}",
            json={"width": 640, "height": 360, "duration_ms": 1000, "favorite": True},
        )
        assert second.status_code == 200
        data2 = second.json()
        assert data2["favorite"] is True
        assert data2["width"] == 1280
        assert data2["height"] == 720
        assert data2["duration_ms"] == 4200
