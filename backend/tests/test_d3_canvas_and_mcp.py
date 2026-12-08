from __future__ import annotations

import io
import json
import sqlite3
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.main import app


def _png_bytes(color=(120, 70, 190)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (80, 45), color).save(buf, "PNG")
    return buf.getvalue()


def test_canvas_dependency_execution_cycle_guard_and_project_zip():
    with TestClient(app) as client:
        models = client.get("/api/models").json()
        mock_img = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "image")

        proj = client.post("/api/projects", json={"name": "自由画布短片"}).json()
        pid = proj["id"]
        ref_asset = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("ref.png", _png_bytes(), "image/png"))],
        ).json()["items"][0]

        cv = client.post(f"/api/projects/{pid}/canvases", json={"name": "主画布"}).json()
        cid = cv["id"]

        # Wire prompt + asset -> generate node
        nodes = [
            {"id": "p1", "type": "prompt", "title": "风格", "x": 40, "y": 40, "data": {"text": "赛博朋克雨夜"}},
            {"id": "a1", "type": "asset", "title": "角色图", "x": 40, "y": 220, "data": {"asset_id": ref_asset["id"]}},
            {
                "id": "g1",
                "type": "generate",
                "title": "主生成",
                "x": 360,
                "y": 120,
                "data": {"model_id": mock_img["id"], "prompt": "风衣侦探特写", "aspect_ratio": "16:9"},
            },
        ]
        edges = [
            {"id": "e1", "source": "p1", "target": "g1"},
            {"id": "e2", "source": "a1", "target": "g1"},
        ]
        assert client.put(f"/api/projects/{pid}/canvases/{cid}", json={"nodes": nodes, "edges": edges}).status_code == 200

        # Execute generate node
        run = client.post(f"/api/projects/{pid}/canvases/{cid}/nodes/g1/run", json={})
        assert run.status_code == 200, run.text
        run_data = run.json()
        assert "赛博朋克雨夜" in run_data["prompt"]
        assert "风衣侦探特写" in run_data["prompt"]
        assert run_data["ref_count"] == 1

        # Wait for job completion and confirm output_asset_id written back to node
        job_id = run_data["job_id"]
        job = None
        for _ in range(40):
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.1)
        assert job and job["status"] == "succeeded", job
        out_asset_id = job["assets"][0]["id"]

        cv_after = client.get(f"/api/projects/{pid}/canvases/{cid}").json()
        g_node = next(n for n in cv_after["nodes"] if n["id"] == "g1")
        assert g_node["data"]["output_asset_id"] == out_asset_id

        # Cycle detection returns 409
        cyclic_edges = [*edges, {"id": "e_cyc", "source": "g1", "target": "p1"}]
        client.put(f"/api/projects/{pid}/canvases/{cid}", json={"edges": cyclic_edges})
        bad_run = client.post(f"/api/projects/{pid}/canvases/{cid}/nodes/g1/run", json={})
        assert bad_run.status_code == 409

        # Export project offline ZIP bundle
        bundle = client.get(f"/api/projects/{pid}/export.zip")
        assert bundle.status_code == 200
        assert "application/zip" in bundle.headers["content-type"]
        with zipfile.ZipFile(io.BytesIO(bundle.content), "r") as zf:
            names = set(zf.namelist())
            assert "project.json" in names
            assert "script.fountain" in names
            assert any(n.startswith("media/") for n in names)
            meta = json.loads(zf.read("project.json").decode("utf-8"))
            assert meta["project"]["id"] == pid
            assert len(meta["canvases"]) == 1


def test_mcp_jsonrpc_gateway_initialize_list_and_call():
    with TestClient(app) as client:
        info = client.get("/api/mcp/info")
        assert info.status_code == 200
        assert len(info.json()["tools"]) >= 8

        init = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init.status_code == 200
        assert init.json()["result"]["serverInfo"]["name"] == "oneframe"

        listed = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in listed.json()["result"]["tools"]}
        assert {"oneframe_list_models", "oneframe_create_project", "oneframe_generate", "oneframe_import_script"} <= tool_names

        # Create project via MCP tools/call
        created = client.post(
            "/api/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "oneframe_create_project", "arguments": {"name": "MCP 创建项目"}},
            },
        ).json()
        assert created["result"]["isError"] is False
        pid = created["result"]["structuredContent"]["id"]

        # Import script via MCP tools/call
        imported = client.post(
            "/api/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "oneframe_import_script",
                    "arguments": {"project_id": pid, "text": "INT. 书房 - 夜\n翻开日记。"},
                },
            },
        ).json()
        assert imported["result"]["isError"] is False
        assert imported["result"]["structuredContent"]["imported_scenes"] == 1


def test_schema_v13_migration_from_v12_db(tmp_path: Path):
    db_file = tmp_path / "v12.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '12');
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        """
    )
    db._migrate_v13(conn, source=db_file)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "canvases" in tables
    assert (tmp_path / "v12.db.v12.bak").exists()
    conn.close()
