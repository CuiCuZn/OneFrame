# D4 升级方案：原生 ComfyUI 接入、AI 智能编剧、TTS 配音与全自动成片工作台

> 状态：已完成实施（Phase 1–4 全部落地，全量测试与前端构建通过）
> 日期：2026-12-12
> 路线定位：D4 本地算力与全自动成片闭环（基于 OneFrame 现有 D3 底座，补齐原生 ComfyUI 调度、LLM 智能拆剧本、本地 TTS 配音、导演台批量生产与成片质感增强）
> 不变原则：本地优先、SQLite 单进程、单模型单渠道不兜底、受现有访问保护中间件统一约束

---

## 1. 背景、本机环境与已就绪资产

### 1.1 目标业务链路

将一段小说文本或创意想法输入 OneFrame 工作台，半自动/全自动走完完整影视成片流程（在关键节点保留人工审稿与单镜抽卡微调）：

```text
[输入小说 / 创意文本]
      ↓  ① LLM 智能编剧（结构化 JSON 输出）
[角色外貌设定表 + 分场分镜脚本（首帧图词 / 运镜词 / 旁白台词 / 说话人）]
      ↓  ② 人工快速微调剧本（卡点 1）
   ├─► 调本地 ComfyUI 原生 API（Z-Image-Turbo）──► 批量生成全部「首帧图」（人工挑片/重抽，卡点 2）
   └─► 调本地 TTS（CosyVoice / OpenAI 兼容）────► 批量生成角色配音 .wav + 反推每镜真实时长
      ↓  ③ 渠道级串行调度（防 8G 显存/16G 内存 OOM）
[调本地 ComfyUI 原生 API（Wan 2.2 TI2V-5B 首帧转视频 / 可选关键镜头切云端 MiniMax H3 API）]
      ↓  ④ 时间线自动同步与 FFmpeg 后期成片
[V1 画面轨 + A1 配音/BGM 轨 + S1 字幕轨] ──► 转场 / 硬字幕烧录 / 混音导出最终 MP4
```

### 1.2 本机硬件约束（开发调度逻辑时必须严格遵守）

* **GPU**：NVIDIA GeForce **RTX 3070（8GB VRAM）**，CUDA 13.1
* **CPU**：Intel Core i7-12700K
* **系统内存**：**16GB RAM**（实际可用 ~15.7GB，**本地大模型切换最易卡脖子**）
* **磁盘**：`E:` 盘剩余 ~327GB（模型与媒体主力盘）
* **核心工程约束**：
  1. 本地 ComfyUI 渠道**必须强制全局串行（图像 + 视频共享同一把并发数为 1 的锁）**，严禁同时并发提交生图和生视频任务导致显存/内存争抢崩溃。
  2. 批处理必须采用**分阶段执行**策略：先跑完所有首帧图 -> 可选调用 ComfyUI `/free` 释放显存 -> 跑 TTS 配音 -> 再逐镜串行跑视频生成。

### 1.3 本机已就绪的 ComfyUI 环境与模型资产

* **ComfyUI 服务**：Comfy Desktop v0.42.1，监听 `http://127.0.0.1:8188`
* **已安装插件**：`ComfyUI-GGUF`、`ComfyUI-VideoHelperSuite`
* **模型共享根目录**：`E:\Comfy-Desktop\ComfyUI-Shared\models`
  * `diffusion_models\z_image_turbo_int8_convrot.safetensors`（5.78 GB，原生中文快速生图，8~9 步）
  * `text_encoders\qwen_3_4b_fp8_mixed.safetensors`（5.25 GB，Z-Image 文本编码器）
  * `vae\ae.safetensors`（0.31 GB，Z-Image VAE）
  * `unet\Wan2.2-TI2V-5B-Q6_K.gguf`（3.92 GB，文生 + 首帧图生视频主模型）
  * `text_encoders\umt5_xxl_fp8_e4m3fn_scaled.safetensors`（6.27 GB，Wan 2.2 文本编码器，原生中文）
  * `vae\wan2.2_vae.safetensors`（1.31 GB，Wan 2.2 VAE）
  * `checkpoints\Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors`（6.62 GB，英文写实 SDXL）
  * `checkpoints\Illustrious-XL-v2.0.safetensors`（6.46 GB，英文二次元 SDXL）
