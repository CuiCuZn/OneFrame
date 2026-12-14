"""SQLite persistence layer (WAL, foreign keys, small typed helpers)."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_meta (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channels (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  protocol TEXT NOT NULL,
  base_url TEXT NOT NULL DEFAULT '',
  headers TEXT NOT NULL DEFAULT '{}',
  enabled INTEGER NOT NULL DEFAULT 1,
  note TEXT NOT NULL DEFAULT '',
  max_concurrency INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channel_keys (
  id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  label TEXT NOT NULL DEFAULT '',
  secret TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'untested',
  cooldown_until TEXT,
  fail_count INTEGER NOT NULL DEFAULT 0,
  ok_count INTEGER NOT NULL DEFAULT 0,
  last_used_at TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_keys_channel ON channel_keys(channel_id);

CREATE TABLE IF NOT EXISTS models (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  modality TEXT NOT NULL,
  channel_id TEXT NOT NULL DEFAULT '',
  upstream_model TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  caps TEXT NOT NULL DEFAULT '{}',
  params TEXT NOT NULL DEFAULT '{}',
  price TEXT NOT NULL DEFAULT '{}',
  overrides TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  cover_asset_id TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  sort_order INTEGER NOT NULL DEFAULT 0,
  meta TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS project_folders (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  parent_id TEXT,
  cover_asset_id TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_folders_project ON project_folders(project_id, sort_order, created_at);

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  model_id TEXT,
  model_name TEXT NOT NULL DEFAULT '',
  channel_name TEXT NOT NULL DEFAULT '',
  modality TEXT NOT NULL DEFAULT 'image',
  project_id TEXT,
  folder_id TEXT,
  request TEXT NOT NULL,
  status TEXT NOT NULL,
  stage TEXT NOT NULL DEFAULT '',
  progress REAL NOT NULL DEFAULT 0,
  route_id TEXT,
  channel_id TEXT,
  key_id TEXT,
  upstream_job_id TEXT,
  attempts TEXT NOT NULL DEFAULT '[]',
  error TEXT,
  price REAL NOT NULL DEFAULT 0,
  currency TEXT NOT NULL DEFAULT 'USD',
  external_url TEXT,
  canceled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS assets (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  path TEXT,
  thumb_path TEXT,
  poster_path TEXT,
  width INTEGER,
  height INTEGER,
  duration_ms INTEGER,
  bytes INTEGER,
  job_id TEXT,
  prompt TEXT NOT NULL DEFAULT '',
  negative TEXT NOT NULL DEFAULT '',
  model_id TEXT,
  model_name TEXT NOT NULL DEFAULT '',
  channel_name TEXT NOT NULL DEFAULT '',
  params TEXT NOT NULL DEFAULT '{}',
  favorite INTEGER NOT NULL DEFAULT 0,
  adopted INTEGER NOT NULL DEFAULT 0,
  locked INTEGER NOT NULL DEFAULT 0,
  locked_at TEXT,
  locked_by TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  origin TEXT NOT NULL DEFAULT 'generated',
  meta TEXT NOT NULL DEFAULT '{}',
  parent_id TEXT,
  root_id TEXT,
  tool TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  project_id TEXT,
  folder_id TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_created ON assets(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_assets_job ON assets(job_id);

CREATE TABLE IF NOT EXISTS asset_refs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'reference',
  variant TEXT NOT NULL DEFAULT 'base',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_refs_source ON asset_refs(source_asset_id);
CREATE INDEX IF NOT EXISTS idx_asset_refs_target ON asset_refs(target_type, target_id);

CREATE TABLE IF NOT EXISTS asset_subtitles (
  id TEXT PRIMARY KEY,
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  language TEXT NOT NULL DEFAULT 'zh',
  label TEXT NOT NULL DEFAULT '默认字幕',
  source TEXT NOT NULL DEFAULT 'manual',
  segments TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_subtitles_asset ON asset_subtitles(asset_id, created_at);

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT 'editor',
  password_hash TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_sessions (
  token TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id);

CREATE TABLE IF NOT EXISTS story_scenes (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  chapter TEXT NOT NULL DEFAULT '',
  scene_no INTEGER NOT NULL DEFAULT 1,
  heading TEXT NOT NULL,
  location TEXT NOT NULL DEFAULT '',
  time_of_day TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scenes_project ON story_scenes(project_id, sort_order, scene_no);

CREATE TABLE IF NOT EXISTS story_characters (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  appearance TEXT NOT NULL DEFAULT '',
  voice_preset TEXT NOT NULL DEFAULT '',
  voice_ref_asset_id TEXT,
  ref_asset_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_story_characters_project ON story_characters(project_id, created_at);

CREATE TABLE IF NOT EXISTS storyboard_shots (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  scene_id TEXT NOT NULL REFERENCES story_scenes(id) ON DELETE CASCADE,
  shot_no INTEGER NOT NULL DEFAULT 1,
  title TEXT NOT NULL DEFAULT '',
  shot_size TEXT NOT NULL DEFAULT '中景',
  camera_angle TEXT NOT NULL DEFAULT '平视',
  camera_move TEXT NOT NULL DEFAULT '固定',
  duration_ms INTEGER NOT NULL DEFAULT 4000,
  prompt TEXT NOT NULL DEFAULT '',
  video_prompt TEXT NOT NULL DEFAULT '',
  speaker TEXT NOT NULL DEFAULT '',
  dialogue TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  ref_asset_ids TEXT NOT NULL DEFAULT '[]',
  entity_ids TEXT NOT NULL DEFAULT '[]',
  hero_asset_id TEXT,
  audio_asset_id TEXT,
  last_frame_asset_id TEXT,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shots_scene ON storyboard_shots(scene_id, sort_order, shot_no);
CREATE INDEX IF NOT EXISTS idx_shots_project ON storyboard_shots(project_id, sort_order);

CREATE TABLE IF NOT EXISTS shot_assets (
  shot_id TEXT NOT NULL REFERENCES storyboard_shots(id) ON DELETE CASCADE,
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'candidate',
  created_at TEXT NOT NULL,
  PRIMARY KEY (shot_id, asset_id)
);
CREATE INDEX IF NOT EXISTS idx_shot_assets_asset ON shot_assets(asset_id);

CREATE TABLE IF NOT EXISTS timelines (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT '主时间线',
  width INTEGER NOT NULL DEFAULT 1280,
  height INTEGER NOT NULL DEFAULT 720,
  fps INTEGER NOT NULL DEFAULT 24,
  tracks TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_timelines_project ON timelines(project_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS timeline_snapshots (
  id TEXT PRIMARY KEY,
  timeline_id TEXT NOT NULL REFERENCES timelines(id) ON DELETE CASCADE,
  label TEXT NOT NULL DEFAULT '',
  tracks TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_timeline_snapshots_tl ON timeline_snapshots(timeline_id, created_at DESC);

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

CREATE TABLE IF NOT EXISTS project_entities (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  appearance TEXT NOT NULL DEFAULT '',
  voice_id TEXT NOT NULL DEFAULT '',
  voice_name TEXT NOT NULL DEFAULT '',
  voice_speed REAL NOT NULL DEFAULT 1.0,
  primary_asset_id TEXT,
  sheet_asset_id TEXT,
  meta TEXT NOT NULL DEFAULT '{}',
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_unique ON project_entities(project_id, kind, name);
CREATE INDEX IF NOT EXISTS idx_entities_project ON project_entities(project_id, kind, sort_order, created_at);

CREATE TABLE IF NOT EXISTS library_items (
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL DEFAULT 'folder',
  external_id TEXT,
  kind TEXT NOT NULL DEFAULT 'other',
  title TEXT NOT NULL DEFAULT '',
  subtitle TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT '',
  category_path TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  search_text TEXT NOT NULL DEFAULT '',
  image_path TEXT NOT NULL,
  thumb_path TEXT,
  depth_path TEXT,
  depth_thumb_path TEXT,
  has_depth INTEGER NOT NULL DEFAULT 0,
  group_key TEXT NOT NULL DEFAULT '',
  variant_label TEXT NOT NULL DEFAULT '',
  width INTEGER,
  height INTEGER,
  favorite INTEGER NOT NULL DEFAULT 0,
  nsfw INTEGER NOT NULL DEFAULT 0,
  meta TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_library_kind ON library_items(kind, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_library_external ON library_items(source, external_id);

-- One row per (item, dimension, value): the multi-level classification that
-- powers the reference library's category tree and facet chips.
CREATE TABLE IF NOT EXISTS library_facets (
  item_id TEXT NOT NULL REFERENCES library_items(id) ON DELETE CASCADE,
  field TEXT NOT NULL,
  value TEXT NOT NULL,
  level INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (item_id, field, value)
);
CREATE INDEX IF NOT EXISTS idx_library_facets_value ON library_facets(field, value);
CREATE INDEX IF NOT EXISTS idx_library_facets_item ON library_facets(item_id);

CREATE TABLE IF NOT EXISTS settings (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prompts (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'custom',
  text TEXT NOT NULL,
  negative TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  favorite INTEGER NOT NULL DEFAULT 0,
  builtin INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_prompts_category ON prompts(category, favorite, created_at DESC);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex


@contextlib.contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]


def _backup_v1(conn: sqlite3.Connection, source: Path) -> None:
    _backup_copy(conn, source, ".v1.bak")


def _backup_copy(conn: sqlite3.Connection, source: Path, suffix: str) -> None:
    if not source.exists():
        return
    target = source.with_name(source.name + suffix)
    if target.exists():
        return
    conn.commit()
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest, pages=64)
    finally:
        dest.close()


def _migrate_models_v2(conn: sqlite3.Connection, source: Path | None = None) -> int:
    """v1 used ``models`` + ``routes``; v2 binds one model to one channel/model.

    Existing multi-route models are split into independent models so that every
    (vendor, model) pair becomes its own selectable entry.  The original database
    is copied next to the live one before any change.
    """

    if "channel_id" in _table_columns(conn, "models"):
        conn.execute("DROP TABLE IF EXISTS routes")
        return 0

    _backup_v1(conn, source or config.DB_PATH)
    conn.execute("ALTER TABLE models ADD COLUMN channel_id TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE models ADD COLUMN upstream_model TEXT NOT NULL DEFAULT ''")
    conn.execute("ALTER TABLE models ADD COLUMN overrides TEXT NOT NULL DEFAULT '{}'")

    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "routes" not in tables:
        return 0

    created = 0
    models = rows(conn, "SELECT * FROM models")
    for model in models:
        routes = rows(
            conn,
            """
            SELECT r.*, c.name AS channel_name
            FROM routes r LEFT JOIN channels c ON c.id = r.channel_id
            WHERE r.model_id = ?
            ORDER BY r.priority DESC, r.weight DESC
            """,
            (model["id"],),
        )
        if not routes:
            continue
        primary = routes[0]
        conn.execute(
            "UPDATE models SET channel_id=?, upstream_model=?, overrides=? WHERE id=?",
            (
                primary["channel_id"],
                primary["upstream_model"],
                primary["overrides"] or "{}",
                model["id"],
            ),
        )
        for extra in routes[1:]:
            suffix = extra.get("channel_name") or "线路"
            conn.execute(
                """
                INSERT INTO models
                  (id, name, modality, channel_id, upstream_model, description, enabled,
                   caps, params, price, overrides, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id(),
                    f"{model['name']} · {suffix}",
                    model["modality"],
                    extra["channel_id"],
                    extra["upstream_model"],
                    model["description"],
                    int(bool(model["enabled"]) and bool(extra["enabled"])),
                    model["caps"],
                    model["params"],
                    model["price"],
                    extra["overrides"] or "{}",
                    now(),
                    now(),
                ),
            )
            created += 1
    conn.execute("DROP TABLE IF EXISTS routes")
    return created


