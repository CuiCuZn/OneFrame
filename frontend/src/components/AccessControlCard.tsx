import { useCallback, useEffect, useState } from "react";
import { KeyRound, Shield, ShieldCheck, Trash2, UserPlus } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import type { AuthUser, UserRole } from "../lib/types";
import { Badge, Button, Field, IconButton, Modal, Toggle } from "./ui";

const ROLE_LABEL: Record<UserRole, string> = {
  admin: "管理员",
  editor: "创作者",
  viewer: "只读成员",
};

export default function AccessControlCard() {
  const { auth, refresh, refreshAuth, toast } = useStore();
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [setupUser, setSetupUser] = useState("admin");
  const [setupName, setSetupName] = useState("管理员");
  const [setupPass, setSetupPass] = useState("");
  const [setupBusy, setSetupBusy] = useState(false);

  const [newUsername, setNewUsername] = useState("");
  const [newDisplay, setNewDisplay] = useState("");
  const [newRole, setNewRole] = useState<UserRole>("editor");
  const [newPass, setNewPass] = useState("");
  const [creating, setCreating] = useState(false);
  const [resetTarget, setResetTarget] = useState<AuthUser | null>(null);
  const [resetPass, setResetPass] = useState("");
  const [resetBusy, setResetBusy] = useState(false);

  const enabled = Boolean(auth?.auth_enabled);
  const hasAdmin = Boolean(auth?.has_admin);
  const canManage = !enabled || auth?.user?.role === "admin";

  const loadUsers = useCallback(async () => {
    if (!canManage) return;
    try {
      const res = await api.auth.listUsers();
      setUsers(res.items);
    } catch {
      /* ignore */
    }
  }, [canManage]);

  useEffect(() => {
    if (hasAdmin && canManage) {
      void loadUsers();
    }
  }, [hasAdmin, canManage, loadUsers]);

  const handleSetup = async () => {
    if (!setupUser.trim() || setupPass.length < 4) {
      toast("请填写用户名和至少 4 位密码", "error");
      return;
    }
    setSetupBusy(true);
    try {
      await api.auth.setup({
        username: setupUser.trim(),
        display_name: setupName.trim() || setupUser.trim(),
        password: setupPass,
      });
      setSetupPass("");
      toast("已创建管理员并开启本地访问保护", "success");
      await refresh();
      await loadUsers();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "开启失败", "error");
    } finally {
      setSetupBusy(false);
    }
  };

  const toggleMode = async (next: boolean) => {
    try {
      await api.auth.setMode(next);
      toast(next ? "已开启访问保护" : "已关闭访问保护（恢复免登录模式）", "success");
      await refreshAuth();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "切换失败", "error");
    }
  };

  const handleCreateUser = async () => {
    if (!newUsername.trim() || newPass.length < 4) {
      toast("请填写成员用户名与至少 4 位密码", "error");
      return;
    }
    setCreating(true);
    try {
      await api.auth.createUser({
        username: newUsername.trim(),
        display_name: newDisplay.trim() || newUsername.trim(),
        role: newRole,
        password: newPass,
      });
      setNewUsername("");
      setNewDisplay("");
      setNewPass("");
      toast("已添加成员", "success");
      await loadUsers();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "添加成员失败", "error");
    } finally {
      setCreating(false);
    }
  };

  const changeRole = async (user: AuthUser, role: UserRole) => {
    try {
      await api.auth.patchUser(user.id, { role });
      toast("角色已更新", "success");
      await loadUsers();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "更新角色失败", "error");
    }
  };

  const resetPassword = (user: AuthUser) => {
    setResetTarget(user);
    setResetPass("");
  };

  const confirmResetPassword = async () => {
    if (!resetTarget) return;
    if (resetPass.length < 4) {
      toast("密码至少 4 位", "error");
      return;
    }
    setResetBusy(true);
    try {
      await api.auth.patchUser(resetTarget.id, { password: resetPass });
      toast("密码已重置并撤销该成员旧会话", "success");
      setResetTarget(null);
      setResetPass("");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "重置失败", "error");
    } finally {
      setResetBusy(false);
    }
  };

  const removeUser = async (user: AuthUser) => {
    if (!window.confirm(`删除成员「${user.display_name}（${user.username}）」？`)) return;
    try {
      await api.auth.deleteUser(user.id);
      toast("成员已删除", "success");
      await loadUsers();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  return (
    <section className="panel">
      <div className="panel-head">
        <span className="panel-title">
          {enabled ? <ShieldCheck size={15} /> : <Shield size={15} />} 访问保护与成员
        </span>
        <Badge tone={enabled ? "ok" : "neutral"} dot={enabled}>
          {enabled ? "已保护" : "默认免登录"}
        </Badge>
      </div>
      <div className="panel-pad" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {!hasAdmin ? (
          <>
            <p className="hint-block" style={{ margin: 0 }}>
              单人本机使用无需开启。如需局域网共享或防止他人误删/查看密钥，可初始化管理员开启密码登录与三级角色（管理员 / 创作者 / 只读）。
            </p>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
              <Field label="管理员用户名">
                <input
                  className="input"
                  value={setupUser}
                  onChange={(event) => setSetupUser(event.target.value)}
                  placeholder="admin"
                />
              </Field>
              <Field label="显示名">
                <input
                  className="input"
                  value={setupName}
                  onChange={(event) => setSetupName(event.target.value)}
                  placeholder="管理员"
                />
              </Field>
            </div>
            <Field label="初始密码（至少 4 位）">
              <input
                className="input"
                type="password"
                value={setupPass}
                onChange={(event) => setSetupPass(event.target.value)}
                placeholder="请输入密码"
              />
            </Field>
            <div>
              <Button variant="primary" size="sm" loading={setupBusy} onClick={() => void handleSetup()}>
                创建管理员并开启保护
              </Button>
            </div>
          </>
        ) : !canManage ? (
          <p className="hint-block" style={{ margin: 0 }}>
            当前以 <strong>{auth?.user?.display_name}</strong>（{ROLE_LABEL[auth?.user?.role ?? "viewer"]}）身份登录。仅管理员可开关访问保护或管理成员。
          </p>
        ) : (
          <>
            <div className="setting-row" style={{ paddingTop: 0 }}>
              <div>
                <strong>启用本地密码登录</strong>
                <em>开启后未登录用户无法访问接口；关闭即恢复单人免登录</em>
              </div>
              <Toggle
                checked={enabled}
                label="启用本地密码登录"
                onChange={(value) => void toggleMode(value)}
              />
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <strong style={{ fontSize: 12 }}>成员列表（{users.length}）</strong>
              {users.map((user) => (
                <div className="member-row" key={user.id}>
                  <div className="member-info">
                    <strong>{user.display_name}</strong>
                    <span>@{user.username}</span>
                  </div>
                  <select
                    className="select select-compact"
                    value={user.role}
                    onChange={(event) => void changeRole(user, event.target.value as UserRole)}
                  >
                    <option value="admin">管理员</option>
                    <option value="editor">创作者</option>
                    <option value="viewer">只读成员</option>
                  </select>
                  <IconButton label="重置密码" onClick={() => void resetPassword(user)}>
                    <KeyRound size={13} />
                  </IconButton>
                  <IconButton label="删除成员" onClick={() => void removeUser(user)}>
                    <Trash2 size={13} />
                  </IconButton>
                </div>
              ))}
            </div>

            <div className="member-add">
              <strong style={{ fontSize: 12 }}>新增成员</strong>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6 }}>
                <input
                  className="input"
                  style={{ height: 32, fontSize: 12 }}
                  value={newUsername}
                  onChange={(event) => setNewUsername(event.target.value)}
                  placeholder="用户名（英文/数字）"
                />
                <input
                  className="input"
                  style={{ height: 32, fontSize: 12 }}
                  value={newDisplay}
                  onChange={(event) => setNewDisplay(event.target.value)}
                  placeholder="显示名（可选）"
                />
                <select
                  className="select select-compact"
                  style={{ width: "100%", height: 32 }}
                  value={newRole}
                  onChange={(event) => setNewRole(event.target.value as UserRole)}
                >
                  <option value="editor">创作者（可生成/管理项目）</option>
                  <option value="viewer">只读成员（仅浏览/导出）</option>
                  <option value="admin">管理员（全部权限）</option>
                </select>
                <input
                  className="input"
                  style={{ height: 32, fontSize: 12 }}
                  type="password"
                  value={newPass}
                  onChange={(event) => setNewPass(event.target.value)}
                  placeholder="初始密码（≥4位）"
                />
              </div>
              <div>
                <Button
                  size="sm"
                  variant="soft"
                  icon={<UserPlus size={13} />}
                  loading={creating}
                  onClick={() => void handleCreateUser()}
                >
                  添加成员
                </Button>
              </div>
            </div>
          </>
        )}
      </div>
      <Modal
        open={Boolean(resetTarget)}
        title={`重置密码 · ${resetTarget?.display_name ?? ""}`}
        subtitle="重置后该成员在其他设备上的登录会话会立即失效。"
        width={420}
        onClose={() => {
          setResetTarget(null);
          setResetPass("");
        }}
        footer={
          <>
            <Button
              variant="ghost"
              onClick={() => {
                setResetTarget(null);
                setResetPass("");
              }}
            >
              取消
            </Button>
            <Button variant="primary" loading={resetBusy} onClick={() => void confirmResetPassword()}>
              确认重置
            </Button>
          </>
        }
      >
        <Field label="新密码（至少 4 位）">
          <input
            className="input"
            type="password"
            value={resetPass}
            onChange={(event) => setResetPass(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") void confirmResetPassword();
            }}
            placeholder="输入新密码"
            autoFocus
          />
        </Field>
      </Modal>
    </section>
  );
}
