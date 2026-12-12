"""Fountain screenplay / novel parser, Fountain exporter and shot prompt composer."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from . import llm, prompt as prompt_engine

SHOT_SIZES = ["大特写", "特写", "近景", "中景", "中全景", "全景", "远景"]
CAMERA_ANGLES = ["平视", "俯拍", "仰拍", "过肩", "主观视角", "低角度", "鸟瞰"]
CAMERA_MOVES = ["固定", "推镜", "拉镜", "横摇", "跟拍", "环绕", "升降", "手持"]

_FOUNTAIN_HEADING_RE = re.compile(
    r"^(?:(?:\.(?!\.)\S)|(?:INT\.?/EXT\.?|EXT\.?/INT\.?|INT\.?|EXT\.?|I/E|EST\.?)\s+|(?:内景|外景|内外景|内/外)\s*[·.\-：:\s])",
    re.IGNORECASE,
)
_CHAPTER_RE = re.compile(r"^(?:#{1,3}\s+(.+)|第[一二三四五六七八九十百千万0-9]+[章节幕回][^\n]*)$")
_SCENE_PREFIX_RE = re.compile(r"^第[一二三四五六七八九十百千万0-9]+场[·.\-：:\s]*(.*)$")
_TITLE_META_RE = re.compile(
    r"^(?:Title|Credit|Author|Authors|Source|Draft date|Date|Contact|Notes|Copyright)\s*:",
    re.IGNORECASE,
)
_BONY_NOTE_RE = re.compile(r"^\[\[.*?\]\]$")


def _split_heading(heading: str) -> tuple[str, str]:
    """Extract (location, time_of_day) from a scene heading."""

    clean = heading.lstrip(".").strip()
    clean = re.sub(
        r"^(?:INT\.?/EXT\.?|EXT\.?/INT\.?|INT\.?|EXT\.?|I/E|EST\.?|内景|外景|内外景|内/外)\s*[·.\-：:\s]*",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()
    if " - " in clean:
        loc, tod = clean.rsplit(" - ", 1)
        return loc.strip(), tod.strip()
    if "—" in clean:
        loc, tod = clean.rsplit("—", 1)
        return loc.strip(), tod.strip()
    for sep in (" / ", " · ", "，", ","):
        if sep in clean:
            loc, tod = clean.rsplit(sep, 1)
            if len(tod.strip()) <= 8:
                return loc.strip(), tod.strip()
    return clean, ""


def parse_fountain(raw_text: str) -> list[dict[str, Any]]:
    """Parse standard Fountain (and Chinese screenplay headings) into structured scenes."""

    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    scenes: list[dict[str, Any]] = []
    chapter = ""
    current: dict[str, Any] | None = None
    body_lines: list[str] = []

    # Skip leading Fountain title-page key: value header block (including indented continuation lines)
    idx = 0
    in_title_meta = False
    while idx < len(lines):
        raw_line = lines[idx]
        stripped_line = raw_line.strip()
        if not stripped_line:
            idx += 1
            if in_title_meta:
                break
            continue
        if _TITLE_META_RE.match(stripped_line):
            in_title_meta = True
            idx += 1
            continue
        if in_title_meta and (raw_line.startswith(" ") or raw_line.startswith("\t")):
            idx += 1
            continue
        break

    def flush() -> None:
        nonlocal current, body_lines
        if current is None:
            return
        body = "\n".join(body_lines).strip()
        first_para = next((p.strip() for p in body.split("\n\n") if p.strip()), "")
        current["body"] = body
        current["summary"] = first_para[:160]
        scenes.append(current)
        current = None
        body_lines = []

    for line in lines[idx:]:
        stripped = line.strip()
        chap_match = _CHAPTER_RE.match(stripped)
        if chap_match and not _SCENE_PREFIX_RE.match(stripped):
            chapter = (chap_match.group(1) or stripped).strip()
            continue

        is_heading = bool(_FOUNTAIN_HEADING_RE.match(stripped) or _SCENE_PREFIX_RE.match(stripped))
        if is_heading:
            flush()
            heading = stripped.lstrip(".").strip()
            location, time_of_day = _split_heading(heading)
            current = {
                "chapter": chapter,
                "heading": heading,
                "location": location,
                "time_of_day": time_of_day,
                "summary": "",
                "body": "",
            }
            continue

        if _BONY_NOTE_RE.match(stripped):
            continue
        if current is None:
            if not stripped:
                continue
            current = {
                "chapter": chapter,
                "heading": chapter or "第 1 场",
                "location": "",
                "time_of_day": "",
                "summary": "",
                "body": "",
            }
        body_lines.append(line.rstrip())

    flush()
    return scenes


def parse_story_text(raw_text: str) -> list[dict[str, Any]]:
    """Split novel / outline prose into scenes by chapter markers or blank-line paragraphs."""

    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    # If the text already looks like Fountain headings, delegate directly.
    if any(_FOUNTAIN_HEADING_RE.match(line.strip()) for line in text.split("\n")):
        return parse_fountain(text)

    blocks = [b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()]
    scenes: list[dict[str, Any]] = []
    chapter = ""
    scene_idx = 0

    for block in blocks:
        first_line, _, rest = block.partition("\n")
        first_line = first_line.strip()
        chap_match = _CHAPTER_RE.match(first_line)
        synthetic_heading = False
        if chap_match and not _SCENE_PREFIX_RE.match(first_line):
            chapter = (chap_match.group(1) or first_line).strip()
            if not rest.strip():
                continue
            body = rest.strip()
            scene_idx += 1
            heading = f"{chapter} · 场次 {scene_idx}"
            synthetic_heading = True
        elif _SCENE_PREFIX_RE.match(first_line):
            scene_idx += 1
            heading = first_line
            body = rest.strip() or first_line
        else:
            scene_idx += 1
            heading = f"第 {scene_idx} 场" + (f" · {chapter}" if chapter else "")
            body = block
            synthetic_heading = True
        location, time_of_day = ("", "") if synthetic_heading else _split_heading(heading)
        scenes.append(
            {
                "chapter": chapter,
                "heading": heading,
                "location": location,
                "time_of_day": time_of_day,
                "summary": body.replace("\n", " ")[:160],
                "body": body,
            }
        )
    return scenes


def auto_shots_from_scene(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate initial shot drafts from a scene's body paragraphs (capped at 6 per scene)."""

    body = (scene.get("body") or "").strip()
    if not body:
        return [
            {
                "title": "建立镜头",
                "shot_size": "全景",
                "camera_angle": "平视",
                "camera_move": "推镜",
                "duration_ms": 4000,
                "prompt": scene.get("heading") or "场景建立镜头",
                "dialogue": "",
            }
        ]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", body) if p.strip()][:6]
    shots: list[dict[str, Any]] = []
    for index, para in enumerate(paragraphs, start=1):
        lines = [line.strip() for line in para.split("\n") if line.strip()]
        dialogue = ""
        visual_parts: list[str] = []
        for line in lines:
            if "：" in line or ":" in line:
                dialogue = (dialogue + "\n" + line).strip()
            visual_parts.append(line)
        visual = " ".join(visual_parts)[:400]
        shots.append(
            {
                "title": f"镜头 {index}",
                "shot_size": "全景" if index == 1 else "中景",
                "camera_angle": "平视",
                "camera_move": "固定" if index > 1 else "推镜",
                "duration_ms": 4000,
                "prompt": visual,
                "dialogue": dialogue,
            }
        )
    return shots


