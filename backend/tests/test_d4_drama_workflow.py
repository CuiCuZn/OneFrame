from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import prompt as prompt_engine
from app.core import storage, storyboard_ai
from app.main import app


def _png_bytes(color=(90, 140, 210), size=(120, 80)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _wait_job(client: TestClient, job_id: str, timeout_steps: int = 80) -> dict:
    job = {}
    for _ in range(timeout_steps):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job.get("status") in ("succeeded", "failed", "canceled"):
            return job
        time.sleep(0.1)
    return job


def test_resolve_at_refs_and_first_frame_protection():
    refs = [
        {"asset_id": "a_hero", "role": "first_frame", "name": "林舟"},
        {"asset_id": "a_char", "role": "character", "name": "林舟"},
        {"asset_id": "a_scene", "role": "scene", "name": "霓虹事务所_夜晚"},
        {"asset_id": "a_char", "role": "character", "name": "林舟"},  # duplicate
    ]
    res = prompt_engine.resolve_at_refs(
        "镜头推进，@图片9[林舟]站在[霓虹事务所_夜晚]窗边。",
        refs,
        first_frame_mode=True,
    )
    # First frame stays slot 1; character asset gets slot 2 (not misbound to slot 1!); scene gets slot 3
    assert len(res["refs"]) == 3
    assert res["refs"][0]["role"] == "first_frame"
    assert "@图2[林舟]" in res["prompt"]
    assert "@图3[霓虹事务所_夜晚]" in res["prompt"]
    assert "---参考图映射---" in res["prompt"]
    assert "起始首帧" in res["prompt"]


def test_shotkey_bijection_and_continuity_context():
    shots = [
        {"id": "aaaa1111bbbb", "prompt": "开场全景"},
        {"id": "cccc2222dddd", "prompt": "推近特写"},
    ]
    ctx = storyboard_ai.build_continuity_context(shots, external_prev_prompt="上一场末镜：雨夜街道")
    assert ctx["schema"] == "video_prompt_continuity_v1"
    assert ctx["links"][0]["linkType"] == "EXTERNAL_PREVIOUS"
    assert ctx["links"][1]["linkType"] == "BATCH_PREVIOUS"
    assert ctx["links"][1]["previousShotKey"] == "SB-aaaa1111"

    keys = [storyboard_ai.make_shot_key(s["id"]) for s in shots]
    # Exact bijection (even reordered) succeeds and returns in expected order
    ok = storyboard_ai.validate_bijection(
        keys,
        [
            {"shotKey": keys[1], "prompt": "第二镜描述", "camera_move": "推镜"},
            {"shotKey": keys[0], "prompt": "第一镜描述", "camera_move": "固定"},
        ],
    )
    assert ok is not None
    assert [item["prompt"] for item in ok] == ["第一镜描述", "第二镜描述"]

    # Missing or duplicate key must be rejected
    assert storyboard_ai.validate_bijection(keys, [{"shotKey": keys[0], "prompt": "only one"}]) is None
    assert (
        storyboard_ai.validate_bijection(
            keys,
            [
                {"shotKey": keys[0], "prompt": "dup1"},
                {"shotKey": keys[0], "prompt": "dup2"},
            ],
        )
        is None
    )


def test_rps_entities_extract_generate_ai_plan_grid_dub_and_timeline_a1():
    with TestClient(app) as client:
        models = client.get("/api/models").json()
        mock_img = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "image")
        mock_tts = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "audio")
        mock_vid = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "video")

        # Verify presets & camera/voice catalog
        catalog = client.get("/api/catalog").json()
        preset_ids = {p["id"] for p in catalog.get("presets", [])}
        assert {"kling_video", "vidu_video", "minimax_video", "openai_tts"} <= preset_ids

        presets_res = client.get("/api/prompts/camera-presets").json()
        assert len(presets_res["camera_presets"]) >= 10
        assert len(presets_res["voices"]) >= 6

        # 1. Create project & import Fountain script
        proj = client.post("/api/projects", json={"name": "D4 漫剧全流程"}).json()
        pid = proj["id"]
        script = (
            "# 第一章 雨夜线索\n\n"
            "INT. 霓虹事务所 - 夜\n"
            "[林舟]：“旧怀表怎么会停在三点？”\n\n"
            "雨滴敲打百叶窗，林舟点燃台灯，低头审视桌上的旧怀表。\n\n"
            "[苏晚]：“因为那个人昨晚来过。”\n\n"
            "林舟抬头看向门口，霓虹光从窗缝斜切过桌面。\n"
        )
        imp = client.post(
            f"/api/projects/{pid}/storyboard/import",
            json={"mode": "fountain", "text": script, "auto_shots": True},
        )
        assert imp.status_code == 200, imp.text
        board = imp.json()["storyboard"]
        scene = board["scenes"][0]
        sid = scene["id"]
        # Ensure we have 4 shots for 2x2 grid test
        while len(scene["shots"]) < 4:
            client.post(
                f"/api/projects/{pid}/scenes/{sid}/shots",
                json={"title": f"补镜 {len(scene['shots']) + 1}", "prompt": "林舟凝视桌面线索"},
            )
            scene = client.get(f"/api/projects/{pid}/storyboard").json()["scenes"][0]

        # 2. Extract RPS entities (rules mode) & verify scene normalization + deduplication
        ext = client.post(f"/api/projects/{pid}/entities/extract", json={"use_llm": False})
        assert ext.status_code == 200, ext.text
        ext_data = ext.json()
        assert ext_data["source"] == "rules"
        assert ext_data["created"] >= 3
        names_by_kind = {(e["kind"], e["name"]) for e in ext_data["items"]}
        assert ("character", "林舟") in names_by_kind
        assert ("scene", "霓虹事务所_夜晚") in names_by_kind

        # Idempotent second extraction creates 0 duplicates
        ext2 = client.post(f"/api/projects/{pid}/entities/extract", json={"use_llm": False}).json()
        assert ext2["created"] == 0

        # Bind voice to character 林舟 and generate primary image
        linzhou = next(e for e in ext_data["items"] if e["kind"] == "character" and e["name"] == "林舟")
        patched_ent = client.patch(
            f"/api/projects/{pid}/entities/{linzhou['id']}",
            json={"voice_id": "echo", "voice_name": "Echo（磁性男声）", "voice_speed": 1.1},
        )
        assert patched_ent.status_code == 200
        assert patched_ent.json()["voice_id"] == "echo"

        ent_gen = client.post(
            f"/api/projects/{pid}/entities/{linzhou['id']}/generate",
            json={"model_id": mock_img["id"], "mode": "primary"},
        )
        assert ent_gen.status_code == 200, ent_gen.text
        ent_job = _wait_job(client, ent_gen.json()["job_id"])
        assert ent_job["status"] == "succeeded", ent_job
        ents_after = client.get(f"/api/projects/{pid}/entities").json()["items"]
        linzhou_after = next(e for e in ents_after if e["id"] == linzhou["id"])
        assert linzhou_after["primary_asset_id"] == ent_job["assets"][0]["id"]

        # 3. Bind entity to shot #1 and run AI continuity planner (rules mode)
        shot1 = scene["shots"][0]
        client.patch(
            f"/api/projects/{pid}/shots/{shot1['id']}",
            json={"entity_ids": [linzhou["id"]], "dialogue": "[林舟]：“旧怀表怎么会停在三点？”"},
        )
        plan_res = client.post(
            f"/api/projects/{pid}/scenes/{sid}/ai-plan",
            json={"mode": "video_prompts", "use_llm": False, "apply": True},
        )
        assert plan_res.status_code == 200, plan_res.text
        plan_data = plan_res.json()
        assert plan_data["updated_count"] == len(scene["shots"])
        assert "@图1[林舟]" in plan_data["items"][0]["prompt"]
        assert "镜头运动：" in plan_data["items"][0]["prompt"]

        # 4. Generate 2x2 storyboard grid -> worker auto-splits & fills all 4 shots!
        shot_ids_4 = [s["id"] for s in scene["shots"][:4]]
        grid_res = client.post(
            f"/api/projects/{pid}/scenes/{sid}/generate-grid",
            json={"model_id": mock_img["id"], "layout": "2x2", "shot_ids": shot_ids_4},
        )
        assert grid_res.status_code == 200, grid_res.text
        grid_job = _wait_job(client, grid_res.json()["job_id"])
        assert grid_job["status"] == "succeeded", grid_job

        board_after_grid = client.get(f"/api/projects/{pid}/storyboard").json()
        for s in board_after_grid["scenes"][0]["shots"][:4]:
            assert s["hero_asset_id"] is not None, f"shot {s['id']} was not auto-filled from grid"

        # 5. Strict last_frame pre-submit capability check:
        # mock_vid only has features=['first_frame'], NOT 'last_frame' -> must fail with 422 (Unsupported)!
        lf_asset = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("tail.png", _png_bytes((200, 80, 90)), "image/png"))],
        ).json()["items"][0]
        client.patch(f"/api/projects/{pid}/shots/{shot1['id']}", json={"last_frame_asset_id": lf_asset["id"]})
        bad_lf = client.post(
            f"/api/projects/{pid}/shots/{shot1['id']}/generate",
            json={"model_id": mock_vid["id"], "use_hero_as_first_frame": True, "use_last_frame": True},
        )
        assert bad_lf.status_code == 422
        assert "尾帧" in bad_lf.json()["detail"]

        # 6. Dub shot #1 via mock TTS -> auto-matches 林舟's voice 'echo' & binds audio_asset_id
        dub_res = client.post(
            f"/api/projects/{pid}/shots/{shot1['id']}/dub",
            json={"model_id": mock_tts["id"]},
        )
        assert dub_res.status_code == 200, dub_res.text
        dub_data = dub_res.json()
        assert dub_data["speaker"] == "林舟"
        assert dub_data["voice"] == "echo"
        assert dub_data["speed"] == pytest.approx(1.1)
        dub_job = _wait_job(client, dub_data["job_id"])
        assert dub_job["status"] == "succeeded", dub_job
        dub_asset_id = dub_job["assets"][0]["id"]
        assert dub_job["assets"][0]["kind"] == "audio"

        board_after_dub = client.get(f"/api/projects/{pid}/storyboard").json()
        shot1_after = next(s for s in board_after_dub["scenes"][0]["shots"] if s["id"] == shot1["id"])
        assert shot1_after["audio_asset_id"] == dub_asset_id

        # 7. Create timeline from storyboard -> A1 audio track automatically populated!
        tl = client.post(
            f"/api/projects/{pid}/timelines",
            json={"name": "含配音初剪", "from_storyboard": True},
        )
        assert tl.status_code == 200, tl.text
        tl_data = tl.json()
        a1 = next(t for t in tl_data["tracks"] if t["kind"] == "audio")
        assert len(a1["clips"]) == 1
        assert a1["clips"][0]["asset_id"] == dub_asset_id

        # 8. MCP exposes entity listing & extraction
        mcp_list = client.post(
            "/api/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "oneframe_list_entities", "arguments": {"project_id": pid}},
            },
        )
        assert mcp_list.status_code == 200
        assert "林舟" in mcp_list.json()["result"]["content"][0]["text"]


