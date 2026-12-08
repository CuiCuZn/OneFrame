from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import prompt as prompt_engine
from app.core import prompt_enhance, prompt_rewrite, storyboard, subtitles, taxonomy, tools
from app.errors import ProviderError, Unsupported
from app.main import app
from app.providers.base import GenRequest, raise_for_status
from app.providers.gemini import GeminiImageAdapter
from app.providers.openai_video import _video_size


def test_raise_for_status_classifies_402_quota_and_400_content_policy():
    r402 = httpx.Response(402, json={"error": {"message": "Insufficient credits"}})
    with pytest.raises(ProviderError) as e402:
        raise_for_status(r402, "生成")
    assert e402.value.kind == "quota"

    r400 = httpx.Response(400, json={"error": {"code": "content_policy_violation", "message": "blocked"}})
    with pytest.raises(ProviderError) as e400:
        raise_for_status(r400, "生成")
    assert e400.value.kind == "content"


def test_video_size_supports_square_and_default_resolution():
    assert _video_size({"aspect_ratio": "1:1", "resolution": "720p"}) == "720x720"
    assert _video_size({"aspect_ratio": "9:16"}) == "720x1280"
    assert _video_size({"aspect_ratio": "16:9"}) == "1280x720"


def test_gemini_imagen_refs_rejected_in_validate():
    adapter = GeminiImageAdapter()
    with pytest.raises(Unsupported):
        adapter.validate(GenRequest(model="imagen-3.0-generate-002", prompt="hi", refs=[object()]))  # type: ignore[list-item]


def test_prompt_compile_handles_unknown_role_and_duplicate_roles():
    res = prompt_engine.compile_recipe(
        {
            "refs": [
                {"role": "character", "title": "A"},
                {"role": "character", "title": "B"},
                {"role": "first_frame", "title": "Frame 1"},
            ],
            "language": "zh",
        }
    )
    assert "图1、图2" in res["prompt"]
    assert "图3" in res["prompt"]


def test_prompt_enhance_is_idempotent_and_think_cleanup():
    first = prompt_enhance.enhance({"prompt": "cyberpunk street", "modality": "image", "has_refs": True})
    second = prompt_enhance.enhance({"prompt": first["prompt"], "modality": "image", "has_refs": True})
    assert second["prompt"] == first["prompt"]

    cleaned = prompt_rewrite.clean_completion("<think>step1</think>\n<think>unclosed chain")
    assert cleaned == ""


def test_tools_expression_default_preset():
    p = tools.character_prompt({"mode": "expression"})
    assert "neutral" in p.lower() or "calm" in p.lower()


def test_subtitles_vtt_note_and_adjacent_cues_and_angle_brackets():
    vtt = (
        "WEBVTT\n\n"
        "NOTE\n00:00:00.000 --> 00:00:01.000\ncommented cue\n\n"
        "00:00:01.000 --> 00:00:02.000\nx < 5 and y > 3\n"
        "00:00:02.500 --> 00:00:03.500\nSecond cue without blank line\n"
    )
    segs = subtitles.parse_subtitle_text(vtt)
    assert len(segs) == 2
    assert segs[0]["text"] == "x < 5 and y > 3"
    assert segs[1]["text"] == "Second cue without blank line"

    formatted = subtitles.format_vtt([{"start_ms": 0, "end_ms": 1000, "text": "a\n\nb --> c"}])
    assert "-->\n" not in formatted.split("WEBVTT", 1)[1]
    assert "--&gt;" in formatted


def test_storyboard_ellipsis_and_valid_camera_move():
    novel = "第一章 初遇\n\n...他沉默了很久。\n\n窗外下起了雨。"
    scenes = storyboard.parse_story_text(novel)
    assert len(scenes) >= 1
    assert all(s["time_of_day"] == "" for s in scenes)

    empty_shots = storyboard.auto_shots_from_scene({"heading": "第 1 场", "body": ""})
    assert empty_shots[0]["camera_move"] in storyboard.CAMERA_MOVES


def test_taxonomy_classify_folder_preserves_spaces_in_filename():
    c = taxonomy.classify_folder("my photo 01.png", "my photo 01")
    assert c.category == "根目录"
    assert c.category_path == "根目录"


def test_estimate_rejects_nan_duration():
    with TestClient(app) as client:
        models = client.get("/api/models").json()
        model_id = models[0]["id"]
        bad = client.get(f"/api/estimate?model_id={model_id}&duration=nan")
        assert bad.status_code == 422


def test_whitespace_only_schemas_rejected_and_stats_include_by_currency():
    with TestClient(app) as client:
        bad_prompt = client.post(
            "/api/prompts",
            json={"title": "   ", "text": "hello", "category": "custom"},
        )
        assert bad_prompt.status_code == 422

        bad_channel = client.post(
            "/api/channels",
            json={"name": "   ", "protocol": "openai_image", "base_url": "https://a.test/v1"},
        )
        assert bad_channel.status_code == 422

        stats = client.get("/api/stats").json()
        assert "by_currency" in stats["spend"]
        assert isinstance(stats["spend"]["by_currency"], dict)
