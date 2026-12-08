from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import auth as auth_core
from app.core import storage, timeline as timeline_core
from app.main import app
from app.providers.base import GenRequest, ProviderContext
from app.providers.generic import GenericAdapter
from app.providers.openai_images import OpenAIImagesAdapter


def _png_bytes(color=(90, 130, 180)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, "PNG")
    return buf.getvalue()


def test_lock_blocks_assign_patch_project_move_and_project_delete():
    with TestClient(app) as client:
        proj = client.post("/api/projects", json={"name": "锁保护测试项目"}).json()
        folder = client.post(f"/api/projects/{proj['id']}/folders", json={"name": "主目录"}).json()
        up = client.post(
            f"/api/assets/upload?project_id={proj['id']}&folder_id={folder['id']}",
            files=[("files", ("locked.png", _png_bytes(), "image/png"))],
        ).json()["items"][0]
        asset_id = up["id"]
        try:
            assert client.post(f"/api/assets/{asset_id}/lock", json={"locked": True}).status_code == 200
            # Batch assign must reject locked assets
            assert (
                client.post(
                    "/api/assets/assign",
                    json={"asset_ids": [asset_id], "project_id": None, "folder_id": None},
                ).status_code
                == 409
            )
            # Single PATCH project_id must reject locked assets
            assert (
                client.patch(f"/api/assets/{asset_id}", json={"project_id": None}).status_code
                == 409
            )
            # Deleting folder or project containing locked assets must reject
            assert client.delete(f"/api/projects/{proj['id']}/folders/{folder['id']}").status_code == 409
            assert client.delete(f"/api/projects/{proj['id']}").status_code == 409
        finally:
            client.post(f"/api/assets/{asset_id}/lock", json={"locked": False})
            client.delete(f"/api/assets/{asset_id}")
            client.delete(f"/api/projects/{proj['id']}")


