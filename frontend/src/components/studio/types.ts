import type { Asset, Job, JobAsset } from "../../lib/types";

export interface RefSlot {
  key: string;
  role: string;
  name: string;
  thumb: string;
  asset_id?: string;
  library_id?: string;
  variant?: "base" | "depth";
  group_key?: string;
  gender?: string;
}

export const ROLE_ORDER = ["character", "costume", "pose", "style", "reference"];
export const ACTIVE_JOBS_KEY = "of.activeJobIds";

export function refFullUrl(ref: RefSlot): string {
  if (ref.library_id) {
    const query = ref.variant === "depth" ? "?variant=depth" : "";
    return `/api/library/${ref.library_id}/file${query}`;
  }
  if (ref.asset_id) return `/api/assets/${ref.asset_id}/file`;
  return ref.thumb;
}

export function roleFromLibraryKind(kind: string | undefined, fallback: string): string {
  if (kind === "portrait") return "character";
  if (kind && ROLE_ORDER.includes(kind)) return kind;
  return fallback;
}

export function isTerminal(status: string): boolean {
  return ["succeeded", "failed", "canceled", "uncertain"].includes(status);
}

export function statusLabel(status: Job["status"]): string {
  return (
    {
      queued: "排队中",
      submitting: "提交中",
      running: "生成中",
      succeeded: "完成",
      failed: "失败",
      canceled: "已取消",
      uncertain: "待核对",
    } as const
  )[status];
}

export function hasAssetRefs(asset: JobAsset | Asset): boolean {
  const meta = (asset as Asset).meta ?? asset.meta ?? {};
  if (typeof meta.refs === "number") return meta.refs > 0;
  if (Array.isArray(meta.refs_snapshot)) return meta.refs_snapshot.length > 0;
  return false;
}
