from __future__ import annotations

import io
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.main import app


def _png_bytes(color=(110, 140, 200), size=(64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_immutable_version_lock_protects_and_allows_derived():
    with TestClient(app) as client:
        asset = client.post(
            "/api/assets/upload",
            files=[("files", ("final.png", _png_bytes(), "image/png"))],
        ).json()["items"][0]
        assert asset["locked"] is False

        # Lock sets locked=True and auto-adopts
        locked = client.post(f"/api/assets/{asset['id']}/lock", json={"locked": True})
        assert locked.status_code == 200, locked.text
        data = locked.json()
        assert data["locked"] is True
        assert data["adopted"] is True
        assert data["locked_at"]

        # Filter by locked=true & check stats
        assert [i["id"] for i in client.get("/api/assets?locked=true").json()["items"]] == [asset["id"]]
        assert client.get("/api/assets/stats").json()["locked"] == 1

        # Destructive operations are blocked with 409
        assert client.delete(f"/api/assets/{asset['id']}").status_code == 409
        assert client.patch(f"/api/assets/{asset['id']}", json={"adopted": False}).status_code == 409
        assert client.patch(f"/api/assets/{asset['id']}", json={"tags": "hacked"}).status_code == 409
        assert client.post(f"/api/assets/{asset['id']}/adopt", json={"adopted": False}).status_code == 409

        # Non-destructive derivative (upscale creates v2) is allowed
        up = client.post(f"/api/assets/{asset['id']}/upscale", json={"factor": 2})
        assert up.status_code == 200
        assert up.json()["version"] == 2
        assert up.json()["locked"] is False

        # Unlock restores delete permission
        unlocked = client.post(f"/api/assets/{asset['id']}/lock", json={"locked": False})
        assert unlocked.status_code == 200
        assert unlocked.json()["locked"] is False
        assert client.delete(f"/api/assets/{asset['id']}").status_code == 200


def test_local_auth_setup_rbac_and_toggle():
    with TestClient(app) as client:
        # By default auth is disabled and APIs are open
        status0 = client.get("/api/auth/status").json()
        assert status0["auth_enabled"] is False
        assert status0["has_admin"] is False
        assert client.get("/api/projects").status_code == 200

        # Setup first admin & enable protection
        setup = client.post(
            "/api/auth/setup",
            json={"username": "admin", "display_name": "主管理员", "password": "secret123"},
        )
        assert setup.status_code == 200, setup.text
        admin_token = setup.json()["token"]
        assert setup.json()["auth_enabled"] is True

        # Anonymous client is blocked with 401 on protected endpoints
        with TestClient(app) as anon:
            assert anon.get("/api/auth/status").status_code == 200
            assert anon.get("/api/health").status_code == 200
            r401 = anon.get("/api/projects")
            assert r401.status_code == 401
            assert r401.json()["code"] == "auth_required"

        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        # Admin creates editor and viewer
        editor = client.post(
            "/api/auth/users",
            headers=admin_headers,
            json={"username": "creator", "display_name": "画师", "role": "editor", "password": "pass123"},
        )
        viewer = client.post(
            "/api/auth/users",
            headers=admin_headers,
            json={"username": "guest", "display_name": "访客", "role": "viewer", "password": "pass123"},
        )
        assert editor.status_code == 200 and viewer.status_code == 200

        # Cannot delete last active admin
        users = client.get("/api/auth/users", headers=admin_headers).json()["items"]
        admin_id = next(u["id"] for u in users if u["username"] == "admin")
        assert client.delete(f"/api/auth/users/{admin_id}", headers=admin_headers).status_code == 409
        assert (
            client.patch(f"/api/auth/users/{admin_id}", headers=admin_headers, json={"role": "editor"}).status_code
            == 409
        )

        # Viewer can GET but cannot POST
        with TestClient(app) as viewer_client:
            login_v = viewer_client.post("/api/auth/login", json={"username": "guest", "password": "pass123"})
            assert login_v.status_code == 200
            assert viewer_client.get("/api/projects").status_code == 200
            assert viewer_client.post("/api/projects", json={"name": "越权项目"}).status_code == 403

        # Editor can create projects/assets & lock, but cannot modify channels/settings/users
        with TestClient(app) as editor_client:
            login_e = editor_client.post("/api/auth/login", json={"username": "creator", "password": "pass123"})
            assert login_e.status_code == 200
            proj = editor_client.post("/api/projects", json={"name": "画师项目"})
            assert proj.status_code == 200
            # Blocked on admin-only write endpoints
            assert (
                editor_client.post(
                    "/api/channels",
                    json={"name": "bad", "protocol": "openai_image", "base_url": "https://a.test/v1"},
                ).status_code
                == 403
            )
            assert editor_client.put("/api/settings", json={"values": {"theme": "light"}}).status_code == 403
            assert editor_client.get("/api/auth/users").status_code == 403

        # Admin disables auth -> anonymous works again
        off = client.put("/api/auth/mode", headers=admin_headers, json={"enabled": False})
        assert off.status_code == 200
        assert off.json()["auth_enabled"] is False
        with TestClient(app) as anon2:
            assert anon2.get("/api/projects").status_code == 200


def test_schema_v10_migration_from_v9_db(tmp_path: Path):
    db_file = tmp_path / "v9.db"
    conn = sqlite3.connect(db_file)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        INSERT INTO app_meta(k, v) VALUES ('schema_version', '9');
        CREATE TABLE assets (id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL);
        """
    )
    db._migrate_v10(conn, source=db_file)
    cols = set(db._table_columns(conn, "assets"))
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"locked", "locked_at", "locked_by"} <= cols
    assert {"users", "user_sessions"} <= tables
    assert (tmp_path / "v9.db.v9.bak").exists()
    conn.close()


def test_batch_delete_skips_locked_and_clears_entity_refs():
    import io
    from PIL import Image

    def make_png(color):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color).save(buf, "PNG")
        return buf.getvalue()

    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "批量删除测试"}).json()["id"]
        a1 = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("a1.png", make_png((200, 100, 100)), "image/png"))],
        ).json()["items"][0]
        a2 = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("a2.png", make_png((100, 200, 100)), "image/png"))],
        ).json()["items"][0]
        assert client.post(f"/api/assets/{a1['id']}/lock", json={"locked": True}).status_code == 200
        ent = client.post(
            f"/api/projects/{pid}/entities",
            json={"kind": "character", "name": "测试角色", "sheet_asset_id": a2["id"]},
        ).json()
        assert ent["sheet_asset_id"] == a2["id"]

        res = client.post("/api/assets/batch-delete", json={"asset_ids": [a1["id"], a2["id"]]})
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["deleted"] == 1
        assert data["deleted_ids"] == [a2["id"]]
        assert data["skipped_locked"] == 1
        assert client.get(f"/api/assets/{a1['id']}").status_code == 200
        assert client.get(f"/api/assets/{a2['id']}").status_code == 404
        ent_after = client.get(f"/api/projects/{pid}/entities").json()["items"][0]
        assert ent_after["sheet_asset_id"] is None

        # Only locked asset remaining -> 409 conflict
        bad = client.post("/api/assets/batch-delete", json={"asset_ids": [a1["id"]]})
        assert bad.status_code == 409
