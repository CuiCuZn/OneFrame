import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Boxes,
  Braces,
  Clapperboard,
  Cpu,
  FlaskConical,
  Gem,
  Headphones,
  KeyRound,
  Layers,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Upload,
  X,
  Zap,
} from "lucide-react";
import { api, ApiError, type ModelPayload } from "../lib/api";
import { useStore } from "../lib/store";
import { money } from "../lib/hooks";
import type { Channel, Model, Modality, ProtocolDoc } from "../lib/types";
import PresetOnboardingModal from "../components/PresetOnboardingModal";
import {
  Badge,
  Button,
  EmptyState,
  Field,
  IconButton,
  Modal,
  Segmented,
  Toggle,
} from "../components/ui";

const ALL_MODELS_KEY = "__all__";

function protocolShort(protocol: string, fallback: string): string {
  switch (protocol) {
    case "openai_image":
      return "OpenAI 图像";
    case "openai_video":
      return "OpenAI 视频";
    case "openai_tts":
      return "OpenAI 语音";
    case "gemini_image":
      return "Gemini 图像";
    case "gemini_video":
      return "Gemini 视频";
    case "comfyui":
      return "ComfyUI";
    case "generic":
      return "自定义 JSON";
    case "mock":
      return "离线演示";
    default:
      return fallback || protocol;
  }
}

function modalityForProtocol(protocol?: string): Modality {
  if (!protocol) return "image";
  if (protocol.includes("video")) return "video";
  if (protocol.includes("tts") || protocol.includes("audio")) return "audio";
  return "image";
}

function channelHealth(channel: Channel): "ok" | "warn" | "error" | "off" {
  if (!channel.enabled) return "off";
  if (channel.protocol === "mock") return "ok";
  if (channel.protocol === "comfyui" && channel.keys.length === 0) return "ok";
  if (channel.keys.length === 0) return "warn";
  const enabledKeys = channel.keys.filter((key) => key.enabled);
  if (enabledKeys.length === 0) return "warn";
  if (enabledKeys.every((key) => key.status === "error")) return "error";
  return "ok";
}

function priceUnit(mode: Model["price"]["mode"]): string {
  if (mode === "unconfigured") return "";
  if (mode === "per_second") return "/ 秒";
  if (mode === "per_1k_chars") return "/ 千字";
  if (mode === "per_request") return "/ 次";
  return "/ 张";
}

const ICONS: Record<string, typeof Sparkles> = {
  openai_image: Sparkles,
  openai_video: Clapperboard,
  openai_tts: Headphones,
  gemini_image: Gem,
  gemini_video: Gem,
  comfyui: Cpu,
  generic: Braces,
  mock: FlaskConical,
};

const FEATURES = [
  { id: "reference", label: "参考图" },
  { id: "first_frame", label: "首帧" },
  { id: "last_frame", label: "尾帧" },
  { id: "seed", label: "随机种子" },
  { id: "negative", label: "反向提示词" },
  { id: "img2img", label: "图生图" },
  { id: "inpaint", label: "局部重绘" },
  { id: "tts", label: "语音合成" },
];

const EMPTY_MODEL: ModelPayload = {
  name: "",
  modality: "image",
  channel_id: "",
  upstream_model: "",
  description: "",
  enabled: true,
  caps: { max_refs: 4, max_count: 1, features: ["reference"], sizes: [], aspects: [] },
  params: {},
  price: { mode: "per_image", amount: 0.04, currency: "CNY" },
  overrides: {},
};