def test_upload_rejects_disallowed_html_and_sniff_mime_distinguishes_avif_and_bom():
    assert storage.sniff_mime(b"\xff\xfehello") == "application/octet-stream"
    assert storage.sniff_mime(b"\x00\x00\x00\x1cftypavif\x00\x00\x00\x00") == "image/avif"
    assert storage.sniff_mime(b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00") == "audio/mp4"

    with TestClient(app) as client:
        bad = client.post(
            "/api/assets/upload",
            files=[("files", ("evil.html", b"<script>alert(1)</script>", "text/html"))],
        )
        assert bad.status_code == 409, bad.text


def test_hashed_sessions_password_reset_revokes_and_editor_cannot_unlock():
    with TestClient(app) as client:
        with db.connect() as conn:
            prev_enabled = auth_core.is_auth_enabled(conn)
            if not auth_core.has_admin(conn):
                conn.execute(
                    """
                    INSERT INTO users (id, username, display_name, role, password_hash, enabled, created_at, updated_at)
                    VALUES (?, 'p1admin', 'P1Admin', 'admin', ?, 1, ?, ?)
                    """,
                    (db.new_id(), auth_core.hash_password("adminpass"), db.now(), db.now()),
                )
            auth_core.set_auth_enabled(conn, True)
            admin_row = db.one(conn, "SELECT * FROM users WHERE role='admin' AND enabled=1 LIMIT 1")
            admin_token, _ = auth_core.create_session(conn, admin_row["id"])
            stored = db.one(conn, "SELECT token FROM user_sessions WHERE user_id = ? ORDER BY created_at DESC LIMIT 1", (admin_row["id"],))
            assert stored["token"].startswith("sha256$")
            assert stored["token"] != admin_token

        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        editor_name = f"p1ed_{db.new_id()[:6]}"
        created_ed = client.post(
            "/api/auth/users",
            headers=admin_headers,
            json={"username": editor_name, "display_name": "Ed", "role": "editor", "password": "oldpassword"},
        )
        assert created_ed.status_code == 200, created_ed.text
        editor_id = created_ed.json()["id"]

        try:
            with TestClient(app) as editor_client:
                ed_login = editor_client.post("/api/auth/login", json={"username": editor_name, "password": "oldpassword"})
                assert ed_login.status_code == 200
                ed_headers = {"Authorization": f"Bearer {ed_login.json()['token']}"}

                # Admin uploads and locks asset; editor cannot unlock it
                asset = client.post(
                    "/api/assets/upload",
                    headers=admin_headers,
                    files=[("files", ("a.png", _png_bytes(), "image/png"))],
                ).json()["items"][0]
                try:
                    assert client.post(f"/api/assets/{asset['id']}/lock", headers=admin_headers, json={"locked": True}).status_code == 200
                    unlock_ed = editor_client.post(f"/api/assets/{asset['id']}/lock", headers=ed_headers, json={"locked": False})
                    assert unlock_ed.status_code == 403, unlock_ed.text
                finally:
                    client.post(f"/api/assets/{asset['id']}/lock", headers=admin_headers, json={"locked": False})
                    client.delete(f"/api/assets/{asset['id']}", headers=admin_headers)

                # Resetting editor's password must revoke existing sessions
                reset = client.patch(
                    f"/api/auth/users/{editor_id}",
                    headers=admin_headers,
                    json={"password": "newpassword123"},
                )
                assert reset.status_code == 200, reset.text
                assert editor_client.get("/api/projects", headers=ed_headers).status_code == 401
        finally:
            client.delete(f"/api/auth/users/{editor_id}", headers=admin_headers)
            with db.connect() as conn:
                auth_core.set_auth_enabled(conn, prev_enabled)


def test_mcp_rejects_malformed_jsonrpc_types_cleanly():
    with TestClient(app) as client:
        r1 = client.post("/api/mcp", json=["not-an-object"])
        assert r1.status_code == 200
        assert r1.json()["error"]["code"] == -32600

        r2 = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": ["bad"]})
        assert r2.status_code == 200
        assert r2.json()["error"]["code"] == -32602


@pytest.mark.asyncio
async def test_openai_images_omit_response_format_and_size_map():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"data": [{"b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = ProviderContext(
            client=client,
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
            headers={},
            request=GenRequest(model="gpt-image-1", prompt="cat", params={"aspect_ratio": "3:2", "resolution": "1K"}),
            overrides={"response_format": "omit", "size_map": {"3:2": "1536x1024"}},
        )
        res = await OpenAIImagesAdapter().submit(ctx)
        assert len(res.outputs) == 1
        body = json.loads(seen[0].read().decode("utf-8"))
        assert "response_format" not in body
        assert body["size"] == "1536x1024"


@pytest.mark.asyncio
async def test_generic_adapter_no_second_order_injection_and_url_encoded_poll_id():
    seen_bodies: list[dict] = []
    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        if req.method == "POST":
            seen_bodies.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"id": "../../admin/secret"})
        return httpx.Response(200, json={"status": "done", "data": [{"b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = ProviderContext(
            client=client,
            base_url="https://api.custom.example/v1",
            api_key="sk-x",
            headers={},
            request=GenRequest(model="m1", prompt="draw {{base_url}} literal"),
            overrides={
                "generic": {
                    "path": "/gen",
                    "body": {"prompt": "prefix {{prompt}}"},
                    "response": {"id": "id"},
                    "poll": {"path": "/tasks/{{id}}", "status": "status", "success": ["done"], "items": "data", "b64": "b64_json"},
                }
            },
        )
        adapter = GenericAdapter()
        sub = await adapter.submit(ctx)
        # {{base_url}} inside user prompt MUST NOT be expanded
        assert seen_bodies[0]["prompt"] == "prefix draw {{base_url}} literal"
        await adapter.poll(ctx, sub)
        # ../../admin/secret MUST be percent-encoded so no path traversal occurs
        assert "%2F..%2Fadmin%2Fsecret" in seen_urls[1]


def test_timeline_normalize_tracks_handles_null_volume():
    tracks = timeline_core.normalize_tracks(
        [{"id": "a1", "kind": "audio", "name": "A1", "clips": [{"id": "c1", "start_ms": 0, "duration_ms": 1000, "volume": None}]}]
    )
    assert tracks[0]["clips"][0]["volume"] == 1.0
