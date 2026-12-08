# D3 收尾方案：自由画布节点图、项目离线打包与 MCP / Agent 网关（M3）

> 状态：已完成（2026-12-08）
> 日期：2026-12-08
> 路线定位：D3 影视工作室 · 第三里程碑（补齐自由画布节点编排、项目离线归档包与标准 MCP 外部 Agent 网关）
> 不变原则：本地优先、SQLite 单进程、单模型单渠道不兜底、受现有访问保护中间件统一约束

---

## 1. 模块一：自由画布节点图与项目离线打包（Schema v12 → v13）

升级前自动备份 `oneframe.db.v12.bak`。

### 1.1 数据表

```sql
CREATE TABLE IF NOT EXISTS canvases (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT '创意画布',
  nodes TEXT NOT NULL DEFAULT '[]',
  edges TEXT NOT NULL DEFAULT '[]',
  viewport TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_canvases_project ON canvases(project_id, updated_at DESC);
```

节点类型：
- `note`：灵感便签
- `prompt`：提示词节点（连线至下游 `generate` 时自动贡献提示词片段）
- `asset`：素材节点（连线至下游 `generate` 时自动作为参考图传入）
- `generate`：生成节点（汇聚上游所有 `prompt` 文本与 `asset`/`generate` 产出的图像，提交标准 `jobs` 任务，完成后由 `worker` 自动回填 `output_asset_id`）

### 1.2 接口（`backend/app/api/canvases.py`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/projects/{pid}/canvases` | 列出/新建自由画布 |
| GET/PUT/DELETE | `/api/projects/{pid}/canvases/{cid}` | 读取（附 `asset_map`）、保存节点/连线/视口、删除 |
| POST | `/api/projects/{pid}/canvases/{cid}/nodes/{nid}/run` | 环路检测 + 上游依赖汇聚 + 提交生成任务并自动回写节点结果 |
| GET | `/api/projects/{pid}/export.zip` | 项目离线归档包（含 `project.json`、`script.fountain`、分镜/时间线/画布数据与项目媒体文件） |

---

## 2. 模块二：标准 MCP / Agent 外部调度网关（`backend/app/api/mcp.py`）

实现标准 **MCP JSON-RPC 2.0 HTTP 网关 `POST /api/mcp`** 与信息端点 `GET /api/mcp/info`：
- 支持方法：`initialize`、`ping`、`tools/list`、`tools/call`；
- 暴露工具：`oneframe_list_models`、`oneframe_list_projects`、`oneframe_create_project`、`oneframe_search_library`、`oneframe_generate`、`oneframe_get_job`、`oneframe_list_assets`、`oneframe_get_storyboard`、`oneframe_import_script`；
- 完全复用后端权限中间件与单模型单渠道路由规则；在「设置」页提供一键复制 MCP 客户端配置 JSON。

---

## 3. 前端改动

- 侧栏主导航新增「**画布**」（`#/canvas`），新增 `frontend/src/pages/Canvas.tsx`（可拖拽节点、SVG 曲线连线、缩放、素材节点绑定、生成节点一键运行与结果回显、以及「离线打包导出 ZIP」入口）。
- `Projects.tsx` 顶栏同步增加「离线打包 ZIP」快捷按钮。
- `Settings.tsx` 新增「Agent / MCP 网关」卡片展示本机 MCP 端点、可用工具列表与一键复制配置。

---

## 4. 实施与验证记录（2026-12-08）

- Schema 升级至 v13（自动备份 `.v12.bak`），新增 `canvases` 表。
- 落地 `backend/app/api/canvases.py`（画布 CRUD、拓扑环路检测与上游提示词/参考图自动汇聚执行、结果自动回写节点 `output_asset_id`、以及项目离线归档 ZIP 导出 `GET /api/projects/{pid}/export.zip`）。
- 落地 `backend/app/api/mcp.py`（标准 MCP JSON-RPC 2.0 端点 `POST /api/mcp` 与配置端点 `GET /api/mcp/info`，暴露 9 个创作与项目管理工具）。
- 落地前端 `frontend/src/pages/Canvas.tsx` 与 `frontend/src/components/McpGatewayCard.tsx`。
- 回归测试：`backend/tests/test_d3_canvas_and_mcp.py` 全部通过；后端全量 `100 passed`，前端 `npm run build` 0 报错通过。