* **参考工作流目录**：`E:\Comfy-Desktop\ComfyUI-Installs\ComfyUI\ComfyUI\user\default\workflows\`
  * `01_基础写实生图_JuggernautXL.json`
  * `02_基础二次元生图_IllustriousXL.json`
  * `03_Wan2.2_5B_文生与图生视频.json`
  * `04_Wan2.2_5B_进阶优化版.json`（含 `EasyCache` + `CFGZeroStar` + `VAEDecodeTiled` + 可选 `FreSca` / `Upscale`）

---

## 2. OneFrame 现有底座评估（已具备 ~75%–80% 能力）

OneFrame 与目标工作台技术栈完全一致（`FastAPI + SQLite + asyncio + React 19 + Vite + 本机 FFmpeg`），核心骨架已经完备：

| 已有模块 | 当前能力 | 关键源码位置 |
| :--- | :--- | :--- |
| **导演台（剧本与分镜）** | 小说/Fountain 导入、场次/镜头表、景别/机位/运镜字段、单镜生关键帧、**以主图作为首帧生视频（`use_hero_as_first_frame`）**、多候选挑片 | `backend/app/core/storyboard.py`<br>`backend/app/api/storyboard.py`<br>`frontend/src/pages/Director.tsx` |
| **剪辑台（多轨时间线）** | 分镜一键转 V1 画面 / A1 音频 / S1 字幕三轨、实时播放预览、快照回溯、本机 `ffmpeg` 拼接与 `amix` 多音轨混音导出 MP4 | `backend/app/core/timeline.py`<br>`backend/app/api/timelines.py`<br>`frontend/src/pages/Timeline.tsx` |
| **异步任务与队列** | `queued -> submitting -> running -> polling -> downloading -> succeeded` 状态机、断点恢复、任务中心 | `backend/app/core/worker.py`<br>`frontend/src/components/TaskCenter.tsx` |
| **人物一致性与资产管理** | 参考图角色化、五视图角色设定图、参考库分类树、血缘追溯、不可变版本锁定 | `backend/app/core/lineage.py`<br>`frontend/src/components/CharacterToolsModal.tsx` |
| **扩展能力** | 自由节点画布、项目离线打包 ZIP、标准 MCP JSON-RPC 2.0 网关（`/api/mcp`） | `backend/app/api/canvases.py`<br>`backend/app/api/mcp.py` |

---

## 3. 精准定位的 5 个核心缺口与改造方案

### M1（P0）：原生 ComfyUI 协议适配器 + 渠道级并发锁

#### 现状问题
1. `backend/app/providers/presets.py`（L40–L52、L519–L549）的 `comfyui_local` 预设走的是 `GenericAdapter` 请求 `/v1/images/generations`，**只适配套了 OpenAI 壳的第三方网关，无法直接驱动原版 ComfyUI（`127.0.0.1:8188`）**。
2. `backend/app/config.py`（L46–L47）与 `backend/app/core/worker.py`（L156–L157）默认 `IMAGE_WORKERS=3`、`VIDEO_WORKERS=2` 且图像与视频锁独立，向本地 8G 显存 ComfyUI 并发推任务会引发频繁换模卡死或 OOM。

#### 改造设计
1. **新增协议适配器 `backend/app/providers/comfyui.py`（`ComfyUIAdapter`）**，并在 `backend/app/providers/__init__.py` 注册 `protocol = "comfyui"`：
   * `modalities = {"image", "video"}`、`supports_reference = True`、`supports_video = True`
   * **`submit(ctx)`**：
     1. 若 `ctx.request.refs` 非空（如首帧图/参考图），先调用 `POST {base_url}/upload/image`（multipart form-data）上传到 ComfyUI `input/` 目录，拿到返回的 `name`。
     2. 读取模型 `overrides["comfyui"]` 中的**工作流 API Format JSON 模板**（`workflow`）与**字段映射表**（`bindings` 或占位符替换），注入以下变量：
        * `prompt` / `negative`
        * `width` / `height`（根据 `aspect_ratio` + `resolution` 计算，按 `32` 的倍数对齐以兼容 Wan 2.2 / Z-Image）
        * `seed`（若未传则自动生成随机 64 位正整数）
        * `frames`（由 `duration` × `fps` 计算并向下/向上对齐至 `4k + 1`，默认 8G 安全档上限可配置，如 `49/73/81`）
        * `first_frame`（上传后的图片文件名；当视频模型处于纯文生视频无参考图时，支持自动移除/跳过 `LoadImage` 节点与 `start_image` 连线）
     3. 调用 `POST {base_url}/prompt` 提交，返回 `SubmitResult(upstream_id=prompt_id, poll_after=2.0)`。
   * **`poll(ctx, handle)`**：
     1. 请求 `GET {base_url}/history/{prompt_id}`；若尚未出现在 history 中，可选查询 `GET {base_url}/queue` 返回排队/执行中状态（`progress` 估算）。
     2. 完成后遍历 `outputs` 中指定 `output_node_id`（或自动扫描所有带 `images` / `gifs` / `videos` 的输出节点），按 `GET {base_url}/view?filename=...&subfolder=...&type=...` 下载二进制字节并封装为 `Output(data=..., kind=..., mime=...)`。
     3. 若 `status.status_str == "error"`，提取节点报错消息返回 `PollResult(failed=True, error=...)`。
   * **`cancel(ctx, handle)`**：调用 `POST {base_url}/queue`（delete）或 `POST {base_url}/interrupt` 终止本机任务，避免取消后显卡仍在空算。
   * **显存释放钩子（可选）**：当 `overrides.comfyui.free_memory_after` 为 `true` 或切换不同模型时，调用 `POST {base_url}/free`（`{"unload_models": true, "free_memory": true}`）。
2. **更新 `presets.py` 中的 `comfyui_local` 预设**（`protocol = "comfyui"`、`base_url = "http://127.0.0.1:8188"`、`needs_key = False`），预置 3 套开箱即用模型配置（内置标准 API Format JSON）：
   * **本地 Z-Image-Turbo（INT8 中文生图）**：`z_image_turbo_int8_convrot.safetensors` + `qwen_3_4b_fp8_mixed.safetensors` + `ae.safetensors`，默认 9 步、CFG=1、支持中文。
   * **本地 Wan 2.2 TI2V-5B（GGUF 文生/图生视频）**：`UnetLoaderGGUF`（`Wan2.2-TI2V-5B-Q6_K.gguf`）+ `ModelSamplingSD3(8)` + `EasyCache(0.2)` + `CFGZeroStar` + `VAEDecodeTiled(512,64,32,8)` + `CreateVideo(24)` + `SaveVideo`，默认 832×480、2~5 秒可调，自动兼容有无首帧参考图。
   * **本地 SDXL（Juggernaut XL / Illustrious XL）**：`CheckpointLoaderSimple` 通用模板，切换 `ckpt_name` 即可。
3. **渠道级并发锁（`worker.py`）**：
   * 在 `JobRunner` 中维护按 `channel_id` 分组的 `asyncio.Semaphore`（优先级：渠道配置 `max_concurrency` -> `comfyui` 协议默认 `1` -> 其他协议沿用全局 `IMAGE_WORKERS`/`VIDEO_WORKERS`）。
   * 确保同一 `comfyui` 渠道下，**图像任务与视频任务严格串行排队执行**，绝不并发争抢 8G 显存。
4. **前端模型编辑页适配（`Models.tsx` / `PresetOnboardingModal.tsx`）**：
   * 支持 `comfyui` 协议选择、测试连接（`GET /system_stats` 读取 GPU 型号与显存回显）、以及导入/编辑 ComfyUI API Format JSON 模板。

---

### M2（P0）：可配置 LLM 文本引擎 + 导演台 AI 智能拆剧本与批量生成编排

#### 现状问题
1. `backend/app/core/storyboard.py`（L132–L222）的 `parse_story_text()` / `auto_shots_from_scene()` 仅为正则按空行硬切，把原文直接截断 400 字当 `prompt`，每镜死写 `4000ms`。
2. `backend/app/core/prompt_rewrite.py`（L22–L23）写死了 Pollinations 单个免费模型（`glm-5.3-flash-free`），无法自定义 DeepSeek / Qwen / Gemini / 本地 Ollama。
3. `frontend/src/pages/Director.tsx`（L228–L241）只能逐镜手动点生成，缺少批量生首帧、批量首帧转视频与尾帧接力。

#### 改造设计
1. **通用可配置 LLM 文本客户端 `backend/app/core/llm.py`**：
   * 在 `settings` 中新增可配置项（加密存 Key）：`llm_base_url`、`llm_api_key`、`llm_model`（兼容任何 OpenAI `/chat/completions` 接口，如 DeepSeek、阿里百炼 Qwen、硅基流动、本地 Ollama `http://127.0.0.1:11434/v1`）。
   * 重构 `prompt_rewrite.py`：优先走用户配置的通用 LLM，未配置时平滑回退到现有 Pollinations / 本地规则。