def export_fountain(
    project_name: str,
    scenes: list[dict[str, Any]],
    shots_by_scene: dict[str, list[dict[str, Any]]],
) -> str:
    """Export project scenes and shots into standard Fountain (.fountain) format."""

    safe_project = " ".join((project_name or "").splitlines()).strip()
    out: list[str] = [
        f"Title: {safe_project}",
        "Credit: Created with OneFrame Director",
        "",
    ]
    last_chapter = ""
    for scene in scenes:
        chapter = (scene.get("chapter") or "").strip()
        if chapter and chapter != last_chapter:
            out.append(f"# {chapter}")
            out.append("")
            last_chapter = chapter
        heading = (scene.get("heading") or f"第 {scene.get('scene_no', 1)} 场").strip()
        if not _FOUNTAIN_HEADING_RE.match(heading):
            out.append(f".{heading}")
        else:
            out.append(heading)
        out.append("")
        body = (scene.get("body") or "").strip()
        if body:
            out.append(body)
            out.append("")
        shots = shots_by_scene.get(scene["id"], [])
        for shot in shots:
            dur = (int(shot.get("duration_ms") or 4000)) / 1000
            meta = f"镜头 {shot.get('shot_no', 1)} · {shot.get('shot_size', '中景')} · {shot.get('camera_angle', '平视')} · {shot.get('camera_move', '固定')} · {dur:.1f}s"
            note = " ".join((shot.get("prompt") or shot.get("title") or "").splitlines()).replace("]]", "] ]").strip()
            out.append(f"[[{meta} | {note}]]" if note else f"[[{meta}]]")
        if shots:
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def compose_shot_prompt(scene: dict[str, Any], shot: dict[str, Any], extra: str = "") -> str:
    """Compose a production-ready visual prompt from scene atmosphere + camera grammar + shot text."""

    parts: list[str] = []
    camera_bits = [
        bit
        for bit in (
            shot.get("shot_size"),
            shot.get("camera_angle"),
            shot.get("camera_move"),
        )
        if bit and bit != "固定"
    ]
    if camera_bits:
        parts.append("，".join(camera_bits))
    scene_bits = [bit for bit in (scene.get("location"), scene.get("time_of_day")) if bit]
    if scene_bits:
        parts.append("，".join(scene_bits))
    body = (shot.get("prompt") or shot.get("title") or scene.get("summary") or scene.get("heading") or "").strip()
    if body:
        parts.append(body)
    if extra.strip():
        parts.append(extra.strip())
    return "；".join(parts)


