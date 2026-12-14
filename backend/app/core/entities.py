"""Project RPS (Role / Prop / Scene) entity extraction, normalization and prompt builders."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from . import prompt as prompt_engine
from . import prompt_rewrite, storyboard as sb

TIME_OF_DAY_MAP: list[tuple[tuple[str, ...], str]] = [
    (("子夜", "午夜", "半夜", "midnight"), "子夜"),
    (("深夜", "late night"), "深夜"),
    (("夜", "晚", "night", "evening"), "夜晚"),
    (("黄昏", "傍晚", "日落", "夕阳", "dusk", "sunset"), "黄昏"),
    (("凌晨", "黎明", "破晓", "dawn"), "凌晨"),
    (("早晨", "清晨", "早", "morning"), "早晨"),
    (("中午", "正午", "午间", "noon"), "中午"),
    (("下午", "午后", "afternoon"), "下午"),
    (("上午", "日", "白天", "day"), "上午"),
]

_BRACKET_SPEAKER_RE = re.compile(r"^\s*[\[【]([^\]】]{1,24})[\]】]\s*[:：]?\s*[“\"「]?(.*?)[”\"」]?\s*$")
_COLON_SPEAKER_RE = re.compile(r"^\s*([\u4e00-\u9fffA-Za-z0-9_·]{1,16})\s*[:：]\s*[“\"「]?(.*?)[”\"」]?\s*$")
_PROP_HINT_RE = re.compile(
    r"([\u4e00-\u9fff]{1,6}(?:照片|信封|钥匙|台灯|雨伞|手枪|长剑|佩剑|怀表|手机|戒指|项链|书信|日记|卷轴|面具|吊坠|匕首|地图|相机|行李箱|咖啡杯|酒杯|茶杯|公文包|令牌|玉佩))"
)
_NON_CHAR_WORDS = {
    "内景", "外景", "内外景", "镜头", "画面", "场景", "旁白", "画外音", "字幕", "音效",
    "音乐", "特写", "近景", "中景", "全景", "远景", "推镜", "拉镜", "横摇", "跟拍",
    "注", "备注", "提示", "风格", "台词", "对白", "动作", "时间", "地点",
}

EXTRACT_SYSTEM_PROMPT = """你是专业的 AI 漫剧与影视制片资产建立师。请从给定的剧本或故事文本中提取去重的三类核心视觉资产：
1. characters（角色）：仅记录身份、关系、外貌与服饰特征，不写事件经过或台词。
2. scenes（稳定空间场景）：场景 name 必须归一化为「地点_时段」，时段只能从【凌晨、早晨、上午、中午、下午、黄昏、夜晚、深夜、子夜】中选择，无法确定时用「上午」。不输出场次编号或角色动作。
3. props（关键道具）：剧情中反复出现或具有重要叙事作用的具体物品，写明材质、颜色与造型特征。