2. **数据模型扩展（Schema v13 → v14，升级前自动备份 `oneframe.db.v13.bak`）**：
   * 新增 `story_characters` 表（项目级角色档案，保证跨镜头人物一致性与音色复用）：
     ```sql
     CREATE TABLE IF NOT EXISTS story_characters (
       id TEXT PRIMARY KEY,
       project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
       name TEXT NOT NULL,
       appearance TEXT NOT NULL DEFAULT '',
       voice_preset TEXT NOT NULL DEFAULT '',
       voice_ref_asset_id TEXT,
       ref_asset_id TEXT,
       created_at TEXT NOT NULL,
       updated_at TEXT NOT NULL
     );
     ```
   * `storyboard_shots` 补充字段（通过 `ALTER TABLE` 幂等迁移）：
     * `video_prompt TEXT NOT NULL DEFAULT ''`（区分静态首帧画面词 `prompt` 与动态运镜词 `video_prompt`）
     * `speaker TEXT NOT NULL DEFAULT ''`（旁白或角色名，对应 `story_characters.name`）
     * `audio_asset_id TEXT`（绑定该镜头生成的 TTS 配音资产 ID）
3. **AI 智能拆剧本接口 `POST /api/projects/{pid}/storyboard/ai-breakdown`**：
   * 入参：`text`（小说段落/大纲）、`style`（视觉风格）、`target_shot_duration_s`（默认 3~4 秒）、`replace_existing`、`max_scenes`。
   * Prompt 约束 LLM 返回严格 JSON：
     * `characters[]`：自动提取角色名与固定视觉外貌特征词（发色、服装、年龄、辨识特征）。
     * `scenes[]` -> `shots[]`：每个镜头拆出 `title`、`shot_size`、`camera_angle`、`camera_move`、`duration_ms`、`prompt`（已自动拼入角色固定外貌词的**静态首帧图提示词**）、`video_prompt`（聚焦动作、神态变化、镜头运动的**图生视频提示词**）、`speaker`、`dialogue`。
   * 写入数据库并在导演台直接呈现，允许用户像现在一样增删改镜头后再进入生成阶段。
