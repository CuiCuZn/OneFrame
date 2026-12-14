from __future__ import annotations

import sqlite3
from pathlib import Path

from app import db


def _v1_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE channels (
          id TEXT PRIMARY KEY, name TEXT, protocol TEXT, base_url TEXT, headers TEXT,
          enabled INTEGER, note TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE models (
          id TEXT PRIMARY KEY, name TEXT, modality TEXT, description TEXT, enabled INTEGER,
          caps TEXT, params TEXT, price TEXT, created_at TEXT, updated_at TEXT
        );
        CREATE TABLE routes (
          id TEXT PRIMARY KEY, model_id TEXT, channel_id TEXT, upstream_model TEXT,
          priority INTEGER, weight INTEGER, enabled INTEGER, overrides TEXT
        );
        """
    )
    now = db.now()
    conn.execute(
        "INSERT INTO channels VALUES ('a', 'A厂', 'openai_image', 'https://a/v1', '{}', 1, '', ?, ?)",
        (now, now),
    )
    conn.execute(
        "INSERT INTO channels VALUES ('c', 'C厂', 'openai_image', 'https://c/v1', '{}', 1, '', ?, ?)",
        (now, now),
    )
    conn.execute(
        "INSERT INTO models VALUES ('m', 'a 模型', 'image', '', 1, '{}', '{}', '{}', ?, ?)",
        (now, now),
    )
    conn.execute("INSERT INTO routes VALUES ('r1', 'm', 'a', 'a-1', 200, 100, 1, '{}')")
    conn.execute("INSERT INTO routes VALUES ('r2', 'm', 'c', 'a-1', 100, 100, 1, '{}')")
    conn.commit()


def test_v1_routes_become_independent_models(tmp_path: Path):
    source = tmp_path / "v1.db"
    conn = sqlite3.connect(source)
    conn.row_factory = sqlite3.Row
    _v1_schema(conn)

    created = db._migrate_models_v2(conn, source)  # noqa: SLF001
    conn.commit()

    assert created == 1
    models = db.rows(conn, "SELECT * FROM models ORDER BY channel_id")
    assert len(models) == 2
    pairs = {(model["channel_id"], model["upstream_model"]) for model in models}
    assert pairs == {("a", "a-1"), ("c", "a-1")}
    assert any(model["name"].endswith("C厂") for model in models)
    tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "routes" not in tables
    conn.close()

    # The v1 database is preserved next to the migrated file.
    assert (tmp_path / "v1.db.v1.bak").exists()
    backup = sqlite3.connect(tmp_path / "v1.db.v1.bak")
    tables = {row[0] for row in backup.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "routes" in tables
    backup.close()


def test_v15_adds_assets_channel_name_and_backfills(tmp_path: Path):
    source = tmp_path / "v14.db"
    conn = sqlite3.connect(source)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE app_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
        CREATE TABLE channels (id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE models (id TEXT PRIMARY KEY, channel_id TEXT NOT NULL DEFAULT '');
        CREATE TABLE jobs (id TEXT PRIMARY KEY, channel_name TEXT NOT NULL DEFAULT '');
        CREATE TABLE assets (
          id TEXT PRIMARY KEY,
          kind TEXT NOT NULL,
          job_id TEXT,
          model_id TEXT,
          meta TEXT NOT NULL DEFAULT '{}',
          created_at TEXT NOT NULL
        );
        """
    )
    now = db.now()
    conn.execute("INSERT INTO app_meta VALUES ('schema_version', '14')")
    conn.execute("INSERT INTO channels VALUES ('ch1', 'YeeMagine')")
    conn.execute("INSERT INTO models VALUES ('m1', 'ch1')")
    conn.execute("INSERT INTO jobs VALUES ('j1', 'Cortex')")
    conn.execute("INSERT INTO assets VALUES ('a1', 'image', 'j1', NULL, '{}', ?)", (now,))
    conn.execute("INSERT INTO assets VALUES ('a2', 'image', NULL, 'm1', '{}', ?)", (now,))
    conn.execute("INSERT INTO assets VALUES ('a3', 'image', NULL, NULL, '{\"channel\":\"流光绘影\"}', ?)", (now,))
    conn.commit()

    db._migrate_v15(conn, source)  # noqa: SLF001
    conn.commit()

    cols = {row["name"] for row in conn.execute("PRAGMA table_info(assets)")}
    assert "channel_name" in cols
    got = {row["id"]: row["channel_name"] for row in db.rows(conn, "SELECT id, channel_name FROM assets")}
    assert got == {"a1": "Cortex", "a2": "YeeMagine", "a3": "流光绘影"}
    conn.close()
    assert (tmp_path / "v14.db.v14.bak").exists()

