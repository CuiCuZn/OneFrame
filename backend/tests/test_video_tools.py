from __future__ import annotations

import io
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, db
from app.core import storage
from app.main import app

pytestmark = pytest.mark.skipif(
    not storage.media_tool("ffmpeg") or not storage.media_tool("ffprobe"),
    reason="ffmpeg/ffprobe required",
)


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def source_video(client):
    config.ensure_dirs()
    source = config.MEDIA_DIR / "test-video-tools.mp4"
    if not source.exists():
        subprocess.run(
            [
                storage.media_tool("ffmpeg"), "-y",
                "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=25:d=2",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                "-shortest", str(source),
            ],
            capture_output=True, timeout=60, check=True,
        )
    with db.connect() as conn:
        existing = db.one(conn, "SELECT * FROM assets WHERE prompt = ?", ("测试视频",))
        if existing:
            return existing
        asset_id = db.new_id()
        conn.execute(
            """
            INSERT INTO assets
              (id, kind, path, thumb_path, width, height, duration_ms, bytes, prompt,
               model_name, params, origin, meta, parent_id, root_id, tool, version, created_at)
            VALUES (?, 'video', ?, NULL, 320, 240, 2000, ?, '测试视频',
                    '上传素材', '{}', 'upload', '{}', NULL, NULL, '', 1, ?)
            """,
            (
                asset_id,
                source.relative_to(config.DATA_DIR).as_posix(),
                source.stat().st_size,
                db.now(),
            ),
        )
        return db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,))


def test_trim_precise_creates_video_version(client, source_video):
    response = client.post(
        f"/api/assets/{source_video['id']}/trim",
        json={"start_ms": 500, "end_ms": 1500, "precise": True},
    )
    assert response.status_code == 200, response.text
    item = response.json()["item"]
    assert item["kind"] == "video"
    assert item["tool"] == "trim"
    assert item["parent_id"] == source_video["id"]
    assert item["root_id"] == source_video["id"]
    assert item["version"] == 2
    assert 800 <= item["duration_ms"] <= 1200
    assert item["meta"]["trim"]["start_ms"] == 500
    assert client.get(item["url"]).status_code == 200
    assert client.get(item["thumb_url"]).status_code == 200


def test_trim_fast_copy(client, source_video):
    response = client.post(
        f"/api/assets/{source_video['id']}/trim",
        json={"start_ms": 0, "end_ms": 1000},
    )
    assert response.status_code == 200, response.text
    item = response.json()["item"]
    assert item["kind"] == "video"
    assert item["meta"]["trim"]["precise"] is False


def test_extract_frame_creates_image_root(client, source_video):
    response = client.post(f"/api/assets/{source_video['id']}/frames", json={"at_ms": 1000})
    assert response.status_code == 200, response.text
    item = response.json()["item"]
    assert item["kind"] == "image"
    assert item["tool"] == "frame"
    assert item["parent_id"] == source_video["id"]
    assert item["root_id"] == item["id"]
    assert item["version"] == 1
    assert (item["width"], item["height"]) == (320, 240)
    media = client.get(item["url"])
    assert media.status_code == 200
    assert media.headers["content-type"].startswith("image/")


def test_set_cover_updates_poster(client, source_video):
    response = client.post(f"/api/assets/{source_video['id']}/cover", json={"at_ms": 1200})
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["poster_url"]
    assert item["meta"]["cover"]["at_ms"] == 1200
    poster = client.get(item["poster_url"])
    assert poster.status_code == 200
    assert poster.headers["content-type"].startswith("image/")
    thumb = client.get(item["thumb_url"])
    assert thumb.status_code == 200


def test_video_tools_reject_invalid_ranges(client, source_video):
    assert client.post(
        f"/api/assets/{source_video['id']}/trim",
        json={"start_ms": 1000, "end_ms": 1000},
    ).status_code == 409
    assert client.post(
        f"/api/assets/{source_video['id']}/trim",
        json={"start_ms": 0, "end_ms": 5000},
    ).status_code == 409
    assert client.post(
        f"/api/assets/{source_video['id']}/frames",
        json={"at_ms": 2000},
    ).status_code == 409
    assert client.post(
        f"/api/assets/{source_video['id']}/cover",
        json={"at_ms": 2000},
    ).status_code == 409


def test_video_tools_reject_image_assets(client):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buffer, "PNG")
    upload = client.post(
        "/api/assets/upload",
        files=[("files", ("tiny.png", buffer.getvalue(), "image/png"))],
    )
    assert upload.status_code == 200, upload.text
    image_id = upload.json()["items"][0]["id"]
    assert client.post(
        f"/api/assets/{image_id}/trim",
        json={"start_ms": 0, "end_ms": 500},
    ).status_code == 409
    assert client.post(
        f"/api/assets/{image_id}/frames",
        json={"at_ms": 0},
    ).status_code == 409