4. **导演台批量生产与尾帧接力（`api/storyboard.py` + `Director.tsx`）**：
   * 新增 **`POST /api/projects/{pid}/storyboard/batch-generate`**：
     * `mode`：`keyframes`（为所有未出主图的镜头批量排队生首帧图）| `videos`（为所有已有首帧图的镜头批量排队做首帧图生视频）
     * `scene_id`（可选，仅跑单场或跑全片）、`model_id`、`aspect_ratio`、`resolution` / `duration`、`skip_existing`（默认 `true`，已出片镜头不重复算）。
     * 按分镜顺序写入 `jobs` 队列，由 M1 的渠道串行锁平稳逐个执行，前端任务中心实时展示进度。
   * 新增 **“抽取上一镜尾帧设为本镜首帧”** 快捷操作（复用现有 `storage.py` 抽帧能力），实现连续长镜头接力。

---

### M3（P1）：本地 TTS 配音闭环（CosyVoice / OpenAI 兼容）

#### 现状问题
* `backend/app/api/subtitles.py` 仅支持 ASR 语音转写；`backend/app/core/timeline.py`（L126–L130）从分镜生成时间线时 **`A1 音轨` 始终为空 `clips: []`**。

#### 改造设计
1. **新增 TTS 引擎 `backend/app/core/tts.py`**：
   * 支持两种主流本地/云端协议（通过设置页配置 `tts_provider` / `tts_base_url` / `tts_api_key` / `tts_model`）：
     1. **`openai_speech`**：标准 `POST {base_url}/audio/speech`（兼容 OpenAI、硅基流动、本地兼容 CosyVoice / F5-TTS / Fish Speech 网关）。
     2. **`cosyvoice`**：对接阿里开源 CosyVoice 2/3 原生零样本克隆接口（传 `tts_text` + 角色参考音频 `prompt_wav` + `prompt_text`）。
2. **镜头单条 & 批量配音接口**：
   * `POST /api/projects/{pid}/shots/{sid}/tts`：读取 `shot.dialogue` + `shot.speaker` 对应角色音色 -> 生成音频保存为 `assets(kind='audio')` -> 用 `ffprobe` 测得真实时长 `duration_ms` -> 绑定 `shot.audio_asset_id`，且当 `sync_duration=true` 时自动把 `shot.duration_ms` 更新为 `max(2000, audio_duration_ms + 300)`（实现**以声定画**）。
   * `POST /api/projects/{pid}/storyboard/batch-tts`：一键为全部带对白镜头批量生成配音。
3. **时间线同步升级（`timeline.py` `build_tracks_from_storyboard`）**：
   * 生成 V1、S1 的同时，若镜头绑定了 `audio_asset_id`，自动将音频片段按完全一致的 `start_ms` 和时长排入 **A1 配音轨**，实现音画字幕三轨自动对齐。

---

