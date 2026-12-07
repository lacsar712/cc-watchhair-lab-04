# -*- coding: utf-8 -*-
"""共享夹具：每次测试一套独立 sqlite 库；并发夹具在本文件就位。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """独立数据目录 + 前端目录，并让已导入模块的 DB 常量指向临时库。"""
    monkeypatch.setenv("WATCHHAIR_DATA", str(tmp_path))
    monkeypatch.setenv("LAB_FRONTEND", str(BACKEND.parents[0] / "frontend"))
    import db
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "watchhair.sqlite3")
    from seed import seed_data
    seed_data()
    return tmp_path


@pytest.fixture()
def make_iso():
    def _make(iso_no="ISO-T-001", bal_no="BAL-T-001", delta_s=1.5, status="未测"):
        from db import connect, now_iso
        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO isochron_test(iso_no, bal_no, delta_s, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (iso_no, bal_no, delta_s, status, "fixture", "tester", now_iso(), now_iso()),
            )
            conn.commit()
            return int(cur.lastrowid)
    return _make
