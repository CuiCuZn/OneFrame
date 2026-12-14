from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from app import config, db
from app.core import library, prompt, router, storage
from app.errors import Unsupported
from app.providers import GenRequest
from app.providers.base import RefImage


@pytest.fixture(autouse=True)
def clean_db():
    db.init_db()
    with db.connect() as conn:
        for table in ("models", "channel_keys", "channels", "library_items", "assets", "jobs"):
            conn.execute(f"DELETE FROM {table}")
    yield


def make_channel(protocol="mock", endpoint="", enabled=1) -> str:
    channel_id = db.new_id()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO channels(id, name, protocol, base_url, headers, enabled, note, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, '{}', ?, '', ?, ?)",
            (channel_id, f"{protocol}-channel", protocol, endpoint, enabled, db.now(), db.now()),
        )
    return channel_id


def make_model(
    modality="image",
    caps=None,
    params=None,
    channel_id="",
    upstream="mock-image",
) -> str:
    model_id = db.new_id()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO models(id, name, modality, channel_id, upstream_model, description, enabled, "
            "caps, params, price, overrides, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, '', 1, ?, ?, '{}', '{}', ?, ?)",
            (
                model_id,
                "Test Model",
                modality,
                channel_id,
                upstream,
                db.dumps(caps or {"max_refs": 2, "max_count": 4, "features": ["reference"]}),
                db.dumps(params or {"size": ["1024x1024"]}),
                db.now(),
                db.now(),
            ),
        )
    return model_id


def test_prompt_recipe_preserves_ref_order_and_marks_mapping():
    result = prompt.compile_recipe(
        {
            "refs": [
                {"role": "pose", "title": "站立"},
                {"role": "costume", "title": "风衣"},
                {"role": "character", "title": "短发"},
            ],
            "style": "cinematic",
            "extra": "雨夜天台",
            "language": "zh",
        }
    )
    text = result["prompt"]
    assert "参考图对应关系：图1 = 姿势构图、图2 = 服装造型、图3 = 人物外貌。" in text
    assert "以图3的人物为准" in text
    assert "让同一个人物穿上图2" in text
    assert "参考图1的肢体姿态" in text
    assert [item["role"] for item in result["refs"]] == ["pose", "costume", "character"]
    assert [item["index"] for item in result["refs"]] == [1, 2, 3]
    assert "雨夜天台" in text
    assert "电影" in text
    assert result["negative"]


def test_prompt_recipe_english():
    result = prompt.compile_recipe(
        {"refs": [{"role": "pose", "title": "standing"}], "language": "en", "extra": "rooftop"}
    )
    assert "image 1 = pose and framing" in result["prompt"]
    assert "take only the pose" in result["prompt"]


def test_router_rejects_too_many_refs():
    channel = make_channel()
    model_id = make_model(channel_id=channel, upstream="mock-image")
    with db.connect() as conn:
        model = router.load_model(conn, model_id)
        req = GenRequest(model="", prompt="x", refs=[RefImage() for _ in range(3)])
        with pytest.raises(Unsupported):
            router.check(conn, model, req)


def test_router_binds_one_channel_and_validates_parameters():
    channel = make_channel()
    model_id = make_model(channel_id=channel, upstream="mock-image")
    with db.connect() as conn:
        model = router.load_model(conn, model_id)
        assert model["channel_id"] == channel
        assert model["upstream_model"] == "mock-image"
        assert model["available"] is True
        router.check(conn, model, GenRequest(model="mock-image", prompt="x", count=1))
        with pytest.raises(Unsupported):
            router.check(conn, model, GenRequest(model="mock-image", prompt="x", params={"aspect_ratio": "5:4"}))
        with pytest.raises(Unsupported):
            router.check(conn, model, GenRequest(model="mock-image", prompt="x", params={"resolution": "8K"}))


def test_model_without_channel_is_unavailable():
    model_id = make_model()
    with db.connect() as conn:
        model = router.load_model(conn, model_id)
        assert model["available"] is False
        assert model["reason"] == "未绑定服务渠道"


def test_key_pool_skips_cooling_and_disabled():
    channel = make_channel(protocol="openai_image", endpoint="https://relay.example.com/v1")
    with db.connect() as conn:
        for label, cooldown, enabled in [
            ("cooling", "2999-01-01T00:00:00+00:00", 1),
            ("disabled", None, 0),
            ("healthy", None, 1),
        ]:
            conn.execute(
                "INSERT INTO channel_keys(id, channel_id, label, secret, enabled, status, cooldown_until, created_at) "
                "VALUES (?, ?, ?, 'x', ?, 'untested', ?, ?)",
                (db.new_id(), channel, label, enabled, cooldown, db.now()),
            )
        key = router.pick_key(conn, channel)
        assert key is not None and key["label"] == "healthy"