### M4（P2）：时间线 FFmpeg 成片质感补丁（`backend/app/core/timeline.py`）

#### 现状问题
1. 导出成片只存外挂字幕轨，无硬字幕烧录选项；
2. 画面拼接为生硬直切（`concat -c copy`），静态图无轻微运镜；
3. 第 239 行对 V1 视频片段硬编码了 `-an`，会剥离有声视频（如 MiniMax H3 / Veo 3 / LTX-2）的原生音轨。

#### 改造设计
在 `POST /api/projects/{pid}/timelines/{tid}/render` 支持可选渲染参数（保持向后兼容，不传时维持原行为）：
1. **`burn_subtitles: bool = False`**：导出临时 `.srt` 文件后通过 FFmpeg `subtitles` 滤镜（做好 Windows 盘符冒号与反斜杠转义，默认 `Microsoft YaHei` 描边样式）直接烧录硬字幕进成片 MP4。
2. **`transition: str = "none"`**（`none` | `fade`）与 **`transition_ms: int = 300`**：开启 `fade` 时使用 FFmpeg `xfade` 滤镜做平滑叠化转场。
3. **`ken_burns: bool = False`**：针对 V1 中的静态图片片段，用 `zoompan` 加缓慢微推镜，避免静止画面发呆。
4. **`keep_video_audio: bool = False`**：开启后检测 V1 视频是否自带音轨，保留并与 A1 配音/BGM 轨一起进入 `amix` 混音；同时支持在 A2 轨放 BGM 并设置低音量/自动避让。

---

## 4. 分阶段实施路线与验收清单

建议在新会话中按以下 4 个里程碑依次落地，每完成一个里程碑跑一遍全量回归测试（`pytest` + `npm run build`）：

| 阶段 | 核心交付 | 主要改动文件 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **Phase 1（M1）** | 原生 `ComfyUIAdapter` + 渠道级串行锁 + 本地 Z-Image-Turbo / Wan 2.2 / SDXL 预设 | `providers/comfyui.py`、`providers/__init__.py`、`providers/presets.py`、`core/worker.py`、`frontend/src/pages/Models.tsx` | 1. 一键添加本地 ComfyUI 渠道并测通 `127.0.0.1:8188`；<br>2. 在 OneFrame 创作台成功用 **Z-Image-Turbo** 中文出图、用 **Wan 2.2 5B** 完成文生与首帧图生视频；<br>3. 连发 3 个任务验证本机严格串行排队不爆显存；<br>4. 补充单元测试并通过全量 `pytest`。 |
| **Phase 2（M2）** | 通用 LLM 配置 + `story_characters` 表（Schema v14）+ AI 智能拆剧本 + 导演台批量生首帧/转视频 | `core/llm.py`、`core/prompt_rewrite.py`、`db.py`、`api/storyboard.py`、`frontend/src/pages/Director.tsx`、`Settings.tsx` | 1. 输入 300 字小说，AI 自动拆出角色档案 + 分镜表（含首帧词/运镜词/对白）；<br>2. 一键批量生首帧 -> 人工挑片重抽 -> 一键批量首帧转视频全部落库。 |
| **Phase 3（M3）** | 本地 TTS（CosyVoice / OpenAI 兼容）+ 镜头批量配音 + 时间线 A1 自动对齐 | `core/tts.py`、`api/storyboard.py`、`core/timeline.py`、`Director.tsx`、`Settings.tsx` | 1. 导演台一键为对白分镜生成配音 `.wav` 并自动回写时长；<br>2. 同步时间线后 V1/A1/S1 三轨自动对齐并可预览播放。 |
| **Phase 4（M4）** | 硬字幕烧录、转场 `xfade`、静图微推镜、保留 V1 原声 | `core/timeline.py`、`api/timelines.py`、`Timeline.tsx` | 1. 导出带清晰中文硬字幕和淡入淡出转场的完整 MP4；<br>2. 含原声的 V1 视频开启保留原声后正常混音导出。 |

---

## 5. 下次新会话快捷启动提示词

在 `E:\AI-Data\OneFrame` 中新开会话后，可直接复制以下指令开始执行：

> 请阅读 `docs/15-D4本地ComfyUI接入与全自动成片升级方案.md`，我们先按 **Phase 1（M1）** 开始实施：给 OneFrame 实现原生 `ComfyUIAdapter`（对接我本机 `http://127.0.0.1:8188` 上已就绪的 Z-Image-Turbo INT8 和 Wan 2.2 TI2V-5B GGUF 工作流）以及渠道级串行并发锁。先核对现有代码细节并给出具体改动计划，再动手实现并跑通测试。
