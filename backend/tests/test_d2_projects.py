from __future__ import annotations

import io
import sqlite3
import time

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.main import app


def _png_bytes(color=(70, 130, 190), size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_project_and_folder_crud_covers_and_safe_delete():
    with TestClient(app) as client:
        # Create project
        p_resp = client.post(
            "/api/projects",
            json={"name": "霓虹短片", "description": "赛博侦探概念设定"},
        )
        assert p_resp.status_code == 200, p_resp.text
        project = p_resp.json()
        assert project["status"] == "active"
        assert project["asset_count"] == 0

        # Create folder
        f_resp = client.post(
            f"/api/projects/{project['id']}/folders",
            json={"name": "主角设定"},
        )
        assert f_resp.status_code == 200, f_resp.text
        folder = f_resp.json()
        assert folder["name"] == "主角设定"

        # Upload two assets directly into project/folder
        up = client.post(
            f"/api/assets/upload?project_id={project['id']}&folder_id={folder['id']}",
            files=[
                ("files", ("a.png", _png_bytes((100, 120, 140)), "image/png")),
                ("files", ("b.png", _png_bytes((200, 100, 80)), "image/png")),
            ],
        )
        assert up.status_code == 200, up.text
        a1, a2 = up.json()["items"]
        assert a1["project_id"] == project["id"]
        assert a1["folder_id"] == folder["id"]

        # Project list aggregates counts and fallback cover
        listed = client.get("/api/projects?include_folders=true").json()
        proj_item = next(item for item in listed["items"] if item["id"] == project["id"])
        assert proj_item["asset_count"] == 2
        assert proj_item["folder_count"] == 1
        assert proj_item["cover_url"] != ""

        # Explicitly set cover on project and folder
        patched = client.patch(
            f"/api/projects/{project['id']}",
            json={"cover_asset_id": a1["id"], "status": "archived"},
        )
        assert patched.status_code == 200
        assert patched.json()["cover_asset_id"] == a1["id"]
        assert patched.json()["status"] == "archived"

        f_patched = client.patch(
            f"/api/projects/{project['id']}/folders/{folder['id']}",
            json={"name": "主角定稿", "cover_asset_id": a1["id"]},
        )
        assert f_patched.status_code == 200
        assert f_patched.json()["name"] == "主角定稿"
        assert f_patched.json()["cover_asset_id"] == a1["id"]

        # Deleting cover asset clears explicit cover_asset_id
        assert client.delete(f"/api/assets/{a1['id']}").status_code == 200
        detail = client.get(f"/api/projects/{project['id']}").json()
        assert detail["cover_asset_id"] is None
        assert detail["asset_count"] == 1

        # Deleting folder preserves asset a2 in project root
        assert client.delete(f"/api/projects/{project['id']}/folders/{folder['id']}").status_code == 200
        a2_after_folder = client.get(f"/api/assets/{a2['id']}").json()
        assert a2_after_folder["project_id"] == project["id"]
        assert a2_after_folder["folder_id"] is None

        # Deleting project detaches a2 safely without deleting file
        assert client.delete(f"/api/projects/{project['id']}").status_code == 200
        a2_after_project = client.get(f"/api/assets/{a2['id']}").json()
        assert a2_after_project["project_id"] is None
        assert a2_after_project["folder_id"] is None
        assert client.get(f"/api/assets/{a2['id']}/file").status_code == 200


def test_asset_assign_filters_and_cross_project_validation():
    with TestClient(app) as client:
        p1 = client.post("/api/projects", json={"name": "项目 A"}).json()
        p2 = client.post("/api/projects", json={"name": "项目 B"}).json()
        f1 = client.post(f"/api/projects/{p1['id']}/folders", json={"name": "A-场景"}).json()
        f2 = client.post(f"/api/projects/{p2['id']}/folders", json={"name": "B-道具"}).json()

        up = client.post(
            "/api/assets/upload",
            files=[
                ("files", ("1.png", _png_bytes((20, 40, 60)), "image/png")),
                ("files", ("2.png", _png_bytes((60, 40, 20)), "image/png")),
            ],
        ).json()["items"]
        a1, a2 = up

        # Cross-project folder mismatch must be rejected
        bad = client.post(
            "/api/assets/assign",
            json={"asset_ids": [a1["id"]], "project_id": p1["id"], "folder_id": f2["id"]},
        )
        assert bad.status_code == 409

        # Assign a1 -> p1/f1, a2 -> p1 root
        ok1 = client.post(
            "/api/assets/assign",
            json={"asset_ids": [a1["id"]], "project_id": p1["id"], "folder_id": f1["id"]},
        )
        assert ok1.status_code == 200 and ok1.json()["updated"] == 1
        ok2 = client.post(
            "/api/assets/assign",
            json={"asset_ids": [a2["id"]], "project_id": p1["id"], "folder_id": None},
        )
        assert ok2.status_code == 200 and ok2.json()["updated"] == 1

        # Verify project & folder filters
        assert client.get(f"/api/assets?project_id={p1['id']}").json()["total"] == 2
        assert [
            item["id"]
            for item in client.get(f"/api/assets?project_id={p1['id']}&folder_id={f1['id']}").json()["items"]
        ] == [a1["id"]]
        assert [
            item["id"]
            for item in client.get(f"/api/assets?project_id={p1['id']}&folder_id=__root__").json()["items"]
        ] == [a2["id"]]

        # Switching project via PATCH clears stale folder_id
        moved = client.patch(f"/api/assets/{a1['id']}", json={"project_id": p2["id"]}).json()
        assert moved["project_id"] == p2["id"]
        assert moved["folder_id"] is None

        # Detaching makes asset appear in __unassigned__
        client.patch(f"/api/assets/{a2['id']}", json={"project_id": None})
        unassigned_ids = [
            item["id"]
            for item in client.get("/api/assets?project_id=__unassigned__").json()["items"]
        ]
        assert a2["id"] in unassigned_ids


def test_generate_and_derived_assets_inherit_project_and_folder():
    with TestClient(app) as client:
        models = client.get("/api/models").json()
        mock_img = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "image")

        p = client.post("/api/projects", json={"name": "自动归属项目"}).json()
        f = client.post(f"/api/projects/{p['id']}/folders", json={"name": "角色原画"}).json()

        gen = client.post(
            "/api/generate",
            json={
                "model_id": mock_img["id"],
                "prompt": "雨夜街头霓虹灯下的风衣侦探",
                "count": 1,
                "params": {"aspect_ratio": "1:1", "resolution": "1K"},
                "project_id": p["id"],
                "folder_id": f["id"],
            },
        )
        assert gen.status_code == 200, gen.text
        job_id = gen.json()["job_id"]

        # Wait for mock job completion
        job = None
        for _ in range(40):
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.1)
        assert job and job["status"] == "succeeded", job
        assert job["project_id"] == p["id"]
        assert job["folder_id"] == f["id"]
        assert len(job["assets"]) == 1
        asset_id = job["assets"][0]["id"]

        # Filter jobs by project_id
        proj_jobs = client.get(f"/api/jobs?project_id={p['id']}").json()
        assert any(item["id"] == job_id for item in proj_jobs["items"])

        # Asset inherits project_id & folder_id
        asset = client.get(f"/api/assets/{asset_id}").json()
        assert asset["project_id"] == p["id"]
        assert asset["folder_id"] == f["id"]

        # Derived assets (upscale & split) automatically inherit project_id & folder_id
        upscaled = client.post(f"/api/assets/{asset_id}/upscale", json={"factor": 2})
        assert upscaled.status_code == 200
        assert upscaled.json()["project_id"] == p["id"]
        assert upscaled.json()["folder_id"] == f["id"]

        split = client.post(
            f"/api/assets/{asset_id}/split",
            json={"rows": 2, "columns": 2, "cells": [0]},
        )
        assert split.status_code == 200
        assert split.json()["items"][0]["project_id"] == p["id"]
        assert split.json()["items"][0]["folder_id"] == f["id"]


def test_schema_v8_migration_from_v7_db(tmp_path):
    db_file = tmp_path / "v7.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '7');
        CREATE TABLE jobs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
        CREATE TABLE assets (id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL);
        """
    )
    db._migrate_v8(conn, source=db_file)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"projects", "project_folders"} <= tables
    assert {"project_id", "folder_id"} <= set(db._table_columns(conn, "assets"))
    assert {"project_id", "folder_id"} <= set(db._table_columns(conn, "jobs"))
    assert (tmp_path / "v7.db.v7.bak").exists()
    conn.close()