def _migrate_library_v3(conn: sqlite3.Connection) -> None:
    """v3 adds category paths, a search blob and the facet table.

    Existing rows are reclassified from their source JSON (or from their filenames)
    once, by ``core.library.ensure_taxonomy`` right after startup.
    """

    columns = _table_columns(conn, "library_items")
    if "category_path" not in columns:
        conn.execute("ALTER TABLE library_items ADD COLUMN category_path TEXT NOT NULL DEFAULT ''")
    if "search_text" not in columns:
        conn.execute("ALTER TABLE library_items ADD COLUMN search_text TEXT NOT NULL DEFAULT ''")
    if "nsfw" not in columns:
        conn.execute("ALTER TABLE library_items ADD COLUMN nsfw INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_path ON library_items(category_path)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_nsfw ON library_items(nsfw, kind)")


def _migrate_jobs_v5(conn: sqlite3.Connection) -> None:
    job_columns = _table_columns(conn, "jobs")
    needs_column = "channel_name" not in job_columns
    if needs_column:
        conn.execute("ALTER TABLE jobs ADD COLUMN channel_name TEXT NOT NULL DEFAULT ''")
    schema_ver = scalar(conn, "SELECT v FROM app_meta WHERE k = 'schema_version'")
    try:
        current_ver = int(schema_ver or 0)
    except (TypeError, ValueError):
        current_ver = 0
    if not needs_column and current_ver >= 5:
        return

    conn.execute(
        """
        UPDATE jobs
        SET channel_name = (
            SELECT name FROM channels WHERE channels.id = jobs.channel_id
        )
        WHERE (channel_name IS NULL OR channel_name = '')
          AND channel_id IS NOT NULL AND channel_id != ''
          AND EXISTS (SELECT 1 FROM channels WHERE channels.id = jobs.channel_id)
        """
    )
    conn.execute(
        """
        UPDATE jobs
        SET channel_name = (
            SELECT c.name FROM models m
            JOIN channels c ON c.id = m.channel_id
            WHERE m.id = jobs.model_id
        )
        WHERE (channel_name IS NULL OR channel_name = '')
          AND model_id IS NOT NULL AND model_id != ''
          AND EXISTS (SELECT 1 FROM models m JOIN channels c ON c.id = m.channel_id WHERE m.id = jobs.model_id)
        """
    )
    empty_rows = rows(conn, "SELECT id, request FROM jobs WHERE channel_name IS NULL OR channel_name = ''")
    for r in empty_rows:
        req = loads(r.get("request"), {})
        cname = req.get("channel_name")
        if cname:
            conn.execute("UPDATE jobs SET channel_name = ? WHERE id = ?", (cname, r["id"]))


