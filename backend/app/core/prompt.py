"""Prompt engineering: style presets and the reference recipe compiler.

The compiler turns "which reference plays which role" into an explicit,
numbered instruction.  This is the single biggest quality lever for multi-image
models: telling the model *what to copy* and *what not to copy* per image.
"""

from __future__ import annotations

import re
from typing import Any

ROLE_LABELS = {
    "character": ("人物外貌", "character identity"),
    "scene": ("场景空间", "scene location"),
    "prop": ("关键道具", "key prop"),
    "costume": ("服装造型", "costume"),
    "pose": ("姿势构图", "pose and framing"),
    "style": ("画面风格", "visual style"),
    "first_frame": ("视频首帧", "first frame"),
    "last_frame": ("视频尾帧", "last frame"),
    "reference": ("参考图", "reference"),
}

CAMERA_MOVE_PRESETS: list[dict[str, str]] = [
    {"id": "static", "name": "固定构图", "category": "基础", "zh": "固定机位稳定构图，主体自然微动", "en": "locked-off static camera, subtle subject motion"},
    {"id": "dolly_in", "name": "缓慢推镜", "category": "推拉", "zh": "镜头平稳缓慢向前推进至主体近景，增强情绪张力", "en": "slow smooth dolly in toward the subject"},
    {"id": "dolly_out", "name": "缓慢拉镜", "category": "推拉", "zh": "镜头平稳向后拉远，逐步揭示完整环境与空间关系", "en": "slow smooth dolly out revealing the full environment"},
    {"id": "pan_lr", "name": "水平横摇", "category": "摇移", "zh": "机位平稳水平横摇扫过场景，顺滑引导视线", "en": "smooth horizontal pan across the scene"},
    {"id": "tracking", "name": "跟拍追踪", "category": "运动", "zh": "手持稳定器平缓跟拍主体移动，保持人物在视觉中心", "en": "smooth gimbal tracking shot following the moving subject"},
    {"id": "orbit", "name": "环绕推轨", "category": "运动", "zh": "镜头围绕主体做 180 度弧形环绕推轨，凸显空间立体感", "en": "cinematic orbital arc camera move around the subject"},
    {"id": "crane_down", "name": "航拍俯冲", "category": "升降", "zh": "高空航拍视角流畅俯冲下降，切入地面主体视角", "en": "aerial drone crane down descending smoothly onto the subject"},
    {"id": "low_tilt_up", "name": "低机位仰摇", "category": "升降", "zh": "低角度仰拍缓慢向上摇镜，塑造人物压迫感与气场", "en": "low-angle slow tilt up emphasizing monumental presence"},
    {"id": "dolly_zoom", "name": "希区柯克变焦", "category": "风格", "zh": "滑动变焦（希区柯克变焦），主体大小不变而背景空间剧烈拉伸", "en": "dolly zoom vertigo effect warping background perspective"},
    {"id": "handheld", "name": "手持纪实", "category": "风格", "zh": "轻微呼吸感手持镜头近距离跟随，增强临场真实感", "en": "intimate handheld documentary camera with subtle breathing motion"},
    {"id": "fpv_through", "name": "一镜到底穿越", "category": "运动", "zh": "流畅一镜到底向前穿梭过前景遮挡物，自然过渡至核心画面", "en": "continuous one-take fly-through passing foreground elements"},
    {"id": "macro_slow", "name": "微距升格", "category": "特写", "zh": "微距特写慢动作升格，捕捉飞溅水滴、飘浮尘埃与细微神情", "en": "macro close-up in cinematic slow motion capturing fine details"},
]
CAMERA_PRESET_BY_ID = {item["id"]: item for item in CAMERA_MOVE_PRESETS}