def compose_shot_video_prompt(scene: dict[str, Any], shot: dict[str, Any], extra: str = "") -> str:
    """Compose a motion-focused prompt for image-to-video generation, preferring ``shot.video_prompt``."""

    vprompt = str(shot.get("video_prompt") or "").strip()
    if vprompt:
        move = str(shot.get("camera_move") or "").strip()
        parts: list[str] = []
        if move and move != "固定" and move not in vprompt:
            parts.append(f"运镜：{move}")
        parts.append(vprompt)
        if extra.strip():
            parts.append(extra.strip())
        return "；".join(parts)
    return compose_shot_prompt(scene, shot, extra=extra)


AI_BREAKDOWN_SYSTEM = """你是资深影视导演与 AI 分镜编剧。用户会提供一段小说、故事大纲或创意文本，你需要把它拆解为可直接用于 AI 生图与首帧图生视频的结构化分镜脚本。

必须严格输出单个 JSON 对象（不要输出任何额外解释文字或 Markdown 注释），结构如下：
{
  "characters": [
    {
      "name": "角色姓名（如：林舟）",
      "appearance": "固定外貌设定：年龄、性别、发型发色、五官特征、固定服装款式与颜色、显著配饰，确保跨镜头人物一致"
    }
  ],
  "scenes": [
    {
      "chapter": "章节名（可空）",
      "heading": "INT./EXT. 地点 - 时段（如：EXT. 雨夜霓虹街角 - 夜）",
      "location": "具体地点",
      "time_of_day": "时段（日/夜/黄昏/黎明等）",
      "summary": "本场一句话剧情梗概",
      "body": "本场精简剧本正文",
      "shots": [
        {
          "title": "简短镜头标题（4~12字）",
          "shot_size": "必须从 [大特写, 特写, 近景, 中景, 中全景, 全景, 远景] 中选一",
          "camera_angle": "必须从 [平视, 俯拍, 仰拍, 过肩, 主观视角, 低角度, 鸟瞰] 中选一",
          "camera_move": "必须从 [固定, 推镜, 拉镜, 横摇, 跟拍, 环绕, 升降, 手持] 中选一",
          "duration_ms": 3500,
          "prompt": "静态首帧图提示词：包含景别构图、场景光线氛围，并在每次有角色出场时完整嵌入该角色的固定外貌特征词，适合文生图",
          "video_prompt": "动态图生视频提示词：聚焦画面中的主体动作、表情微动、环境动态与镜头运动，适合首帧图生视频",
          "speaker": "说话人角色名或'旁白'（本镜无台词则为空字符串）",
          "dialogue": "本镜台词或旁白内容（无则为空字符串）"
        }
      ]
    }
  ]
}

拆镜原则：
1. 先提炼所有核心人物到 characters，外貌词要具体可执行（避免空泛形容）。
2. 每个镜头专注一个核心动作或视觉瞬间，时长贴近用户指定的目标单镜时长。
3. prompt 写静态定格首帧画面，不要写“然后/接着”等跨时间转折；video_prompt 写从该首帧出发的连续动态与运镜。
4. 若有对白或旁白，拆分到对应镜头并标明 speaker，避免单个镜头塞入过长台词。
5. 所有字段均用中文撰写，严格保证合法 JSON。"""