def test_storage_saves_image_and_thumbnail():
    buffer = io.BytesIO()
    Image.new("RGB", (300, 200), (120, 40, 200)).save(buffer, "PNG")
    record = storage.save_output(buffer.getvalue(), "image")
    assert record["width"] == 300 and record["height"] == 200
    path = config.DATA_DIR / record["path"]
    thumb = config.DATA_DIR / record["thumb_path"]
    assert path.exists() and thumb.exists()
    with Image.open(thumb) as image:
        assert max(image.size) <= 640


def test_library_rejects_paths_outside_roots(tmp_path: Path):
    with pytest.raises(PermissionError):
        library.resolve_allowed(str(tmp_path))


def test_library_folder_import(tmp_path: Path):
    with db.connect() as conn:
        db.set_setting(conn, "library_roots", str(tmp_path))
    folder = tmp_path / "set" / "cat"
    folder.mkdir(parents=True)
    for index in range(2):
        Image.new("RGB", (120, 160), (30 * index, 80, 120)).save(folder / f"a{index}.png")

    result = library.import_folder(str(tmp_path / "set"), kind="pose")
    assert result["added"] == 2
    with db.connect() as conn:
        rows = library.list_items(conn, kind="pose")
        assert rows["total"] == 2
        item = rows["items"][0]
        path, _ = library.file_for(conn, item["id"], prefer_thumb=True)
        assert path.exists()
    again = library.import_folder(str(tmp_path / "set"), kind="pose")
    assert again["added"] == 0


def test_library_random_unifies_gender_and_excludes_couple():
    with db.connect() as conn:
        now = db.now()
        entries = [
            ("pose-m", "pose", "男性跑步", "男性结构线稿 / 站姿", {"tags": ["男性"], "source_repo": "hongye007/open-pose-costume"}),
            ("pose-f", "pose", "侧坐托腮", "全身单人・标准系 / 坐姿", {"series": "全身单人・标准系", "source_repo": "anhao/ai-pose-gallery-zh"}),
            ("pose-c", "pose", "双人拥抱", "双人缠绵 / 拥抱", {"series": "双人缠绵", "source_repo": "anhao/ai-pose-gallery-zh"}),
            ("costume-m", "costume", "民国 · 长衫", "中国历代", {"source_repo": "anhao/ai-pose-gallery-zh"}),
            ("costume-f", "costume", "明 · 披风", "中国历代", {"source_repo": "anhao/ai-pose-gallery-zh"}),
            ("portrait-m", "portrait", "男性 · 清爽短发", "正脸参考 / 短发", {"tags": ["男性"], "source_repo": "hongye007/open-pose-costume"}),
            ("portrait-f", "portrait", "中发・标准款", "正脸参考 / 中发", {"source_repo": "anhao/ai-pose-gallery-zh"}),
        ]
        for item_id, kind, title, cat_path, meta in entries:
            conn.execute(
                "INSERT INTO library_items(id, source, kind, title, category_path, image_path, meta, created_at) "
                "VALUES (?, 'test', ?, ?, ?, ?, ?, ?)",
                (item_id, kind, title, cat_path, f"{item_id}.png", db.dumps(meta), now),
            )
        conn.execute("INSERT INTO library_facets(item_id, field, value, level) VALUES ('costume-m', '单品', '男装', 3)")
        conn.execute("INSERT INTO library_facets(item_id, field, value, level) VALUES ('costume-f', '单品', '女装', 3)")

        for _ in range(15):
            assert library.random_item(conn, kind="pose", gender="female")["id"] == "pose-f"
            assert library.random_item(conn, kind="pose", gender="male")["id"] == "pose-m"
            assert library.random_item(conn, kind="costume", match_id="portrait-m")["id"] == "costume-m"
            assert library.random_item(conn, kind="costume", match_id="portrait-f")["id"] == "costume-f"
            assert library.random_item(conn, kind="pose", match_id="portrait-f")["id"] == "pose-f"
            assert library.random_item(conn, kind="pose", match_id="portrait-m")["id"] == "pose-m"


