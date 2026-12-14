import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { api, ApiError, setOnUnauthorized } from "./api";
import { applyTheme, persistTheme, resolveTheme, storedTheme, type ResolvedTheme, type ThemeMode } from "./theme";
import type { AuthStatus, Catalog, Channel, Job, Model, Project, ProjectList } from "./types";

export interface Toast {
  id: number;
  message: string;
  kind: "info" | "success" | "error";
}

interface StoreValue {
  auth: AuthStatus | null;
  catalog: Catalog | null;
  models: Model[];
  channels: Channel[];
  projects: Project[];
  activeProjectId: string;
  setActiveProjectId: (id: string) => void;
  settings: Record<string, string>;
  activeJobs: Job[];
  activeJobCount: number;
  loading: boolean;
  error: string | null;
  toasts: Toast[];
  toast: (message: string, kind?: Toast["kind"]) => void;
  dismiss: (id: number) => void;
  refresh: () => Promise<void>;
  refreshAuth: () => Promise<AuthStatus | null>;
  logout: () => Promise<void>;
  refreshModels: () => Promise<void>;
  refreshChannels: () => Promise<void>;
  refreshProjects: () => Promise<ProjectList | null>;
  refreshActiveJobs: () => Promise<Job[]>;
  saveSetting: (key: string, value: string) => Promise<void>;
  saveSettings: (values: Record<string, string>) => Promise<void>;
  theme: ThemeMode;
  resolvedTheme: ResolvedTheme;
  setTheme: (mode: ThemeMode) => void;
}

const StoreContext = createContext<StoreValue | null>(null);