def _pick_enum(value: Any, allowed: list[str], default: str) -> str:
    text = str(value or "").strip()
    if text in allowed:
        return text
    for item in allowed:
        if item in text:
            return item
    return default


def normalize_ai_breakdown(
    parsed: dict[str, Any],
    *,
    target_shot_duration_s: float = 3.5,
    max_scenes: int = 6,
) -> dict[str, Any]:
    """Sanitize and normalize LLM JSON breakdown into safe DB-ready structures."""

    default_dur_ms = max(1500, min(15_000, int(round(target_shot_duration_s * 1000))))

    raw_chars = parsed.get("characters")
    characters: list[dict[str, str]] = []
    seen_char_names: set[str] = set()
    if isinstance(raw_chars, list):
        for item in raw_chars[:24]:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:80]
            if not name or name in seen_char_names:
                continue
            seen_char_names.add(name)
            appearance = str(item.get("appearance") or item.get("description") or "").strip()[:2000]
            characters.append({"name": name, "appearance": appearance})

    raw_scenes = parsed.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("AI 拆镜结果缺少有效的 scenes 场次列表")

    scenes: list[dict[str, Any]] = []
    for s_idx, s_item in enumerate(raw_scenes[:max_scenes], start=1):
        if not isinstance(s_item, dict):
            continue
        heading = str(s_item.get("heading") or s_item.get("title") or f"第 {s_idx} 场").strip()[:160]
        parsed_loc, parsed_tod = _split_heading(heading)
        location = str(s_item.get("location") or parsed_loc).strip()[:120]
        time_of_day = str(s_item.get("time_of_day") or parsed_tod).strip()[:40]
        chapter = str(s_item.get("chapter") or "").strip()[:80]
        summary = str(s_item.get("summary") or "").strip()[:400]
        body = str(s_item.get("body") or summary).strip()[:8000]

        raw_shots = s_item.get("shots")
        shots: list[dict[str, Any]] = []
        if isinstance(raw_shots, list):
            for sh_idx, sh in enumerate(raw_shots[:12], start=1):
                if not isinstance(sh, dict):
                    continue
                title = str(sh.get("title") or f"镜头 {sh_idx}").strip()[:120]
                shot_size = _pick_enum(sh.get("shot_size"), SHOT_SIZES, "中景")
                camera_angle = _pick_enum(sh.get("camera_angle"), CAMERA_ANGLES, "平视")
                camera_move = _pick_enum(sh.get("camera_move"), CAMERA_MOVES, "固定")

                dur_raw = sh.get("duration_ms")
                if dur_raw is None and sh.get("duration_s") is not None:
                    try:
                        dur_raw = float(sh["duration_s"]) * 1000
                    except (TypeError, ValueError):
                        dur_raw = None
                elif dur_raw is None and sh.get("duration") is not None:
                    try:
                        d_val = float(sh["duration"])
                        dur_raw = d_val * 1000 if d_val <= 60 else d_val
                    except (TypeError, ValueError):
                        dur_raw = None
                try:
                    duration_ms = int(round(float(dur_raw))) if dur_raw is not None else default_dur_ms
                except (TypeError, ValueError):
                    duration_ms = default_dur_ms
                duration_ms = max(1500, min(15_000, duration_ms))

                prompt = str(sh.get("prompt") or sh.get("image_prompt") or title).strip()[:4000]
                video_prompt = str(sh.get("video_prompt") or sh.get("motion_prompt") or "").strip()[:4000]
                if not video_prompt:
                    video_prompt = (
                        f"{camera_move}，{title}，画面自然流动"
                        if camera_move != "固定"
                        else f"镜头平稳，{title}，主体细微自然动态"
                    )
                speaker = str(sh.get("speaker") or "").strip()[:80]
                dialogue = str(sh.get("dialogue") or "").strip()[:2000]
                shots.append(
                    {
                        "title": title,
                        "shot_size": shot_size,
                        "camera_angle": camera_angle,
                        "camera_move": camera_move,
                        "duration_ms": duration_ms,
                        "prompt": prompt,
                        "video_prompt": video_prompt,
                        "speaker": speaker,
                        "dialogue": dialogue,
                    }
                )
        if not shots:
            shots.append(
                {
                    "title": "建立镜头",
                    "shot_size": "全景",
                    "camera_angle": "平视",
                    "camera_move": "推镜",
                    "duration_ms": default_dur_ms,
                    "prompt": summary or heading,
                    "video_prompt": f"镜头缓慢推进，展现{location or heading}的氛围动态",
                    "speaker": "",
                    "dialogue": "",
                }
            )
        scenes.append(
            {
                "chapter": chapter,
                "heading": heading,
                "location": location,
                "time_of_day": time_of_day,
                "summary": summary or (body[:160] if body else heading),
                "body": body,
                "shots": shots,
            }
        )

    if not scenes:
        raise ValueError("AI 拆镜结果未能解析出有效场次")
    return {"characters": characters, "scenes": scenes}