def test_canvas_camera_preset_and_last_frame_relay():
    with TestClient(app) as client:
        models = client.get("/api/models").json()
        mock_img = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "image")
        mock_vid = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "video")

        proj = client.post("/api/projects", json={"name": "画布尾帧接力"}).json()
        pid = proj["id"]
        cv = client.post(f"/api/projects/{pid}/canvases", json={"name": "接力画布"}).json()
        cid = cv["id"]

        # Test camera preset injection on image generate node
        nodes = [
            {
                "id": "g_img",
                "type": "generate",
                "title": "运镜图",
                "x": 100,
                "y": 100,
                "data": {"model_id": mock_img["id"], "prompt": "霓虹街头", "camera_preset": "dolly_zoom"},
            }
        ]
        client.put(f"/api/projects/{pid}/canvases/{cid}", json={"nodes": nodes, "edges": []})
        run_img = client.post(f"/api/projects/{pid}/canvases/{cid}/nodes/g_img/run", json={})
        assert run_img.status_code == 200, run_img.text
        assert "希区柯克变焦" in run_img.json()["prompt"]

        # Test video tail-frame extraction when ffmpeg is installed
        if not storage.media_tool("ffmpeg"):
            pytest.skip("ffmpeg not installed in test environment")

        nodes_vid = [
            {
                "id": "g_vid",
                "type": "generate",
                "title": "第一段视频",
                "x": 100,
                "y": 100,
                "data": {"model_id": mock_vid["id"], "prompt": "镜头推近雨夜侦探", "camera_preset": "dolly_in"},
            }
        ]
        client.put(f"/api/projects/{pid}/canvases/{cid}", json={"nodes": nodes_vid, "edges": []})
        run_vid = client.post(f"/api/projects/{pid}/canvases/{cid}/nodes/g_vid/run", json={})
        assert run_vid.status_code == 200, run_vid.text
        vid_job = _wait_job(client, run_vid.json()["job_id"], timeout_steps=120)
        assert vid_job["status"] == "succeeded", vid_job

        relay = client.post(f"/api/projects/{pid}/canvases/{cid}/nodes/g_vid/extract-last-frame")
        assert relay.status_code == 200, relay.text
        relay_data = relay.json()
        assert relay_data["asset"]["kind"] == "image"
        assert relay_data["node"]["type"] == "asset"
        assert relay_data["node"]["data"]["ref_role"] == "first_frame"
        assert len(relay_data["canvas"]["nodes"]) == 2
        assert len(relay_data["canvas"]["edges"]) == 1


