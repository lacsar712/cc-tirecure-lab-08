# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("TIRECURE_DATA") or "/data")
DB_PATH = DATA / "tirecure.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS green_tire(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mold_lot TEXT NOT NULL,
  sku TEXT NOT NULL,
  blank_kg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cure_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL,
  mold_lot TEXT NOT NULL,
  charge_pcs REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS press_curve(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  curve_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  peak_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rheometer_point(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rheo_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  tc90_s REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS demold_cool(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cool_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  exit_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS uniformity_check(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uni_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  rfv REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS balance_recheck(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bal_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  gram_mm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cure_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  sign_grade REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_cure_cert_no ON cure_cert(cert_no);
-- TC08 模次指纹齐套边表：一签一指纹边，升正式事务内与主表双写
CREATE TABLE IF NOT EXISTS cert_fingerprint_edge(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_id INTEGER NOT NULL,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  mold_lot TEXT,
  mold_cycle_no TEXT,
  fp_hash TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  UNIQUE(cert_no)
);
-- TC08 硫化时长戳边表：一签一时长戳，duration_s>0 且 stamped_at 非空
CREATE TABLE IF NOT EXISTS cert_duration_stamp(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_id INTEGER NOT NULL,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  duration_s REAL NOT NULL,
  stamped_at TEXT NOT NULL,
  source_rheo_no TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  UNIQUE(cert_no)
);
-- TC08 乙案影子升签匣：升签意图旁路凭证双写两轨
CREATE TABLE IF NOT EXISTS cert_promote_shadow(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  box_no TEXT NOT NULL,
  track TEXT NOT NULL,
  cert_id INTEGER,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  intent TEXT NOT NULL,
  status TEXT NOT NULL,
  missing TEXT,
  payload_json TEXT,
  formal_cert_id INTEGER,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  archived_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_cert_fp_cert ON cert_fingerprint_edge(cert_no);
CREATE INDEX IF NOT EXISTS idx_cert_dur_cert ON cert_duration_stamp(cert_no);
CREATE INDEX IF NOT EXISTS idx_shadow_box ON cert_promote_shadow(box_no);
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
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=float(os.environ.get("TIRECURE_SQLITE_TIMEOUT", "15")))
    conn.row_factory = sqlite3.Row
    # 争用双升时等待写锁交接，而不是立刻 database is locked
    busy_ms = int(os.environ.get("TIRECURE_BUSY_TIMEOUT", "8000"))
    conn.execute(f"PRAGMA busy_timeout={busy_ms}")
    # 本实训环境 fsync 极慢；测试/本地核验可用 TIRECURE_SQLITE_SYNCHRONOUS=OFF。
    # 默认 NORMAL：事务原子性与锁语义不变，仅降低 fsync 频次。
    sync = os.environ.get("TIRECURE_SQLITE_SYNCHRONOUS", "NORMAL").upper()
    if sync in ("OFF", "NORMAL", "FULL"):
        conn.execute(f"PRAGMA synchronous={sync}")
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
