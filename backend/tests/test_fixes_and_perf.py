from __future__ import annotations

import asyncio
import base64
import io
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, db
from app.core import router as routing
from app.core import storage, worker
from app.main import app
from app.providers import GenRequest, ProviderContext, RefImage
from app.providers.base import Output
from app.providers.generic import GenericAdapter


def _png_bytes(color=(30, 90, 150)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, "PNG")
    return buf.getvalue()


def test_generate_rejects_refs_exceeding_max_refs():
    with TestClient(app) as client:
        channels = client.get("/api/channels").json()
        mock_ch = next(c for c in channels if c["protocol"] == "mock")
        created = client.post(
            "/api/models",
            json={
                "name": "无参考图测试模型",
                "modality": "image",
                "channel_id": mock_ch["id"],
                "upstream_model": "mock-image",
                "caps": {"max_refs": 0, "max_count": 1, "features": []},
            },
        )
        assert created.status_code == 200, created.text
        model_id = created.json()["id"]
        try:
            resp = client.post(
                "/api/generate",
                json={
                    "model_id": model_id,
                    "prompt": "test prompt",
                    "refs": [{"asset_id": "fake", "role": "reference"}],
                },
            )
            assert resp.status_code == 422, resp.text
            assert "参考图" in resp.json()["detail"]
        finally:
            client.delete(f"/api/models/{model_id}")


def test_generic_adapter_b64_refs_mode_encodes_base64():
    raw_img = _png_bytes((200, 100, 50))
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"data": [{"b64_json": base64.b64encode(raw_img).decode("ascii")}]},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ctx = ProviderContext(
                client=client,
                base_url="https://mock.local",
                api_key="k",
                headers={},
                request=GenRequest(
                    model="custom-m",
                    prompt="hi",
                    refs=[RefImage(name="r1", mime="image/png", data=raw_img)],
                ),
                overrides={
                    "generic": {
                        "path": "/gen",
                        "body": {"model": "{{model}}", "prompt": "{{prompt}}"},
                        "refs": {"mode": "b64", "field": "images"},
                        "response": {"items": "data", "b64": "b64_json"},
                    }
                },
            )
            result = await GenericAdapter().submit(ctx)
            assert len(result.outputs) == 1

    asyncio.run(run())
    assert isinstance(captured["body"]["images"], list)
    assert captured["body"]["images"][0] == base64.b64encode(raw_img).decode("ascii")


def test_upload_sets_root_id_and_versions_include_source():
    with TestClient(app) as client:
        up = client.post(
            "/api/assets/upload",
            files=[("files", ("sample.png", _png_bytes(), "image/png"))],
        )
        assert up.status_code == 200, up.text
        asset = up.json()["items"][0]
        assert asset["root_id"] == asset["id"]
        assert asset["version"] == 1

        up2 = client.post(f"/api/assets/{asset['id']}/upscale", json={"factor": 2})
        assert up2.status_code == 200, up2.text
        derived = up2.json()
        assert derived["root_id"] == asset["id"]
        assert derived["version"] == 2

        versions = client.get(f"/api/assets/{derived['id']}/versions")
        assert versions.status_code == 200
        ids = [item["id"] for item in versions.json()["items"]]
        assert ids == [asset["id"], derived["id"]]


