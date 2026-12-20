import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  BookOpen,
  ChevronDown,
  Clapperboard,
  Download,
  GitCompare,
  ImagePlus,
  Palette,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import { money, useEsc, useInterval, usePersistentState } from "../lib/hooks";
import type { Asset, Job, JobAsset, LibraryItem, RefInput } from "../lib/types";
import CompareModal, { type CompareSource } from "../components/CompareModal";
import CompositeRefModal from "../components/CompositeRefModal";
import CostumeExtractModal from "../components/CostumeExtractModal";
import CharacterToolsModal from "../components/CharacterToolsModal";
import GridSplitModal from "../components/GridSplitModal";
import InpaintModal from "../components/InpaintModal";
import MatrixModal from "../components/MatrixModal";
import PromptLibraryDrawer from "../components/PromptLibraryDrawer";
import EnhanceModal from "../components/EnhanceModal";
import RefineModal from "../components/RefineModal";
import JobRow from "../components/studio/JobRow";
import RefPickerModal from "../components/studio/RefPickerModal";
import RefTray from "../components/studio/RefTray";
import ResultTile from "../components/studio/ResultTile";
import StudioLightbox from "../components/studio/StudioLightbox";
import {
  ACTIVE_JOBS_KEY,
  isTerminal,
  refFullUrl,
  roleFromLibraryKind,
  type RefSlot,
} from "../components/studio/types";
import { Badge, Button, EmptyState, Modal, Segmented } from "../components/ui";

interface Props {
  onGoModels: () => void;
}

interface DraftPayload {
  prompt?: string;
  negative?: string;
  model_id?: string | null;
  params?: Record<string, unknown>;
  refs?: { asset_id?: string; role?: string; name?: string }[];
}

