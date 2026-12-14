import { lazy, Suspense, useState } from "react";
import {
  Activity,
  Aperture,
  BarChart3,
  BookOpen,
  Boxes,
  Clapperboard,
  Film,
  FolderKanban,
  History,
  Images,
  LayoutGrid,
  ListTodo,
  Lock,
  LogOut,
  Moon,
  Settings2,
  Sparkles,
  Sun,
  UserRound,
  Wifi,
  Workflow,
} from "lucide-react";
import { api, ApiError } from "./lib/api";
import { ROUTES, useHashRoute } from "./lib/hooks";
import { useStore } from "./lib/store";
import { Button, Field, IconButton, ToastHost } from "./components/ui";
import TaskCenter from "./components/TaskCenter";
const Studio = lazy(() => import("./pages/Studio"));
const Projects = lazy(() => import("./pages/Projects"));
const Director = lazy(() => import("./pages/Director"));
const TimelinePage = lazy(() => import("./pages/Timeline"));
const CanvasPage = lazy(() => import("./pages/Canvas"));
const Models = lazy(() => import("./pages/Models"));
const Library = lazy(() => import("./pages/Library"));
const Gallery = lazy(() => import("./pages/Gallery"));
const Records = lazy(() => import("./pages/Records"));
const Insights = lazy(() => import("./pages/Insights"));
const SettingsPage = lazy(() => import("./pages/Settings"));

const ICONS: Record<string, typeof Sparkles> = {
  studio: Sparkles,
  projects: FolderKanban,
  director: Clapperboard,
  timeline: Film,
  canvas: Workflow,
  models: Boxes,
  library: Images,
  gallery: LayoutGrid,
  records: History,
  insights: BarChart3,
  settings: Settings2,
};

