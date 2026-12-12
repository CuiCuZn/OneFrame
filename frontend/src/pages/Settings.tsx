import { useEffect, useState } from "react";
import {
  Bot,
  Check,
  Clipboard,
  Cpu,
  Database,
  Eye,
  FolderOpen,
  FolderPlus,
  HardDrive,
  KeyRound,
  MonitorSmartphone,
  Moon,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Sun,
  Trash2,
  Volume2,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import { formatBytes, useCopy } from "../lib/hooks";
import type { SystemInfo } from "../lib/types";
import AccessControlCard from "../components/AccessControlCard";
import McpGatewayCard from "../components/McpGatewayCard";
import { Badge, Button, Field, PageHead, Segmented, Spinner, Toggle } from "../components/ui";

const LLM_PRESETS = [
  { label: "DeepSeek", baseUrl: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  { label: "阿里百炼 Qwen", baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
  { label: "硅基流动", baseUrl: "https://api.siliconflow.cn/v1", model: "Qwen/Qwen2.5-72B-Instruct" },
  { label: "本地 Ollama", baseUrl: "http://127.0.0.1:11434/v1", model: "qwen2.5:14b" },
];

const TTS_PRESETS = [
  {
    label: "本地 CosyVoice（原生）",
    provider: "cosyvoice" as const,
    baseUrl: "http://127.0.0.1:50000",
    model: "",
    voice: "中文女",
  },
  {
    label: "本地 OpenAI 兼容 TTS",
    provider: "openai_speech" as const,
    baseUrl: "http://127.0.0.1:8000/v1",
    model: "cosyvoice",
    voice: "中文女",
  },
  {
    label: "硅基流动 CosyVoice",
    provider: "openai_speech" as const,
    baseUrl: "https://api.siliconflow.cn/v1",
    model: "FunAudioLLM/CosyVoice2-0.5B",
    voice: "FunAudioLLM/CosyVoice2-0.5B:alex",
  },
  {
    label: "OpenAI TTS",
    provider: "openai_speech" as const,
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini-tts",
    voice: "alloy",
  },
];

export default function SettingsPage() {
  const { models, settings, saveSetting, saveSettings, toast, theme, resolvedTheme, setTheme } = useStore();
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [newRoot, setNewRoot] = useState("");
  const [llmBaseUrl, setLlmBaseUrl] = useState("");
  const [llmModel, setLlmModel] = useState("");
  const [llmApiKey, setLlmApiKey] = useState("");
  const [llmSaving, setLlmSaving] = useState(false);
  const [llmTesting, setLlmTesting] = useState(false);
  const [ttsProvider, setTtsProvider] = useState<"openai_speech" | "cosyvoice">("openai_speech");
  const [ttsBaseUrl, setTtsBaseUrl] = useState("");
  const [ttsModel, setTtsModel] = useState("");
  const [ttsVoice, setTtsVoice] = useState("");
  const [ttsApiKey, setTtsApiKey] = useState("");
  const [ttsSaving, setTtsSaving] = useState(false);
  const [ttsTesting, setTtsTesting] = useState(false);
  const [ttsPreviewUrl, setTtsPreviewUrl] = useState("");
  const { copied, copy } = useCopy();

  useEffect(() => {
    setLlmBaseUrl(settings.llm_base_url ?? "");
    setLlmModel(settings.llm_model ?? "");
    setLlmApiKey("");
  }, [settings.llm_base_url, settings.llm_model, settings.llm_api_key]);

  useEffect(() => {
    setTtsProvider(settings.tts_provider === "cosyvoice" ? "cosyvoice" : "openai_speech");
    setTtsBaseUrl(settings.tts_base_url ?? "");
    setTtsModel(settings.tts_model ?? "");
    setTtsVoice(settings.tts_voice ?? "");
    setTtsApiKey("");
  }, [settings.tts_provider, settings.tts_base_url, settings.tts_model, settings.tts_voice, settings.tts_api_key]);

  const llmConfigured = Boolean((settings.llm_base_url || "").trim() && (settings.llm_model || "").trim());
  const llmKeySaved = settings.llm_api_key_configured === "1";
  const ttsConfigured = Boolean((settings.tts_base_url || "").trim());
  const ttsKeySaved = settings.tts_api_key_configured === "1";

  const saveTts = async (clearKey = false) => {
    setTtsSaving(true);
    try {
      const payload: Record<string, string> = {
        tts_provider: ttsProvider,
        tts_base_url: ttsBaseUrl.trim(),
        tts_model: ttsModel.trim(),
        tts_voice: ttsVoice.trim(),
      };
      if (clearKey) {
        payload.tts_api_key = "";
      } else if (ttsApiKey.trim()) {
        payload.tts_api_key = ttsApiKey.trim();
      }
      await saveSettings(payload);
      setTtsApiKey("");
      toast(clearKey ? "已清空 TTS API Key" : "AI 配音引擎配置已保存", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存配置失败", "error");
    } finally {
      setTtsSaving(false);
    }
  };

  const testTts = async () => {
    setTtsTesting(true);
    setTtsPreviewUrl("");
    try {
      const res = await api.settings.testTts({
        provider: ttsProvider,
        base_url: ttsBaseUrl.trim(),
        model: ttsModel.trim(),
        voice: ttsVoice.trim(),
        api_key: ttsApiKey.trim() || undefined,
      });
      if (res.audio_data_url) setTtsPreviewUrl(res.audio_data_url);
      toast(res.message, res.ok ? "success" : "error");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "配音测试失败", "error");
    } finally {
      setTtsTesting(false);
    }
  };

  const saveLlm = async (clearKey = false) => {
    setLlmSaving(true);
    try {
      const payload: Record<string, string> = {
        llm_base_url: llmBaseUrl.trim(),
        llm_model: llmModel.trim(),
      };
      if (clearKey) {
        payload.llm_api_key = "";
      } else if (llmApiKey.trim()) {
        payload.llm_api_key = llmApiKey.trim();
      }
      await saveSettings(payload);
      setLlmApiKey("");
      toast(clearKey ? "已清空 LLM API Key" : "AI 文本引擎配置已保存", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存配置失败", "error");
    } finally {
      setLlmSaving(false);
    }
  };

  const testLlm = async () => {
    setLlmTesting(true);
    try {
      const res = await api.settings.testLlm({
        base_url: llmBaseUrl.trim(),
        model: llmModel.trim(),
        api_key: llmApiKey.trim() || undefined,
      });
      toast(res.message, res.ok ? "success" : "error");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "连通性测试失败", "error");
    } finally {
      setLlmTesting(false);
    }
  };

  const extraRoots = (system?.library_roots ?? []).filter((root) => root !== system?.data_dir);

  const saveRoots = async (roots: string[]) => {
    try {
      await saveSetting("library_roots", roots.join(";"));
      setSystem(await api.system());
      toast("参考库目录已更新", "success");
    } catch (error) {
      toast(error instanceof Error ? error.message : "保存目录失败", "error");
    }
  };

  const addRoot = async () => {
    const value = newRoot.trim();
    if (!value) return;
    if (extraRoots.includes(value)) return toast("这个目录已经在列表里了");
    await saveRoots([...extraRoots, value]);
    setNewRoot("");
  };

  useEffect(() => {
    api
      .system()
      .then(setSystem)
      .catch(() => toast("系统信息读取失败", "error"));
  }, [toast]);

  const imageModels = models.filter((model) => model.modality === "image");
  const videoModels = models.filter((model) => model.modality === "video");
  const nsfw = settings.library_nsfw === "1";

  return (
    <>
      <PageHead
        eyebrow="Preferences"
        title="设置"
        description="默认模型、并发与本地数据位置。所有配置都保存在本机 data/oneframe.db。"
      />

      <div className="settings-grid">
        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Sun size={15} /> 外观
            </span>
            <Badge tone="neutral">{resolvedTheme === "light" ? "浅色" : "深色"}</Badge>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <Segmented
              value={theme}
              onChange={setTheme}
              options={[
                { value: "dark", label: (<><Moon size={13} /> 深色</>) },
                { value: "light", label: (<><Sun size={13} /> 浅色</>) },
                { value: "auto", label: (<><MonitorSmartphone size={13} /> 跟随系统</>) },
              ]}
            />
            <p className="hint-block">
              深色适合长时间看图与剪辑，浅色在白天更省眼；右上角的太阳/月亮按钮可随时切换，滚动条与原生控件会一起跟随主题。
            </p>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Sparkles size={15} /> 创作默认
            </span>
          </div>
          <div className="panel-pad">
            <Field label="默认图像模型">
              <select
                className="select"
                value={settings.default_image_model ?? ""}
                onChange={(event) => void saveSetting("default_image_model", event.target.value)}
              >
                <option value="">自动选择第一个可用模型</option>
                {imageModels.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.name}
                  </option>
                ))}
              </select>
            </Field>
            <div className="setting-row">
              <div>
                <strong>默认视频模型</strong>
                <em>打开创作台并切到视频时使用</em>
              </div>
              <select
                className="select"
                value={settings.default_video_model ?? ""}
                onChange={(event) => void saveSetting("default_video_model", event.target.value)}
              >
                <option value="">自动</option>
                {videoModels.map((model) => (
                  <option key={model.id} value={model.id}>
                    {model.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="setting-row">
              <div>
                <strong>提示词语言</strong>
                <em>参考编排时生成中文或英文指令</em>
              </div>
              <select
                className="select"
                value={settings.prompt_language ?? "zh"}
                onChange={(event) => void saveSetting("prompt_language", event.target.value)}
              >
                <option value="zh">中文</option>
                <option value="en">English</option>
              </select>
            </div>

          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Bot size={15} /> AI 文本引擎（LLM）
            </span>
            <Badge tone={llmConfigured ? "ok" : "neutral"} dot={llmConfigured}>
              {llmConfigured ? settings.llm_model : "未配置（默认回退）"}
            </Badge>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <span className="faint" style={{ fontSize: 11.5 }}>快速预设：</span>
              {LLM_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setLlmBaseUrl(preset.baseUrl);
                    setLlmModel(preset.model);
                  }}
                >
                  {preset.label}
                </button>
              ))}
            </div>
            <Field label="服务地址（OpenAI 兼容 /v1）">
              <input
                className="input"
                value={llmBaseUrl}
                onChange={(e) => setLlmBaseUrl(e.target.value)}
                placeholder="https://api.deepseek.com/v1 或 http://127.0.0.1:11434/v1"
              />
            </Field>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
              <Field label="模型名称">
                <input
                  className="input"
                  value={llmModel}
                  onChange={(e) => setLlmModel(e.target.value)}
                  placeholder="deepseek-chat / qwen-plus / qwen2.5:14b"
                />
              </Field>
              <Field
                label="API Key（本地加密）"
                hint={llmKeySaved ? `已保存：${settings.llm_api_key || "••••"}` : "本地 Ollama 可留空"}
              >
                <input
                  className="input"
                  type="password"
                  value={llmApiKey}
                  onChange={(e) => setLlmApiKey(e.target.value)}
                  placeholder={llmKeySaved ? "留空保持原密钥不变" : "sk-..."}
                />
              </Field>
            </div>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <Button
                size="sm"
                variant="primary"
                loading={llmSaving}
                onClick={() => void saveLlm(false)}
              >
                保存配置
              </Button>
              <Button
                size="sm"
                variant="soft"
                icon={<RefreshCw size={13} />}
                loading={llmTesting}
                onClick={() => void testLlm()}
              >
                测试连接
              </Button>
              {llmKeySaved && (
                <Button
                  size="sm"
                  variant="ghost"
                  loading={llmSaving}
                  onClick={() => void saveLlm(true)}
                >
                  清空 Key
                </Button>
              )}
            </div>
            <p className="hint-block">
              用于导演台「AI 智能拆剧本」以及创作台提示词 AI 改写；未配置时提示词改写会自动回退内置模型或本地规则。
            </p>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Volume2 size={15} /> AI 配音引擎（TTS）
            </span>
            <Badge tone={ttsConfigured ? "ok" : "neutral"} dot={ttsConfigured}>
              {ttsConfigured
                ? settings.tts_provider === "cosyvoice"
                  ? "CosyVoice 原生"
                  : settings.tts_model || "OpenAI 兼容"
                : "未配置"}
            </Badge>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
              <span className="faint" style={{ fontSize: 11.5 }}>快速预设：</span>
              {TTS_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setTtsProvider(preset.provider);
                    setTtsBaseUrl(preset.baseUrl);
                    setTtsModel(preset.model);
                    setTtsVoice(preset.voice);
                  }}
                >
                  {preset.label}
                </button>
              ))}
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "180px 1fr", gap: 10 }}>
              <Field label="接口协议">
                <select
                  className="select"
                  value={ttsProvider}
                  onChange={(e) => setTtsProvider(e.target.value as "openai_speech" | "cosyvoice")}
                >
                  <option value="openai_speech">OpenAI /audio/speech</option>
                  <option value="cosyvoice">CosyVoice 2/3 原生</option>
                </select>
              </Field>
              <Field label="服务地址">
                <input
                  className="input"
                  value={ttsBaseUrl}
                  onChange={(e) => setTtsBaseUrl(e.target.value)}
                  placeholder={
                    ttsProvider === "cosyvoice"
                      ? "http://127.0.0.1:50000"
                      : "http://127.0.0.1:8000/v1 或 https://api.siliconflow.cn/v1"
                  }
                />
              </Field>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
              <Field label="默认模型" hint={ttsProvider === "cosyvoice" ? "原生模式可留空" : "如 tts-1 / CosyVoice2-0.5B"}>
                <input
                  className="input"
                  value={ttsModel}
                  onChange={(e) => setTtsModel(e.target.value)}
                  placeholder={ttsProvider === "cosyvoice" ? "无需填写" : "tts-1"}
                />
              </Field>
              <Field label="默认音色 / 说话人">
                <input
                  className="input"
                  value={ttsVoice}
                  onChange={(e) => setTtsVoice(e.target.value)}
                  placeholder={ttsProvider === "cosyvoice" ? "中文女" : "alloy / 中文女"}
                />
              </Field>
              <Field
                label="API Key（可选）"
                hint={ttsKeySaved ? `已保存：${settings.tts_api_key || "••••"}` : "本地服务可留空"}
              >
                <input
                  className="input"
                  type="password"
                  value={ttsApiKey}
                  onChange={(e) => setTtsApiKey(e.target.value)}
                  placeholder={ttsKeySaved ? "留空保持原密钥" : "sk-..."}
                />
              </Field>
            </div>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <Button size="sm" variant="primary" loading={ttsSaving} onClick={() => void saveTts(false)}>
                保存配置
              </Button>
              <Button
                size="sm"
                variant="soft"
                icon={<Volume2 size={13} />}
                loading={ttsTesting}
                onClick={() => void testTts()}
              >
                测试并试听
              </Button>
              {ttsKeySaved && (
                <Button size="sm" variant="ghost" loading={ttsSaving} onClick={() => void saveTts(true)}>
                  清空 Key
                </Button>
              )}
            </div>
            {ttsPreviewUrl && (
              <audio controls src={ttsPreviewUrl} style={{ width: "100%", height: 34 }} />
            )}
            <p className="hint-block">
              用于导演台单镜/批量配音并按真实音频时长回写分镜（以声定画）；在角色档案中为角色绑定参考音频即可启用 CosyVoice 零样本音色克隆。
            </p>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Eye size={15} /> 内容与显示
            </span>
            <Badge tone={nsfw ? "warn" : "neutral"}>{nsfw ? "已显示" : "默认隐藏"}</Badge>
          </div>
          <div className="panel-pad">
            <div className="setting-row">
              <div>
                <strong>显示 NSFW 参考素材</strong>
                <em>性感姿势、内衣 / 性感穿搭与泳装等素材</em>
              </div>
              <Toggle
                checked={nsfw}
                label="显示 NSFW 参考素材"
                onChange={(value) => void saveSetting("library_nsfw", value ? "1" : "0")}
              />
            </div>
            <p className="hint-block">
              默认关闭。关闭时只是不在参考库里展示这些素材，磁盘上的文件不会被删除；开启后立即生效，参考库与创作台的「从参考库选择」都会一起变化。
            </p>
          </div>
        </section>

        <AccessControlCard />

        <McpGatewayCard />

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Cpu size={15} /> 运行
            </span>
          </div>
          <div className="panel-pad">
            {!system ? (
              <Spinner label="读取中…" />
            ) : (
              <>
                <div className="setting-row">
                  <div>
                    <strong>图像并发</strong>
                    <em>同时提交的上游图像任务数</em>
                  </div>
                  <Badge tone="neutral">{system.workers.image}</Badge>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>视频并发</strong>
                    <em>同时轮询的视频任务数</em>
                  </div>
                  <Badge tone="neutral">{system.workers.video}</Badge>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>ffmpeg</strong>
                    <em>用于视频封面与时长探测</em>
                  </div>
                  <Badge tone={system.ffmpeg ? "ok" : "warn"} dot>
                    {system.ffmpeg ? "已就绪" : "未检测到"}
                  </Badge>
                </div>
                <div className="setting-row">
                  <div>
                    <strong>服务地址</strong>
                    <em>默认只监听本机回环地址</em>
                  </div>
                  <span className="mono faint" style={{ fontSize: 11 }}>
                    {system.host ?? "127.0.0.1"}:{system.port ?? 8787}
                  </span>
                </div>
                <p className="hint-block">
                  修改并发或监听地址：设置环境变量 ONEFRAME_IMAGE_WORKERS / ONEFRAME_VIDEO_WORKERS /
                  ONEFRAME_HOST 后重启。
                </p>
              </>
            )}
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <Database size={15} /> 本地数据
            </span>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {system ? (
              <>
                <div className="setting-row">
                  <div>
                    <strong>数据目录</strong>
                    <em>数据库、密钥、媒体与缩略图</em>
                  </div>
                </div>
                <div className="code-block">{system.data_dir}</div>
                <div className="setting-row">
                  <div>
                    <strong>数据库</strong>
                    <em>SQLite · WAL</em>
                  </div>
                </div>
                <div className="code-block">{system.db_path}</div>
                <div className="setting-row">
                  <div>
                    <strong>媒体目录</strong>
                    <em>数据目录共占用 {formatBytes(system.data_bytes)}</em>
                  </div>
                </div>
                <div className="code-block">{system.media_dir}</div>
                <div className="setting-row">
                  <div>
                    <strong>参考库允许目录</strong>
                    <em>只读索引，不复制文件</em>
                  </div>
                </div>
                <div className="code-block">{system.library_roots.join("\n")}</div>
                <button
                  className="btn btn-soft btn-sm"
                  onClick={() => void copy(system.data_dir)}
                  style={{ alignSelf: "flex-start" }}
                >
                  {copied ? <Check size={14} /> : <Clipboard size={14} />}
                  {copied ? "已复制" : "复制数据目录"}
                </button>
              </>
            ) : (
              <Spinner label="读取中…" />
            )}
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <FolderPlus size={15} /> 参考库目录
            </span>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <p className="hint-block">
              参考库只索引这些目录里的图片，不复制、不上传。默认允许 data 目录；把姿势图库所在磁盘加进来即可直接导入。
            </p>
            <div className="code-block">{system?.data_dir ?? "data"}（内置）</div>
            {extraRoots.map((root) => (
              <div className="row" key={root}>
                <div className="code-block grow">{root}</div>
                <button
                  className="icon-btn"
                  title="移除该目录"
                  onClick={() => void saveRoots(extraRoots.filter((item) => item !== root))}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
            <div className="row">
              <input
                className="input"
                placeholder="D:\\refs\\ai-pose-gallery-zh"
                value={newRoot}
                onChange={(event) => setNewRoot(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void addRoot();
                }}
              />
              <button className="btn btn-soft" onClick={() => void addRoot()}>
                <Plus size={14} /> 添加
              </button>
            </div>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <ShieldCheck size={15} /> 安全与备份
            </span>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="setting-row">
              <div>
                <strong>密钥加密</strong>
                <em>Fernet 对称加密，主密钥在 data/secret.key</em>
              </div>
              <Badge tone="ok" dot>
                本地加密
              </Badge>
            </div>
            <div className="setting-row">
              <div>
                <strong>密钥回显</strong>
                <em>接口只返回前后各四位</em>
              </div>
              <Badge tone="ok" dot>
                已脱敏
              </Badge>
            </div>
            <p className="hint-block">
              备份：复制整个 data 目录即可。secret.key 与数据库必须一起备份，否则已保存的 API Key
              无法解密。不要把 data 目录提交到公开仓库。
            </p>
            <p className="hint-block">
              本平台默认只监听 127.0.0.1，不做登录鉴权；如果要放到局域网或公网，请在前面加一层反向代理与访问控制。
            </p>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <KeyRound size={15} /> 快捷键
            </span>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span className="muted">提交生成</span>
              <span className="badge">Ctrl / ⌘ + Enter</span>
            </div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span className="muted">关闭弹窗</span>
              <span className="badge">Esc</span>
            </div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <span className="muted">打开接口文档</span>
              <a className="badge" href="/docs" target="_blank" rel="noreferrer">
                /docs
              </a>
            </div>
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <span className="panel-title">
              <FolderOpen size={15} /> 关于
            </span>
          </div>
          <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="row">
              <span className="brand-mark" style={{ width: 34, height: 34 }}>
                <svg viewBox="0 0 28 28">
                  <rect x="3.5" y="3.5" width="21" height="21" rx="6" />
                  <rect x="10" y="10" width="8" height="8" rx="2.4" />
                  <circle cx="21.4" cy="6.6" r="1.5" />
                </svg>
              </span>
              <div>
                <strong style={{ fontSize: 14 }}>一格 OneFrame</strong>
                <div className="faint" style={{ fontSize: 11 }}>
                  v{system?.version ?? "1.0.0"} · 本地优先的 AI 图像工作台
                </div>
              </div>
            </div>
            <p className="hint-block">
              一个入口接所有图像与视频模型：多厂商密钥池、按厂商 × 模型独立调度、参考图编排与本地作品库，全部离线可控。
            </p>
            <div className="row">
              <HardDrive size={13} className="faint" />
              <span className="faint" style={{ fontSize: 11 }}>
                数据不会离开这台机器
              </span>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}


