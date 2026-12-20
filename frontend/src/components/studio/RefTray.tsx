import type { RefObject } from "react";
import {
  Combine,
  ImagePlus,
  Images,
  Link2,
  Lock,
  Plus,
  Shirt,
  Shuffle,
  Sparkles,
  Unlock,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { Button } from "../ui";
import { ROLE_ORDER, type RefSlot } from "./types";

interface Props {
  modality: "image" | "video";
  maxRefs: number;
  refs: RefSlot[];
  slots: { id: string; name: string; hint: string }[];
  locks: Record<string, boolean>;
  randomBusy: boolean;
  fileInput: RefObject<HTMLInputElement | null>;
  onUpload: (files: FileList | null) => void;
  onOpenPicker: () => void;
  onOpenAssetPicker?: () => void;
  onOpenUrl: () => void;
  onOpenCostume: () => void;
  onOpenComposite: () => void;
  onRandomize: () => void;
  onCompilePrompt: () => void;
  onPreview: (ref: RefSlot) => void;
  onChangeRole: (key: string, role: string) => void;
  onToggleLock: (role: string) => void;
  onRemove: (key: string) => void;
}

export default function RefTray({
  modality,
  maxRefs,
  refs,
  slots,
  locks,
  randomBusy,
  fileInput,
  onUpload,
  onOpenPicker,
  onOpenAssetPicker,
  onOpenUrl,
  onOpenCostume,
  onOpenComposite,
  onRandomize,
  onCompilePrompt,
  onPreview,
  onChangeRole,
  onToggleLock,
  onRemove,
}: Props) {
  return (
    <div className="composer-refs">
      <div className="composer-refs-head">
        <div className="composer-refs-title">
          <Images size={14} />
          <span>参考图</span>
          <span className="composer-refs-count">
            {refs.length}/{maxRefs}
          </span>
        </div>
        <div className="composer-refs-actions">
          <Button
            size="sm"
            variant="outline"
            icon={<Upload size={13} />}
            onClick={() => fileInput.current?.click()}
          >
            上传
          </Button>
          <Button
            size="sm"
            variant="outline"
            icon={<Images size={13} />}
            onClick={onOpenPicker}
          >
            参考库
          </Button>
          {onOpenAssetPicker && (
            <Button
              size="sm"
              variant="outline"
              icon={<Sparkles size={13} />}
              onClick={onOpenAssetPicker}
              title="从已生成的作品中选择参考图"
            >
              作品库
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            icon={<Link2 size={13} />}
            onClick={onOpenUrl}
            title="从图片 URL 添加参考"
          >
            URL
          </Button>
          {modality === "image" && (
            <Button
              size="sm"
              variant="outline"
              icon={<Shirt size={13} />}
              onClick={onOpenCostume}
              title="从穿搭照片提取服装单品"
            >
              提取服饰
            </Button>
          )}
          <Button
            size="sm"
            variant="outline"
            icon={<Combine size={13} />}
            onClick={onOpenComposite}
            disabled={refs.length < 2}
            title="把多张参考合成一张"
          >
            合成参考
          </Button>
          <Button
            size="sm"
            variant="outline"
            icon={<Shuffle size={13} />}
            onClick={onRandomize}
            loading={randomBusy}
            title="随机搭配姿势、服装、人像；锁定的槽位不变"
          >
            随机搭配
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<Wand2 size={13} />}
            onClick={onCompilePrompt}
            disabled={!refs.length}
            title="给每张参考图指定角色并编排进提示词"
          >
            编排提示词
          </Button>
        </div>
      </div>

      <div className="composer-refs-body">
        {refs.length === 0 ? (
          <div
            className="composer-refs-empty"
            onClick={() => fileInput.current?.click()}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              event.preventDefault();
              if (event.dataTransfer.files?.length) {
                onUpload(event.dataTransfer.files);
              }
            }}
          >
            <ImagePlus size={16} style={{ color: "var(--faint)" }} />
            <span>点击上传或拖入参考图，也可从参考库选择（支持指定人物、服装、姿势、风格）</span>
          </div>
        ) : (
          <div className="composer-refs-list">
            {refs.map((ref) => (
              <div className="composer-ref-card" key={ref.key}>
                <button
                  type="button"
                  className="ref-open"
                  title="查看大图"
                  onClick={() => onPreview(ref)}
                >
                  <img className="ref-thumb" src={ref.thumb} alt={ref.name} loading="lazy" />
                </button>
                <div className="composer-ref-meta">
                  <select
                    className="ref-role"
                    value={ref.role}
                    onChange={(event) => onChangeRole(ref.key, event.target.value)}
                  >
                    {ROLE_ORDER.map((role) => (
                      <option key={role} value={role}>
                        {slots.find((item) => item.id === role)?.name ?? role}
                      </option>
                    ))}
                  </select>
                  <span className="ref-name" title={ref.name}>
                    {ref.name}
                  </span>
                </div>
                <button
                  type="button"
                  className={`ref-lock ${locks[ref.role] ? "is-on" : ""}`}
                  onClick={() => onToggleLock(ref.role)}
                  title={locks[ref.role] ? "解锁槽位" : "锁定槽位（随机搭配时不变）"}
                >
                  {locks[ref.role] ? <Lock size={11} /> : <Unlock size={11} />}
                </button>
                <button
                  type="button"
                  className="composer-ref-remove"
                  onClick={() => onRemove(ref.key)}
                  title="移除"
                >
                  <X size={12} />
                </button>
              </div>
            ))}

            {refs.length < maxRefs && (
              <button
                type="button"
                className="composer-ref-add"
                onClick={() => fileInput.current?.click()}
                title="添加更多参考图"
              >
                <Plus size={14} />
                <span>添加</span>
              </button>
            )}
          </div>
        )}
      </div>

      <input
        ref={fileInput}
        type="file"
        accept="image/*"
        multiple
        hidden
        onChange={(event) => onUpload(event.target.files)}
      />
    </div>
  );
}