async def ai_breakdown_story(
    conn: sqlite3.Connection,
    *,
    text: str,
    style: str = "none",
    target_shot_duration_s: float = 3.5,
    max_scenes: int = 6,
) -> dict[str, Any]:
    """Call configured LLM to break down novel / idea text into characters + scenes + shots."""

    style_info = prompt_engine.STYLE_BY_ID.get(style, prompt_engine.STYLE_BY_ID["none"])
    style_desc = style_info.get("zh") or (style if style and style != "none" else "电影写实感")
    user_msg = (
        f"视觉风格：{style_desc}\n"
        f"目标单镜时长：约 {target_shot_duration_s:.1f} 秒（{int(round(target_shot_duration_s * 1000))} ms）\n"
        f"最大场次数：{max_scenes}\n\n"
        f"原始故事/创意文本：\n{text.strip()[:24000]}"
    )
    raw, used_model = await llm.chat(
        conn,
        AI_BREAKDOWN_SYSTEM,
        user_msg,
        temperature=0.5,
        max_tokens=4096,
        timeout=120.0,
        json_mode=True,
    )
    parsed = llm.extract_json_object(raw)
    result = normalize_ai_breakdown(
        parsed,
        target_shot_duration_s=target_shot_duration_s,
        max_scenes=max_scenes,
    )
    result["model"] = used_model
    return result