def _migrate_v6(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v6 adds reference variants/depth, asset lineage and the prompt library."""

    asset_columns = set(_table_columns(conn, "assets"))
    library_columns = set(_table_columns(conn, "library_items"))
    asset_fields = {"parent_id", "root_id", "tool", "version"}
    library_fields = {"group_key", "variant_label", "depth_path", "depth_thumb_path", "has_depth"}
    if asset_fields <= asset_columns and library_fields <= library_columns:
        return

    _backup_copy(conn, source or config.DB_PATH, ".v5.bak")
    for column, ddl in (
        ("parent_id", "ALTER TABLE assets ADD COLUMN parent_id TEXT"),
        ("root_id", "ALTER TABLE assets ADD COLUMN root_id TEXT"),
        ("tool", "ALTER TABLE assets ADD COLUMN tool TEXT NOT NULL DEFAULT ''"),
        ("version", "ALTER TABLE assets ADD COLUMN version INTEGER NOT NULL DEFAULT 1"),
    ):
        if column not in asset_columns:
            conn.execute(ddl)
    for column, ddl in (
        ("group_key", "ALTER TABLE library_items ADD COLUMN group_key TEXT NOT NULL DEFAULT ''"),
        ("variant_label", "ALTER TABLE library_items ADD COLUMN variant_label TEXT NOT NULL DEFAULT ''"),
        ("depth_path", "ALTER TABLE library_items ADD COLUMN depth_path TEXT"),
        ("depth_thumb_path", "ALTER TABLE library_items ADD COLUMN depth_thumb_path TEXT"),
        ("has_depth", "ALTER TABLE library_items ADD COLUMN has_depth INTEGER NOT NULL DEFAULT 0"),
    ):
        if column not in library_columns:
            conn.execute(ddl)

    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_root ON assets(root_id, version)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_parent ON assets(parent_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_group ON library_items(group_key)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_depth ON library_items(has_depth, kind)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS prompts (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          category TEXT NOT NULL DEFAULT 'custom',
          text TEXT NOT NULL,
          negative TEXT NOT NULL DEFAULT '',
          tags TEXT NOT NULL DEFAULT '',
          favorite INTEGER NOT NULL DEFAULT 0,
          builtin INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_prompts_category ON prompts(category, favorite, created_at DESC)"
    )
    conn.execute("UPDATE assets SET root_id = id WHERE root_id IS NULL OR root_id = ''")
    conn.execute("UPDATE assets SET version = 1 WHERE version IS NULL OR version < 1")


def _migrate_v7(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v7 adds asset adoption flag and structured bidirectional asset_refs index."""

    asset_columns = set(_table_columns(conn, "assets"))
    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    schema_ver = scalar(conn, "SELECT v FROM app_meta WHERE k = 'schema_version'")
    try:
        current_ver = int(schema_ver or 0)
    except (TypeError, ValueError):
        current_ver = 0
    needs_column = "adopted" not in asset_columns
    needs_table = "asset_refs" not in tables
    needs_backfill = needs_column or needs_table or current_ver < 7

    if needs_column or needs_table:
        _backup_copy(conn, source or config.DB_PATH, ".v6.bak")
    if needs_column:
        conn.execute("ALTER TABLE assets ADD COLUMN adopted INTEGER NOT NULL DEFAULT 0")
    if needs_table:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS asset_refs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              source_asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
              target_type TEXT NOT NULL,
              target_id TEXT NOT NULL,
              role TEXT NOT NULL DEFAULT 'reference',
              variant TEXT NOT NULL DEFAULT 'base',
              created_at TEXT NOT NULL
            )
            """
        )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_adopted ON assets(adopted, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_asset_refs_source ON asset_refs(source_asset_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_asset_refs_target ON asset_refs(target_type, target_id)")
    if needs_backfill:
        from .core import lineage

        lineage.backfill_refs(conn)


def _migrate_v8(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v8 adds projects, project_folders and nullable project/folder links on assets and jobs."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    asset_columns = set(_table_columns(conn, "assets"))
    job_columns = set(_table_columns(conn, "jobs"))
    needs_projects = "projects" not in tables or "project_folders" not in tables
    needs_asset_cols = not ({"project_id", "folder_id"} <= asset_columns)
    needs_job_cols = not ({"project_id", "folder_id"} <= job_columns)

    if needs_projects or needs_asset_cols or needs_job_cols:
        _backup_copy(conn, source or config.DB_PATH, ".v7.bak")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS projects (
          id TEXT PRIMARY KEY,
          name TEXT NOT NULL,
          description TEXT NOT NULL DEFAULT '',
          cover_asset_id TEXT,
          status TEXT NOT NULL DEFAULT 'active',
          sort_order INTEGER NOT NULL DEFAULT 0,
          meta TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS project_folders (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL,
          parent_id TEXT,
          cover_asset_id TEXT,
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    for column, ddl in (
        ("project_id", "ALTER TABLE assets ADD COLUMN project_id TEXT"),
        ("folder_id", "ALTER TABLE assets ADD COLUMN folder_id TEXT"),
    ):
        if column not in asset_columns:
            conn.execute(ddl)
    for column, ddl in (
        ("project_id", "ALTER TABLE jobs ADD COLUMN project_id TEXT"),
        ("folder_id", "ALTER TABLE jobs ADD COLUMN folder_id TEXT"),
    ):
        if column not in job_columns:
            conn.execute(ddl)

    conn.execute("CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status, updated_at DESC)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_project_folders_project "
        "ON project_folders(project_id, sort_order, created_at)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_project ON assets(project_id, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_folder ON assets(folder_id, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at DESC)")


def _migrate_v9(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v9 adds asset_subtitles table for structured subtitle tracks & transcriptions."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "asset_subtitles" not in tables:
        _backup_copy(conn, source or config.DB_PATH, ".v8.bak")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS asset_subtitles (
          id TEXT PRIMARY KEY,
          asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
          language TEXT NOT NULL DEFAULT 'zh',
          label TEXT NOT NULL DEFAULT '默认字幕',
          source TEXT NOT NULL DEFAULT 'manual',
          segments TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_subtitles_asset ON asset_subtitles(asset_id, created_at)")


def _migrate_v10(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v10 adds immutable asset version locks and optional local users/sessions."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    asset_columns = set(_table_columns(conn, "assets"))
    needs_lock_cols = not ({"locked", "locked_at", "locked_by"} <= asset_columns)
    needs_auth_tables = "users" not in tables or "user_sessions" not in tables

    if needs_lock_cols or needs_auth_tables:
        _backup_copy(conn, source or config.DB_PATH, ".v9.bak")

    for column, ddl in (
        ("locked", "ALTER TABLE assets ADD COLUMN locked INTEGER NOT NULL DEFAULT 0"),
        ("locked_at", "ALTER TABLE assets ADD COLUMN locked_at TEXT"),
        ("locked_by", "ALTER TABLE assets ADD COLUMN locked_by TEXT NOT NULL DEFAULT ''"),
    ):
        if column not in asset_columns:
            conn.execute(ddl)

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
          id TEXT PRIMARY KEY,
          username TEXT NOT NULL UNIQUE,
          display_name TEXT NOT NULL DEFAULT '',
          role TEXT NOT NULL DEFAULT 'editor',
          password_hash TEXT NOT NULL DEFAULT '',
          enabled INTEGER NOT NULL DEFAULT 1,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_sessions (
          token TEXT PRIMARY KEY,
          user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          expires_at TEXT NOT NULL,
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_locked ON assets(locked, created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id)")


def _migrate_v11(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v11 adds story_scenes, storyboard_shots and shot_assets for D3-M1 Director."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if not ({"story_scenes", "storyboard_shots", "shot_assets"} <= tables):
        _backup_copy(conn, source or config.DB_PATH, ".v10.bak")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS story_scenes (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          chapter TEXT NOT NULL DEFAULT '',
          scene_no INTEGER NOT NULL DEFAULT 1,
          heading TEXT NOT NULL,
          location TEXT NOT NULL DEFAULT '',
          time_of_day TEXT NOT NULL DEFAULT '',
          summary TEXT NOT NULL DEFAULT '',
          body TEXT NOT NULL DEFAULT '',
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS storyboard_shots (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          scene_id TEXT NOT NULL REFERENCES story_scenes(id) ON DELETE CASCADE,
          shot_no INTEGER NOT NULL DEFAULT 1,
          title TEXT NOT NULL DEFAULT '',
          shot_size TEXT NOT NULL DEFAULT '中景',
          camera_angle TEXT NOT NULL DEFAULT '平视',
          camera_move TEXT NOT NULL DEFAULT '固定',
          duration_ms INTEGER NOT NULL DEFAULT 4000,
          prompt TEXT NOT NULL DEFAULT '',
          dialogue TEXT NOT NULL DEFAULT '',
          notes TEXT NOT NULL DEFAULT '',
          ref_asset_ids TEXT NOT NULL DEFAULT '[]',
          hero_asset_id TEXT,
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shot_assets (
          shot_id TEXT NOT NULL REFERENCES storyboard_shots(id) ON DELETE CASCADE,
          asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
          role TEXT NOT NULL DEFAULT 'candidate',
          created_at TEXT NOT NULL,
          PRIMARY KEY (shot_id, asset_id)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scenes_project ON story_scenes(project_id, sort_order, scene_no)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shots_scene ON storyboard_shots(scene_id, sort_order, shot_no)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shots_project ON storyboard_shots(project_id, sort_order)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shot_assets_asset ON shot_assets(asset_id)")


def _migrate_v12(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v12 adds timelines and timeline_snapshots tables for D3-M2 nonlinear editing."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if not ({"timelines", "timeline_snapshots"} <= tables):
        _backup_copy(conn, source or config.DB_PATH, ".v11.bak")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS timelines (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL DEFAULT '主时间线',
          width INTEGER NOT NULL DEFAULT 1280,
          height INTEGER NOT NULL DEFAULT 720,
          fps INTEGER NOT NULL DEFAULT 24,
          tracks TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS timeline_snapshots (
          id TEXT PRIMARY KEY,
          timeline_id TEXT NOT NULL REFERENCES timelines(id) ON DELETE CASCADE,
          label TEXT NOT NULL DEFAULT '',
          tracks TEXT NOT NULL DEFAULT '[]',
          created_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_timelines_project ON timelines(project_id, updated_at DESC)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_timeline_snapshots_tl ON timeline_snapshots(timeline_id, created_at DESC)"
    )


def _migrate_v13(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v13 adds canvases table for D3-M3 free node-graph canvas."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "canvases" not in tables:
        _backup_copy(conn, source or config.DB_PATH, ".v12.bak")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS canvases (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL DEFAULT '创意画布',
          nodes TEXT NOT NULL DEFAULT '[]',
          edges TEXT NOT NULL DEFAULT '[]',
          viewport TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_canvases_project ON canvases(project_id, updated_at DESC)")


def _migrate_v14(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v14 adds project_entities (RPS), story_characters, and extends storyboard_shots for D4."""

    tables = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    shot_cols = set(_table_columns(conn, "storyboard_shots")) if "storyboard_shots" in tables else set()
    needs_upgrade = (
        "project_entities" not in tables
        or "story_characters" not in tables
        or (
            "storyboard_shots" in tables
            and not (
                {"entity_ids", "audio_asset_id", "last_frame_asset_id", "video_prompt", "speaker"}
                <= shot_cols
            )
        )
    )
    if needs_upgrade:
        _backup_copy(conn, source or config.DB_PATH, ".v13.bak")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS project_entities (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          kind TEXT NOT NULL,
          name TEXT NOT NULL,
          summary TEXT NOT NULL DEFAULT '',
          appearance TEXT NOT NULL DEFAULT '',
          voice_id TEXT NOT NULL DEFAULT '',
          voice_name TEXT NOT NULL DEFAULT '',
          voice_speed REAL NOT NULL DEFAULT 1.0,
          primary_asset_id TEXT,
          sheet_asset_id TEXT,
          meta TEXT NOT NULL DEFAULT '{}',
          sort_order INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS story_characters (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          name TEXT NOT NULL,
          appearance TEXT NOT NULL DEFAULT '',
          voice_preset TEXT NOT NULL DEFAULT '',
          voice_ref_asset_id TEXT,
          ref_asset_id TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_unique ON project_entities(project_id, kind, name)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_entities_project ON project_entities(project_id, kind, sort_order, created_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_story_characters_project ON story_characters(project_id, created_at)"
    )
    if "storyboard_shots" in tables:
        if "entity_ids" not in shot_cols:
            conn.execute("ALTER TABLE storyboard_shots ADD COLUMN entity_ids TEXT NOT NULL DEFAULT '[]'")
        if "audio_asset_id" not in shot_cols:
            conn.execute("ALTER TABLE storyboard_shots ADD COLUMN audio_asset_id TEXT")
        if "last_frame_asset_id" not in shot_cols:
            conn.execute("ALTER TABLE storyboard_shots ADD COLUMN last_frame_asset_id TEXT")
        if "video_prompt" not in shot_cols:
            conn.execute("ALTER TABLE storyboard_shots ADD COLUMN video_prompt TEXT NOT NULL DEFAULT ''")
        if "speaker" not in shot_cols:
            conn.execute("ALTER TABLE storyboard_shots ADD COLUMN speaker TEXT NOT NULL DEFAULT ''")
    if "channels" in tables and "max_concurrency" not in _table_columns(conn, "channels"):
        conn.execute("ALTER TABLE channels ADD COLUMN max_concurrency INTEGER")


def _migrate_v15(conn: sqlite3.Connection, source: Path | None = None) -> None:
    """v15 adds ``channel_name`` to ``assets`` and backfills existing rows."""

    asset_cols = set(_table_columns(conn, "assets"))
    needs_column = "channel_name" not in asset_cols
    schema_ver = scalar(conn, "SELECT v FROM app_meta WHERE k = 'schema_version'")
    try:
        current_ver = int(schema_ver or 0)
    except (TypeError, ValueError):
        current_ver = 0
    if not needs_column and current_ver >= 15:
        return

    if needs_column:
        _backup_copy(conn, source or config.DB_PATH, ".v14.bak")
        conn.execute("ALTER TABLE assets ADD COLUMN channel_name TEXT NOT NULL DEFAULT ''")

    conn.execute(
        """
        UPDATE assets
        SET channel_name = (
            SELECT j.channel_name FROM jobs j WHERE j.id = assets.job_id
        )
        WHERE (channel_name IS NULL OR channel_name = '')
          AND job_id IS NOT NULL AND job_id != ''
          AND EXISTS (
            SELECT 1 FROM jobs j
            WHERE j.id = assets.job_id AND j.channel_name IS NOT NULL AND j.channel_name != ''
          )
        """
    )
    conn.execute(
        """
        UPDATE assets
        SET channel_name = (
            SELECT c.name FROM models m
            JOIN channels c ON c.id = m.channel_id
            WHERE m.id = assets.model_id
        )
        WHERE (channel_name IS NULL OR channel_name = '')
          AND model_id IS NOT NULL AND model_id != ''
          AND EXISTS (
            SELECT 1 FROM models m
            JOIN channels c ON c.id = m.channel_id
            WHERE m.id = assets.model_id AND c.name IS NOT NULL AND c.name != ''
          )
        """
    )
    empty_rows = rows(
        conn, "SELECT id, meta FROM assets WHERE channel_name IS NULL OR channel_name = ''"
    )
    for row in empty_rows:
        meta = loads(row.get("meta"), {})
        cname = str(meta.get("channel") or "").strip()
        if cname:
            conn.execute("UPDATE assets SET channel_name = ? WHERE id = ?", (cname, row["id"]))


def init_db() -> None:
    config.ensure_dirs()
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        # Take a versioned backup BEFORE executescript(SCHEMA) creates new tables on upgrades.
        existing_tables = {
            row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "app_meta" in existing_tables:
            raw_ver = scalar(conn, "SELECT v FROM app_meta WHERE k = 'schema_version'")
            try:
                cur_ver = int(raw_ver or 0)
            except (TypeError, ValueError):
                cur_ver = 0
            if 0 < cur_ver < 15:
                _backup_copy(conn, config.DB_PATH, f".v{cur_ver}.bak")
        conn.executescript(SCHEMA)
        for key, value in config.DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(k, v) VALUES (?, ?)", (key, value)
            )
        _migrate_models_v2(conn)
        _migrate_library_v3(conn)
        _migrate_jobs_v5(conn)
        _migrate_v6(conn)
        _migrate_v7(conn)
        _migrate_v8(conn)
        _migrate_v9(conn)
        _migrate_v10(conn)
        _migrate_v11(conn)
        _migrate_v12(conn)
        _migrate_v13(conn)
        _migrate_v14(conn)
        _migrate_v15(conn)
        if "max_concurrency" not in _table_columns(conn, "channels"):
            conn.execute("ALTER TABLE channels ADD COLUMN max_concurrency INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_models_channel ON models(channel_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_root ON assets(root_id, version)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_parent ON assets(parent_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_adopted ON assets(adopted, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_locked ON assets(locked, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_project ON assets(project_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_folder ON assets(folder_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_channel_status ON jobs(channel_id, status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_asset_refs_source ON asset_refs(source_asset_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_asset_refs_target ON asset_refs(target_type, target_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_subtitles_asset ON asset_subtitles(asset_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires ON user_sessions(expires_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scenes_project ON story_scenes(project_id, sort_order, scene_no)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_story_characters_project ON story_characters(project_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_shots_scene ON storyboard_shots(scene_id, sort_order, shot_no)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_shots_project ON storyboard_shots(project_id, sort_order)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_shot_assets_asset ON shot_assets(asset_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_timelines_project ON timelines(project_id, updated_at DESC)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_timeline_snapshots_tl ON timeline_snapshots(timeline_id, created_at DESC)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_canvases_project ON canvases(project_id, updated_at DESC)")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_entities_unique ON project_entities(project_id, kind, name)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_entities_project ON project_entities(project_id, kind, sort_order, created_at)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_library_group ON library_items(group_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_library_depth ON library_items(has_depth, kind)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_library_facets_lookup ON library_facets(field, level, value, item_id)"
        )
        conn.execute(
            "INSERT INTO app_meta(k, v) VALUES ('schema_version', '15') "
            "ON CONFLICT(k) DO UPDATE SET v = excluded.v"
        )


def rows(conn: sqlite3.Connection, sql: str, args: tuple | list = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def one(conn: sqlite3.Connection, sql: str, args: tuple | list = ()) -> dict | None:
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def scalar(conn: sqlite3.Connection, sql: str, args: tuple | list = ()) -> Any:
    row = conn.execute(sql, args).fetchone()
    return row[0] if row else None


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def loads(value: str | None, fallback: Any = None) -> Any:
    if not value:
        return {} if fallback is None else fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return {} if fallback is None else fallback


def settings_all(conn: sqlite3.Connection) -> dict[str, str]:
    data = {r["k"]: r["v"] for r in rows(conn, "SELECT k, v FROM settings")}
    return {**config.DEFAULT_SETTINGS, **data}


def setting(conn: sqlite3.Connection, key: str, fallback: str = "") -> str:
    row = one(conn, "SELECT v FROM settings WHERE k = ?", (key,))
    return row["v"] if row else config.DEFAULT_SETTINGS.get(key, fallback)


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(k, v) VALUES (?, ?) "
        "ON CONFLICT(k) DO UPDATE SET v = excluded.v",
        (key, str(value)),
    )


def touch(path: Path) -> str:
    """Relative POSIX path used in URLs/DB when the file lives under data/."""
    try:
        return path.resolve().relative_to(config.DATA_DIR).as_posix()
    except ValueError:
        return str(path.resolve())