STYLE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "none",
        "name": "不加风格",
        "zh": "",
        "en": "",
    },
    {
        "id": "cinematic",
        "name": "电影感",
        "zh": "电影剧照质感，柔和体积光与浅景深，低饱和高动态范围，35mm 胶片颗粒，构图留白克制",
        "en": "cinematic still, soft volumetric light, shallow depth of field, low saturation, high dynamic range, subtle 35mm grain, restrained composition",
    },
    {
        "id": "photo",
        "name": "写实摄影",
        "zh": "写实摄影，85mm 人像镜头，自然光，皮肤质感真实，细节清晰，中景构图",
        "en": "realistic photography, 85mm portrait lens, natural light, authentic skin texture, crisp detail, medium shot",
    },
    {
        "id": "editorial",
        "name": "时尚大片",
        "zh": "高级时尚杂志大片，硬光与柔光结合，干净背景，轮廓光勾边，杂志封面构图",
        "en": "high fashion editorial, hard and soft light mix, clean backdrop, rim light, magazine cover composition",
    },
    {
        "id": "anime",
        "name": "日系动画",
        "zh": "日系动画赛璐璐上色，干净线稿，通透高光，柔和渐变天空，细腻发丝，TV 动画质感",
        "en": "Japanese anime cel shading, clean lineart, luminous highlights, soft gradient sky, detailed hair, TV anime quality",
    },
    {
        "id": "illustration",
        "name": "厚涂插画",
        "zh": "韩系半厚涂插画，笔触可见，丰富明暗层次，强对比色彩，精致面部刻画",
        "en": "semi-thick painterly illustration, visible brushwork, rich values, strong color contrast, refined facial rendering",
    },
    {
        "id": "3d",
        "name": "3D 渲染",
        "zh": "高质量 3D 渲染，PBR 材质，柔和全局光照，次表面散射皮肤，Octane 质感",
        "en": "high quality 3D render, PBR materials, soft global illumination, subsurface scattering skin, Octane look",
    },
    {
        "id": "watercolor",
        "name": "水彩手绘",
        "zh": "水彩手绘，纸纹肌理，湿画法晕染，留白自然，淡雅配色",
        "en": "watercolor painting, paper texture, wet-on-wet bleeding, natural white space, delicate palette",
    },
    {
        "id": "cyberpunk",
        "name": "赛博朋克",
        "zh": "赛博朋克夜景，雨夜霓虹，冷暖双色轮廓光，湿润地面反射，体积雾",
        "en": "cyberpunk night, neon rain, teal and magenta rim light, wet reflective ground, volumetric fog",
    },
    {
        "id": "ink",
        "name": "国风水墨",
        "zh": "中国水墨，宣纸质感，墨色浓淡层次，留白意境，工笔与写意结合",
        "en": "Chinese ink wash, rice paper texture, layered ink tones, negative space, fine-brush meets freehand",
    },
    {
        "id": "film",
        "name": "复古胶片",
        "zh": "复古胶片摄影，柯达 Portra 色调，轻微漏光，柔和高光溢出，暖色阴影",
        "en": "vintage film photography, Kodak Portra palette, slight light leak, soft highlight bloom, warm shadows",
    },
    {
        "id": "studio",
        "name": "棚拍白底",
        "zh": "纯白背景棚拍，均匀柔光箱照明，干净投影，电商级清晰度，全身构图",
        "en": "studio shot on pure white, even softbox lighting, clean shadow, e-commerce clarity, full body",
    },
    {
        "id": "concept",
        "name": "角色设定图",
        "zh": "角色设定图，正面全身站立，中性表情，清晰服装结构，干净纯色背景，概念设计稿",
        "en": "character concept sheet, front full-body standing, neutral expression, clear costume structure, clean solid background",
    },
    {
        "id": "noir",
        "name": "黑白硬光",
        "zh": "黑白摄影，强硬侧逆光，高对比，深黑阴影，戏剧化氛围",
        "en": "black and white photography, hard side-back light, high contrast, deep shadows, dramatic mood",
    },
]

STYLE_BY_ID = {item["id"]: item for item in STYLE_PRESETS}

DEFAULT_NEGATIVE = (
    "低质量, 模糊, 噪点, 变形的手, 多余手指, 肢体错位, 五官崩坏, 文字, 水印, 签名, logo"
)

QUALITY_LINES = {
    "zh": "输出单画面、单人物、单视角，不要拼贴、分镜、设定集或局部特写；画面中不要出现文字、标志与水印。",
    "en": "Single frame, single subject, single viewpoint. No collage, storyboard, character sheet or inset close-up. No text, logos or watermarks.",
}


def _label(role: str, language: str) -> str:
    zh, en = ROLE_LABELS.get(role, ROLE_LABELS["reference"])
    return zh if language == "zh" else en


