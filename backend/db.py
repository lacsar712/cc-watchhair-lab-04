# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("WATCHHAIR_DATA") or "/data")
DB_PATH = DATA / "watchhair.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS movement_in(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  move_no TEXT NOT NULL,
  caliber TEXT NOT NULL,
  qty REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hairspring_pick(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  hair_no TEXT NOT NULL,
  move_no TEXT NOT NULL,
  spring_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS balance_fit(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_no TEXT NOT NULL,
  hair_no TEXT NOT NULL,
  amp_deg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS isochron_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iso_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  delta_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS position_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pos_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  pos_delta REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS temp_comp(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  temp_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  comp_ppm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rate_run(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rate_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  spd_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS final_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  rate_no TEXT NOT NULL,
  seal_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS refclk_edge(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iso_id INTEGER NOT NULL,
  batch_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  edge_no TEXT NOT NULL,
  delta_s REAL NOT NULL,
  edge_phase TEXT NOT NULL DEFAULT '活对照',
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS iso_start_snapshot(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  iso_id INTEGER NOT NULL,
  batch_no TEXT NOT NULL,
  bal_no TEXT NOT NULL,
  intent_json TEXT NOT NULL,
  actor TEXT,
  created_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_refclk_edge_iso_edge
  ON refclk_edge(iso_id, edge_no);
CREATE UNIQUE INDEX IF NOT EXISTS idx_iso_start_iso
  ON iso_start_snapshot(iso_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_iso_start_batch_open
  ON iso_start_snapshot(batch_no);
CREATE TRIGGER IF NOT EXISTS trg_refclk_edge_no_update
BEFORE UPDATE ON refclk_edge
BEGIN
  SELECT CASE
    WHEN NOT (OLD.edge_phase = '活对照' AND NEW.edge_phase = '只读归档') THEN
      RAISE(ABORT, '标准钟秒差边为对照账，除升正归档外禁止改写')
  END;
END;
CREATE TRIGGER IF NOT EXISTS trg_refclk_edge_no_delete
BEFORE DELETE ON refclk_edge
BEGIN
  SELECT RAISE(ABORT, '标准钟秒差边为对照账，禁止删除');
END;
CREATE TRIGGER IF NOT EXISTS trg_iso_start_snapshot_no_update
BEFORE UPDATE ON iso_start_snapshot
BEGIN
  SELECT RAISE(ABORT, '开测意图快照为不可变对照文件，禁止改写');
END;
CREATE TRIGGER IF NOT EXISTS trg_iso_start_snapshot_no_delete
BEFORE DELETE ON iso_start_snapshot
BEGIN
  SELECT RAISE(ABORT, '开测意图快照为不可变对照文件，禁止删除');
END;
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
