import { useEffect, useState } from "react";
import {
  Bot,
  Check,
  Clipboard,
  Cpu,
  Database,
  ExternalLink,
  Eye,
  FolderPlus,
  HardDrive,
  Info,
  Keyboard,
  MonitorSmartphone,
  Moon,
  Palette,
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
import { Badge, Button, Field, IconButton, Segmented, Spinner, Toggle } from "../components/ui";

type SettingsTab = "general" | "ai" | "storage" | "security" | "service" | "about";

const SETTINGS_TABS: { id: SettingsTab; label: string; desc: string; icon: typeof Palette }[] = [
  { id: "general", label: "外观与创作", desc: "主题、默认模型、显示", icon: Palette },
  { id: "ai", label: "AI 引擎", desc: "LLM 编剧、TTS 配音", icon: Bot },
  { id: "storage", label: "存储与目录", desc: "数据路径、参考库目录", icon: HardDrive },
  { id: "security", label: "安全与成员", desc: "访问保护、加密备份", icon: ShieldCheck },
  { id: "service", label: "运行与 MCP", desc: "并发状态、外部网关", icon: Cpu },
  { id: "about", label: "快捷键与关于", desc: "快捷键、版本信息", icon: Info },
];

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
  const [tab, setTab] = useState<SettingsTab>("general");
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

  const imageModels = models.filter((model) => model.modality === "image" && model.available);
  const videoModels = models.filter((model) => model.modality === "video" && model.available);
  const nsfw = settings.library_nsfw === "1";

  return (
    <div className="settings-layout">
      <aside className="settings-nav panel">
        <div className="settings-nav-list">
          {SETTINGS_TABS.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                className={`settings-nav-item ${tab === item.id ? "is-active" : ""}`}
                onClick={() => setTab(item.id)}
              >
                <span className="settings-nav-icon">
                  <Icon size={15} />
                </span>
                <span className="settings-nav-text">
                  <strong>{item.label}</strong>
                  <em>{item.desc}</em>
                </span>
              </button>
            );
          })}
        </div>
        <div className="settings-nav-foot">
          <HardDrive size={12} />
          <span>本地存储 · v{system?.version ?? "1.0.0"}</span>
        </div>
      </aside>

      <div className="settings-content">
        <div className="settings-pane">
          {tab === "general" && (
            <>
              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <Sun size={15} /> 外观主题
                  </span>
                  <Badge tone="neutral">{resolvedTheme === "light" ? "浅色" : "深色"}</Badge>
                </div>
                <div className="panel-pad">
                  <div className="setting-row setting-row-compact">
                    <div>
                      <strong>界面配色模式</strong>
                      <em>右上角按钮可随时一键切换浅色或深色主题</em>
                    </div>
                    <Segmented
                      value={theme}
                      onChange={setTheme}
                      options={[
                        { value: "dark", label: (<><Moon size={13} /> 深色</>) },
                        { value: "light", label: (<><Sun size={13} /> 浅色</>) },
                        { value: "auto", label: (<><MonitorSmartphone size={13} /> 跟随系统</>) },
                      ]}
                    />
                  </div>
                </div>
              </section>

              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <Sparkles size={15} /> 创作默认配置
                  </span>
                </div>
                <div className="panel-pad settings-rows">
                  <div className="setting-row">
                    <div>
                      <strong>默认图像模型</strong>
                      <em>打开创作台时自动选中的图像生成模型</em>
                    </div>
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
                  </div>
                  <div className="setting-row">
                    <div>
                      <strong>默认视频模型</strong>
                      <em>切换到视频创作模式时自动选中的模型</em>
                    </div>
                    <select
                      className="select"
                      value={settings.default_video_model ?? ""}
                      onChange={(event) => void saveSetting("default_video_model", event.target.value)}
                    >
                      <option value="">自动选择第一个可用模型</option>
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
                      <em>参考编排与辅助生成时优先输出中文或英文</em>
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
                    <Eye size={15} /> 内容显示
                  </span>
                  <Badge tone={nsfw ? "warn" : "neutral"}>{nsfw ? "已显示" : "默认隐藏"}</Badge>
                </div>
                <div className="panel-pad">
                  <div className="setting-row setting-row-compact">
                    <div>
                      <strong>显示 NSFW 参考素材</strong>
                      <em>开启后参考库与选图弹窗将展示相关分类，关闭不会删除磁盘文件</em>
                    </div>
                    <Toggle
                      checked={nsfw}
                      label="显示 NSFW 参考素材"
                      onChange={(value) => void saveSetting("library_nsfw", value ? "1" : "0")}
                    />
                  </div>
                </div>
              </section>
            </>
          )}

          {tab === "ai" && (
            <>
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
            </>
          )}

          {tab === "storage" && (
            <>
              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <Database size={15} /> 本地数据位置
                  </span>
                  <div className="row" style={{ gap: 8 }}>
                    {system && <Badge tone="neutral">已占用 {formatBytes(system.data_bytes)}</Badge>}
                    {system && (
                      <Button
                        size="sm"
                        variant="soft"
                        icon={copied ? <Check size={13} /> : <Clipboard size={13} />}
                        onClick={() => void copy(system.data_dir)}
                      >
                        {copied ? "已复制" : "复制数据目录"}
                      </Button>
                    )}
                  </div>
                </div>
                <div className="panel-pad">
                  {system ? (
                    <div className="settings-path-list">
                      <div className="settings-path-item">
                        <span className="settings-path-label">
                          <strong>数据根目录</strong>
                          <em>配置、密钥与缓存</em>
                        </span>
                        <code className="settings-path-val">{system.data_dir}</code>
                      </div>
                      <div className="settings-path-item">
                        <span className="settings-path-label">
                          <strong>SQLite 数据库</strong>
                          <em>WAL 模式</em>
                        </span>
                        <code className="settings-path-val">{system.db_path}</code>
                      </div>
                      <div className="settings-path-item">
                        <span className="settings-path-label">
                          <strong>媒体存储目录</strong>
                          <em>原图、视频与缩略图</em>
                        </span>
                        <code className="settings-path-val">{system.media_dir}</code>
                      </div>
                    </div>
                  ) : (
                    <Spinner label="读取中…" />
                  )}
                </div>
              </section>

              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <FolderPlus size={15} /> 参考库索引目录
                  </span>
                  <Badge tone="neutral">{extraRoots.length + 1} 个目录</Badge>
                </div>
                <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  <div className="settings-root-list">
                    <div className="settings-root-row">
                      <code className="settings-path-val">{system?.data_dir ?? "data"}</code>
                      <Badge tone="ok">内置默认</Badge>
                    </div>
                    {extraRoots.map((root) => (
                      <div className="settings-root-row" key={root}>
                        <code className="settings-path-val">{root}</code>
                        <IconButton
                          label="移除该目录"
                          onClick={() => void saveRoots(extraRoots.filter((item) => item !== root))}
                        >
                          <Trash2 size={14} />
                        </IconButton>
                      </div>
                    ))}
                  </div>
                  <div className="row">
                    <input
                      className="input"
                      placeholder="输入本机素材文件夹绝对路径，如 D:\refs\pose-gallery"
                      value={newRoot}
                      onChange={(event) => setNewRoot(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") void addRoot();
                      }}
                    />
                    <Button variant="primary" size="sm" icon={<Plus size={14} />} onClick={() => void addRoot()}>
                      添加目录
                    </Button>
                  </div>
                  <p className="panel-hint" style={{ margin: 0 }}>
                    参考库仅只读索引上述目录中的本地图片，不会复制或上传原文件。
                  </p>
                </div>
              </section>
            </>
          )}

          {tab === "security" && (
            <>
              <AccessControlCard />

              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <ShieldCheck size={15} /> 密钥加密与备份策略
                  </span>
                </div>
                <div className="panel-pad settings-rows">
                  <div className="setting-row">
                    <div>
                      <strong>本地密钥加密</strong>
                      <em>使用 Fernet 对称加密保存，主密钥位于 data/secret.key</em>
                    </div>
                    <Badge tone="ok" dot>
                      已加密
                    </Badge>
                  </div>
                  <div className="setting-row">
                    <div>
                      <strong>接口密钥脱敏</strong>
                      <em>所有列表接口仅返回密钥前后四位，不回传明文</em>
                    </div>
                    <Badge tone="ok" dot>
                      已脱敏
                    </Badge>
                  </div>
                  <div className="setting-row">
                    <div>
                      <strong>整库备份说明</strong>
                      <em>迁移或备份时直接复制整个 data 目录（含 secret.key 与数据库），切勿提交到公开仓库</em>
                    </div>
                  </div>
                </div>
              </section>
            </>
          )}

          {tab === "service" && (
            <>
              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <Cpu size={15} /> 本机运行环境
                  </span>
                  {system && (
                    <span className="mono faint" style={{ fontSize: 11.5 }}>
                      {system.host ?? "127.0.0.1"}:{system.port ?? 8787}
                    </span>
                  )}
                </div>
                <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {!system ? (
                    <Spinner label="读取中…" />
                  ) : (
                    <>
                      <div className="settings-stat-grid">
                        <div className="settings-stat-card">
                          <span>图像并发</span>
                          <strong>{system.workers.image}</strong>
                        </div>
                        <div className="settings-stat-card">
                          <span>视频并发</span>
                          <strong>{system.workers.video}</strong>
                        </div>
                        <div className="settings-stat-card">
                          <span>ffmpeg 媒体工具</span>
                          <strong>
                            <Badge tone={system.ffmpeg ? "ok" : "warn"} dot>
                              {system.ffmpeg ? "已就绪" : "未检测到"}
                            </Badge>
                          </strong>
                        </div>
                        <div className="settings-stat-card">
                          <span>监听地址</span>
                          <strong className="mono" style={{ fontSize: 12.5 }}>
                            {system.host ?? "127.0.0.1"}:{system.port ?? 8787}
                          </strong>
                        </div>
                      </div>
                      <p className="panel-hint" style={{ margin: 0 }}>
                        调整并发或监听地址可设置环境变量{" "}
                        <code className="mono">ONEFRAME_IMAGE_WORKERS</code> /{" "}
                        <code className="mono">ONEFRAME_VIDEO_WORKERS</code> /{" "}
                        <code className="mono">ONEFRAME_HOST</code> 后重启服务。
                      </p>
                    </>
                  )}
                </div>
              </section>

              <McpGatewayCard />
            </>
          )}

          {tab === "about" && (
            <>
              <section className="panel">
                <div className="panel-head">
                  <span className="panel-title">
                    <Keyboard size={15} /> 快捷键与开发入口
                  </span>
                </div>
                <div className="panel-pad settings-rows">
                  <div className="setting-row">
                    <div>
                      <strong>提交当前创作生成</strong>
                      <em>在创作台提示词输入框中快速触发生成</em>
                    </div>
                    <span className="kbd-badge">Ctrl / ⌘ + Enter</span>
                  </div>
                  <div className="setting-row">
                    <div>
                      <strong>关闭弹窗或大图预览</strong>
                      <em>按层次关闭最顶层的对话框与灯箱</em>
                    </div>
                    <span className="kbd-badge">Esc</span>
                  </div>
                  <div className="setting-row">
                    <div>
                      <strong>本地 FastAPI 接口文档</strong>
                      <em>查看或调试全部本地 REST API 接口</em>
                    </div>
                    <a className="btn btn-soft btn-sm" href="/docs" target="_blank" rel="noreferrer">
                      打开 /docs <ExternalLink size={12} />
                    </a>
                  </div>
                </div>
              </section>

              <section className="panel">
                <div className="panel-pad" style={{ display: "flex", alignItems: "center", gap: 14 }}>
                  <span className="brand-mark" style={{ width: 42, height: 42, flex: "none" }}>
                    <svg viewBox="0 0 28 28">
                      <rect x="3.5" y="3.5" width="21" height="21" rx="6" />
                      <rect x="10" y="10" width="8" height="8" rx="2.4" />
                      <circle cx="21.4" cy="6.6" r="1.5" />
                    </svg>
                  </span>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="row" style={{ gap: 8 }}>
                      <strong style={{ fontSize: 15 }}>一格 · OneFrame</strong>
                      <Badge tone="accent">v{system?.version ?? "1.0.0"}</Badge>
                    </div>
                    <p className="muted" style={{ margin: "4px 0 0", fontSize: 12.5 }}>
                      本地优先的 AI 图像与视频创作工作台：多厂商密钥池、按渠道 × 模型独立调度、分镜导演台、节点画布与本地作品库。
                    </p>
                  </div>
                </div>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
