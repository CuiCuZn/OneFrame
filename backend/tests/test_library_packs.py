from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, db
from app.core import auth as auth_core
from app.core import library, library_packs, net
from app.main import app


@pytest.fixture(autouse=True)
def _clean_pack_state():
    config.ensure_dirs()
    db.init_db()
    with db.connect() as conn:
        prev_roots = db.setting(conn, "library_roots", "")
    yield
    library_packs.manager.shutdown()
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM library_items WHERE source LIKE 'pose-gallery:%' OR source LIKE 'open-pose-costume:%'"
        )
        db.set_setting(conn, "library_roots", prev_roots)


def _png_bytes(color=(60, 110, 170)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 64), color).save(buf, "PNG")
    return buf.getvalue()


def _write_img(path: Path, color=(60, 110, 170)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png_bytes(color))


def _create_pose_gallery_fixture(repo_dir: Path) -> None:
    (repo_dir / "data").mkdir(parents=True, exist_ok=True)
    _write_img(repo_dir / "img/poses/p001.png", (30, 60, 90))
    _write_img(repo_dir / "thumbs/poses/p001.webp", (30, 60, 90))
    _write_img(repo_dir / "img/depth/p001.webp", (15, 15, 15))
    (repo_dir / "data/pose-zh.json").write_text(
        json.dumps(
            [
                {
                    "id": "p001",
                    "体系": "全身标准",
                    "分类": "站姿",
                    "角度": "正面",
                    "姿势名称": "测试标准站姿",
                    "姿势编号": "T-001",
                    "关键词": "站姿 测试",
                    "原图": "img/poses/p001.png",
                    "缩略图": "thumbs/poses/p001.webp",
                    "宽": 48,
                    "高": 64,
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _create_opc_fixture(repo_dir: Path) -> None:
    custom = repo_dir / "data" / "custom"
    custom.mkdir(parents=True, exist_ok=True)
    _write_img(repo_dir / "public/custom/costume/originals/c_pack_1.png", (120, 70, 50))
    (custom / "costume.json").write_text(
        json.dumps(
            [
                {
                    "id": "opc_pack_c1",
                    "kind": "costume",
                    "code": "PK-001",
                    "title": {"zh": "测试男士夹克", "en": "Test jacket"},
                    "category": {"zh": "日常穿搭", "en": "Casual"},
                    "series": {"zh": "测试扩展", "en": "Test"},
                    "extended": False,
                    "keywords": {"zh": "男性 夹克", "en": "male jacket"},
                    "tags": [{"zh": "男性"}],
                    "variants": [
                        {
                            "id": "opc_pack_c1_v1",
                            "label": {"zh": "正面"},
                            "original": "custom/costume/originals/c_pack_1.png",
                        }
                    ],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _wait_task_done(client: TestClient, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        resp = client.get("/api/library/packs")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        last = data["task"]
        if last and last["status"] != "running":
            return data
        time.sleep(0.05)
    raise AssertionError(f"pack sync did not finish in time: {last}")


def test_packs_catalog_includes_attribution_and_reuses_local_checkout(tmp_path: Path, monkeypatch):
    packs_dir = tmp_path / "packs"
    packs_dir.mkdir(parents=True)
    monkeypatch.setattr(config, "PACKS_DIR", packs_dir)
    monkeypatch.setattr(library_packs, "_sibling_roots", lambda: [])

    opc_dir = packs_dir / "open-pose-costume"
    _create_opc_fixture(opc_dir)

    with TestClient(app) as client:
        with db.connect() as conn:
            conn.execute("DELETE FROM library_items WHERE source LIKE 'open-pose-costume:%'")

        resp = client.get("/api/library/packs")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        by_id = {p["id"]: p for p in body["packs"]}

        assert set(by_id) == {"ai_pose_gallery", "open_pose_costume"}
        assert by_id["ai_pose_gallery"]["repo_slug"] == "anhao/ai-pose-gallery-zh"
        assert by_id["ai_pose_gallery"]["repo_url"] == "https://github.com/anhao/ai-pose-gallery-zh"
        assert "Anhao" in by_id["ai_pose_gallery"]["author"]
        assert by_id["ai_pose_gallery"]["license_notice"]
        assert by_id["open_pose_costume"]["repo_slug"] == "hongye007/open-pose-costume"
        assert by_id["open_pose_costume"]["repo_url"] == "https://github.com/hongye007/open-pose-costume"
        assert by_id["open_pose_costume"]["status"] == "downloaded"
        assert Path(by_id["open_pose_costume"]["local_path"]).resolve() == opc_dir.resolve()

        # One-click sync reuses the detected local checkout without invoking git
        def _forbid_git(*_args, **_kwargs):
            raise AssertionError("git should not be called when local checkout is already present")

        monkeypatch.setattr(library_packs.subprocess, "Popen", _forbid_git)

        start = client.post("/api/library/packs/sync", json={"pack_ids": ["open_pose_costume"]})
        assert start.status_code == 200, start.text

        final_data = _wait_task_done(client)
        assert final_data["task"]["status"] == "succeeded", final_data["task"]
        pack_status = {p["id"]: p for p in final_data["packs"]}["open_pose_costume"]
        assert pack_status["status"] == "indexed"
        assert pack_status["indexed_count"] == 1

        with db.connect() as conn:
            conn.execute("DELETE FROM library_items WHERE source LIKE 'open-pose-costume:%'")


def test_packs_sync_clones_atomically_with_proxy_mirror_and_sparse(tmp_path: Path, monkeypatch):
    packs_dir = tmp_path / "packs"
    custom_target = tmp_path / "custom_store"
    monkeypatch.setattr(config, "PACKS_DIR", packs_dir)
    monkeypatch.setattr(library_packs, "_sibling_roots", lambda: [])
    monkeypatch.setattr(library_packs.shutil, "which", lambda name: "/usr/bin/git" if name == "git" else None)
    monkeypatch.setattr(net, "validate_url", lambda url, **_kw: url)

    recorded_cmds: list[list[str]] = []

    class _FakeProc:
        def __init__(self, cmd: list[str]):
            recorded_cmds.append(cmd)
            self._rc = 0
            # Simulate git clone / sparse-checkout populating the staging directory
            if "clone" in cmd:
                dest = Path(cmd[-1])
                dest.mkdir(parents=True, exist_ok=True)
                (dest / ".git").mkdir(exist_ok=True)
                if "ai-pose-gallery-zh" in cmd[-2]:
                    _create_pose_gallery_fixture(dest)
                self.stderr = io.BytesIO(
                    b"Cloning into 'staging'...\nReceiving objects:  50% (1/2), 12.0 MiB | 4.5 MiB/s\rReceiving objects: 100% (2/2)\n"
                )
            elif "sparse-checkout" in cmd:
                c_idx = cmd.index("-C")
                dest = Path(cmd[c_idx + 1])
                _create_opc_fixture(dest)
                self.stderr = io.BytesIO(b"Updating files: 100% (2/2), done.\n")
            else:
                self.stderr = io.BytesIO(b"Already up to date.\n")

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            return self._rc

        def terminate(self):
            self._rc = -15

        def kill(self):
            self._rc = -9

    monkeypatch.setattr(library_packs.subprocess, "Popen", lambda cmd, **kwargs: _FakeProc(cmd))

    with TestClient(app) as client:
        with db.connect() as conn:
            conn.execute("DELETE FROM library_items WHERE source LIKE 'pose-gallery:%' OR source LIKE 'open-pose-costume:%'")

        resp = client.post(
            "/api/library/packs/sync",
            json={
                "pack_ids": ["ai_pose_gallery", "open_pose_costume"],
                "proxy_url": "http://127.0.0.1:7890",
                "mirror_prefix": "https://gh-proxy.com",
                "target_dir": str(custom_target),
            },
        )
        assert resp.status_code == 200, resp.text

        final_data = _wait_task_done(client)
        assert final_data["task"]["status"] == "succeeded", final_data["task"]
        assert len(recorded_cmds) == 3

        # Verify proxy flag & mirror URL prefix + sparse checkout args
        assert "-c" in recorded_cmds[0]
        assert "http.proxy=http://127.0.0.1:7890" in recorded_cmds[0]
        assert "https://gh-proxy.com/https://github.com/anhao/ai-pose-gallery-zh.git" in recorded_cmds[0]
        assert "--sparse" in recorded_cmds[1]
        assert "--filter=blob:none" in recorded_cmds[1]
        assert "https://gh-proxy.com/https://github.com/hongye007/open-pose-costume.git" in recorded_cmds[1]
        assert recorded_cmds[2][-2:] == ["data/custom", "public/custom"]

        # Verify atomic move and zero leftover .staging dirs
        assert (custom_target / "ai-pose-gallery-zh" / "data" / "pose-zh.json").is_file()
        assert (custom_target / "open-pose-costume" / "data" / "custom" / "costume.json").is_file()
        assert not list(custom_target.glob(".staging-*"))

        by_id = {p["id"]: p for p in final_data["packs"]}
        assert by_id["ai_pose_gallery"]["indexed_count"] == 1
        assert by_id["open_pose_costume"]["indexed_count"] == 1

        # Verify security boundary remains intact
        assert not library.is_allowed(config.SECRET_KEY_PATH)
        assert not library.is_allowed(config.DB_PATH)

        with db.connect() as conn:
            conn.execute("DELETE FROM library_items WHERE source LIKE 'pose-gallery:%' OR source LIKE 'open-pose-costume:%'")


def test_packs_validation_and_rbac(monkeypatch):
    with TestClient(app) as client:
        # Unknown pack
        r = client.post("/api/library/packs/sync", json={"pack_ids": ["nonexistent"]})
        assert r.status_code == 409

        # Invalid proxy (option injection / bad scheme)
        for bad_proxy in ("--upload-pack=evil", "ftp://1.2.3.4:21", "http://127.0.0.1:7890 --evil"):
            r = client.post(
                "/api/library/packs/sync",
                json={"pack_ids": ["ai_pose_gallery"], "proxy_url": bad_proxy},
            )
            assert r.status_code == 409, bad_proxy

        # Invalid mirror (metadata SSRF / file scheme / option injection)
        for bad_mirror in ("http://169.254.169.254/", "file:///etc/passwd", "--evil"):
            r = client.post(
                "/api/library/packs/sync",
                json={"pack_ids": ["ai_pose_gallery"], "mirror_prefix": bad_mirror},
            )
            assert r.status_code == 409, bad_mirror

        # Disallow targeting DATA_DIR root directly
        r = client.post(
            "/api/library/packs/sync",
            json={"pack_ids": ["ai_pose_gallery"], "target_dir": str(config.DATA_DIR)},
        )
        assert r.status_code == 409

        # RBAC check: non-admin cannot trigger sync or cancel when auth is enabled
        with db.connect() as conn:
            prev_enabled = auth_core.is_auth_enabled(conn)
            auth_core.set_auth_enabled(conn, True)
            uid = db.new_id()
            now = db.now()
            conn.execute(
                "INSERT INTO users(id, username, display_name, password_hash, role, enabled, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'editor', 1, ?, ?)",
                (uid, "pack-editor-test", "Editor", auth_core.hash_password("pass1234"), now, now),
            )
            token, _ = auth_core.create_session(conn, uid)
        try:
            headers = {"Authorization": f"Bearer {token}"}
            assert client.get("/api/library/packs", headers=headers).status_code == 200
            assert client.post("/api/library/packs/sync", headers=headers, json={"pack_ids": ["ai_pose_gallery"]}).status_code == 403
            assert client.post("/api/library/packs/cancel", headers=headers).status_code == 403
        finally:
            with db.connect() as conn:
                auth_core.set_auth_enabled(conn, prev_enabled)
                conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (uid,))
                conn.execute("DELETE FROM users WHERE id = ?", (uid,))


def test_packs_cancel_terminates_process_and_cleans_staging(tmp_path: Path, monkeypatch):
    packs_dir = tmp_path / "packs"
    packs_dir.mkdir(parents=True)
    monkeypatch.setattr(config, "PACKS_DIR", packs_dir)
    monkeypatch.setattr(library_packs, "_sibling_roots", lambda: [])
    monkeypatch.setattr(library_packs.shutil, "which", lambda name: "/usr/bin/git" if name == "git" else None)

    started = {"staging": None, "terminated": False}

    class _SlowStderr:
        def __init__(self, proc):
            self._proc = proc
            self._sent = False

        def read(self, _n: int = 256) -> bytes:
            if not self._sent:
                self._sent = True
                return b"Receiving objects:  10% (10/100)\r"
            while not self._proc._stopped:
                time.sleep(0.02)
            return b""

    class _SlowProc:
        def __init__(self, cmd: list[str]):
            self._stopped = False
            self._rc = None
            dest = Path(cmd[-1])
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "partial.tmp").write_text("partial", encoding="utf-8")
            started["staging"] = dest
            self.stderr = _SlowStderr(self)

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            self._stopped = True
            if self._rc is None:
                self._rc = -15
            return self._rc

        def terminate(self):
            started["terminated"] = True
            self._stopped = True
            self._rc = -15

        def kill(self):
            self.terminate()

    monkeypatch.setattr(library_packs.subprocess, "Popen", lambda cmd, **kwargs: _SlowProc(cmd))

    with TestClient(app) as client:
        resp = client.post("/api/library/packs/sync", json={"pack_ids": ["ai_pose_gallery"]})
        assert resp.status_code == 200, resp.text

        deadline = time.monotonic() + 3.0
        while started["staging"] is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert started["staging"] is not None

        cancel_resp = client.post("/api/library/packs/cancel")
        assert cancel_resp.status_code == 200, cancel_resp.text
        assert cancel_resp.json()["canceled"] is True

        final_data = _wait_task_done(client)
        assert final_data["task"]["status"] == "canceled"
        assert started["terminated"] is True
        assert not started["staging"].exists()