def test_legacy_null_root_id_versions_and_worker_finish_lineage():
    record = storage.save_output(_png_bytes((12, 34, 56)), "image")
    source_id = db.new_id()
    job_id = db.new_id()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO assets
              (id, kind, path, thumb_path, width, height, bytes, prompt, model_name,
               origin, meta, root_id, version, created_at)
            VALUES (?, 'image', ?, ?, 64, 64, 100, 'legacy', '上传素材', 'upload', '{}', NULL, 1, ?)
            """,
            (source_id, record["path"], record.get("thumb_path"), db.now()),
        )
        conn.execute(
            """
            INSERT INTO jobs (id, model_id, model_name, channel_name, modality, request, status, stage, created_at)
            VALUES (?, 'm1', '测试模型', '测试渠道', 'image', '{}', 'running', '生成中', ?)
            """,
            (job_id, db.now()),
        )

    target = routing.Target(
        model_id="m1",
        model_name="测试模型",
        modality="image",
        channel_id="c1",
        channel_name="测试渠道",
        protocol="mock",
        base_url="",
        headers={},
        upstream_model="mock-image",
        overrides={},
        adapter=None,
        price={"mode": "unconfigured", "amount": 0, "currency": "CNY"},
    )
    asyncio.run(
        worker.runner._finish(
            job_id,
            target,
            {
                "prompt": "refine",
                "negative": "",
                "count": 1,
                "params": {},
                "refs": [{"asset_id": source_id, "role": "reference", "name": "源图"}],
                "model_id": "m1",
                "model_name": "测试模型",
                "tool": "refine",
                "options": {"source_asset_id": source_id},
            },
            [Output(data=_png_bytes((90, 90, 90)), kind="image", mime="image/png")],
        )
    )

    with TestClient(app) as client:
        versions = client.get(f"/api/assets/{source_id}/versions").json()["items"]
        assert len(versions) == 2
        assert versions[0]["id"] == source_id
        assert versions[1]["version"] == 2
        assert versions[1]["channel_name"] == "测试渠道"


def test_library_upload_rejects_oversize_and_non_image(monkeypatch: pytest.MonkeyPatch):
    with TestClient(app) as client:
        bad = client.post(
            "/api/library/upload",
            files=[("files", ("notes.txt", b"hello world", "text/plain"))],
        )
        assert bad.status_code == 409

        monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 32)
        big = client.post(
            "/api/library/upload",
            files=[("files", ("big.png", _png_bytes(), "image/png"))],
        )
        assert big.status_code == 409


def test_catalog_supports_mask_and_system_info():
    with TestClient(app) as client:
        catalog = client.get("/api/catalog").json()
        by_id = {item["id"]: item for item in catalog["protocols"]}
        assert by_id["openai_image"]["supports_mask"] is True
        assert by_id["gemini_image"]["supports_mask"] is False

        sys_info = client.get("/api/system").json()
        assert sys_info["host"] == config.HOST
        assert sys_info["port"] == config.PORT
        assert sys_info["ffmpeg"] == (storage.media_tool("ffmpeg") or "")


def test_uncertain_job_resume_and_mask_cleanup_on_delete():
    job_id = db.new_id()
    mask_rel = storage.save_mask(_png_bytes(), job_id)
    mask_abs = storage.resolve_media(mask_rel)
    assert mask_abs and mask_abs.exists()

    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO jobs
              (id, model_id, model_name, channel_name, modality, request, status, stage,
               upstream_job_id, created_at)
            VALUES (?, 'm1', '视频模型', '渠道A', 'video', ?, 'uncertain', '超时', 'upstream-999', ?)
            """,
            (job_id, db.dumps({"prompt": "p", "mask_path": mask_rel}), db.now()),
        )

    with TestClient(app) as client:
        listed = client.get("/api/jobs?status=uncertain").json()["items"]
        row = next(item for item in listed if item["id"] == job_id)
        assert row["can_resume"] is True

        resumed = client.post(f"/api/jobs/{job_id}/resume")
        assert resumed.status_code == 200
        with db.connect() as conn:
            after = db.one(conn, "SELECT status, upstream_job_id FROM jobs WHERE id = ?", (job_id,))
        assert after["status"] == "queued"
        assert after["upstream_job_id"] == "upstream-999"

        # Mark terminal again to test deletion cleans up mask file.
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET status='failed' WHERE id = ?", (job_id,))
        deleted = client.delete(f"/api/jobs/{job_id}")
        assert deleted.status_code == 200
        assert not mask_abs.exists()


def test_models_batch_list_matches_single_model_serialization():
    with TestClient(app) as client:
        all_models = client.get("/api/models").json()
        assert len(all_models) >= 1
        for item in all_models:
            single = client.get(f"/api/models/{item['id']}").json()
            assert item["available"] == single["available"]
            assert item["reason"] == single["reason"]
            assert item["channel_name"] == single["channel_name"]