export function StoreProvider({ children }: { children: ReactNode }) {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [models, setModels] = useState<Model[]>([]);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [activeProjectId, setActiveProjectIdState] = useState<string>(() => {
    try {
      return window.localStorage.getItem("of.activeProjectId") || "";
    } catch {
      return "";
    }
  });
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [activeJobs, setActiveJobs] = useState<Job[]>([]);
  const [activeJobCount, setActiveJobCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [theme, setThemeState] = useState<ThemeMode>(() => storedTheme() ?? "auto");
  const [resolvedTheme, setResolvedTheme] = useState<ResolvedTheme>(() =>
    document.documentElement.dataset.theme === "light" ? "light" : "dark",
  );
  const counter = useRef(0);
  const timers = useRef<number[]>([]);

  const setTheme = useCallback((mode: ThemeMode) => {
    setThemeState(mode);
    persistTheme(mode);
    setResolvedTheme(applyTheme(mode));
    void api.settings.save({ theme: mode }).catch(() => {
      /* the preference still applies locally */
    });
  }, []);

  useEffect(() => {
    setResolvedTheme(applyTheme(theme));
    if (theme !== "auto") return;
    const media = window.matchMedia("(prefers-color-scheme: light)");
    const onChange = () => setResolvedTheme(applyTheme("auto"));
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [theme]);

  const toast = useCallback((message: string, kind: Toast["kind"] = "info") => {
    counter.current += 1;
    const id = counter.current;
    setToasts((current) => [...current.slice(-3), { id, message, kind }]);
    const timer = window.setTimeout(() => {
      setToasts((current) => current.filter((item) => item.id !== id));
    }, kind === "error" ? 5200 : 3200);
    timers.current.push(timer);
  }, []);

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.filter((item) => item.id !== id));
  }, []);

  useEffect(() => () => timers.current.forEach((timer) => window.clearTimeout(timer)), []);

  const setActiveProjectId = useCallback((id: string) => {
    setActiveProjectIdState(id);
    try {
      if (id) window.localStorage.setItem("of.activeProjectId", id);
      else window.localStorage.removeItem("of.activeProjectId");
    } catch {
      /* ignore */
    }
  }, []);

  const refreshModels = useCallback(async () => {
    setModels(await api.models.list());
  }, []);

  const refreshChannels = useCallback(async () => {
    setChannels(await api.channels.list());
  }, []);

  const refreshProjects = useCallback(async (): Promise<ProjectList | null> => {
    try {
      const data = await api.projects.list({ include_folders: true });
      setProjects(data.items);
      setActiveProjectIdState((current) => {
        if (!current) return "";
        return data.items.some((item) => item.id === current) ? current : "";
      });
      return data;
    } catch {
      return null;
    }
  }, []);

  const authBlocked = Boolean(auth?.auth_enabled && !auth.user);
  const canPoll = auth !== null && !authBlocked && !error;

  const refreshActiveJobs = useCallback(async () => {
    if (!canPoll) return [];
    try {
      const data = await api.jobs.list({ status: "active", limit: 50 });
      setActiveJobs((current) => {
        const prevSig = current.map((j) => `${j.id}:${j.status}:${j.progress}:${j.stage}`).join("|");
        const nextSig = data.items.map((j) => `${j.id}:${j.status}:${j.progress}:${j.stage}`).join("|");
        return prevSig === nextSig ? current : data.items;
      });
      setActiveJobCount((current) => (current === data.total ? current : data.total));
      return data.items;
    } catch {
      return [];
    }
  }, [canPoll]);

  useEffect(() => {
    if (canPoll) void refreshActiveJobs();
  }, [canPoll, refreshActiveJobs]);

  useEffect(() => {
    if (!canPoll) return;
    const delay = activeJobCount > 0 ? 2500 : 6000;
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refreshActiveJobs();
    }, delay);
    return () => window.clearInterval(timer);
  }, [canPoll, activeJobCount, refreshActiveJobs]);

  const refreshAuth = useCallback(async () => {
    try {
      const status = await api.auth.status();
      setAuth(status);
      return status;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    let pending = false;
    setOnUnauthorized(() => {
      if (pending) return;
      pending = true;
      void refreshAuth().finally(() => {
        pending = false;
      });
    });
    return () => setOnUnauthorized(null);
  }, [refreshAuth]);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const nextAuth = await api.auth.status();
      setAuth(nextAuth);
      if (nextAuth.auth_enabled && !nextAuth.user) {
        setError(null);
        setLoading(false);
        return;
      }
      const [nextCatalog, nextModels, nextChannels, nextSettings, nextProjects] = await Promise.all([
        api.catalog(),
        api.models.list(),
        api.channels.list(),
        api.settings.get(),
        api.projects.list({ include_folders: true }).catch(() => ({ items: [], unassigned_assets: 0 })),
      ]);
      setCatalog(nextCatalog);
      setModels(nextModels);
      setChannels(nextChannels);
      setSettings(nextSettings);
      setProjects(nextProjects.items);
      setActiveProjectIdState((current) =>
        current && !nextProjects.items.some((item) => item.id === current) ? "" : current,
      );
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "初始化失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.auth.logout();
    } catch {
      /* ignore */
    }
    setActiveJobs([]);
    setActiveJobCount(0);
    await refresh();
  }, [refresh]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const saveSetting = useCallback(async (key: string, value: string) => {
    const next = await api.settings.save({ [key]: value });
    setSettings(next);
  }, []);

  const saveSettings = useCallback(async (values: Record<string, string>) => {
    const next = await api.settings.save(values);
    setSettings(next);
  }, []);

  const value = useMemo<StoreValue>(
    () => ({
      auth,
      catalog,
      models,
      channels,
      projects,
      activeProjectId,
      setActiveProjectId,
      settings,
      activeJobs,
      activeJobCount,
      loading,
      error,
      toasts,
      toast,
      dismiss,
      refresh,
      refreshAuth,
      logout,
      refreshModels,
      refreshChannels,
      refreshProjects,
      refreshActiveJobs,
      saveSetting,
      saveSettings,
      theme,
      resolvedTheme,
      setTheme,
    }),
    [
      auth,
      catalog,
      models,
      channels,
      projects,
      activeProjectId,
      setActiveProjectId,
      settings,
      activeJobs,
      activeJobCount,
      loading,
      error,
      toasts,
      toast,
      dismiss,
      refresh,
      refreshAuth,
      logout,
      refreshModels,
      refreshChannels,
      refreshProjects,
      refreshActiveJobs,
      saveSetting,
      saveSettings,
      theme,
      resolvedTheme,
      setTheme,
    ],
  );

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}

export function useStore(): StoreValue {
  const value = useContext(StoreContext);
  if (!value) throw new Error("useStore must be used inside StoreProvider");
  return value;
}