export default function Models() {
  const { catalog, models, channels, refreshModels, refreshChannels, toast } = useStore();
  const [presetOpen, setPresetOpen] = useState(false);
  const [channelModal, setChannelModal] = useState<{ open: boolean; channel?: Channel }>({ open: false });
  const [modelModal, setModelModal] = useState<{ open: boolean; model?: Model; defaultChannelId?: string }>({
    open: false,
  });
  const [keyChannelId, setKeyChannelId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string>("");
  const [railQuery, setRailQuery] = useState("");
  const [railStatus, setRailStatus] = useState<"all" | "enabled" | "disabled">("all");
  const [modelQuery, setModelQuery] = useState("");
  const [modalityFilter, setModalityFilter] = useState<"all" | Modality>("all");
  const [availFilter, setAvailFilter] = useState<"all" | "available" | "unavailable">("all");
  const [groupByChannel, setGroupByChannel] = useState<"flat" | "channel">("flat");
  const [togglingId, setTogglingId] = useState<string | null>(null);

  const keyChannel = useMemo(
    () => (keyChannelId ? channels.find((item) => item.id === keyChannelId) ?? null : null),
    [channels, keyChannelId],
  );
  const [busy, setBusy] = useState("");
  const protocols = catalog?.protocols ?? [];
  const presets = catalog?.presets ?? [];

  useEffect(() => {
    if (selectedId === ALL_MODELS_KEY) return;
    if (selectedId && channels.some((item) => item.id === selectedId)) return;
    const first = channels.find((item) => item.protocol !== "mock") ?? channels[0];
    setSelectedId(first ? first.id : ALL_MODELS_KEY);
  }, [channels, selectedId]);

  const modelsByChannel = useMemo(() => {
    const map = new Map<string, Model[]>();
    for (const model of models) {
      const list = map.get(model.channel_id) ?? [];
      list.push(model);
      map.set(model.channel_id, list);
    }
    return map;
  }, [models]);

  const filteredChannels = useMemo(() => {
    const q = railQuery.trim().toLowerCase();
    return channels.filter((channel) => {
      if (railStatus === "enabled" && !channel.enabled) return false;
      if (railStatus === "disabled" && channel.enabled) return false;
      if (!q) return true;
      const chModels = modelsByChannel.get(channel.id) ?? [];
      return (
        channel.name.toLowerCase().includes(q) ||
        channel.protocol_label.toLowerCase().includes(q) ||
        channel.base_url.toLowerCase().includes(q) ||
        chModels.some(
          (model) =>
            model.name.toLowerCase().includes(q) ||
            model.upstream_model.toLowerCase().includes(q),
        )
      );
    });
  }, [channels, modelsByChannel, railQuery, railStatus]);

  const selectedChannel = useMemo(
    () => (selectedId && selectedId !== ALL_MODELS_KEY ? channels.find((item) => item.id === selectedId) ?? null : null),
    [channels, selectedId],
  );

  const selectedChannelModels = useMemo(() => {
    if (!selectedChannel) return [];
    const list = modelsByChannel.get(selectedChannel.id) ?? [];
    const q = modelQuery.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (model) =>
        model.name.toLowerCase().includes(q) ||
        model.upstream_model.toLowerCase().includes(q) ||
        model.description.toLowerCase().includes(q),
    );
  }, [selectedChannel, modelsByChannel, modelQuery]);

  const filteredAllModels = useMemo(() => {
    const q = modelQuery.trim().toLowerCase();
    return models.filter((model) => {
      if (modalityFilter !== "all" && model.modality !== modalityFilter) return false;
      if (availFilter === "available" && !model.available) return false;
      if (availFilter === "unavailable" && model.available) return false;
      if (!q) return true;
      return (
        model.name.toLowerCase().includes(q) ||
        model.upstream_model.toLowerCase().includes(q) ||
        model.channel_name.toLowerCase().includes(q) ||
        model.description.toLowerCase().includes(q)
      );
    });
  }, [models, modelQuery, modalityFilter, availFilter]);

  const groupedOverview = useMemo(() => {
    const groups: { channelId: string; channelName: string; items: Model[] }[] = [];
    const index = new Map<string, { channelId: string; channelName: string; items: Model[] }>();
    for (const model of filteredAllModels) {
      const key = model.channel_id || "__unbound__";
      let group = index.get(key);
      if (!group) {
        group = { channelId: model.channel_id, channelName: model.channel_name || "未绑定渠道", items: [] };
        index.set(key, group);
        groups.push(group);
      }
      group.items.push(model);
    }
    return groups;
  }, [filteredAllModels]);

  const availableCount = useMemo(() => models.filter((model) => model.available).length, [models]);
  const enabledChannelsCount = useMemo(() => channels.filter((item) => item.enabled).length, [channels]);

  const testChannel = async (channel: Channel) => {
    setBusy(channel.id);
    try {
      const result = await api.channels.test(channel.id);
      toast(result.message, result.ok ? "success" : "error");
      await refreshChannels();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "测试失败", "error");
    } finally {
      setBusy("");
    }
  };

  const toggleChannelEnabled = async (channel: Channel, nextEnabled: boolean) => {
    setTogglingId(`ch:${channel.id}`);
    try {
      await api.channels.update(channel.id, {
        name: channel.name,
        protocol: channel.protocol,
        base_url: channel.base_url,
        headers: channel.headers ?? {},
        note: channel.note,
        enabled: nextEnabled,
      });
      await Promise.all([refreshChannels(), refreshModels()]);
      toast(nextEnabled ? `已启用渠道「${channel.name}」` : `已停用渠道「${channel.name}」`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "切换状态失败", "error");
    } finally {
      setTogglingId(null);
    }
  };

  const toggleModelEnabled = async (model: Model, nextEnabled: boolean) => {
    setTogglingId(`m:${model.id}`);
    try {
      await api.models.update(model.id, {
        name: model.name,
        modality: model.modality,
        channel_id: model.channel_id,
        upstream_model: model.upstream_model,
        description: model.description,
        enabled: nextEnabled,
        caps: model.caps,
        params: model.params,
        price: model.price,
        overrides: model.overrides ?? {},
      });
      await Promise.all([refreshModels(), refreshChannels()]);
      toast(nextEnabled ? `已启用「${model.name}」` : `已停用「${model.name}」`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "切换状态失败", "error");
    } finally {
      setTogglingId(null);
    }
  };

  const removeChannel = async (channel: Channel) => {
    if (!window.confirm(`删除「${channel.name}」？其下 ${channel.models_count} 个模型也会一起删除。`)) return;
    try {
      await api.channels.remove(channel.id);
      await Promise.all([refreshChannels(), refreshModels()]);
      if (selectedId === channel.id) setSelectedId("");
      toast("渠道已删除", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const removeModel = async (model: Model) => {
    if (!window.confirm(`删除模型「${model.name}」？`)) return;
    try {
      await api.models.remove(model.id);
      await Promise.all([refreshModels(), refreshChannels()]);
      toast("模型已删除", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const realChannels = channels.filter((channel) => channel.protocol !== "mock");

  const renderModelRow = (model: Model, showChannelPill: boolean) => {
    const busyToggle = togglingId === `m:${model.id}`;
    return (
      <div className={`model-row-v2 ${!model.enabled ? "is-disabled" : ""}`} key={model.id}>
        <div className="model-row-main">
          <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
            <strong>{model.name}</strong>
            <Badge tone={model.modality === "video" ? "accent" : model.modality === "audio" ? "ok" : "neutral"}>
              {model.modality === "video" ? "视频" : model.modality === "audio" ? "配音" : "图像"}
            </Badge>
            {showChannelPill && model.channel_name && (
              <button
                type="button"
                className="model-channel-pill"
                onClick={() => {
                  if (model.channel_id) {
                    setSelectedId(model.channel_id);
                    setModelQuery("");
                  }
                }}
                title={`切换到渠道「${model.channel_name}」`}
              >
                {model.channel_name}
              </button>
            )}
            {!model.available && (
              <Badge tone={model.enabled ? "error" : "warn"}>{model.reason || "不可用"}</Badge>
            )}
          </div>
          <em>
            {model.upstream_model || "未填上游模型"}
            {model.description ? ` · ${model.description}` : ""}
            {` · ${model.caps.max_refs} 参考 / 最多 ${model.caps.max_count}`}
          </em>
        </div>

        <div className="model-row-price">
          <b>
            {model.price.mode === "unconfigured"
              ? "未定价"
              : model.price.amount
                ? money(model.price.amount, model.price.currency)
                : "免费"}
          </b>
          {priceUnit(model.price.mode) && <span>{priceUnit(model.price.mode)}</span>}
        </div>

        <div className="model-row-actions">
          <span style={{ opacity: busyToggle ? 0.5 : 1 }}>
            <Toggle
              checked={model.enabled}
              onChange={(checked) => {
                if (!busyToggle) void toggleModelEnabled(model, checked);
              }}
              label={model.enabled ? "停用模型" : "启用模型"}
            />
          </span>
          <IconButton label="编辑模型" onClick={() => setModelModal({ open: true, model })}>
            <Pencil size={15} />
          </IconButton>
          <IconButton label="删除模型" onClick={() => void removeModel(model)}>
            <Trash2 size={15} />
          </IconButton>
        </div>
      </div>
    );
  };

  return (
    <>
      <div className="page-toolbar">
        <div className="page-toolbar-left">
          <span className="page-toolbar-stat">
            渠道 <b>{enabledChannelsCount}/{channels.length}</b> 启用
          </span>
          <span className="page-toolbar-stat">
            模型 <b>{availableCount}/{models.length}</b> 可用
          </span>
        </div>
        <div className="page-toolbar-right">
          <Button
            variant="ghost"
            size="sm"
            icon={<Plus size={14} />}
            onClick={() =>
              setModelModal({
                open: true,
                defaultChannelId: selectedChannel?.id,
              })
            }
          >
            添加模型
          </Button>
          <Button variant="soft" size="sm" onClick={() => setChannelModal({ open: true })}>
            自定义渠道
          </Button>
          <Button variant="primary" size="sm" icon={<Zap size={14} />} onClick={() => setPresetOpen(true)}>
            一键接入厂商
          </Button>
        </div>
      </div>

      {channels.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={<KeyRound size={20} />}
            title="还没有接入任何服务"
            description="支持 OpenAI Images/Videos 兼容中转、Google Gemini/Imagen/Veo，以及自定义 JSON 接口。"
            action={
              <Button variant="primary" onClick={() => setPresetOpen(true)} icon={<Zap size={15} />}>
                一键接入第一个服务
              </Button>
            }
          />
        </div>
      ) : (
        <div className="models-workbench">
          <aside className="models-rail">
            <div className="models-rail-head">
              <div className="ch-rail-search">
                <Search size={13} />
                <input
                  className="input"
                  value={railQuery}
                  onChange={(event) => setRailQuery(event.target.value)}
                  placeholder="搜索渠道或模型…"
                />
                {railQuery && (
                  <button
                    type="button"
                    className="ch-rail-search-clear"
                    onClick={() => setRailQuery("")}
                    aria-label="清空搜索"
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
              <div className="ch-rail-filters">
                {(
                  [
                    ["all", `全部 ${channels.length}`],
                    ["enabled", `启用 ${enabledChannelsCount}`],
                    ["disabled", `停用 ${channels.length - enabledChannelsCount}`],
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    className={`ch-rail-filter-pill ${railStatus === value ? "is-active" : ""}`}
                    onClick={() => setRailStatus(value)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="models-rail-scroll">
              <button
                type="button"
                className={`ch-rail-item ch-rail-item-overview ${selectedId === ALL_MODELS_KEY ? "is-active" : ""}`}
                onClick={() => {
                  setSelectedId(ALL_MODELS_KEY);
                  setModelQuery("");
                }}
              >
                <span className="ch-rail-icon">
                  <Layers size={14} />
                </span>
                <span className="ch-rail-text">
                  <strong>全部模型</strong>
                  <em>跨渠道检索与对比</em>
                </span>
                <span className="ch-rail-count">{models.length}</span>
              </button>

              <div className="ch-rail-section-label">
                <span>服务渠道</span>
                <span>{filteredChannels.length}</span>
              </div>

              {filteredChannels.length === 0 ? (
                <div className="ch-rail-empty">没有匹配的渠道</div>
              ) : (
                filteredChannels.map((channel) => {
                  const Icon = ICONS[channel.protocol] ?? Boxes;
                  const health = channelHealth(channel);
                  const active = selectedId === channel.id;
                  return (
                    <button
                      type="button"
                      key={channel.id}
                      className={`ch-rail-item ${active ? "is-active" : ""} ${!channel.enabled ? "is-off" : ""}`}
                      onClick={() => {
                        setSelectedId(channel.id);
                        setModelQuery("");
                      }}
                    >
                      <span className="ch-rail-icon">
                        <Icon size={14} />
                      </span>
                      <span className="ch-rail-text">
                        <strong>{channel.name}</strong>
                        <em>{protocolShort(channel.protocol, channel.protocol_label)}</em>
                      </span>
                      <span className={`ch-rail-dot is-${health}`} title={channel.enabled ? "已启用" : "已停用"} />
                      <span className="ch-rail-count">{channel.models_count}</span>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          <section className="models-detail">
            {realChannels.length === 0 && (
              <div className="banner" style={{ marginBottom: 14 }}>
                <Sparkles size={18} style={{ color: "var(--accent)" }} />
                <div>
                  <strong>目前只有离线演示渠道</strong>
                  <p>接入真实供应商后，每个「厂商 × 模型」都会单独出现在创作台的下拉里。</p>
                </div>
                <Button size="sm" variant="primary" onClick={() => setPresetOpen(true)}>
                  一键接入
                </Button>
              </div>
            )}

            {selectedChannel ? (
              <>
                <div className="channel-detail-card">
                  <div className="channel-detail-head">
                    <span className="channel-icon">
                      {(() => {
                        const Icon = ICONS[selectedChannel.protocol] ?? Boxes;
                        return <Icon size={19} />;
                      })()}
                    </span>
                    <div className="channel-detail-title">
                      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                        <h2>{selectedChannel.name}</h2>
                        <Badge tone="neutral">
                          {protocolShort(selectedChannel.protocol, selectedChannel.protocol_label)}
                        </Badge>
                        {selectedChannel.enabled ? (
                          <Badge tone="ok" dot>
                            启用中
                          </Badge>
                        ) : (
                          <Badge tone="warn">已停用</Badge>
                        )}
                        {(selectedChannel.max_concurrency || selectedChannel.protocol === "comfyui") && (
                          <Badge tone="neutral">
                            并发 ≤ {selectedChannel.max_concurrency ?? 1}
                          </Badge>
                        )}
                      </div>
                      {selectedChannel.base_url ? (
                        <div className="channel-detail-url" title={selectedChannel.base_url}>
                          {selectedChannel.base_url}
                        </div>
                      ) : (
                        <div className="channel-detail-url">本地离线演示渠道</div>
                      )}
                    </div>

                    <div className="channel-detail-actions">
                      <span style={{ opacity: togglingId === `ch:${selectedChannel.id}` ? 0.5 : 1 }}>
                        <Toggle
                          checked={selectedChannel.enabled}
                          onChange={(checked) => {
                            if (togglingId !== `ch:${selectedChannel.id}`) {
                              void toggleChannelEnabled(selectedChannel, checked);
                            }
                          }}
                          label={selectedChannel.enabled ? "停用渠道" : "启用渠道"}
                        />
                      </span>
                      <Button
                        size="sm"
                        variant="outline"
                        icon={<RefreshCw size={13} />}
                        loading={busy === selectedChannel.id}
                        onClick={() => void testChannel(selectedChannel)}
                      >
                        测试
                      </Button>
                      {selectedChannel.protocol !== "mock" && (
                        <Button
                          size="sm"
                          variant="outline"
                          icon={<KeyRound size={13} />}
                          onClick={() => setKeyChannelId(selectedChannel.id)}
                        >
                          密钥 ({selectedChannel.keys.length})
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={<Pencil size={13} />}
                        onClick={() => setChannelModal({ open: true, channel: selectedChannel })}
                      >
                        编辑
                      </Button>
                      <IconButton label="删除渠道" onClick={() => void removeChannel(selectedChannel)}>
                        <Trash2 size={15} />
                      </IconButton>
                    </div>
                  </div>

                  {selectedChannel.note && (
                    <div className="channel-detail-note">备注：{selectedChannel.note}</div>
                  )}

                  {selectedChannel.protocol !== "mock" && (
                    <div className="channel-keys-strip">
                      {selectedChannel.keys.length === 0 ? (
                        selectedChannel.protocol === "comfyui" ? (
                          <div className="key-row" style={{ color: "var(--muted)" }}>
                            <Cpu size={14} />
                            <span>
                              本地原生直连（免密钥 · 并发上限 {selectedChannel.max_concurrency ?? 1}）
                            </span>
                          </div>
                        ) : (
                          <div className="channel-key-warn">
                            <AlertTriangle size={14} />
                            <span>还没有配置密钥，该渠道下模型将无法生成</span>
                            <Button
                              size="sm"
                              variant="soft"
                              onClick={() => setKeyChannelId(selectedChannel.id)}
                            >
                              添加密钥
                            </Button>
                          </div>
                        )
                      ) : (
                        selectedChannel.keys.map((key) => (
                          <button
                            type="button"
                            key={key.id}
                            className="channel-key-chip"
                            onClick={() => setKeyChannelId(selectedChannel.id)}
                            title="点击管理密钥池"
                          >
                            <span
                              className={`key-dot ${key.status === "ok" ? "ok" : key.status === "error" ? "error" : ""}`}
                            />
                            <span className="channel-key-name">{key.label}</span>
                            <span className="channel-key-mask">{key.masked}</span>
                            <span className="channel-key-stat">
                              {key.ok_count > 0
                                ? `${key.ok_count} 次成功`
                                : key.status === "error"
                                  ? "异常"
                                  : "未测试"}
                            </span>
                          </button>
                        ))
                      )}
                    </div>
                  )}
                </div>

                <div className="detail-models-head">
                  <div className="row" style={{ gap: 8 }}>
                    <h3>
                      渠道下属模型{" "}
                      <span className="count">{(modelsByChannel.get(selectedChannel.id) ?? []).length}</span>
                    </h3>
                  </div>
                  <div className="row" style={{ gap: 8 }}>
                    {(modelsByChannel.get(selectedChannel.id) ?? []).length > 3 && (
                      <div className="ch-rail-search" style={{ width: 200 }}>
                        <Search size={13} />
                        <input
                          className="input"
                          value={modelQuery}
                          onChange={(event) => setModelQuery(event.target.value)}
                          placeholder="筛选本渠道模型…"
                        />
                      </div>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      icon={<Plus size={14} />}
                      onClick={() =>
                        setModelModal({
                          open: true,
                          defaultChannelId: selectedChannel.id,
                        })
                      }
                    >
                      为此渠道添加模型
                    </Button>
                  </div>
                </div>

                {selectedChannelModels.length === 0 ? (
                  <div className="panel">
                    <EmptyState
                      compact
                      icon={<Boxes size={18} />}
                      title={modelQuery ? "没有匹配的模型" : "该渠道下还没有配置模型"}
                      description={
                        modelQuery
                          ? "换个关键词试试，或清空搜索条件。"
                          : `为「${selectedChannel.name}」添加模型后，即可在创作台下拉里直接选用。`
                      }
                      action={
                        modelQuery ? (
                          <Button size="sm" variant="ghost" onClick={() => setModelQuery("")}>
                            清空搜索
                          </Button>
                        ) : (
                          <Button
                            size="sm"
                            variant="primary"
                            icon={<Plus size={14} />}
                            onClick={() =>
                              setModelModal({ open: true, defaultChannelId: selectedChannel.id })
                            }
                          >
                            添加第一个模型
                          </Button>
                        )
                      }
                    />
                  </div>
                ) : (
                  <div className="model-table">
                    {selectedChannelModels.map((model) => renderModelRow(model, false))}
                  </div>
                )}
              </>
            ) : (
              <>
                <div className="overview-toolbar">
                  <div className="ch-rail-search" style={{ flex: "1 1 220px", maxWidth: 320 }}>
                    <Search size={13} />
                    <input
                      className="input"
                      value={modelQuery}
                      onChange={(event) => setModelQuery(event.target.value)}
                      placeholder="搜索模型名、上游 ID 或渠道名…"
                    />
                    {modelQuery && (
                      <button
                        type="button"
                        className="ch-rail-search-clear"
                        onClick={() => setModelQuery("")}
                        aria-label="清空搜索"
                      >
                        <X size={12} />
                      </button>
                    )}
                  </div>

                  <Segmented
                    size="sm"
                    value={modalityFilter}
                    onChange={setModalityFilter}
                    options={[
                      { value: "all", label: "全部类型" },
                      { value: "image", label: "图像" },
                      { value: "video", label: "视频" },
                      { value: "audio", label: "配音" },
                    ]}
                  />

                  <Segmented
                    size="sm"
                    value={availFilter}
                    onChange={setAvailFilter}
                    options={[
                      { value: "all", label: "全部" },
                      { value: "available", label: "可用" },
                      { value: "unavailable", label: "不可用" },
                    ]}
                  />

                  <Segmented
                    size="sm"
                    value={groupByChannel}
                    onChange={setGroupByChannel}
                    options={[
                      { value: "flat", label: "平铺" },
                      { value: "channel", label: "按渠道" },
                    ]}
                  />
                </div>

                {filteredAllModels.length === 0 ? (
                  <div className="panel">
                    <EmptyState
                      compact
                      icon={<Boxes size={18} />}
                      title="没有符合条件的模型"
                      description="调整搜索词或筛选条件，或添加一个新的创作模型。"
                      action={
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setModelQuery("");
                            setModalityFilter("all");
                            setAvailFilter("all");
                          }}
                        >
                          重置筛选
                        </Button>
                      }
                    />
                  </div>
                ) : groupByChannel === "channel" ? (
                  <div className="overview-groups">
                    {groupedOverview.map((group) => (
                      <div className="overview-group" key={group.channelId || group.channelName}>
                        <div className="overview-group-head">
                          <button
                            type="button"
                            className="overview-group-title"
                            onClick={() => {
                              if (group.channelId) {
                                setSelectedId(group.channelId);
                                setModelQuery("");
                              }
                            }}
                          >
                            <strong>{group.channelName}</strong>
                            <span className="count">{group.items.length}</span>
                          </button>
                        </div>
                        <div className="model-table">
                          {group.items.map((model) => renderModelRow(model, false))}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="model-table">
                    {filteredAllModels.map((model) => renderModelRow(model, true))}
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}

      <PresetOnboardingModal
        open={presetOpen}
        presets={presets}
        onClose={() => setPresetOpen(false)}
        onCreated={async () => {
          await Promise.all([refreshChannels(), refreshModels()]);
        }}
      />

      <ChannelModal
        open={channelModal.open}
        channel={channelModal.channel}
        protocols={protocols}
        onClose={() => setChannelModal({ open: false })}
        onSaved={async (createdId) => {
          setChannelModal({ open: false });
          await Promise.all([refreshChannels(), refreshModels()]);
          if (createdId) setSelectedId(createdId);
          toast("已保存渠道", "success");
        }}
      />

      <ModelModal
        open={modelModal.open}
        model={modelModal.model}
        defaultChannelId={modelModal.defaultChannelId}
        channels={channels}
        protocols={protocols}
        onClose={() => setModelModal({ open: false })}
        onSaved={async () => {
          setModelModal({ open: false });
          await Promise.all([refreshModels(), refreshChannels()]);
          toast("已保存模型", "success");
        }}
      />

      <KeysModal
        channel={keyChannel}
        onClose={() => setKeyChannelId(null)}
        onChanged={async () => {
          await Promise.all([refreshChannels(), refreshModels()]);
        }}
      />
    </>
  );
}

function ChannelModal({
  open,
  channel,
  protocols,
  onClose,
  onSaved,
}: {
  open: boolean;
  channel?: Channel;
  protocols: ProtocolDoc[];
  onClose: () => void;
  onSaved: (createdId?: string) => Promise<void>;
}) {
  const { toast } = useStore();
  const [name, setName] = useState("");
  const [protocol, setProtocol] = useState("openai_image");
  const [baseUrl, setBaseUrl] = useState("");
  const [note, setNote] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [maxConcurrency, setMaxConcurrency] = useState("");
  const [keysText, setKeysText] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (channel) {
      setName(channel.name);
      setProtocol(channel.protocol);
      setBaseUrl(channel.base_url);
      setNote(channel.note);
      setEnabled(channel.enabled);
      setMaxConcurrency(channel.max_concurrency ? String(channel.max_concurrency) : "");
      setKeysText("");
    } else {
      setName("");
      setProtocol("openai_image");
      setBaseUrl("https://api.openai.com/v1");
      setNote("");
      setEnabled(true);
      setMaxConcurrency("");
      setKeysText("");
    }
  }, [open, channel]);

  const doc = protocols.find((item) => item.id === protocol);

  const pickProtocol = (item: ProtocolDoc) => {
    setProtocol(item.id);
    if (!channel) {
      setBaseUrl(item.base_url ?? "");
      if (!name) setName(item.label);
      setMaxConcurrency(item.id === "comfyui" ? "1" : "");
    }
  };

  const save = async () => {
    if (!name.trim()) return toast("请填写渠道名称", "error");
    const parsedConcurrency = maxConcurrency.trim() ? Number(maxConcurrency.trim()) : null;
    if (
      parsedConcurrency !== null &&
      (!Number.isInteger(parsedConcurrency) || parsedConcurrency < 1 || parsedConcurrency > 16)
    ) {
      return toast("并发上限必须是 1~16 之间的整数", "error");
    }
    setSaving(true);
    try {
      if (channel) {
        await api.channels.update(channel.id, {
          name: name.trim(),
          protocol,
          base_url: baseUrl.trim(),
          note,
          enabled,
          max_concurrency: parsedConcurrency,
        });
        await onSaved();
      } else {
        const keys = keysText
          .split(/\r?\n|,/)
          .map((line) => line.trim())
          .filter(Boolean)
          .map((secret, index) => ({ label: `密钥 ${index + 1}`, secret }));
        const created = await api.channels.create({
          name: name.trim(),
          protocol,
          base_url: baseUrl.trim(),
          note,
          enabled,
          max_concurrency: parsedConcurrency,
          keys,
        });
        await onSaved(created.id);
      }
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={channel ? "编辑服务渠道" : "接入服务"}
      subtitle="密钥只保存在本机，并使用 Fernet 加密存储"
      onClose={onClose}
      width={640}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={saving} onClick={() => void save()}>
            保存
          </Button>
        </>
      }
    >
      {!channel && (
        <div className="protocol-grid">
          {protocols.map((item) => (
            <button
              key={item.id}
              className={`protocol-option ${protocol === item.id ? "is-active" : ""}`}
              onClick={() => pickProtocol(item)}
            >
              <strong>{item.label}</strong>
              <em>{item.about}</em>
            </button>
          ))}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
        <Field label="渠道名称">
          <input className="input" value={name} onChange={(event) => setName(event.target.value)} placeholder="例如 云雾中转站" />
        </Field>
        <Field label="协议">
          <select className="select" value={protocol} onChange={(event) => setProtocol(event.target.value)}>
            {protocols.map((item) => (
              <option key={item.id} value={item.id}>
                {item.label}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <Field
        label="服务地址"
        hint={
          protocol === "mock"
            ? "演示渠道不需要地址"
            : protocol === "comfyui"
              ? "原版 ComfyUI 服务地址，默认 http://127.0.0.1:8188"
              : "包含 /v1 等版本前缀"
        }
      >
        <input
          className="input"
          value={baseUrl}
          onChange={(event) => setBaseUrl(event.target.value)}
          placeholder={doc?.base_url || "https://your-gateway.example.com/v1"}
          disabled={protocol === "mock"}
        />
      </Field>

      {!channel && protocol !== "mock" && (
        <Field
          label={protocol === "comfyui" ? "API Key（可选）" : "API Key"}
          hint={
            protocol === "comfyui"
              ? "本机 ComfyUI 默认无需密钥，直接留空；如挂在鉴权反代后可填写"
              : "每行一个，可一次粘贴多个密钥组成密钥池"
          }
        >
          <textarea
            className="textarea"
            rows={protocol === "comfyui" ? 2 : 3}
            value={keysText}
            onChange={(event) => setKeysText(event.target.value)}
            placeholder={protocol === "comfyui" ? "无需密钥可留空" : "sk-xxxx\nsk-yyyy"}
          />
        </Field>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 180px", gap: 12 }}>
        <Field label="备注">
          <input className="input" value={note} onChange={(event) => setNote(event.target.value)} placeholder="用途、计费方式等" />
        </Field>
        <Field
          label="并发上限（可选）"
          hint={protocol === "comfyui" ? "ComfyUI 默认 1（串行防爆显存）" : "留空跟随全局设置"}
        >
          <input
            className="input"
            type="number"
            min={1}
            max={16}
            value={maxConcurrency}
            onChange={(event) => setMaxConcurrency(event.target.value)}
            placeholder={protocol === "comfyui" ? "1" : "默认"}
            disabled={protocol === "mock"}
          />
        </Field>
      </div>

      <div className="row">
        <Toggle checked={enabled} onChange={setEnabled} label="启用渠道" />
        <span className="muted" style={{ fontSize: 12 }}>
          启用该渠道
        </span>
        {doc?.docs && (
          <a className="btn btn-ghost btn-sm" href={doc.docs} target="_blank" rel="noreferrer" style={{ marginLeft: "auto" }}>
            接口文档
          </a>
        )}
      </div>
    </Modal>
  );
}

function KeysModal({
  channel,
  onClose,
  onChanged,
}: {
  channel: Channel | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [label, setLabel] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);

  if (!channel) return null;

  const add = async () => {
    if (!secret.trim()) return toast("请粘贴密钥", "error");
    setBusy(true);
    try {
      await api.channels.addKey(channel.id, { label: label.trim() || "新密钥", secret: secret.trim() });
      setSecret("");
      setLabel("");
      await onChanged();
      toast("密钥已加密保存", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: string) => {
    try {
      await api.channels.removeKey(channel.id, id);
      await onChanged();
      toast("已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const reset = async (id: string) => {
    try {
      await api.channels.resetKey(channel.id, id);
      await onChanged();
      toast("状态已重置", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "重置失败", "error");
    }
  };

  return (
    <Modal open title={`密钥池 · ${channel.name}`} subtitle="密钥用于分摊任务；401/429 时冷却，下次任务换用，当次不重试" onClose={onClose} width={560}>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {channel.keys.map((key) => (
          <div className="key-row" key={key.id} style={{ padding: "9px 11px" }}>
            <span className={`key-dot ${key.status === "ok" ? "ok" : key.status === "error" ? "error" : ""}`} />
            <span className="key-label">{key.label}</span>
            <span className="key-mask">{key.masked}</span>
            {key.status === "error" && <span className="badge badge-error">异常</span>}
            <IconButton label="重置状态" onClick={() => void reset(key.id)}>
              <RefreshCw size={14} />
            </IconButton>
            <IconButton label="删除密钥" onClick={() => void remove(key.id)}>
              <Trash2 size={14} />
            </IconButton>
          </div>
        ))}
        {channel.keys.length === 0 && <p className="faint">还没有密钥。</p>}
      </div>

      <div className="divider" />

      <div style={{ display: "grid", gridTemplateColumns: "160px 1fr auto", gap: 8, alignItems: "end" }}>
        <Field label="标签">
          <input className="input" value={label} onChange={(event) => setLabel(event.target.value)} placeholder="主账号" />
        </Field>
        <Field label="新密钥">
          <input
            className="input"
            type="password"
            value={secret}
            onChange={(event) => setSecret(event.target.value)}
            placeholder="粘贴 API Key"
          />
        </Field>
        <Button variant="primary" loading={busy} onClick={() => void add()}>
          添加
        </Button>
      </div>
      <p className="hint-block">密钥不会回传浏览器，页面只显示前后各四位。401/429 的密钥会冷却，下一次任务自动换用同渠道其他密钥；当次任务失败，5xx 与超时也不重试。</p>
    </Modal>
  );
}

function ModelModal({
  open,
  model,
  defaultChannelId,
  channels,
  protocols,
  onClose,
  onSaved,
}: {
  open: boolean;
  model?: Model;
  defaultChannelId?: string;
  channels: Channel[];
  protocols: ProtocolDoc[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [form, setForm] = useState<ModelPayload>(EMPTY_MODEL);
  const [saving, setSaving] = useState(false);
  const [aspectText, setAspectText] = useState("1:1, 3:4, 16:9");
  const [durationText, setDurationText] = useState("5, 8");
  const [resolutionText, setResolutionText] = useState("720p, 1080p");
  const [discover, setDiscover] = useState<{ channel: string; models: string[] } | null>(null);
  const [overridesText, setOverridesText] = useState("{}");
  const [responseFormat, setResponseFormat] = useState<"url" | "b64_json">("url");
  const workflowFileRef = useRef<HTMLInputElement | null>(null);

  const channel = channels.find((item) => item.id === form.channel_id);
  const doc = protocols.find((item) => item.id === channel?.protocol);

  useEffect(() => {
    if (!open) return;
    if (model) {
      setForm({
        name: model.name,
        modality: model.modality,
        channel_id: model.channel_id,
        upstream_model: model.upstream_model,
        description: model.description,
        enabled: model.enabled,
        caps: { ...model.caps },
        params: { ...model.params },
        price: { ...model.price },
        overrides: model.overrides ?? {},
      });
      setAspectText((model.params.aspect_ratio ?? []).join(", "));
      setDurationText((model.params.duration ?? []).join(", "));
      setResolutionText((model.params.resolution ?? []).join(", "));
      setOverridesText(JSON.stringify(model.overrides ?? {}, null, 2));
      setResponseFormat(model.overrides?.response_format === "b64_json" ? "b64_json" : "url");
    } else {
      const target =
        (defaultChannelId ? channels.find((item) => item.id === defaultChannelId) : undefined) ??
        channels[0];
      setForm({
        ...EMPTY_MODEL,
        channel_id: target?.id ?? "",
        modality: modalityForProtocol(target?.protocol),
        overrides: {},
      });
      setAspectText("1:1, 3:4, 16:9");
      setDurationText("5, 8");
      setResolutionText("720p, 1080p");
      setOverridesText("{}");
      setResponseFormat("url");
    }
    setDiscover(null);
    // Intentionally omit `channels` so background refreshes don't wipe unsaved form edits while open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, model?.id, defaultChannelId]);

  useEffect(() => {
    if (!open || model) return;
    if (
      (channel?.protocol === "generic" || channel?.protocol === "comfyui") &&
      Object.keys(form.overrides ?? {}).length === 0 &&
      doc?.template
    ) {
      const text = JSON.stringify(doc.template, null, 2);
      setOverridesText(text);
      setForm((current) => ({ ...current, overrides: doc.template as Record<string, unknown> }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channel?.protocol, open]);

  const handleImportComfyWorkflow = async (file: File | undefined) => {
    if (!file) return;
    try {
      const raw = await file.text();
      const parsed = JSON.parse(raw);
      if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        return toast("工作流文件必须是 JSON 对象", "error");
      }
      if (Array.isArray((parsed as Record<string, unknown>).nodes)) {
        return toast("检测到界面格式工作流，请在 ComfyUI 选择「导出 (API)」(API Format) 后再导入", "error");
      }
      let nextOverrides: Record<string, unknown>;
      if (
        typeof (parsed as Record<string, unknown>).comfyui === "object" &&
        (parsed as Record<string, unknown>).comfyui !== null
      ) {
        nextOverrides = parsed as Record<string, unknown>;
      } else if (typeof (parsed as Record<string, unknown>).workflow === "object") {
        nextOverrides = { comfyui: parsed };
      } else {
        let existingComfy: Record<string, unknown> = {};
        try {
          const cur = JSON.parse(overridesText);
          if (cur && typeof cur.comfyui === "object" && cur.comfyui !== null) {
            existingComfy = { ...(cur.comfyui as Record<string, unknown>) };
          }
        } catch {
          /* ignore */
        }
        nextOverrides = {
          comfyui: {
            align: 32,
            poll_interval: 2.0,
            free_memory_on_switch: true,
            ...existingComfy,
            workflow: parsed,
          },
        };
      }
      setOverridesText(JSON.stringify(nextOverrides, null, 2));
      setForm((current) => ({ ...current, overrides: nextOverrides }));
      toast("已导入 ComfyUI 工作流模板（请确认 {{prompt}} 等占位符或 bindings）", "success");
    } catch {
      toast("无法解析所选 JSON 文件", "error");
    } finally {
      if (workflowFileRef.current) workflowFileRef.current.value = "";
    }
  };

  const params = useMemo(() => {
    const next: Record<string, string[]> = {};
    const split = (text: string) => text.split(/[,，\s]+/).map((item) => item.trim()).filter(Boolean);
    if (form.modality === "image") {
      return next;
    } else {
      if (durationText.trim()) next.duration = split(durationText);
      if (resolutionText.trim()) next.resolution = split(resolutionText);
      if (aspectText.trim()) next.aspect_ratio = split(aspectText);
    }
    return next;
  }, [form.modality, aspectText, durationText, resolutionText]);

  const runDiscover = async () => {
    if (!form.channel_id) return;
    try {
      const result = await api.channels.discover(form.channel_id);
      setDiscover({ channel: form.channel_id, models: result.models });
      toast(result.message, result.ok ? "success" : "error");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "读取失败", "error");
    }
  };

  const save = async () => {
    if (!form.name.trim()) return toast("填写模型名称", "error");
    if (!form.channel_id) return toast("选择所属渠道", "error");
    if (!form.upstream_model.trim()) return toast("填写上游模型名", "error");
    let overrides: Record<string, unknown> = {};
    if (overridesText.trim()) {
      try {
        const parsed = JSON.parse(overridesText);
        if (typeof parsed !== "object" || Array.isArray(parsed) || parsed === null) {
          return toast("自定义模板必须是 JSON 对象", "error");
        }
        overrides = parsed as Record<string, unknown>;
      } catch {
        return toast("自定义模板不是合法 JSON", "error");
      }
    }
    setSaving(true);
    try {
      if (channel?.protocol === "openai_image") {
        overrides = { ...overrides, response_format: responseFormat };
      }
      const payload: ModelPayload = {
        ...form,
        params,
        overrides,
        name: form.name.trim(),
        upstream_model: form.upstream_model.trim(),
      };
      if (model) await api.models.update(model.id, payload);
      else await api.models.create(payload);
      await onSaved();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={model ? "编辑模型" : "添加模型"}
      subtitle="一个模型 = 一个厂商 + 一个上游模型名；不会与其他厂商的同名模型合并"
      onClose={onClose}
      width={720}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={saving} onClick={() => void save()}>
            保存模型
          </Button>
        </>
      }
    >
      <div style={{ display: "grid", gridTemplateColumns: "1.3fr 1fr 100px", gap: 12 }}>
        <Field label="显示名称" hint="创作台下拉里看到的名称">
          <input
            className="input"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
            placeholder="例如 A厂 · a 模型"
          />
        </Field>
        <Field label="类型">
          <select
            className="select"
            value={form.modality}
            onChange={(event) => setForm({ ...form, modality: event.target.value as Modality })}
          >
            <option value="image">图像</option>
            <option value="video">视频</option>
            <option value="audio">配音 / TTS</option>
          </select>
        </Field>
        <Field label="启用">
          <div style={{ height: 34, display: "flex", alignItems: "center" }}>
            <Toggle checked={form.enabled} onChange={(enabled) => setForm({ ...form, enabled })} />
          </div>
        </Field>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.3fr auto", gap: 12, alignItems: "end" }}>
        <Field label="所属渠道（厂商）">
          <select
            className="select"
            value={form.channel_id}
            onChange={(event) => setForm({ ...form, channel_id: event.target.value })}
          >
            <option value="">选择渠道</option>
            {channels.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="上游模型名"
          hint={
            channel?.protocol === "comfyui"
              ? "本机模型文件名（对应 {{model}}），可点右侧「读取列表」扫描"
              : "站点文档里的 model id"
          }
        >
          <input
            className="input"
            list="discovered-models"
            value={form.upstream_model}
            onChange={(event) => setForm({ ...form, upstream_model: event.target.value })}
            placeholder={
              channel?.protocol === "comfyui"
                ? "z_image_turbo_int8_convrot.safetensors / Wan2.2-TI2V-5B-Q6_K.gguf"
                : "gpt-image-1 / gemini-2.5-flash-image"
            }
          />
          <datalist id="discovered-models">
            {(discover?.channel === form.channel_id ? discover.models : []).map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </Field>
        <Button variant="soft" icon={<RefreshCw size={14} />} onClick={() => void runDiscover()} disabled={!form.channel_id}>
          读取列表
        </Button>
      </div>

      <Field label="描述" hint="显示在创作台的参数面板">
        <input
          className="input"
          value={form.description}
          onChange={(event) => setForm({ ...form, description: event.target.value })}
          placeholder="例如 4K 细节，适合角色设定"
        />
      </Field>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
        <Field label="参考图上限">
          <input
            className="input"
            type="number"
            min={0}
            max={16}
            value={form.caps.max_refs}
            onChange={(event) =>
              setForm({ ...form, caps: { ...form.caps, max_refs: Number(event.target.value) } })
            }
          />
        </Field>
        <Field label={form.modality === "video" ? "单次数量（视频固定 1）" : "单次最多张数"}>
          <input
            className="input"
            type="number"
            min={1}
            max={16}
            value={form.caps.max_count}
            onChange={(event) =>
              setForm({ ...form, caps: { ...form.caps, max_count: Number(event.target.value) } })
            }
          />
        </Field>
      </div>

      <div>
        <div className="field-label" style={{ marginBottom: 7 }}>
          支持能力
        </div>
        <div className="check-grid">
          {FEATURES.map((feature) => {
            const on = form.caps.features.includes(feature.id);
            return (
              <label className={`check-pill ${on ? "is-on" : ""}`} key={feature.id}>
                <input
                  type="checkbox"
                  checked={on}
                  onChange={() =>
                    setForm({
                      ...form,
                      caps: {
                        ...form.caps,
                        features: on
                          ? form.caps.features.filter((item) => item !== feature.id)
                          : [...form.caps.features, feature.id],
                      },
                    })
                  }
                />
                {feature.label}
              </label>
            );
          })}
        </div>
      </div>

      {form.modality === "image" ? (
        <p className="hint-block">
          画幅（1:1 / 4:3 / 3:4 / 16:9 / 9:16）与清晰度（1K / 2K / 4K）在创作台统一选择，这里无需配置尺寸。
        </p>
      ) : form.modality === "audio" ? (
        <p className="hint-block">
          配音 / TTS 模型可在「导演台 → 项目角色档案」中绑定各角色专属音色与语速，并对分镜对白一键合成配音入轨。
        </p>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
          <Field label="可选时长（秒）">
            <input className="input" value={durationText} onChange={(event) => setDurationText(event.target.value)} />
          </Field>
          <Field label="可选分辨率">
            <input className="input" value={resolutionText} onChange={(event) => setResolutionText(event.target.value)} />
          </Field>
          <Field label="可选画幅">
            <input className="input" value={aspectText} onChange={(event) => setAspectText(event.target.value)} placeholder="16:9, 9:16, 1:1" />
          </Field>
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
        <Field label="计费方式">
          <select
            className="select"
            value={form.price.mode}
            onChange={(event) =>
              setForm({ ...form, price: { ...form.price, mode: event.target.value as ModelPayload["price"]["mode"] } })
            }
          >
            <option value="per_image">每张</option>
            <option value="per_request">每次</option>
            <option value="per_second">每秒</option>
            <option value="per_1k_chars">每千字</option>
            <option value="unconfigured">不计价</option>
          </select>
        </Field>
        <Field label="单价">
          <input
            className="input"
            type="number"
            step="0.001"
            value={form.price.amount}
            onChange={(event) => setForm({ ...form, price: { ...form.price, amount: Number(event.target.value) } })}
          />
        </Field>
        <Field label="货币">
          <select
            className="select"
            value={form.price.currency}
            onChange={(event) => setForm({ ...form, price: { ...form.price, currency: event.target.value } })}
          >
            <option value="CNY">CNY</option>
            <option value="USD">USD</option>
          </select>
        </Field>
      </div>

      {channel?.protocol === "openai_image" && (
        <Field label="返回格式" hint="多数中转站只支持 URL；官方 OpenAI 两种都支持">
          <select
            className="select"
            value={responseFormat}
            onChange={(event) => setResponseFormat(event.target.value as "url" | "b64_json")}
          >
            <option value="url">URL（推荐）</option>
            <option value="b64_json">base64（b64_json）</option>
          </select>
        </Field>
      )}

      {(channel?.protocol === "generic" ||
        channel?.protocol === "comfyui" ||
        Object.keys(form.overrides ?? {}).length > 0) && (
        <Field
          label={
            channel?.protocol === "comfyui"
              ? "ComfyUI 工作流模板（API Format JSON）"
              : "自定义接口模板（JSON）"
          }
          hint={
            channel?.protocol === "comfyui"
              ? "支持导入 ComfyUI「导出 (API)」JSON；占位符：{{prompt}} {{negative}} {{width}} {{height}} {{seed}} {{frames}} {{fps}} {{batch_size}} {{model}} {{first_frame}}"
              : "仅自定义 JSON 渠道需要"
          }
        >
          {channel?.protocol === "comfyui" && (
            <div className="row" style={{ marginBottom: 6 }}>
              <input
                ref={workflowFileRef}
                type="file"
                accept=".json,application/json"
                style={{ display: "none" }}
                onChange={(event) => void handleImportComfyWorkflow(event.target.files?.[0])}
              />
              <Button
                type="button"
                size="sm"
                variant="soft"
                icon={<Upload size={13} />}
                onClick={() => workflowFileRef.current?.click()}
              >
                导入 ComfyUI API 工作流 JSON
              </Button>
            </div>
          )}
          <textarea
            className="textarea code-textarea"
            rows={channel?.protocol === "comfyui" ? 10 : 8}
            value={overridesText}
            onChange={(event) => setOverridesText(event.target.value)}
            spellCheck={false}
          />
        </Field>
      )}

      <p className="hint-block">
        这个模型只走「{channel?.name || "所选渠道"}」：失败直接失败，不会自动切到别家，也不会在同一任务里换 Key 重发。401/429 的 Key 会冷却，下一次任务换用同渠道其他 Key。
      </p>
    </Modal>
  );
}