def compile_recipe(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic prompt from reference slots.

    payload: {refs:[{role,title}], style, extra, language, subject, quality}
    """

    language = "en" if payload.get("language") == "en" else "zh"
    # Preserve the exact reference order from the composer so 图1/图2/图3 match
    # both the UI cards and the image array dispatched to upstream providers.
    refs = [ref for ref in payload.get("refs", []) if isinstance(ref, dict) and ref.get("role")]
    style = STYLE_BY_ID.get(payload.get("style", "none"), STYLE_BY_ID["none"])
    extra = str(payload.get("extra") or "").strip()
    subject = str(payload.get("subject") or "").strip()

    if not refs and not extra and not subject:
        return {"prompt": "", "negative": DEFAULT_NEGATIVE, "refs": []}

    def indices_for(role: str) -> list[int]:
        return [index + 1 for index, ref in enumerate(refs) if ref.get("role") == role]

    lines: list[str] = []
    mapping: list[dict[str, Any]] = []
    known_primary = {"character", "costume", "pose", "style"}
    if language == "zh":
        if refs:
            header = "、".join(f"图{i + 1} = {_label(ref['role'], 'zh')}" for i, ref in enumerate(refs))
            lines.append(f"参考图对应关系：{header}。")

        def fmt_zh(idxs: list[int]) -> str:
            return "、".join(f"图{i}" for i in idxs)

        character_idxs = indices_for("character")
        costume_idxs = indices_for("costume")
        pose_idxs = indices_for("pose")
        style_idxs = indices_for("style")

        if character_idxs:
            lines.append(
                f"• 人物：以{fmt_zh(character_idxs)}的人物为准，保持脸型、五官、发型、发色与整体气质一致。"
            )
        if subject:
            lines.append(f"• 人物设定：{subject}。" if not character_idxs else f"• 补充特征：{subject}。")
        if costume_idxs:
            lines.append(
                f"• 服装：让同一个人物穿上{fmt_zh(costume_idxs)}中的整套服装与配饰，保留款式、颜色、材质与穿戴方式；"
                "不要复制其背景、陈列方式或模特外观。"
            )
        if pose_idxs:
            lines.append(
                f"• 姿势：参考{fmt_zh(pose_idxs)}的肢体姿态、重心、镜头角度与构图；只取姿势，不复制其外貌与服饰。"
            )
        if style_idxs:
            lines.append(f"• 风格：参考{fmt_zh(style_idxs)}的画面风格、色彩与光影，不复制其中的人物与场景。")
        leftover = [i + 1 for i, ref in enumerate(refs) if ref.get("role") not in known_primary]
        if leftover:
            lines.append(
                "• 其他参考：" + fmt_zh(leftover) + " 仅作为补充信息，不要整图照搬。"
            )
        if style["zh"]:
            lines.append(f"• 风格：{style['zh']}。")
        if extra:
            lines.append(f"• 画面要求：{extra}")
        if payload.get("quality", True):
            lines.append(QUALITY_LINES["zh"])
    else:
        if refs:
            header = ", ".join(
                f"image {i + 1} = {_label(ref['role'], 'en')}" for i, ref in enumerate(refs)
            )
            lines.append(f"Reference mapping: {header}.")

        def fmt_en(idxs: list[int]) -> str:
            return ", ".join(f"image {i}" for i in idxs)

        character_idxs = indices_for("character")
        costume_idxs = indices_for("costume")
        pose_idxs = indices_for("pose")
        style_idxs = indices_for("style")

        if character_idxs:
            lines.append(
                f"- Character: use the person in {fmt_en(character_idxs)}; keep face shape, features, hairstyle, hair color and overall presence consistent."
            )
        if subject:
            lines.append(f"- Character notes: {subject}.")
        if costume_idxs:
            lines.append(
                f"- Costume: dress the same person in the full outfit and accessories from {fmt_en(costume_idxs)}; keep cut, colors, materials and wearing style; do not copy its backdrop, display layout or model."
            )
        if pose_idxs:
            lines.append(
                f"- Pose: follow the body posture, weight distribution, camera angle and framing of {fmt_en(pose_idxs)}; take only the pose, not its appearance or clothes."
            )
        if style_idxs:
            lines.append(
                f"- Style: borrow the look, palette and lighting of {fmt_en(style_idxs)}; do not copy its subject or scene."
            )
        leftover = [i + 1 for i, ref in enumerate(refs) if ref.get("role") not in known_primary]
        if leftover:
            lines.append(
                "- Extra references: " + fmt_en(leftover) + " are supporting context only; do not copy them wholesale."
            )
        if style["en"]:
            lines.append(f"- Style: {style['en']}.")
        if extra:
            lines.append(f"- Scene: {extra}")
        if payload.get("quality", True):
            lines.append(QUALITY_LINES["en"])

    for index, ref in enumerate(refs):
        mapping.append({"index": index + 1, "role": ref["role"], "title": ref.get("title", "")})

    return {
        "prompt": "\n".join(line for line in lines if line.strip()),
        "negative": str(payload.get("negative") or DEFAULT_NEGATIVE),
        "refs": mapping,
        "style": style["id"],
    }


def style_catalog() -> list[dict[str, Any]]:
    return STYLE_PRESETS


def camera_preset_catalog() -> list[dict[str, str]]:
    return CAMERA_MOVE_PRESETS


_AT_REF_RE = re.compile(r"(?:@图片?\d*\s*)?\[([^\[\]\n]{1,60})\]")
_EXISTING_MAPPING_RE = re.compile(r"\n*---参考图映射---[\s\S]*$", re.M)


def resolve_at_refs(
    prompt_text: str,
    refs: list[dict[str, Any]],
    *,
    first_frame_mode: bool = False,
) -> dict[str, Any]:
    """Deterministically normalize ``@图N[完整名称]`` placeholders against ordered refs.

    - Deduplicates references by (asset_id or library_id or name, role).
    - Keeps ``first_frame`` at slot 1 when ``first_frame_mode=True`` and ``last_frame`` at the tail.
    - Rewrites every matching ``@图X[名称]`` / ``@图片X[名称]`` / ``[名称]`` into consecutive
      ``@图N[名称]`` matching the final dispatched ref array.
    - Appends a deterministic ``---参考图映射---`` block so the LLM never invents URLs or numbers.
    """

    base_prompt = _EXISTING_MAPPING_RE.sub("", (prompt_text or "").strip()).strip()
    if not refs:
        return {"prompt": base_prompt, "refs": [], "mapping": []}

    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    first_frames: list[dict[str, Any]] = []
    last_frames: list[dict[str, Any]] = []
    middle: list[dict[str, Any]] = []

    for ref in refs:
        if not isinstance(ref, dict):
            continue
        role = str(ref.get("role") or "reference")
        ident = str(ref.get("asset_id") or ref.get("library_id") or ref.get("name") or "").strip()
        if not ident:
            continue
        key = (ident, "frame" if role in ("first_frame", "last_frame") else "ref")
        if key in seen_keys:
            continue
        seen_keys.add(key)
        item = {**ref, "role": role, "name": str(ref.get("name") or _label(role, "zh")).strip()}
        if role == "first_frame":
            first_frames.append(item)
        elif role == "last_frame":
            last_frames.append(item)
        else:
            middle.append(item)

    if first_frame_mode:
        deduped = [*first_frames, *middle, *last_frames]
    else:
        deduped = [*first_frames, *middle, *last_frames]

    # Map normalized name -> 1-based slot index (skipping first_frame for character name collision
    # when first_frame_mode=True so character assets don't misbind onto the first-frame slot).
    name_to_idx: dict[str, int] = {}
    for idx, item in enumerate(deduped, start=1):
        if first_frame_mode and item["role"] == "first_frame":
            continue
        nm = item["name"]
        if nm and nm not in name_to_idx:
            name_to_idx[nm] = idx

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        if name in name_to_idx:
            return f"@图{name_to_idx[name]}[{name}]"
        return match.group(0)

    rewritten = _AT_REF_RE.sub(_replace, base_prompt)

    mapping_lines: list[str] = []
    mapping: list[dict[str, Any]] = []
    for idx, item in enumerate(deduped, start=1):
        role = item["role"]
        role_zh = _label(role, "zh")
        name = item["name"]
        if first_frame_mode and role == "first_frame":
            desc = f"图{idx} = {role_zh}（起始首帧，已承载构图与角色初始外观，请自然承接运动）"
        elif role == "last_frame":
            desc = f"图{idx} = {role_zh}（目标尾帧，镜头运动平滑过渡至该构图）"
        else:
            desc = f"图{idx} = {role_zh}：{name}"
        mapping_lines.append(desc)
        mapping.append({"index": idx, "role": role, "name": name, "asset_id": item.get("asset_id")})

    final_prompt = f"{rewritten}\n\n---参考图映射---\n" + "\n".join(mapping_lines) if rewritten else "\n".join(mapping_lines)
    return {"prompt": final_prompt.strip(), "refs": deduped, "mapping": mapping}