export default function App() {
  const [route, navigate] = useHashRoute();
  const {
    auth,
    loading,
    error,
    models,
    channels,
    projects,
    activeProjectId,
    setActiveProjectId,
    activeJobCount,
    refresh,
    logout,
    toast,
    resolvedTheme,
    setTheme,
  } = useStore();
  const [taskOpen, setTaskOpen] = useState(false);
  const [loginUser, setLoginUser] = useState("");
  const [loginPass, setLoginPass] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const active = activeJobCount;

  const meta = ROUTES.find((item) => item.id === route) ?? ROUTES[0];
  const realChannels = channels.filter((channel) => channel.protocol !== "mock").length;
  const activeProjects = projects.filter((project) => project.status === "active");

  const submitLogin = async () => {
    if (!loginUser.trim() || !loginPass) {
      toast("请输入用户名和密码", "error");
      return;
    }
    setLoginBusy(true);
    try {
      await api.auth.login({ username: loginUser.trim(), password: loginPass });
      setLoginPass("");
      toast("登录成功", "success");
      await refresh();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "登录失败", "error");
    } finally {
      setLoginBusy(false);
    }
  };

  if (!loading && auth?.auth_enabled && !auth.user) {
    return (
      <div className="login-shell">
        <div className="login-card panel">
          <div className="login-head">
            <span className="brand-mark">
              <Lock size={18} />
            </span>
            <div>
              <strong>一格 · OneFrame</strong>
              <p>当前本地工作台已开启访问保护，请使用成员账号登录</p>
            </div>
          </div>
          <Field label="用户名">
            <input
              className="input"
              value={loginUser}
              onChange={(event) => setLoginUser(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void submitLogin();
              }}
              placeholder="admin"
              autoFocus
            />
          </Field>
          <Field label="密码">
            <input
              className="input"
              type="password"
              value={loginPass}
              onChange={(event) => setLoginPass(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void submitLogin();
              }}
              placeholder="请输入密码"
            />
          </Field>
          <Button variant="primary" loading={loginBusy} onClick={() => void submitLogin()}>
            登录工作台
          </Button>
        </div>
        <ToastHost />
      </div>
    );
  }

  return (
    <div className="app">
      <aside className="rail">
        <button className="brand" onClick={() => navigate("studio")} title="一格 OneFrame">
          <span className="brand-mark">
            <svg viewBox="0 0 28 28" aria-hidden="true">
              <rect x="3.5" y="3.5" width="21" height="21" rx="6" />
              <rect x="10" y="10" width="8" height="8" rx="2.4" />
              <circle cx="21.4" cy="6.6" r="1.5" />
            </svg>
          </span>
          <span className="brand-text">
            <strong>一格</strong>
            <em>ONEFRAME</em>
          </span>
        </button>

        <nav className="rail-nav">
          {ROUTES.map((item) => {
            const Icon = ICONS[item.id];
            return (
              <button
                key={item.id}
                className={`rail-item ${route === item.id ? "is-active" : ""}`}
                onClick={() => navigate(item.id)}
                aria-current={route === item.id}
              >
                <Icon size={18} strokeWidth={1.75} />
                <span>{item.label}</span>
                {item.id === "studio" && active > 0 && <i className="rail-badge">{active}</i>}
              </button>
            );
          })}
        </nav>

        <div className="rail-foot">
          <a className="rail-link" href="/docs" target="_blank" rel="noreferrer" title="FastAPI 接口文档">
            <BookOpen size={17} strokeWidth={1.7} />
          </a>
          <span className="rail-status" title={realChannels ? `${realChannels} 个已接入服务` : "仅离线演示"}>
            <Wifi size={16} strokeWidth={1.7} />
            <i className={realChannels ? "is-ok" : ""} />
          </span>
        </div>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <div className="crumbs">
            <span>一格</span>
            <i>/</i>
            <strong>{meta.label}</strong>
          </div>
          <div className="top-actions">
            {projects.length > 0 && (
              <label className="project-switcher" title="当前创作归属项目">
                <FolderKanban size={14} />
                <select
                  className="project-switcher-select"
                  value={activeProjectId}
                  onChange={(event) => setActiveProjectId(event.target.value)}
                >
                  <option value="">不限项目</option>
                  {activeProjects.map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))}
                  {projects
                    .filter((project) => project.status === "archived")
                    .map((project) => (
                      <option key={project.id} value={project.id}>
                        [归档] {project.name}
                      </option>
                    ))}
                </select>
              </label>
            )}
            {active > 0 && (
              <span className="live-pill">
                <Activity size={14} />
                {active} 个任务进行中
              </span>
            )}
            <IconButton
              label={resolvedTheme === "light" ? "切换到深色" : "切换到浅色"}
              onClick={() => setTheme(resolvedTheme === "light" ? "dark" : "light")}
            >
              {resolvedTheme === "light" ? <Moon size={16} /> : <Sun size={16} />}
            </IconButton>
            <Button
              variant="ghost"
              size="sm"
              icon={<ListTodo size={15} />}
              onClick={() => setTaskOpen(true)}
            >
              任务{active > 0 ? ` · ${active}` : ""}
            </Button>
            <span className="model-pill" title="已接入的创作模型">
              <Aperture size={14} />
              {models.filter((model) => model.available).length} / {models.length} 模型可用
            </span>
            {auth?.auth_enabled && auth.user && (
              <span className="user-pill" title={`@${auth.user.username} (${auth.user.role})`}>
                <UserRound size={13} />
                <span>{auth.user.display_name}</span>
                <button
                  type="button"
                  className="folder-mini-btn"
                  title="退出登录"
                  onClick={() => void logout()}
                >
                  <LogOut size={12} />
                </button>
              </span>
            )}
            {route !== "studio" && (
              <Button
                variant="soft"
                size="sm"
                icon={<Sparkles size={14} style={{ color: "var(--accent)" }} />}
                onClick={() => navigate("studio")}
              >
                开始创作
              </Button>
            )}
          </div>
        </header>

        <main className="page">
          {loading && (
            <div className="boot">
              <span className="spinner" />
              <p>正在唤醒本地工作台…</p>
            </div>
          )}
          {!loading && error && (
            <div className="boot boot-error">
              <h2>连接不上本地服务</h2>
              <p>{error}</p>
              <Button variant="primary" onClick={() => void refresh()}>
                重试
              </Button>
            </div>
          )}
          {!loading && !error && (
            <Suspense
              fallback={
                <div className="boot">
                  <span className="spinner" />
                  <p>正在加载页面…</p>
                </div>
              }
            >
              {route === "studio" && <Studio onGoModels={() => navigate("models")} />}
              {route === "projects" && <Projects onGoStudio={() => navigate("studio")} />}
              {route === "director" && <Director onGoStudio={() => navigate("studio")} onGoProjects={() => navigate("projects")} />}
              {route === "timeline" && <TimelinePage onGoProjects={() => navigate("projects")} />}
              {route === "canvas" && <CanvasPage onGoProjects={() => navigate("projects")} />}
              {route === "models" && <Models />}
              {route === "library" && <Library onUse={() => navigate("studio")} />}
              {route === "gallery" && <Gallery />}
              {route === "records" && <Records />}
              {route === "insights" && <Insights />}
              {route === "settings" && <SettingsPage />}
            </Suspense>
          )}
        </main>
      </div>
      <TaskCenter open={taskOpen} onClose={() => setTaskOpen(false)} />
      <ToastHost />
    </div>
  );
}
