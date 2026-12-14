from __future__ import annotations

import base64
import io

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, db
from app.core import auth as auth_core
from app.core import library, net, storage
from app.errors import Conflict
from app.main import app
from app.providers.base import GenRequest, ProviderContext
from app.providers.openai_video import OpenAIVideoAdapter


def _png_bytes(color=(60, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), color).save(buf, "PNG")
    return buf.getvalue()


def test_failed_login_returns_401_not_500_and_cors_on_401():
    with TestClient(app) as client:
        with db.connect() as conn:
            prev_enabled = auth_core.is_auth_enabled(conn)
            auth_core.set_auth_enabled(conn, True)
        try:
            bad_login = client.post(
                "/api/auth/login",
                json={"username": "no-such-user", "password": "wrong-password"},
            )
            assert bad_login.status_code == 401, bad_login.text
            assert bad_login.json().get("code") == "invalid_credentials"

            # Verify CORS middleware wraps auth_middleware on 401 responses
            unauth = client.get(
                "/api/models",
                headers={"Origin": "http://localhost:5173"},
            )
            assert unauth.status_code == 401, unauth.text
            assert unauth.headers.get("access-control-allow-origin") == "http://localhost:5173"
        finally:
            with db.connect() as conn:
                auth_core.set_auth_enabled(conn, prev_enabled)


def test_library_and_storage_cannot_read_secret_key_or_db():
    config.ensure_dirs()
    assert storage.resolve_media("secret.key") is None
    assert storage.resolve_media("oneframe.db") is None
    assert not library.is_allowed(config.SECRET_KEY_PATH)
    assert not library.is_allowed(config.DB_PATH)
    with pytest.raises(PermissionError):
        library.import_folder(str(config.SECRET_KEY_PATH), kind="custom")
    with pytest.raises(PermissionError):
        library.import_folder(str(config.DB_PATH), kind="custom")


def test_library_upload_is_immediately_servable_full_and_thumb():
    with TestClient(app) as client:
        resp = client.post(
            "/api/library/upload?kind=custom",
            files=[("files", ("ref-sample.png", _png_bytes(), "image/png"))],
        )
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert len(items) == 1
        item_id = items[0]["id"]
        try:
            full = client.get(f"/api/library/{item_id}/file")
            assert full.status_code == 200, full.text
            assert full.content[:4] == b"\x89PNG"

            thumb = client.get(f"/api/library/{item_id}/file?size=thumb")
            assert thumb.status_code == 200, thumb.text
            assert len(thumb.content) > 0
        finally:
            client.delete(f"/api/library/{item_id}")


def test_ssrf_blocks_cgnat_metadata_and_loopback_on_public_urls():
    for bad in (
        "http://127.0.0.1/a.png",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
        "http://100.64.0.1/internal.png",
        "http://[::ffff:127.0.0.1]/a.png",
        "file:///etc/passwd",
    ):
        with pytest.raises(Conflict):
            net.validate_url(bad, allow_private=False, error_cls=Conflict)

    # Even with allow_private=True (local ComfyUI), cloud metadata remains blocked
    for metadata_url in (
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/latest/meta-data/",
    ):
        with pytest.raises(Conflict):
            net.validate_url(metadata_url, allow_private=True, error_cls=Conflict)


def test_ssrf_allows_dns_resolved_proxy_fake_ip_but_blocks_literal_and_local_hosts(monkeypatch):
    # Literal 198.18.x.x URLs remain blocked on public-only checks
    with pytest.raises(Conflict):
        net.validate_url("https://198.18.2.5/result.png", allow_private=False, error_cls=Conflict)

    def _fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "cdn.example.com":
            return [(2, 1, 0, "", ("198.18.2.5", port))]
        if host == "mapped.example.com":
            return [(23, 1, 0, "", ("::ffff:198.18.0.42", port, 0, 0))]
        if host == "mixed.example.com":
            return [
                (2, 1, 0, "", ("198.18.2.5", port)),
                (2, 1, 0, "", ("127.0.0.1", port)),
            ]
        return [(2, 1, 0, "", ("198.18.2.5", port))]

    monkeypatch.setattr(net.socket, "getaddrinfo", _fake_getaddrinfo)

    # Non-local hostnames resolved via TUN Fake-IP DNS (198.18.0.0/15) are allowed
    assert (
        net.validate_url("https://cdn.example.com/result.png", allow_private=False, error_cls=Conflict)
        == "https://cdn.example.com/result.png"
    )
    assert (
        net.validate_url("https://mapped.example.com/result.png", allow_private=False, error_cls=Conflict)
        == "https://mapped.example.com/result.png"
    )

    # Local hostnames remain blocked even if DNS were to return a Fake-IP
    for local_url in (
        "http://localhost/a.png",
        "http://sub.localhost/a.png",
        "http://nas.local/a.png",
    ):
        with pytest.raises(Conflict):
            net.validate_url(local_url, allow_private=False, error_cls=Conflict)

    # Mixed DNS responses containing a real private/loopback IP remain blocked
    with pytest.raises(Conflict):
        net.validate_url("https://mixed.example.com/a.png", allow_private=False, error_cls=Conflict)


@pytest.mark.asyncio
async def test_data_uri_decoding_and_no_cross_origin_key_leak():
    raw = _png_bytes((20, 200, 90))
    data_uri = f"data:image/png;base64,{base64.b64encode(raw).decode('ascii')}"

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(200, content=b"FAKE_MP4_BYTES", headers={"content-type": "video/mp4"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # 1. data: URI decodes without touching httpx transport
        decoded_bytes, mime, _ = await net.stream_download(
            client, data_uri, max_bytes=1024 * 1024
        )
        assert decoded_bytes == raw
        assert mime == "image/png"
        assert len(seen_headers) == 0

        # 2. Cross-origin CDN download must NOT receive Authorization or custom headers
        ctx = ProviderContext(
            client=client,
            base_url="https://api.vendor.example/v1",
            api_key="sk-super-secret",
            headers={"X-Custom-Auth": "secret-val"},
            request=GenRequest(model="sora-2", prompt="test"),
            modality="video",
        )
        adapter = OpenAIVideoAdapter()
        out = await adapter._fetch_media(ctx, "https://presigned-cdn.other.example/video.mp4?sig=1")
        assert out.data == b"FAKE_MP4_BYTES"
        assert len(seen_headers) == 1
        lower_keys = {k.lower() for k in seen_headers[0].keys()}
        assert "authorization" not in lower_keys
        assert "x-custom-auth" not in lower_keys

        # 3. Same-origin download DOES receive Authorization
        out2 = await adapter._fetch_media(ctx, "https://api.vendor.example/v1/videos/123/content")
        assert out2.data == b"FAKE_MP4_BYTES"
        assert seen_headers[1].get("authorization") == "Bearer sk-super-secret"