def test_consistency_fixes_ai_plan_sync_sheet_and_border_trim(tmp_path, monkeypatch):
    import json
    import httpx
    from app.core import worker

    async def noop_tick(self):
        return None

    # 1. Border trimming strips thin dark divider lines but preserves uniformly dark frames
    grid_path = tmp_path / "grid.png"
    grid_img = Image.new("RGB", (200, 100), (200, 190, 175))
    # Draw a 4px black divider down the middle and 2px outer border
    for x in range(200):
        for y in (0, 1, 98, 99):
            grid_img.putpixel((x, y), (0, 0, 0))
    for y in range(100):
        for x in (0, 1, 98, 99, 100, 101, 198, 199):
            grid_img.putpixel((x, y), (0, 0, 0))
    grid_img.save(grid_path, "PNG")

    crops_trimmed = storage.split_image(grid_path, 1, 2, [0, 1], trim_borders=True)
    for _, raw in crops_trimmed:
        with Image.open(io.BytesIO(raw)) as im:
            assert im.width < 100 and im.height < 100
            assert im.getpixel((0, 0))[0] > 150

    dark_path = tmp_path / "dark.png"
    Image.new("RGB", (100, 100), (10, 10, 10)).save(dark_path, "PNG")
    dark_crop = storage.split_image(dark_path, 1, 1, [0], trim_borders=True)[0][1]
    with Image.open(io.BytesIO(dark_crop)) as im:
        assert im.size == (100, 100)

    # 2. Verify ai-plan writes video_prompt without overwriting static prompt,
    #    story_characters syncs to project_entities, ai-breakdown auto-binds entity_ids,
    #    and shot generation supports sheet mode + appearance anchor injection.
    monkeypatch.setattr(worker.JobRunner, "_tick", noop_tick)

    llm_payload = {
        "characters": [
            {"name": "林知夏", "appearance": "26岁女性，深棕齐肩微卷发，墨绿便利店围裙，右耳银色小耳环"}
        ],
        "scenes": [
            {
                "chapter": "第一幕",
                "heading": "INT. 便利店内部 - 深夜",
                "location": "便利店内部",
                "time_of_day": "深夜",
                "summary": "林知夏在暖灯下整理纸杯",
                "body": "林知夏低头整理咖啡杯。",
                "shots": [
                    {
                        "title": "暖灯整理纸杯",
                        "shot_size": "中景",
                        "camera_angle": "平视",
                        "camera_move": "固定",
                        "duration_ms": 6000,
                        "prompt": "便利店暖黄收银台静态首帧",
                        "video_prompt": "林知夏轻手整理纸杯",
                        "speaker": "林知夏",
                        "dialogue": "雨这么大，先喝点热的吧。",
                    }
                ],
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(llm_payload, ensure_ascii=False)}}]},
        )

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "app.core.llm.httpx.AsyncClient",
        lambda *args, **kwargs: real_async_client(*args, transport=httpx.MockTransport(handler), **kwargs),
    )

    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={"values": {"llm_base_url": "http://127.0.0.1:11434/v1", "llm_model": "mock-llm"}},
        )
        models = client.get("/api/models").json()
        mock_img = next(m for m in models if m["protocol"] == "mock" and m["modality"] == "image")

        pid = client.post("/api/projects", json={"name": "一致性修复验证"}).json()["id"]
        bd = client.post(
            f"/api/projects/{pid}/storyboard/ai-breakdown",
            json={"text": "雨夜便利店里林知夏递上热拿铁。", "style": "cinematic"},
        )
        assert bd.status_code == 200, bd.text
        board = bd.json()["storyboard"]
        ents = board["entities"]
        assert any(e["kind"] == "character" and e["name"] == "林知夏" for e in ents)
        zhixia = next(e for e in ents if e["kind"] == "character" and e["name"] == "林知夏")
        scene = board["scenes"][0]
        shot = scene["shots"][0]
        assert zhixia["id"] in shot["entity_ids"]

        # ai-plan video_prompts MUST update video_prompt and preserve static prompt!
        orig_prompt = shot["prompt"]
        plan_res = client.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/ai-plan",
            json={"mode": "video_prompts", "use_llm": False, "apply": True},
        )
        assert plan_res.status_code == 200, plan_res.text
        shot_after = plan_res.json()["storyboard"]["scenes"][0]["shots"][0]
        assert shot_after["prompt"] == orig_prompt
        assert "镜头运动：" in shot_after["video_prompt"]
        assert "@图1[林知夏]" in shot_after["video_prompt"]

        # Legacy character creation/patch mirrors into project_entities
        c_res = client.post(
            f"/api/projects/{pid}/characters",
            json={"name": "周砚", "appearance": "深炭灰长风衣，细边钛金属眼镜", "voice_preset": "onyx"},
        )
        assert c_res.status_code == 200, c_res.text
        ents_now = client.get(f"/api/projects/{pid}/entities").json()["items"]
        zhouyan = next(e for e in ents_now if e["kind"] == "character" and e["name"] == "周砚")
        assert zhouyan["voice_id"] == "onyx"
        assert "钛金属眼镜" in zhouyan["appearance"]

        # Upload distinct primary and sheet images and verify entity_ref_mode='sheet' + appearance anchor
        primary_img = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("primary.png", _png_bytes((220, 80, 80)), "image/png"))],
        ).json()["items"][0]
        sheet_img = client.post(
            f"/api/assets/upload?project_id={pid}",
            files=[("files", ("sheet.png", _png_bytes((80, 220, 80)), "image/png"))],
        ).json()["items"][0]
        client.patch(
            f"/api/projects/{pid}/entities/{zhixia['id']}",
            json={"primary_asset_id": primary_img["id"], "sheet_asset_id": sheet_img["id"]},
        )

        gen = client.post(
            f"/api/projects/{pid}/shots/{shot['id']}/generate",
            json={
                "model_id": mock_img["id"],
                "entity_ref_mode": "sheet",
                "inject_entity_appearance": True,
            },
        )
        assert gen.status_code == 200, gen.text
        job = client.get(f"/api/jobs/{gen.json()['job_id']}").json()
        assert job["request"]["refs"][0]["asset_id"] == sheet_img["id"]
        assert "固定外观锚点：" in job["request"]["prompt"]
        assert "墨绿便利店围裙" in job["request"]["prompt"]
        # Cancel queued job and clean up LLM settings so subsequent tests stay isolated
        with db.connect() as conn:
            conn.execute("UPDATE jobs SET status='canceled', canceled=1 WHERE id = ?", (job["id"],))
        client.put("/api/settings", json={"values": {"llm_base_url": "", "llm_model": "", "llm_api_key": ""}})
