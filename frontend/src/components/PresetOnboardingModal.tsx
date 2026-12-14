import { useEffect, useState } from "react";
import { Check, ExternalLink, Sparkles, Zap } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { money } from "../lib/hooks";
import { useStore } from "../lib/store";
import type { VendorPreset } from "../lib/types";
import { Badge, Button, Field, Modal } from "./ui";

export default function PresetOnboardingModal({
  open,
  presets,
  onClose,
  onCreated,
}: {
  open: boolean;
  presets: VendorPreset[];
  onClose: () => void;
  onCreated: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [presetId, setPresetId] = useState("");
  const [name, setName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [keysText, setKeysText] = useState("");
  const [note, setNote] = useState("");
  const [selectedModels, setSelectedModels] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);

  const activePreset = presets.find((item) => item.id === presetId) ?? presets[0] ?? null;

  const applyPreset = (preset: VendorPreset) => {
    setPresetId(preset.id);
    setName(preset.name);
    setBaseUrl(preset.base_url);
    setNote("");
    setSelectedModels(
      preset.models.filter((item) => item.default_selected).map((item) => item.key),
    );
  };

  useEffect(() => {
    if (!open || presets.length === 0) return;
    setKeysText("");
    applyPreset(presets[0]);
  }, [open, presets]);

  const toggleModel = (key: string) => {
    setSelectedModels((current) =>
      current.includes(key) ? current.filter((item) => item !== key) : [...current, key],
    );
  };

  const submit = async () => {
    if (!activePreset) return;
    if (!name.trim()) {
      toast("请填写渠道名称", "error");
      return;
    }
    if (!baseUrl.trim()) {
      toast("请填写服务地址", "error");
      return;
    }
    const keys = keysText
      .split(/\r?\n|,/)
      .map((line) => line.trim())
      .filter(Boolean)
      .map((secret, index) => ({ label: `密钥 ${index + 1}`, secret }));

    setSaving(true);
    try {
      const result = await api.channels.createFromPreset({
        preset_id: activePreset.id,
        name: name.trim(),
        base_url: baseUrl.trim(),
        note: note.trim(),
        keys,
        model_keys: selectedModels,
      });
      toast(
        result.created_models > 0
          ? `已接入「${result.channel.name}」并开通 ${result.created_models} 个模型`
          : `已接入渠道「${result.channel.name}」`,
        "success",
      );
      await onCreated();
      onClose();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "接入失败", "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="一键接入厂商"
      subtitle="自动预填协议、地址与推荐模型；每个模型仍严格绑定单渠道，失败不跨厂商兜底"
      onClose={onClose}
      width={780}
      footer={
        <>
          {activePreset?.docs && (
            <a
              className="btn btn-ghost btn-sm"
              href={activePreset.docs}
              target="_blank"
              rel="noreferrer"
              style={{ marginRight: "auto" }}
            >
              <ExternalLink size={13} /> 官方文档
            </a>
          )}
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button
            variant="primary"
            icon={<Zap size={15} />}
            loading={saving}
            disabled={!activePreset}
            onClick={() => void submit()}
          >
            一键接入（{selectedModels.length} 个模型）
          </Button>
        </>
      }
    >
      <div className="preset-grid">
        {presets.map((preset) => {
          const active = activePreset?.id === preset.id;
          return (
            <button
              type="button"
              key={preset.id}
              className={`preset-card ${active ? "is-active" : ""}`}
              onClick={() => applyPreset(preset)}
            >
              <div className="preset-card-head">
                <strong>{preset.name}</strong>
                <Badge tone={active ? "accent" : "neutral"}>{preset.badge}</Badge>
              </div>
              <p>{preset.summary}</p>
            </button>
          );
        })}
      </div>

      {activePreset && (
        <div className="preset-form">
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1.4fr", gap: 12 }}>
            <Field label="渠道名称">
              <input
                className="input"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder={activePreset.name}
              />
            </Field>
            <Field
              label="服务地址"
              hint={
                activePreset.max_concurrency
                  ? `协议：${activePreset.protocol} · 默认并发上限 ${activePreset.max_concurrency}（串行防爆显存）`
                  : `协议：${activePreset.protocol}`
              }
            >
              <input
                className="input"
                value={baseUrl}
                onChange={(event) => setBaseUrl(event.target.value)}
                placeholder={activePreset.base_url}
              />
            </Field>
          </div>

          <Field
            label={activePreset.needs_key ? "API Key" : "API Key（可选）"}
            hint={
              activePreset.needs_key
                ? "每行一个，可一次粘贴多个密钥组成密钥池；留空也可稍后在「密钥」里补填"
                : activePreset.key_hint || "本地无鉴权服务可直接留空"
            }
          >
            <textarea
              className="textarea"
              rows={2}
              value={keysText}
              onChange={(event) => setKeysText(event.target.value)}
              placeholder={activePreset.key_hint || "sk-..."}
            />
          </Field>

          <Field
            label={`同步开通推荐模型（已选 ${selectedModels.length}/${activePreset.models.length}）`}
            hint="创建后每条模型都可以独立修改名称、能力与价格"
          >
            <div className="preset-models">
              {activePreset.models.map((item) => {
                const checked = selectedModels.includes(item.key);
                return (
                  <button
                    type="button"
                    key={item.key}
                    className={`preset-model-row ${checked ? "is-active" : ""}`}
                    onClick={() => toggleModel(item.key)}
                  >
                    <span className={`preset-check ${checked ? "is-checked" : ""}`}>
                      {checked ? <Check size={12} /> : null}
                    </span>
                    <div className="preset-model-main">
                      <div className="preset-model-title">
                        <strong>{item.name}</strong>
                        <code>{item.upstream_model}</code>
                        <Badge tone={item.modality === "video" ? "accent" : item.modality === "audio" ? "ok" : "neutral"}>
                          {item.modality === "video" ? "视频" : item.modality === "audio" ? "配音" : "图像"}
                        </Badge>
                      </div>
                      <span className="preset-model-desc">{item.description}</span>
                    </div>
                    <div className="preset-model-meta">
                      {item.caps.max_refs > 0 && (
                        <Badge>
                          <Sparkles size={10} /> 参考 ≤ {item.caps.max_refs}
                        </Badge>
                      )}
                      {item.price.mode !== "unconfigured" && (
                        <span className="faint" style={{ fontSize: 11 }}>
                          {item.price.amount > 0
                            ? `${money(item.price.amount, item.price.currency)}${
                                item.price.mode === "per_second"
                                  ? "/秒"
                                  : item.price.mode === "per_1k_chars"
                                    ? "/千字"
                                    : "/张"
                              }`
                            : "本地免费"}
                        </span>
                      )}
                    </div>
                  </button>
                );
              })}
            </div>
          </Field>

          <Field label="备注（可选）">
            <input
              className="input"
              value={note}
              onChange={(event) => setNote(event.target.value)}
              placeholder="账号来源、额度提醒等"
            />
          </Field>
        </div>
      )}
    </Modal>
  );
}
