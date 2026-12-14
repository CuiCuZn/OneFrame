from __future__ import annotations

import asyncio
import io
import json
import sqlite3

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import lineage
from app.main import app
from app.providers.base import GenRequest, ProviderContext
from app.providers.generic import GenericAdapter
from app.providers.presets import DASHSCOPE_IMAGE_TEMPLATE


def _png_bytes(color=(90, 140, 210), size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_catalog_presets_and_one_click_onboarding():
    with TestClient(app) as client:
        cat = client.get("/api/catalog")
        assert cat.status_code == 200
        presets = cat.json()["presets"]
        preset_ids = {item["id"] for item in presets}
        assert {
            "openai_image",
            "gemini_image",
            "volcengine_ark",
            "dashscope_image",
            "siliconflow",
            "zhipu_bigmodel",
            "comfyui_local",
        } <= preset_ids

        # One-click onboarding with multiple keys + selected models.
        resp = client.post(
            "/api/channels/preset",
            json={
                "preset_id": "siliconflow",
                "name": "我的硅基流动",
                "keys": [
                    {"label": "主密钥", "secret": "sk-test-silicon-1"},
                    {"label": "备用密钥", "secret": "sk-test-silicon-2"},
                ],
                "model_keys": ["qwen_image", "kolors"],
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["channel"]["name"] == "我的硅基流动"
        assert data["channel"]["protocol"] == "openai_image"
        assert data["channel"]["base_url"] == "https://api.siliconflow.cn/v1"
        assert data["channel"]["key_count"] == 2
        assert data["created_models"] == 2
        assert {m["upstream_model"] for m in data["models"]} == {
            "Qwen/Qwen-Image",
            "Kwai-Kolors/Kolors",
        }
        assert all(m["available"] is True for m in data["models"])

        # Local ComfyUI preset uses native comfyui protocol (no key required, serial lock=1).
        local = client.post(
            "/api/channels/preset",
            json={
                "preset_id": "comfyui_local",
                "keys": [],
            },
        )
        assert local.status_code == 200, local.text
        local_data = local.json()
        assert local_data["channel"]["protocol"] == "comfyui"
        assert local_data["channel"]["max_concurrency"] == 1
        assert local_data["created_models"] == 3
        assert all(m["available"] is True for m in local_data["models"])

        # Unknown preset returns 404.
        bad = client.post("/api/channels/preset", json={"preset_id": "unknown_vendor"})
        assert bad.status_code == 404


def test_generic_adapter_dashscope_headers_and_size_star():
    captured: dict = {}
    img_bytes = _png_bytes((200, 100, 50))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            captured["url"] = str(request.url)
            captured["headers"] = dict(request.headers)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"output": {"task_id": "task-dash-001"}})
        if request.url.path.endswith("/tasks/task-dash-001"):
            return httpx.Response(
                200,
                json={
                    "output": {
                        "task_status": "SUCCEEDED",
                        "results": [{"url": "https://cdn.example.com/out.png"}],
                    }
                },
            )
        if str(request.url) == "https://cdn.example.com/out.png":
            return httpx.Response(200, content=img_bytes, headers={"content-type": "image/png"})
        return httpx.Response(404)

    async def run():
        adapter = GenericAdapter()
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            ctx = ProviderContext(
                client=client,
                base_url="https://dashscope.aliyuncs.com/api/v1",
                api_key="sk-dash-key",
                headers={},
                modality="image",
                overrides={"generic": DASHSCOPE_IMAGE_TEMPLATE},
                request=GenRequest(
                    model="wanx2.1-t2i-turbo",
                    prompt="山间云海日出",
                    negative="模糊",
                    count=1,
                    params={"aspect_ratio": "1:1", "resolution": "1K"},
                ),
            )
            submit = await adapter.submit(ctx)
            assert submit.upstream_id == "task-dash-001"
            assert captured["headers"].get("x-dashscope-async") == "enable"
            assert captured["headers"].get("authorization") == "Bearer sk-dash-key"
            assert captured["body"]["parameters"]["size"] == "1024*1024"
            polled = await adapter.poll(ctx, submit)
            assert polled.done is True
            assert len(polled.outputs) == 1
            assert polled.outputs[0].data == img_bytes

    asyncio.run(run())


def test_asset_adoption_filter_and_library_sync():
    with TestClient(app) as client:
        up1 = client.post(
            "/api/assets/upload",
            files=[("files", ("hero.png", _png_bytes((30, 90, 150)), "image/png"))],
        )
        up2 = client.post(
            "/api/assets/upload",
            files=[("files", ("draft.png", _png_bytes((150, 90, 30)), "image/png"))],
        )
        assert up1.status_code == 200 and up2.status_code == 200
        a1 = up1.json()["items"][0]
        a2 = up2.json()["items"][0]
        assert a1["adopted"] is False

        # Adopt + add to reference library.
        adopt = client.post(
            f"/api/assets/{a1['id']}/adopt",
            json={"adopted": True, "add_to_library": True},
        )
        assert adopt.status_code == 200, adopt.text
        payload = adopt.json()
        assert payload["item"]["adopted"] is True
        assert payload["library_created"] is True
        assert payload["library_item"] is not None

        # Repeating adopt+add_to_library is idempotent.
        again = client.post(
            f"/api/assets/{a1['id']}/adopt",
            json={"adopted": True, "add_to_library": True},
        )
        assert again.status_code == 200
        assert again.json()["library_created"] is False

        # Filter list by adopted=true and check stats.
        adopted_list = client.get("/api/assets?adopted=true").json()
        assert [item["id"] for item in adopted_list["items"]] == [a1["id"]]
        stats = client.get("/api/assets/stats").json()
        assert stats["adopted"] == 1

        # Unadopt via PATCH.
        unadopt = client.patch(f"/api/assets/{a1['id']}", json={"adopted": False})
        assert unadopt.status_code == 200
        assert unadopt.json()["adopted"] is False
        assert client.get("/api/assets?adopted=true").json()["total"] == 0
        assert a2["id"] != a1["id"]


def test_bidirectional_lineage_uses_used_by_children_and_backfill():
    with TestClient(app) as client:
        up_a = client.post(
            "/api/assets/upload",
            files=[("files", ("char.png", _png_bytes((40, 120, 80)), "image/png"))],
        )
        up_b = client.post(
            "/api/assets/upload",
            files=[("files", ("scene.png", _png_bytes((80, 40, 120)), "image/png"))],
        )
        asset_a = up_a.json()["items"][0]
        asset_b = up_b.json()["items"][0]

        # Simulate B referencing A as a character reference (meta snapshot + asset_refs).
        snap = [
            {
                "source": "asset",
                "id": asset_a["id"],
                "role": "character",
                "name": "主角定稿",
                "variant": "base",
            }
        ]
        with db.connect() as conn:
            conn.execute(
                "UPDATE assets SET meta = ? WHERE id = ?",
                (db.dumps({"refs": 1, "refs_snapshot": snap}), asset_b["id"]),
            )
            inserted = lineage.record_refs(conn, asset_b["id"], snap)
            assert inserted == 1

        # Create derived child C from B via upscale.
        up_c = client.post(f"/api/assets/{asset_b['id']}/upscale", json={"factor": 2})
        assert up_c.status_code == 200
        asset_c = up_c.json()

        # Check A lineage -> used_by contains B.
        lin_a = client.get(f"/api/assets/{asset_a['id']}/lineage").json()
        assert lin_a["used_by_count"] == 1
        assert lin_a["used_by"][0]["id"] == asset_b["id"]
        assert lin_a["used_by"][0]["role"] == "character"

        # Check B lineage -> uses contains A, children contains C.
        lin_b = client.get(f"/api/assets/{asset_b['id']}/lineage").json()
        assert len(lin_b["uses"]) == 1
        assert lin_b["uses"][0]["id"] == asset_a["id"]
        assert lin_b["uses"][0]["missing"] is False
        assert any(child["id"] == asset_c["id"] for child in lin_b["children"])

        # Check C lineage -> parent is B.
        lin_c = client.get(f"/api/assets/{asset_c['id']}/lineage").json()
        assert lin_c["parent"]["id"] == asset_b["id"]

        # Verify idempotent backfill rebuilds asset_refs from meta.refs_snapshot.
        with db.connect() as conn:
            conn.execute("DELETE FROM asset_refs")
            assert db.scalar(conn, "SELECT COUNT(*) FROM asset_refs") == 0
            rebuilt = lineage.backfill_refs(conn)
            assert rebuilt >= 1
            assert lineage.backfill_refs(conn) == 0

        # Deleting A keeps B's reference traceable and marks it missing.
        assert client.delete(f"/api/assets/{asset_a['id']}").status_code == 200
        lin_b_after = client.get(f"/api/assets/{asset_b['id']}/lineage").json()
        assert len(lin_b_after["uses"]) == 1
        assert lin_b_after["uses"][0]["id"] == asset_a["id"]
        assert lin_b_after["uses"][0]["missing"] is True


def test_schema_v7_migration_idempotent_on_v6_db(tmp_path):
    """Verify _migrate_v7 upgrades a v6-like database and backfills refs cleanly."""

    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '6');
        CREATE TABLE jobs (id TEXT PRIMARY KEY, request TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE assets (
          id TEXT PRIMARY KEY,
          kind TEXT NOT NULL,
          job_id TEXT,
          meta TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL
        );
        INSERT INTO assets(id, kind, job_id, meta, created_at)
        VALUES ('a1', 'image', NULL, '{}', '2026-12-01T00:00:00+00:00');
        INSERT INTO assets(id, kind, job_id, meta, created_at)
        VALUES ('a2', 'image', NULL, '{"refs_snapshot":[{"asset_id":"a1","role":"pose"}]}', '2026-12-02T00:00:00+00:00');
        """
    )
    db._migrate_v7(conn, source=db_file)
    cols = set(db._table_columns(conn, "assets"))
    assert "adopted" in cols
    refs = db.rows(conn, "SELECT * FROM asset_refs")
    assert len(refs) == 1
    assert refs[0]["source_asset_id"] == "a2"
    assert refs[0]["target_type"] == "asset"
    assert refs[0]["target_id"] == "a1"
    assert refs[0]["role"] == "pose"
    assert (tmp_path / "legacy.db.v6.bak").exists()
    conn.close()