export default function Studio({ onGoModels }: Props) {
  const {
    catalog,
    models,
    projects,
    activeProjectId,
    setActiveProjectId,
    refreshProjects,
    settings,
    refreshActiveJobs,
    toast,
  } = useStore();
  const [folderId, setFolderId] = useState("");
  const [modality, setModality] = usePersistentState<"image" | "video">("of.modality", "image");
  const [selectedModels, setSelectedModels] = usePersistentState<Record<"image" | "video", string>>(
    "of.modelIds",
    { image: "", video: "" },
  );
  const modelId = selectedModels[modality] ?? "";
  const setModelIdFor = useCallback(
    (targetModality: "image" | "video", id: string) => {
      setSelectedModels((current) =>
        current[targetModality] === id ? current : { ...current, [targetModality]: id },
      );
    },
    [setSelectedModels],
  );
  const setModelId = useCallback(
    (id: string) => setModelIdFor(modality, id),
    [modality, setModelIdFor],
  );
  const [prompt, setPrompt] = usePersistentState("of.prompt", "");
  const [negative, setNegative] = usePersistentState("of.negative", "");
  const [negativeOpen, setNegativeOpen] = useState(false);
  const [style, setStyle] = usePersistentState("of.style", "none");
  const [count, setCount] = usePersistentState("of.count", 1);
  const [aspect, setAspect] = usePersistentState("of.aspect", "1:1");
  const [duration, setDuration] = usePersistentState("of.duration", "5");
  const [resolution, setResolution] = usePersistentState("of.resolution", "1K");
  const [videoResolution, setVideoResolution] = usePersistentState("of.vres", "720p");
  const [seed, setSeed] = useState("");
  const [refs, setRefs] = usePersistentState<RefSlot[]>("of.refs", []);
  const [recentOpen, setRecentOpen] = usePersistentState<boolean>("of.studioRecentOpen", true);
  const [menuOpen, setMenuOpen] = useState(false);
  useEsc(() => setMenuOpen(false), menuOpen);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerSource, setPickerSource] = useState<"library" | "assets">("library");
  const [submitting, setSubmitting] = useState(false);
  const [sessionAssets, setSessionAssets] = useState<JobAsset[]>([]);
  const [activeJobs, setActiveJobs] = useState<Job[]>([]);
  const [jobsRestored, setJobsRestored] = useState(false);
  const [recent, setRecent] = useState<Asset[]>([]);
  const [lightbox, setLightbox] = useState<JobAsset | Asset | null>(null);
  const [refPreview, setRefPreview] = useState<RefSlot | null>(null);
  useEsc(() => setRefPreview(null), Boolean(refPreview));
  const [compare, setCompare] = useState<{
    left: CompareSource;
    right: CompareSource;
    alternatives?: CompareSource[];
    mode: "fidelity" | "selection";
  } | null>(null);
  const [urlOpen, setUrlOpen] = useState(false);
  const [urlValue, setUrlValue] = useState("");
  const [urlBusy, setUrlBusy] = useState(false);
  const [costumeOpen, setCostumeOpen] = useState(false);
  const [compositeOpen, setCompositeOpen] = useState(false);
  const [locks, setLocks] = useState<Record<string, boolean>>({});
  const [randomBusy, setRandomBusy] = useState(false);
  const [matrixOpen, setMatrixOpen] = useState(false);
  const [inpaintAsset, setInpaintAsset] = useState<JobAsset | Asset | null>(null);
  const [refineAsset, setRefineAsset] = useState<JobAsset | Asset | null>(null);
  const [splitAsset, setSplitAsset] = useState<JobAsset | Asset | null>(null);
  const [characterAsset, setCharacterAsset] = useState<JobAsset | Asset | null>(null);
  const [promptLibraryOpen, setPromptLibraryOpen] = useState(false);
  const [enhanceOpen, setEnhanceOpen] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const promptRef = useRef<HTMLTextAreaElement>(null);
  const restoredJobs = useRef(false);

  const pool = useMemo(
    () => models.filter((model) => model.modality === modality),
    [models, modality],
  );
  const availableModels = useMemo(
    () => pool.filter((item) => item.available),
    [pool],
  );
  const model = useMemo(
    () =>
      availableModels.find((item) => item.id === modelId) ??
      availableModels[0] ??
      pool.find((item) => item.id === modelId) ??
      pool[0],
    [availableModels, pool, modelId],
  );
  const activeProject = useMemo(
    () => projects.find((item) => item.id === activeProjectId) ?? null,
    [projects, activeProjectId],
  );
  const projectFolders = activeProject?.folders ?? [];

  useEffect(() => {
    if (!activeProject) {
      setFolderId("");
      return;
    }
    if (folderId && !projectFolders.some((item) => item.id === folderId)) {
      setFolderId("");
    }
  }, [activeProject, projectFolders, folderId]);

  const slots = catalog?.roles ?? [];
  const features = model?.caps.features ?? [];
  const showRefs = (model?.caps.max_refs ?? 0) > 0;
  const showNegative = features.includes("negative");
  const showSeed = features.includes("seed");
  const showCount = (model?.caps.max_count ?? 1) > 1;

  const applyDraft = useCallback(
    (draft: DraftPayload) => {
      if (draft.prompt) setPrompt(draft.prompt);
      if (draft.negative) {
        setNegative(draft.negative);
        setNegativeOpen(true);
      }
      if (draft.model_id) {
        const target = models.find((item) => item.id === draft.model_id);
        if (target && (target.modality === "image" || target.modality === "video")) {
          setModality(target.modality);
          setModelIdFor(target.modality, target.id);
        }
      }
      const nextParams = draft.params ?? {};
      if (nextParams.aspect_ratio) setAspect(String(nextParams.aspect_ratio));
      if (nextParams.duration) setDuration(String(nextParams.duration));
      if (nextParams.resolution) {
        const value = String(nextParams.resolution);
        if (["1K", "2K", "4K"].includes(value)) setResolution(value);
        else setVideoResolution(value);
      }
      if (nextParams.seed != null && nextParams.seed !== "") {
        setSeed(String(nextParams.seed));
      }
      if (draft.refs?.length) {
        setRefs(
          draft.refs
            .filter((ref) => ref.asset_id)
            .map((ref) => ({
              key: `asset-${ref.asset_id}`,
              role: ref.role || "reference",
              name: ref.name || "上一版结果",
              thumb: `/api/assets/${ref.asset_id}/file?size=thumb`,
              asset_id: ref.asset_id,
            })),
        );
      }
      toast("已恢复参数", "success");
    },
    [models, setAspect, setDuration, setModality, setModelIdFor, setNegative, setPrompt, setRefs, setResolution, setVideoResolution, toast],
  );

  useEffect(() => {
    if (!pool.length) return;
    const source = availableModels.length > 0 ? availableModels : pool;
    if (!source.some((item) => item.id === modelId)) {
      const preferred = modality === "image" ? settings.default_image_model : settings.default_video_model;
      const next = source.find((item) => item.id === preferred) ?? source[0];
      setModelIdFor(modality, next.id);
    }
  }, [pool, availableModels, modelId, modality, setModelIdFor, settings.default_image_model, settings.default_video_model]);

  useEffect(() => {
    if (!model) return;
    const aspects = catalog?.aspects ?? ["1:1"];
    if (modality === "image" && !aspects.includes(aspect)) setAspect(aspects[0]);
    const imageRes = catalog?.image_resolutions ?? ["1K", "2K", "4K"];
    if (modality === "image" && !imageRes.includes(resolution)) setResolution(imageRes[0]);
    const durations = model.params.duration ?? [];
    if (durations.length && !durations.map(String).includes(String(duration))) {
      setDuration(String(durations[0]));
    }
    const videoRes = model.params.resolution ?? [];
    if (videoRes.length && !videoRes.includes(videoResolution)) setVideoResolution(videoRes[0]);
    if (count > model.caps.max_count) setCount(model.caps.max_count);
  }, [model, modality, catalog, aspect, resolution, duration, videoResolution, count, setAspect, setResolution, setDuration, setVideoResolution, setCount]);

  const loadRecent = useCallback(async () => {
    try {
      const data = await api.assets.list({ limit: 8 });
      setRecent(data.items);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    void loadRecent();
  }, [loadRecent]);

  // Receiving a reference from the library page.
  useEffect(() => {
    const raw = window.localStorage.getItem("of.pendingRef");
    if (!raw) return;
    window.localStorage.removeItem("of.pendingRef");
    try {
      const parsed = JSON.parse(raw) as { item?: LibraryItem; role?: string; variant?: string } | LibraryItem;
      const item = "item" in parsed && parsed.item ? parsed.item : (parsed as LibraryItem);
      const role = ("role" in parsed && parsed.role) || roleFromLibraryKind(item.kind, "reference");
      const variant: "base" | "depth" =
        "variant" in parsed && parsed.variant === "depth" ? "depth" : "base";
      setRefs((current) => {
        if (current.some((ref) => ref.library_id === item.id && (ref.variant ?? "base") === variant)) return current;
        const next = [
          ...current.filter((ref) => ref.role !== role),
          {
            key: `lib-${item.id}-${variant}`,
            role,
            name: item.title || item.category || "参考素材",
            thumb:
              variant === "depth" && item.depth_thumb_url
                ? item.depth_thumb_url
                : item.thumb_url,
            library_id: item.id,
            variant,
            group_key: item.group_key,
            gender: item.gender,
          },
        ];
        return next.slice(-6);
      });
    } catch {
      /* ignore */
    }
  }, [setRefs]);

  // Reusing a work from the gallery: restore prompt, params and (optionally) the reference.
  useEffect(() => {
    const raw = window.localStorage.getItem("of.pendingDraft");
    if (!raw) return;
    window.localStorage.removeItem("of.pendingDraft");
    try {
      applyDraft(JSON.parse(raw) as DraftPayload);
    } catch {
      /* ignore */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Keep in-flight jobs across page switches.
  useEffect(() => {
    if (restoredJobs.current) return;
    restoredJobs.current = true;
    let ids: string[] = [];
    try {
      const raw = JSON.parse(window.localStorage.getItem(ACTIVE_JOBS_KEY) || "[]");
      if (Array.isArray(raw)) ids = raw.filter((item): item is string => typeof item === "string");
    } catch {
      ids = [];
    }
    if (!ids.length) {
      setJobsRestored(true);
      return;
    }
    void Promise.all(
      ids.map(async (id) => {
        try {
          return await api.jobs.get(id);
        } catch {
          return null;
        }
      }),
    )
      .then((jobs) => {
        const valid = jobs.filter(Boolean) as Job[];
        if (!valid.length) return;
        const fresh = valid
          .filter((job) => job.status === "succeeded")
          .flatMap((job) => job.assets);
        if (fresh.length) {
          setSessionAssets((current) => {
            const known = new Set(current.map((asset) => asset.id));
            return [...fresh.filter((asset) => !known.has(asset.id)), ...current];
          });
        }
        setActiveJobs(valid.filter((job) => !isTerminal(job.status)));
      })
      .finally(() => setJobsRestored(true));
  }, []);

  useEffect(() => {
    if (!jobsRestored) return;
    const ids = activeJobs.filter((job) => !isTerminal(job.status)).map((job) => job.id);
    try {
      window.localStorage.setItem(ACTIVE_JOBS_KEY, JSON.stringify(ids));
    } catch {
      /* storage may be disabled */
    }
  }, [activeJobs, jobsRestored]);

  useEffect(() => {
    const element = promptRef.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 280)}px`;
  }, [prompt]);

  const activeIds = activeJobs.filter((job) => !isTerminal(job.status)).map((job) => job.id);
  const poll = useCallback(async () => {
    if (!activeIds.length) return;
    const results = await Promise.all(
      activeIds.map(async (id) => {
        try {
          return await api.jobs.get(id);
        } catch {
          return null;
        }
      }),
    );
    const updated = results.filter(Boolean) as Job[];
    if (!updated.length) return;
    setActiveJobs((current) =>
      current.map((job) => updated.find((item) => item.id === job.id) ?? job),
    );
    const finished = updated.filter((job) => isTerminal(job.status));
    if (finished.length) {
      void refreshActiveJobs();
      const fresh = finished.flatMap((job) => job.assets);
      if (fresh.length) {
        setSessionAssets((current) => {
          const known = new Set(current.map((asset) => asset.id));
          return [...fresh.filter((asset) => !known.has(asset.id)), ...current];
        });
        void loadRecent();
      }
      for (const job of finished) {
        if (job.status === "failed") toast(job.error || "生成失败", "error");
        if (job.status === "succeeded") {
          toast(`生成完成 · ${job.asset_count} 个结果`, "success");
          window.setTimeout(() => {
            setActiveJobs((current) =>
              current.filter((item) => !(item.id === job.id && item.status === "succeeded")),
            );
          }, 6000);
        }
      }
    }
  }, [activeIds.join(","), loadRecent, refreshActiveJobs, toast]);

  useInterval(() => void poll(), activeIds.length ? 1200 : null);

  const estimate = useMemo(() => {
    if (!model) return { text: "—", hint: "" };
    const price = model.price;
    if (price.mode === "unconfigured") {
      return { text: "未配置价格", hint: "以上游账单为准" };
    }
    if (!price.amount) {
      return { text: "免费", hint: `${model.channel_name} · ${model.upstream_model}` };
    }
    const quantity =
      price.mode === "per_second"
        ? model.modality === "video"
          ? Number(duration)
          : 1
        : model.modality === "video"
          ? 1
          : showCount
            ? count
            : 1;
    return {
      text: money(price.amount * quantity, price.currency),
      hint: `${model.channel_name} · ${model.upstream_model}`,
    };
  }, [model, count, duration, showCount]);

  const params = useMemo(() => {
    const result: Record<string, string | number> = {};
    if (!model) return result;
    if (model.modality === "image") {
      result.aspect_ratio = aspect;
      result.resolution = resolution;
    } else {
      const allowed = model.params;
      if (allowed.duration?.length) result.duration = duration;
      if (allowed.resolution?.length) result.resolution = videoResolution;
      if (allowed.aspect_ratio?.length) result.aspect_ratio = aspect;
    }
    if (showSeed && seed.trim()) {
      const parsedSeed = Number(seed.trim());
      result.seed = Number.isFinite(parsedSeed) ? parsedSeed : seed.trim();
    }
    return result;
  }, [model, aspect, resolution, duration, videoResolution, seed, showSeed]);

  const addRef = (ref: RefSlot) => {
    setRefs((current) =>
      [
        ...current.filter(
          (item) => item.key !== ref.key && (item.role !== ref.role || ref.role === "reference"),
        ),
        ref,
      ].slice(-6),
    );
  };

  const removeRef = (key: string) => setRefs((current) => current.filter((item) => item.key !== key));

  const changeRole = (key: string, role: string) => {
    setRefs((current) =>
      current.map((item) => (item.key === key ? { ...item, role } : item)),
    );
  };

  const uploadFiles = useCallback(
    async (files: File[]) => {
      if (!files.length) return;
      try {
        const data = await api.assets.upload(files.slice(0, 4));
        const added: RefSlot[] = data.items.map((asset) => ({
          key: `asset-${asset.id}`,
          role: "reference",
          name: "上传参考",
          thumb: asset.thumb_url,
          asset_id: asset.id,
        }));
        setRefs((current) => {
          const addedKeys = new Set(added.map((a) => a.key));
          return [...current.filter((item) => !addedKeys.has(item.key)), ...added].slice(-6);
        });
        toast(`已上传 ${added.length} 张参考图`, "success");
      } catch (error) {
        toast(error instanceof ApiError ? error.message : "上传失败", "error");
      }
    },
    [setRefs, toast],
  );

  const uploadRefs = (files: FileList | null) => {
    if (!files?.length) return;
    const picked = Array.from(files).slice(0, 4);
    if (fileInput.current) fileInput.current.value = "";
    void uploadFiles(picked);
  };

  useEffect(() => {
    const handlePaste = (event: ClipboardEvent) => {
      if (document.querySelector(".modal-backdrop")) return;
      const files = Array.from(event.clipboardData?.items ?? [])
        .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
        .map((item) => item.getAsFile())
        .filter((file): file is File => Boolean(file));
      if (!files.length) return;
      event.preventDefault();
      void uploadFiles(files.slice(0, 4));
    };
    window.addEventListener("paste", handlePaste);
    return () => window.removeEventListener("paste", handlePaste);
  }, [uploadFiles]);

  const addAssetRef = (asset: Asset) => {
    const key = `asset-${asset.id}`;
    setRefs((current) =>
      [
        ...current.filter((item) => item.key !== key),
        {
          key,
          role: "reference",
          name: asset.prompt ? asset.prompt.slice(0, 40) : "参考图",
          thumb: asset.thumb_url,
          asset_id: asset.id,
        },
      ].slice(-6),
    );
  };

  const addExtractedCostume = (asset: Pick<Asset, "id" | "thumb_url" | "url" | "prompt">) => {
    setRefs((current) =>
      [
        ...current.filter((ref) => ref.role !== "costume"),
        {
          key: `asset-${asset.id}`,
          role: "costume",
          name: "提取服饰",
          thumb: asset.thumb_url,
          asset_id: asset.id,
        },
      ].slice(-6),
    );
    toast("已作为服装参考加入", "success");
  };

  const addComposite = (asset: Pick<Asset, "id" | "thumb_url" | "url" | "prompt">) => {
    setRefs((current) => {
      const entry: RefSlot = {
        key: `asset-${asset.id}`,
        role: "reference",
        name: "参考拼图",
        thumb: asset.thumb_url,
        asset_id: asset.id,
      };
      if ((model?.caps.max_refs ?? 1) <= 1) return [entry];
      return [...current, entry].slice(-6);
    });
  };

  const randomizeRefs = async () => {
    setRandomBusy(true);
    try {
      const displayTargets = [
        { kind: "pose", role: "pose" },
        { kind: "costume", role: "costume" },
        { kind: "portrait", role: "character" },
      ] as const;

      // Determine gender anchor from any locked reference (character > costume > pose).
      let targetGender = "";
      let anchorMatchId = "";
      for (const role of ["character", "costume", "pose"] as const) {
        if (!locks[role]) continue;
        const locked = refs.find((ref) => ref.role === role);
        if (!locked) continue;
        if (locked.gender === "male" || locked.gender === "female") {
          targetGender = locked.gender;
          break;
        }
        if (locked.library_id && !anchorMatchId) {
          anchorMatchId = locked.library_id;
        }
      }

      // Sample character (portrait) first when unlocked so pose & costume match its gender.
      const sampleOrder = [
        { kind: "portrait", role: "character" },
        { kind: "pose", role: "pose" },
        { kind: "costume", role: "costume" },
      ] as const;
      const pickedByRole: Record<string, RefSlot> = {};

      for (const target of sampleOrder) {
        if (locks[target.role]) continue;
        const item = await api.library.random({
          kind: target.kind,
          ...(targetGender ? { gender: targetGender } : anchorMatchId ? { match_id: anchorMatchId } : {}),
        });
        if (!targetGender && (item.gender === "male" || item.gender === "female")) {
          targetGender = item.gender;
        }
        pickedByRole[target.role] = {
          key: `lib-${item.id}-base`,
          role: target.role,
          name: item.title || item.category || "随机素材",
          thumb: item.thumb_url,
          library_id: item.id,
          variant: "base" as const,
          group_key: item.group_key,
          gender: item.gender,
        };
      }

      let next = [...refs];
      for (const target of displayTargets) {
        const picked = pickedByRole[target.role];
        if (!picked) continue;
        next = [...next.filter((ref) => ref.role !== target.role), picked];
      }
      setRefs(next.slice(-6));
      const genderLabel =
        targetGender === "male" ? "（男性）" : targetGender === "female" ? "（女性）" : "";
      toast(`已随机搭配${genderLabel}，锁定的槽位保持不变`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "随机搭配失败", "error");
    } finally {
      setRandomBusy(false);
    }
  };

  const changePose = async (asset: JobAsset | Asset) => {
    try {
      const data = await api.assets.refs(asset.id);
      const pose = data.items.find((item) => item.role === "pose" && item.source === "library");
      const character = data.items.find((item) => item.role === "character" && item.source === "library");
      let picked: LibraryItem | null = null;
      if (pose) {
        const variants = await api.library.variants(pose.id);
        picked = variants.items.find((item) => item.id !== pose.id) ?? null;
      }
      if (!picked) {
        picked = await api.library.random({
          kind: "pose",
          exclude: pose ? [pose.id] : [],
          match_id: character?.id || pose?.id || "",
        });
      }
      if (!picked) {
        toast("没有找到可替换的姿势", "error");
        return;
      }
      setRefs((current) =>
        [
          ...current.filter((ref) => ref.role !== "pose"),
          {
            key: `lib-${picked!.id}-base`,
            role: "pose",
            name: picked!.title || picked!.category || "随机姿势",
            thumb: picked!.thumb_url,
            library_id: picked!.id,
            variant: "base" as const,
            group_key: picked!.group_key,
            gender: picked!.gender,
          },
        ].slice(-6),
      );
      toast("已换一个姿势，其他参考和参数保持不变", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "换姿势失败", "error");
    }
  };

  const toggleFavorite = async (asset: JobAsset | Asset) => {
    const next = !Boolean(asset.favorite);
    try {
      await api.assets.patch(asset.id, { favorite: next });
      setSessionAssets((current) =>
        current.map((item) => (item.id === asset.id ? { ...item, favorite: next } : item)),
      );
      setRecent((current) =>
        current.map((item) => (item.id === asset.id ? { ...item, favorite: next } : item)),
      );
      setLightbox((current) =>
        current && current.id === asset.id ? { ...current, favorite: next } : current,
      );
      toast(next ? "已收藏" : "已取消收藏", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "收藏操作失败", "error");
    }
  };

  const toggleAdopt = async (asset: JobAsset | Asset) => {
    const next = !Boolean(asset.adopted);
    try {
      const result = await api.assets.adopt(asset.id, {
        adopted: next,
        add_to_library: false,
      });
      const adopted = Boolean(result.item.adopted);
      setSessionAssets((current) =>
        current.map((item) => (item.id === asset.id ? { ...item, adopted } : item)),
      );
      setRecent((current) =>
        current.map((item) => (item.id === asset.id ? { ...item, adopted } : item)),
      );
      setLightbox((current) =>
        current && current.id === asset.id ? { ...current, adopted } : current,
      );
      toast(adopted ? "已标记为采纳定稿" : "已取消采纳", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "采纳操作失败", "error");
    }
  };

  const toggleLock = async (asset: JobAsset | Asset) => {
    const next = !Boolean(asset.locked);
    try {
      const updated = await api.assets.lock(asset.id, next);
      const locked = Boolean(updated.locked);
      const adopted = Boolean(updated.adopted);
      setSessionAssets((current) =>
        current.map((item) => (item.id === asset.id ? { ...item, locked, adopted } : item)),
      );
      setRecent((current) =>
        current.map((item) => (item.id === asset.id ? { ...item, locked, adopted } : item)),
      );
      setLightbox((current) =>
        current && current.id === asset.id ? { ...current, locked, adopted } : current,
      );
      toast(locked ? "已锁定为不可变定稿" : "已解锁版本", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "锁定操作失败", "error");
    }
  };

  const upscaleAsset = async (asset: JobAsset | Asset) => {
    if (!window.confirm("本地放大只提升分辨率，不会补充 AI 细节。继续放大 2 倍？")) return;
    try {
      const result = await api.assets.upscale(asset.id, 2);
      setLightbox(result);
      void loadRecent();
      toast("已生成 2x 放大版本", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "放大失败", "error");
    }
  };

  const importUrl = async () => {
    const value = urlValue.trim();
    if (!value) return toast("先填写图片地址", "error");
    setUrlBusy(true);
    try {
      const asset = await api.assets.importUrl(value);
      addAssetRef(asset);
      setUrlOpen(false);
      setUrlValue("");
      toast("已从 URL 添加参考图", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "导入失败", "error");
    } finally {
      setUrlBusy(false);
    }
  };

  const compareAsset = async (asset: JobAsset | Asset) => {
    if (asset.kind !== "image") {
      toast("视频暂不支持对比", "error");
      return;
    }
    try {
      const data = await api.assets.refs(asset.id);
      const validRefs = data.items
        .filter((item) => !item.missing)
        .map((item) => ({
          url: item.url,
          label: `参考 · ${item.name || item.role}`,
          kind: "reference" as const,
          missing: item.missing,
        }));
      if (!validRefs.length) {
        toast("这条结果没有可用的参考图", "error");
        return;
      }
      setCompare({
        left: { url: asset.url, label: "生成结果", kind: "generated" },
        right: validRefs[0],
        alternatives: validRefs,
        mode: "fidelity",
      });
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "读取参考图失败", "error");
    }
  };

  const compilePrompt = async () => {
    if (!refs.length) {
      toast("先添加参考图，再编排提示词");
      return;
    }
    try {
      const result = await api.compilePrompt({
        refs: refs.map((ref) => ({ role: ref.role, title: ref.name })),
        style,
        extra: prompt,
        language: settings.prompt_language === "en" ? "en" : "zh",
        quality: true,
        negative,
      });
      setPrompt(result.prompt);
      if (showNegative && result.negative && !negative) setNegative(result.negative);
      promptRef.current?.focus();
      toast("已按参考图编排提示词", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "编排失败", "error");
    }
  };

  const hasComposerContent = Boolean(
    prompt.trim() || negative.trim() || refs.length > 0 || style !== "none" || seed.trim(),
  );

  const clearComposer = () => {
    if (!hasComposerContent) return;
    setPrompt("");
    setNegative("");
    setNegativeOpen(false);
    setRefs([]);
    setLocks({});
    setStyle("none");
    setSeed("");
    if (fileInput.current) fileInput.current.value = "";
    toast("已清空提示词、参考图与预设风格");
  };

  const compositeSources = useMemo(
    () =>
      refs.map((ref) => ({
        role: ref.role,
        label: slots.find((slot) => slot.id === ref.role)?.name ?? ref.role,
        url: refFullUrl(ref),
      })),
    [refs, slots],
  );

  const submit = async () => {
    if (submitting) return;
    if (!model) {
      toast("请先在「模型与密钥」接入一个模型", "error");
      return;
    }
    if (!model.available) {
      toast("该模型当前不可用，请检查渠道与密钥", "error");
      return;
    }
    if (!prompt.trim()) {
      promptRef.current?.focus();
      toast("先写下你想生成的画面");
      return;
    }
    setSubmitting(true);
    try {
      const refInputs: RefInput[] = refs.map((ref) => ({
        role: ref.role,
        name: ref.name,
        ...(ref.asset_id ? { asset_id: ref.asset_id } : {}),
        ...(ref.library_id ? { library_id: ref.library_id } : {}),
        ...(ref.variant && ref.variant !== "base" ? { variant: ref.variant } : {}),
      }));
      const result = await api.generate({
        model_id: model.id,
        prompt: prompt.trim(),
        negative: showNegative ? negative.trim() : "",
        count: model.modality === "video" || !showCount ? 1 : count,
        params,
        refs: showRefs ? refInputs : [],
        style,
        project_id: activeProjectId || null,
        folder_id: activeProjectId && folderId ? folderId : null,
      });
      if (activeProjectId) void refreshProjects();
      const job = await api.jobs.get(result.job_id);
      try {
        const saved = JSON.parse(window.localStorage.getItem(ACTIVE_JOBS_KEY) || "[]") as string[];
        if (!saved.includes(job.id)) {
          window.localStorage.setItem(ACTIVE_JOBS_KEY, JSON.stringify([...saved, job.id]));
        }
      } catch {
        /* ignore */
      }
      setActiveJobs((current) => [job, ...current].slice(0, 6));
      void refreshActiveJobs();
      toast(`已进入队列 · ${result.target?.channel_name ?? ""}`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "提交失败", "error");
    } finally {
      setSubmitting(false);
    }
  };

  const cancelJob = async (id: string) => {
    try {
      const result = await api.jobs.cancel(id);
      toast(result.message);
      const job = await api.jobs.get(id);
      setActiveJobs((current) => current.map((item) => (item.id === id ? job : item)));
      void refreshActiveJobs();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "取消失败", "error");
    }
  };

  const retryJob = async (id: string) => {
    try {
      await api.jobs.retry(id);
      const job = await api.jobs.get(id);
      setActiveJobs((current) => current.map((item) => (item.id === id ? job : item)));
      void refreshActiveJobs();
      toast("已重新排队");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "重试失败", "error");
    }
  };

  const resumeJob = async (id: string) => {
    try {
      await api.jobs.resume(id);
      const job = await api.jobs.get(id);
      setActiveJobs((current) => current.map((item) => (item.id === id ? job : item)));
      void refreshActiveJobs();
      toast("已恢复上游状态查询");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "恢复查询失败", "error");
    }
  };

  if (!catalog) return null;

  const onlyMock = models.length > 0 && models.every((item) => item.protocol === "mock");

  return (
    <div className="studio">
      <section className="studio-main" style={{ position: "relative" }}>
        {onlyMock && (
          <div className="banner">
            <Sparkles size={18} style={{ color: "var(--accent)" }} />
            <div>
              <strong>现在用的是离线演示模型</strong>
              <p>接入你的第一个 API，就能在这里切换真实模型出图。</p>
            </div>
            <Button size="sm" variant="primary" onClick={onGoModels}>
              接入服务
            </Button>
          </div>
        )}

        {!pool.length && (
          <div className="panel">
            <EmptyState
              icon={<Sparkles size={20} />}
              title="还没有可用的创作模型"
              description="先在「模型与密钥」里接入一个 OpenAI 兼容、Gemini 或自定义接口，然后回来开始创作。"
              action={
                <Button variant="primary" onClick={onGoModels} icon={<ArrowRight size={15} />}>
                  去接入
                </Button>
              }
            />
          </div>
        )}

        {pool.length > 0 && (
          <div className="composer">
            <div className="composer-top">
              <Segmented
                size="sm"
                value={modality}
                onChange={(value) => setModality(value)}
                options={[
                  { value: "image", label: "图像" },
                  { value: "video", label: "视频" },
                ]}
              />
              <div className="model-select-wrap">
                <button className="model-select" onClick={() => setMenuOpen((open) => !open)}>
                  {modality === "video" ? <Clapperboard size={15} /> : <Sparkles size={15} />}
                  <span>{model?.name ?? "选择模型"}</span>
                  <ChevronDown size={14} style={{ color: "var(--faint)" }} />
                </button>
                {menuOpen && (
                  <>
                    <div className="model-menu">
                      {availableModels.map((item) => (
                        <button
                          key={item.id}
                          className={`model-option ${item.id === model?.id ? "is-active" : ""}`}
                          onClick={() => {
                            setModelId(item.id);
                            setMenuOpen(false);
                          }}
                        >
                          <div className="model-option-main">
                            <strong>{item.name}</strong>
                            <em>
                              {item.channel_name} · {item.upstream_model}
                            </em>
                          </div>
                          <Badge tone="ok" dot>
                            可用
                          </Badge>
                        </button>
                      ))}
                      <button
                        className="model-option"
                        onClick={() => {
                          setMenuOpen(false);
                          onGoModels();
                        }}
                      >
                        <div className="model-option-main">
                          <strong>管理模型…</strong>
                          <em>添加厂商、密钥与模型</em>
                        </div>
                        <Plus size={15} />
                      </button>
                    </div>
                    <div className="menu-scrim" onClick={() => setMenuOpen(false)} />
                  </>
                )}
              </div>
              {model && !model.available && <Badge tone="error">{model.reason || "不可用"}</Badge>}
              {model && model.available && availableModels.length > 0 && (
                <Badge tone="neutral">{model.channel_name}</Badge>
              )}
              <div className="composer-top-actions">
                {projects.length > 0 && (
                  <div className="studio-project-target">
                    <select
                      className="select select-compact"
                      value={activeProjectId}
                      onChange={(event) => {
                        setActiveProjectId(event.target.value);
                        setFolderId("");
                      }}
                      title="生成结果自动归属到所选项目"
                    >
                      <option value="">归属：未归类</option>
                      {projects
                        .filter((project) => project.status === "active" || project.id === activeProjectId)
                        .map((project) => (
                          <option key={project.id} value={project.id}>
                            项目：{project.name}
                          </option>
                        ))}
                    </select>
                    {activeProject && projectFolders.length > 0 && (
                      <select
                        className="select select-compact"
                        value={folderId}
                        onChange={(event) => setFolderId(event.target.value)}
                        title="生成结果保存到指定文件夹"
                      >
                        <option value="">根目录</option>
                        {projectFolders.map((folder) => (
                          <option key={folder.id} value={folder.id}>
                            📁 {folder.name}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  icon={<Trash2 size={13} />}
                  disabled={!hasComposerContent}
                  onClick={clearComposer}
                  title="清空提示词、反向词、参考图与预设风格"
                >
                  一键清除
                </Button>
              </div>
            </div>

            {showRefs && (
              <RefTray
                modality={modality}
                maxRefs={model?.caps.max_refs ?? 6}
                refs={refs}
                slots={slots}
                locks={locks}
                randomBusy={randomBusy}
                fileInput={fileInput}
                onUpload={uploadRefs}
                onOpenPicker={() => {
                  setPickerSource("library");
                  setPickerOpen(true);
                }}
                onOpenAssetPicker={() => {
                  setPickerSource("assets");
                  setPickerOpen(true);
                }}
                onOpenUrl={() => setUrlOpen(true)}
                onOpenCostume={() => setCostumeOpen(true)}
                onOpenComposite={() => setCompositeOpen(true)}
                onRandomize={() => void randomizeRefs()}
                onCompilePrompt={() => void compilePrompt()}
                onPreview={setRefPreview}
                onChangeRole={changeRole}
                onToggleLock={(role) =>
                  setLocks((current) => ({ ...current, [role]: !current[role] }))
                }
                onRemove={removeRef}
              />
            )}

            <textarea
              ref={promptRef}
              className="prompt-area"
              placeholder={
                modality === "video"
                  ? "描述镜头：主体、动作、环境、机位与运动方式…（Ctrl + Enter 生成）"
                  : "描述画面：主体、服装、光线、构图与氛围…（Ctrl + Enter 生成）"
              }
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              onKeyDown={(event) => {
                if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
                  event.preventDefault();
                  void submit();
                }
              }}
              rows={3}
            />

            <div className="prompt-toolbar">
              <Button
                size="sm"
                variant="ghost"
                icon={<BookOpen size={13} />}
                onClick={() => setPromptLibraryOpen(true)}
              >
                提示词库
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<Sparkles size={13} />}
                onClick={() => setEnhanceOpen(true)}
                disabled={!prompt.trim()}
              >
                增强
              </Button>
            </div>

            {showNegative && negativeOpen && (
              <div className="negative-row">
                <textarea
                  className="textarea"
                  placeholder="反向提示词：不希望出现的元素"
                  value={negative}
                  onChange={(event) => setNegative(event.target.value)}
                />
              </div>
            )}

            <div className="composer-params">
              {modality === "image" ? (
                <>
                  <div className="composer-param-item">
                    <label className="composer-param-label">画幅</label>
                    <select
                      className="select composer-param-select"
                      value={aspect}
                      onChange={(event) => setAspect(event.target.value)}
                    >
                      {(catalog.aspects ?? ["1:1"]).map((value) => (
                        <option key={value} value={value}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="composer-param-item">
                    <label className="composer-param-label">清晰度</label>
                    <select
                      className="select composer-param-select"
                      value={resolution}
                      onChange={(event) => setResolution(event.target.value)}
                    >
                      {(catalog.image_resolutions ?? ["1K", "2K", "4K"]).map((value) => (
                        <option key={value} value={value}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </div>

                  {showCount && (
                    <div className="composer-param-item">
                      <label className="composer-param-label">数量</label>
                      <select
                        className="select composer-param-select"
                        value={count}
                        onChange={(event) => setCount(Number(event.target.value))}
                      >
                        {Array.from({ length: model?.caps.max_count ?? 4 }, (_, i) => i + 1).map((n) => (
                          <option key={n} value={n}>
                            {n} 张
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </>
              ) : (
                <>
                  {model?.params.duration?.length ? (
                    <div className="composer-param-item">
                      <label className="composer-param-label">时长</label>
                      <select
                        className="select composer-param-select"
                        value={String(duration)}
                        onChange={(event) => setDuration(event.target.value)}
                      >
                        {model.params.duration.map((value) => (
                          <option key={value} value={String(value)}>
                            {value} 秒
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : null}

                  {model?.params.resolution?.length ? (
                    <div className="composer-param-item">
                      <label className="composer-param-label">清晰度</label>
                      <select
                        className="select composer-param-select"
                        value={videoResolution}
                        onChange={(event) => setVideoResolution(event.target.value)}
                      >
                        {model.params.resolution.map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : null}

                  {model?.params.aspect_ratio?.length ? (
                    <div className="composer-param-item">
                      <label className="composer-param-label">画幅</label>
                      <select
                        className="select composer-param-select"
                        value={aspect}
                        onChange={(event) => setAspect(event.target.value)}
                      >
                        {model.params.aspect_ratio.map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : null}
                </>
              )}

              {showSeed && (
                <div className="composer-param-item">
                  <label className="composer-param-label">随机种子</label>
                  <div className="composer-param-seed-wrap">
                    <input
                      className="input composer-param-seed-input"
                      placeholder="留空随机"
                      value={seed}
                      onChange={(event) => setSeed(event.target.value.replace(/[^0-9]/g, ""))}
                    />
                    {seed && (
                      <button
                        type="button"
                        className="composer-param-seed-clear"
                        title="重置种子"
                        onClick={() => setSeed("")}
                      >
                        <RotateCcw size={12} />
                      </button>
                    )}
                  </div>
                </div>
              )}

              {(features.length > 0 || (model?.caps.max_refs ?? 0) > 0) && (
                <div className="composer-param-badges">
                  {features.map((feature) => (
                    <Badge key={feature} tone="neutral">
                      {catalog.features[feature] ?? feature}
                    </Badge>
                  ))}
                  {(model?.caps.max_refs ?? 0) > 0 && (
                    <Badge tone="neutral">参考 ≤ {model?.caps.max_refs}</Badge>
                  )}
                </div>
              )}
            </div>

            <div className="composer-tools">
              <span className="composer-tools-label">
                <Palette size={13} style={{ opacity: 0.7 }} />
                <span>预设风格</span>
              </span>
              <div className="style-strip">
                {(catalog.styles ?? []).map((item) => (
                  <button
                    key={item.id}
                    className={`chip ${style === item.id ? "is-active" : ""}`}
                    onClick={() => setStyle(item.id)}
                    title={item.zh || "不加预设风格"}
                  >
                    {item.name}
                  </button>
                ))}
              </div>
            </div>

            <div className="composer-foot">
              <div className="composer-meta">
                {showNegative && (
                  <button className="chip" onClick={() => setNegativeOpen((value) => !value)}>
                    {negativeOpen ? "收起反向词" : "反向词"}
                  </button>
                )}
                {showRefs && refs.length > 0 && (
                  <span>
                    {refs.length} 张参考 ·{" "}
                    {refs.map((ref) => slots.find((r) => r.id === ref.role)?.name).join(" / ")}
                  </span>
                )}
              </div>
              <div className="row">
                <span className="cost">
                  预计 <strong>{estimate.text}</strong>
                </span>
                {modality === "image" && (
                  <Button
                    variant="soft"
                    size="lg"
                    icon={<GitCompare size={16} />}
                    disabled={!prompt.trim()}
                    onClick={() => setMatrixOpen(true)}
                    title="同一提示词发给多个模型，结果分列对比"
                  >
                    对比生成
                  </Button>
                )}
                <Button
                  variant="primary"
                  size="lg"
                  icon={submitting ? undefined : <Sparkles size={16} />}
                  loading={submitting}
                  onClick={() => void submit()}
                >
                  {modality === "video" ? "生成视频" : "生成"}
                </Button>
              </div>
            </div>
          </div>
        )}

        {activeJobs.length > 0 && (
          <div className="result-section" style={{ marginTop: 16 }}>
            <div className="section-bar">
              <h2>
                生成任务 <span className="count">{activeJobs.length}</span>
              </h2>
              <button
                className="btn btn-ghost btn-sm"
                onClick={() =>
                  setActiveJobs((current) => current.filter((job) => !isTerminal(job.status)))
                }
              >
                清理已完成
              </button>
            </div>
            <div className="job-list">
              {activeJobs.map((job) => (
                <JobRow
                  key={job.id}
                  job={job}
                  onCancel={cancelJob}
                  onRetry={retryJob}
                  onResume={resumeJob}
                />
              ))}
            </div>
          </div>
        )}

        <div className="result-section" style={{ marginTop: 16 }}>
          <div className="section-bar section-collapsible">
            <button
              type="button"
              className="section-collapse-btn"
              onClick={() => setRecentOpen((open) => !open)}
              title={recentOpen ? "点击折叠隐藏" : "点击展开显示"}
            >
              <ChevronDown
                size={16}
                className={`collapse-chevron ${recentOpen ? "is-open" : ""}`}
              />
              <h2>
                {sessionAssets.length ? "本次结果" : "最近作品"}
                <span className="count">{sessionAssets.length || recent.length}</span>
              </h2>
            </button>
            <div className="row" style={{ gap: 8 }}>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setRecentOpen((open) => !open)}
              >
                {recentOpen ? "收起" : "展开"}
              </button>
              <a className="btn btn-ghost btn-sm" href="#/gallery">
                作品库 <ArrowRight size={14} />
              </a>
            </div>
          </div>
          {recentOpen &&
            ((sessionAssets.length ? sessionAssets : recent).length === 0 ? (
              <EmptyState
                compact
                icon={<ImagePlus size={18} />}
                title="还没有作品"
                description="写下第一句提示词，或者从参考图库挑一张姿势开始。"
              />
            ) : (
              <div className="result-grid">
                {(sessionAssets.length ? sessionAssets : recent).map((asset) => (
                  <ResultTile
                    key={asset.id}
                    asset={asset as JobAsset}
                    onOpen={() => setLightbox(asset as JobAsset)}
                    onFavorite={() => void toggleFavorite(asset)}
                  />
                ))}
              </div>
            ))}
        </div>
      </section>

      <RefPickerModal
        open={pickerOpen}
        initialSource={pickerSource}
        onClose={() => setPickerOpen(false)}
        onPick={(item, variant) => {
          const autoRole = roleFromLibraryKind(item.kind, "reference");
          addRef({
            key: `lib-${item.id}-${variant ?? "base"}`,
            role: autoRole,
            name: item.title || item.category || "参考素材",
            thumb:
              variant === "depth" && item.depth_thumb_url
                ? item.depth_thumb_url
                : item.thumb_url,
            library_id: item.id,
            variant: variant ?? "base",
            group_key: item.group_key,
            gender: item.gender,
          });
          setPickerOpen(false);
          toast(variant === "depth" ? "已加入深度图参考" : "已加入参考图", "success");
        }}
        onPickAsset={(asset) => {
          addRef({
            key: `asset-${asset.id}`,
            role: "reference",
            name: asset.prompt ? asset.prompt.slice(0, 18) : "已生成作品",
            thumb: asset.thumb_url || asset.url,
            asset_id: asset.id,
          });
          setPickerOpen(false);
          toast("已从作品库加入参考图", "success");
        }}
      />

      {refPreview && (
        <div
          className="lightbox"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setRefPreview(null);
          }}
        >
          <div
            className="lb-stage"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) setRefPreview(null);
            }}
          >
            <button
              className="icon-btn lb-close"
              onClick={() => setRefPreview(null)}
              title="关闭"
            >
              <X size={18} />
            </button>
            <img src={refFullUrl(refPreview)} alt={refPreview.name} />
          </div>
          <aside className="lb-side">
            <div>
              <h3>参考图</h3>
              <div className="kv">
                <b>用途</b>
                <span>
                  {slots.find((item) => item.id === refPreview.role)?.name ?? refPreview.role}
                  {refPreview.variant === "depth" ? " · 深度图" : ""}
                </span>
                <b>名称</b>
                <span>{refPreview.name || "—"}</span>
              </div>
            </div>
            <div className="lb-actions">
              <a className="btn btn-soft" href={refFullUrl(refPreview)} download>
                <Download size={15} /> 下载原图
              </a>
              <button
                className="btn btn-ghost"
                onClick={() => {
                  removeRef(refPreview.key);
                  setRefPreview(null);
                }}
              >
                <Trash2 size={15} /> 从参考图移除
              </button>
            </div>
          </aside>
        </div>
      )}

      <StudioLightbox
        asset={lightbox}
        onClose={() => setLightbox(null)}
        onFavorite={(asset) => void toggleFavorite(asset)}
        onAdopt={(asset) => void toggleAdopt(asset)}
        onLock={(asset) => void toggleLock(asset)}
        onUseAsReference={(asset) => {
          applyDraft({
            prompt: (asset as Asset).prompt,
            negative: (asset as Asset).negative,
            model_id: (asset as Asset).model_id,
            params: ((asset as Asset).params ?? {}) as Record<string, unknown>,
            refs: [{ asset_id: asset.id, role: "reference", name: "上一版结果" }],
          });
          setLightbox(null);
          toast("已将该结果带入参考槽位", "success");
        }}
        onReuse={(asset) => {
          applyDraft({
            prompt: (asset as Asset).prompt,
            negative: (asset as Asset).negative,
            model_id: (asset as Asset).model_id,
            params: ((asset as Asset).params ?? {}) as Record<string, unknown>,
            refs: [],
          });
          setLightbox(null);
        }}
        onOpenAsset={(assetId) => {
          void api.assets
            .get(assetId)
            .then((fetched) => setLightbox(fetched))
            .catch(() => toast("无法打开关联作品", "error"));
        }}
        onCompare={(asset) => void compareAsset(asset)}
        onChangePose={(asset) => void changePose(asset)}
        onTool={(tool, asset) => {
          if (tool === "inpaint") setInpaintAsset(asset);
          else if (tool === "refine") setRefineAsset(asset);
          else if (tool === "split") setSplitAsset(asset);
          else setCharacterAsset(asset);
        }}
        onUpscale={(asset) => void upscaleAsset(asset)}
        onVersionSelect={(asset) => setLightbox(asset)}
        onVersionCompare={(asset) => {
          if (!lightbox) return;
          setCompare({
            left: { url: asset.url, label: `v${asset.version}`, kind: "asset" },
            right: { url: lightbox.url, label: "当前版本", kind: "asset" },
            mode: "selection",
          });
        }}
        onVideoMetadata={(asset, meta) => {
          void api.assets
            .patch(asset.id, meta)
            .then((updated) => {
              setSessionAssets((current) =>
                current.map((item) => (item.id === updated.id ? { ...item, ...meta } : item)),
              );
              setRecent((current) => current.map((item) => (item.id === updated.id ? updated : item)));
              setLightbox((current) =>
                current && current.id === updated.id ? { ...current, ...meta } : current,
              );
            })
            .catch(() => {
              /* best effort */
            });
        }}
      />

      <InpaintModal open={Boolean(inpaintAsset)} asset={inpaintAsset} onClose={() => setInpaintAsset(null)} />
      <RefineModal open={Boolean(refineAsset)} asset={refineAsset} onClose={() => setRefineAsset(null)} />
      <GridSplitModal
        open={Boolean(splitAsset)}
        asset={splitAsset}
        onClose={() => setSplitAsset(null)}
      />
      <CharacterToolsModal
        open={Boolean(characterAsset)}
        asset={characterAsset}
        onClose={() => setCharacterAsset(null)}
      />

      <PromptLibraryDrawer
        open={promptLibraryOpen}
        onClose={() => setPromptLibraryOpen(false)}
        currentPrompt={prompt}
        onInsert={(text) => {
          setPrompt((current) => (current.trim() ? `${current}\n${text}` : text));
          setPromptLibraryOpen(false);
        }}
      />

      <EnhanceModal
        open={enhanceOpen}
        onClose={() => setEnhanceOpen(false)}
        prompt={prompt}
        negative={negative}
        style={style}
        modality={modality}
        hasRefs={refs.length > 0}
        onApply={(nextPrompt, nextNegative) => {
          setPrompt(nextPrompt);
          if (showNegative && nextNegative) setNegative(nextNegative);
        }}
      />

      <Modal
        open={urlOpen}
        title="从 URL 添加参考"
        subtitle="只支持 http/https 图片，单张不超过 25MB；内网地址会被拒绝"
        onClose={() => setUrlOpen(false)}
        width={520}
        footer={
          <>
            <Button variant="ghost" onClick={() => setUrlOpen(false)}>
              取消
            </Button>
            <Button variant="primary" loading={urlBusy} onClick={() => void importUrl()}>
              添加
            </Button>
          </>
        }
      >
        <input
          className="input"
          value={urlValue}
          onChange={(event) => setUrlValue(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") void importUrl();
          }}
          placeholder="https://example.com/reference.png"
          autoFocus
        />
      </Modal>

      <CompositeRefModal
        open={compositeOpen}
        sources={compositeSources}
        onClose={() => setCompositeOpen(false)}
        onUse={addComposite}
      />

      <MatrixModal
        open={matrixOpen}
        onClose={() => setMatrixOpen(false)}
        base={{
          prompt: prompt.trim(),
          negative: showNegative ? negative.trim() : "",
          params,
          refs: refs.map((ref) => ({
            role: ref.role,
            name: ref.name,
            ...(ref.asset_id ? { asset_id: ref.asset_id } : {}),
            ...(ref.library_id ? { library_id: ref.library_id } : {}),
            ...(ref.variant && ref.variant !== "base" ? { variant: ref.variant } : {}),
          })),
          style,
        }}
      />

      <CostumeExtractModal
        open={costumeOpen}
        onClose={() => setCostumeOpen(false)}
        onUse={addExtractedCostume}
      />

      <CompareModal
        open={Boolean(compare)}
        onClose={() => setCompare(null)}
        left={compare?.left ?? null}
        right={compare?.right ?? null}
        alternatives={compare?.alternatives}
        initialMode={compare?.mode === "fidelity" ? "overlay" : "side"}
      />
    </div>
  );
}