严格只输出合法 JSON 对象，不要输出任何 Markdown 代码围栏、解释或额外字段：
{"characters":[{"name":"","summary":"","appearance":""}],"scenes":[{"name":"地点_时段","location":"","time_of_day":"","summary":"","appearance":""}],"props":[{"name":"","summary":"","appearance":""}]}"""


def normalize_time_of_day(raw: str) -> str:
    text = (raw or "").strip().lower()
    if not text:
        return "上午"
    for keywords, canonical in TIME_OF_DAY_MAP:
        for kw in keywords:
            if kw in text:
                return canonical
    return "上午"


def normalize_scene_name(location: str, time_of_day: str = "") -> str:
    loc = re.sub(r"^(?:INT\.?|EXT\.?|I/E|内景|外景|内外景)\s*[·.\-：:\s]*", "", (location or "").strip(), flags=re.I)
    loc = re.sub(r"\s+", " ", loc).strip(" _-·：:")
    if not loc or loc in ("无", "未知", "unknown"):
        loc = "主场景"
    if "_" in loc:
        head, tail = loc.rsplit("_", 1)
        if tail in {"凌晨", "早晨", "上午", "中午", "下午", "黄昏", "夜晚", "深夜", "子夜"}:
            return f"{head.strip()}_{tail}"
    tod = normalize_time_of_day(time_of_day)
    return f"{loc}_{tod}"


def parse_dialogue_speaker(dialogue: str) -> tuple[str, str]:
    """Parse ``[角色名]：“台词”`` or ``角色名：台词`` into ``(speaker_name, spoken_text)``.

    Stage directions like ``(沉默)`` are stripped so only speakable lines remain.
    """

    raw = (dialogue or "").strip()
    if not raw:
        return "", ""
    # Take primary segment if multi-speaker pipe format is used
    first = raw.split("|", 1)[0].strip()
    m = _BRACKET_SPEAKER_RE.match(first)
    if m:
        speaker = m.group(1).strip()
        spoken = m.group(2).strip().strip("“”\"「」")
        return speaker, spoken
    m = _COLON_SPEAKER_RE.match(first)
    if m:
        candidate = m.group(1).strip()
        spoken = m.group(2).strip().strip("“”\"「」")
        if candidate not in _NON_CHAR_WORDS and len(candidate) <= 12:
            return candidate, spoken
    cleaned = re.sub(r"^[（(][^）)]{1,24}[）)]\s*", "", first).strip().strip("“”\"「」")
    return "", cleaned


def extract_entities_rules(
    scenes: list[dict[str, Any]],
    raw_text: str = "",
) -> dict[str, list[dict[str, Any]]]:
    """Deterministic local fallback extractor for RPS entities."""

    scene_map: dict[str, dict[str, Any]] = {}
    char_map: dict[str, dict[str, Any]] = {}
    prop_map: dict[str, dict[str, Any]] = {}

    source_scenes = list(scenes)
    if raw_text.strip():
        parsed = sb.parse_fountain(raw_text) or sb.parse_story_text(raw_text)
        source_scenes.extend(parsed)

    corpus_chunks: list[str] = []
    if raw_text.strip():
        corpus_chunks.append(raw_text)

    for sc in source_scenes:
        heading = str(sc.get("heading") or "").strip()
        loc = str(sc.get("location") or heading).strip()
        tod = str(sc.get("time_of_day") or "").strip()
        body = str(sc.get("body") or "").strip()
        if body:
            corpus_chunks.append(body)
        if loc:
            norm_name = normalize_scene_name(loc, tod)
            if norm_name not in scene_map:
                scene_map[norm_name] = {
                    "kind": "scene",
                    "name": norm_name,
                    "summary": (sc.get("summary") or body.splitlines()[0] if body else heading)[:160],
                    "appearance": f"{loc}，{normalize_time_of_day(tod)}光线与环境氛围，完整空间结构与细节陈设",
                    "meta": {"location": loc, "time_of_day": normalize_time_of_day(tod)},
                }

    corpus = "\n".join(corpus_chunks)
    for line in corpus.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        speaker, _spoken = parse_dialogue_speaker(stripped)
        if speaker and speaker not in _NON_CHAR_WORDS and speaker not in char_map:
            char_map[speaker] = {
                "kind": "character",
                "name": speaker,
                "summary": "剧本出场角色",
                "appearance": f"{speaker}，清晰人物面部特征、发型与标志性服装造型",
                "meta": {},
            }
        # Also detect Fountain standalone uppercase English character cues
        if re.match(r"^[A-Z][A-Z0-9 _-]{1,18}$", stripped) and not stripped.startswith(("INT", "EXT", "CUT", "FADE")):
            cname = stripped.title()
            if cname not in char_map:
                char_map[cname] = {
                    "kind": "character",
                    "name": cname,
                    "summary": "剧本出场角色",
                    "appearance": f"{cname}, distinct facial features, hairstyle and signature wardrobe",
                    "meta": {},
                }
        for match in _PROP_HINT_RE.finditer(stripped):
            pname = match.group(1).strip()
            # Clean leading verbs/particles
            pname = re.sub(r"^(?:拿着|举着|点燃|审视|握着|打开|放下|撑着|戴着|掏出|桌上|手中|一只|一把|一张|一枚|一个|那把|那张|这把|这张|的)", "", pname).strip()
            if 2 <= len(pname) <= 10 and pname not in prop_map:
                prop_map[pname] = {
                    "kind": "prop",
                    "name": pname,
                    "summary": "剧本关键道具",
                    "appearance": f"{pname}，清晰造型结构、材质质感与局部使用痕迹",
                    "meta": {},
                }

    return {
        "characters": list(char_map.values())[:24],
        "scenes": list(scene_map.values())[:24],
        "props": list(prop_map.values())[:24],
    }


def _parse_llm_entities(raw: str) -> dict[str, list[dict[str, Any]]] | None:
    cleaned = prompt_rewrite.clean_completion(raw)
    if not cleaned:
        return None
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(cleaned[start : end + 1])
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None

    out: dict[str, list[dict[str, Any]]] = {"characters": [], "scenes": [], "props": []}
    seen: set[tuple[str, str]] = set()
    for group, kind in (("characters", "character"), ("scenes", "scene"), ("props", "prop")):
        items = obj.get(group)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            meta: dict[str, Any] = {}
            if kind == "scene":
                loc = str(item.get("location") or name).strip()
                tod = str(item.get("time_of_day") or "").strip()
                name = normalize_scene_name(loc, tod)
                meta = {"location": loc, "time_of_day": normalize_time_of_day(tod)}
            key = (kind, name)
            if key in seen:
                continue
            seen.add(key)
            out[group].append(
                {
                    "kind": kind,
                    "name": name[:80],
                    "summary": str(item.get("summary") or "").strip()[:1000],
                    "appearance": str(item.get("appearance") or "").strip()[:4000],
                    "meta": meta,
                }
            )
    if not any(out.values()):
        return None
    return out


async def extract_entities(
    conn: sqlite3.Connection,
    scenes: list[dict[str, Any]],
    raw_text: str = "",
    *,
    use_llm: bool = True,
) -> tuple[dict[str, list[dict[str, Any]]], str, str | None]:
    """Extract RPS entities via LLM when available, falling back cleanly to local rules."""

    baseline = extract_entities_rules(scenes, raw_text)
    if not use_llm:
        return baseline, "rules", None

    script_parts: list[str] = []
    if raw_text.strip():
        script_parts.append(raw_text.strip())
    else:
        for sc in scenes:
            heading = str(sc.get("heading") or "").strip()
            body = str(sc.get("body") or "").strip()
            script_parts.append(f"{heading}\n{body}".strip())
    joined = "\n\n".join(p for p in script_parts if p)[:12000]
    if not joined:
        return baseline, "rules", None

    try:
        raw = await prompt_rewrite._chat(conn, EXTRACT_SYSTEM_PROMPT, f"请提取以下剧本中的角色、场景与道具：\n\n{joined}")
        parsed = _parse_llm_entities(raw)
        if not parsed:
            raise ValueError("LLM 返回的实体 JSON 无效")
        return parsed, "llm", None
    except Exception as exc:
        return baseline, "rules", f"AI 提取回退本地规则：{exc}"


def build_entity_prompt(
    entity: dict[str, Any],
    *,
    mode: str = "primary",
    style_id: str = "none",
    extra_prompt: str = "",
) -> str:
    """Build deterministic generation prompt for a character, scene or prop entity."""

    kind = entity.get("kind", "character")
    name = str(entity.get("name") or "").strip()
    summary = str(entity.get("summary") or "").strip()
    appearance = str(entity.get("appearance") or "").strip()
    desc = appearance or summary or name

    if kind == "character":
        if mode == "sheet":
            base = (
                f"角色五视图设定卡（3:2 横版），纯白无缝背景，左侧为正面头肩特写，右侧从左到右排列同一角色「{name}」的正面、正左侧面、正右侧面、背面四个全身站立视图。"
                f"角色特征：{desc}。全部视图保持同一人物脸型、五官、发型、体型与完整服装细节一致，柔和均匀棚拍光，无文字无水印无网格线。"
            )
        else:
            base = (
                f"角色白底全身主视图，纯白干净棚拍背景，正面自然站立全身构图，角色「{name}」。"
                f"外貌与服装设定：{desc}。中性清晰神态，服装材质与配饰结构完整可见，均匀柔光，单人物单画面，无文字无水印。"
            )
    elif kind == "scene":
        if mode == "sheet":
            base = (
                f"场景四视图设计稿（2×2 等大四宫格，清晰细分隔线），无人空镜，展示场景「{name}」的四个核心机位视角（主入口全景、内部纵深视角、反打视角、高角度空间布局）。"
                f"场景特征：{desc}。保持统一建筑材质、时段光线、色温与陈设一致，画面中不要出现人物，无文字水印。"
            )
        else:
            base = (
                f"影视无人空镜主场景概念图，场景「{name}」。"
                f"空间与光影设定：{desc}。完整呈现空间布局、建筑结构、材质细节、天气与时段光线氛围，画面中不要出现人物与文字水印。"
            )
    else:
        base = (
            f"独立道具设定图，纯白无缝棚拍背景，居中完整展示关键道具「{name}」。"
            f"造型与材质特征：{desc}。清晰呈现比例结构、材质反光、纹理与使用痕迹，柔和均匀棚拍光，不要出现人物、手部或杂乱背景，无文字水印。"
        )

    parts = [base]
    style = prompt_engine.STYLE_BY_ID.get(style_id or "none")
    if style and style.get("zh"):
        parts.append(f"画风要求：{style['zh']}。")
    if extra_prompt.strip():
        parts.append(f"补充要求：{extra_prompt.strip()}")
    return "\n".join(parts)
