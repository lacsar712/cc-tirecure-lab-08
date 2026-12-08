# -*- coding: utf-8 -*-
"""TC08  pytest 共享夹具：每个测试独立临时库，backend 入 sys.path。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 任何在夹具补丁之前误导入 db 的路径，也落可写临时目录，绝不写 /data。
os.environ.setdefault("TIRECURE_DATA", tempfile.mkdtemp(prefix="tc08-pytest-"))


class Lab:
    """对单个隔离 SQLite 库的薄封装：服务直调 + http_core 进程内调用。"""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.db_path = data_dir / "tirecure.sqlite3"

    # ---- 库表直查 ----
    def connect(self):
        import db
        return db.connect()

    def cert_row(self, cert_no: str = "CERT-08") -> dict:
        with self.connect() as conn:
            r = conn.execute("SELECT * FROM cure_cert WHERE cert_no=?", (cert_no,)).fetchone()
        if r is None:
            raise AssertionError(f"夹具缺少签 {cert_no}")
        return dict(r)

    def cert_id(self, cert_no: str = "CERT-08") -> int:
        return int(self.cert_row(cert_no)["id"])

    def scalar(self, sql: str, args=()):
        with self.connect() as conn:
            return conn.execute(sql, args).fetchone()[0]

    def table_count(self, table: str, where: str = "1=1", args=()) -> int:
        return int(self.scalar(f"SELECT COUNT(*) FROM {table} WHERE {where}", args))

    def fp_edge_count(self, cert_no: str = "CERT-08") -> int:
        try:
            return self.table_count("cert_fingerprint_edge", "cert_no=?", (cert_no,))
        except Exception:
            return 0

    def dur_stamp_count(self, cert_no: str = "CERT-08") -> int:
        try:
            return self.table_count("cert_duration_stamp", "cert_no=?", (cert_no,))
        except Exception:
            return 0

    def raw_execute(self, sql: str, args=()) -> None:
        with self.connect() as conn:
            conn.execute(sql, args)
            conn.commit()

    # ---- 会话 / 进程内 HTTP ----
    def login(self, username: str = "dispatcher", password: str = "tirecure") -> str:
        from auth import login
        token = login(username, password)
        assert token, f"登录失败 {username}"
        return token

    def http(self, method: str, path: str, body=None, token: str | None = None):
        """直接走 http_core.handle（与 Quart 路由同一处理函数），返回 (status, json_or_raw)。"""
        from http_core import handle
        headers = {"X-Tirecure-Token": token} if token else {}
        st, b, ct, _set_c, _del_c, _redir = handle(
            method, path, body if body is not None else {}, {}, headers
        )
        try:
            data = json.loads(b.decode("utf-8")) if b else {}
        except Exception:
            data = {"_raw": b.decode("utf-8", "replace")}
        return st, data


@pytest.fixture()
def lab(tmp_path, monkeypatch) -> Lab:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TIRECURE_DATA", str(data_dir))
    # 本机/沙箱 fsync 极慢：测试库关闭同步刷盘（事务/锁/回滚语义不变）
    monkeypatch.setenv("TIRECURE_SQLITE_SYNCHRONOUS", "OFF")
    monkeypatch.setenv("TIRECURE_BUSY_TIMEOUT", "8000")

    import db
    monkeypatch.setattr(db, "DATA", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "tirecure.sqlite3")

    # 清空进程内会话，避免跨测试 token 串用
    try:
        from auth import _SESSIONS
        _SESSIONS.clear()
    except Exception:
        pass

    from seed import seed_data
    seed_data()

    return Lab(data_dir)
