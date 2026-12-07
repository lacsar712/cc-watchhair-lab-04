# -*- coding: utf-8 -*-
"""标准钟秒差边服务 · 开测对照账。

口径（钉死，不许只拨进行中态位）：
- 开测联开：进行中态、标准钟秒差边、开测意图快照同事务落账；秒差边空则整笔回滚。
- 秒差边为对照账：除升正时 活对照 -> 只读归档 一次翻转外，库内触发器禁改禁删。
- 位差席只读「只读归档」秒差集合；活对照未归档，位差对照集合即为空。
"""
from __future__ import annotations

import json
from typing import Any

from db import connect, now_iso

EDGE_PHASE_LIVE = "活对照"
EDGE_PHASE_ARCHIVED = "只读归档"
ISO_IN_PROGRESS = "进行中"
ISO_FORMAL = "正式"

# 一次开测标准钟取 3 个秒差点（可被夹具 monkeypatch 覆盖以复现空边/失败）。
DEFAULT_EDGE_COUNT = 3


def generate_edges(iso_id: int, batch_no: str, bal_no: str) -> list[dict[str, Any]]:
    """标准钟取数：生成开测秒差边。夹具可替换为本函数以复现空边或取数失败。"""
    return [
        {
            "edge_no": f"RCLK-{iso_id}-{idx + 1:02d}",
            "delta_s": round(0.1 * (idx + 1), 4),
        }
        for idx in range(DEFAULT_EDGE_COUNT)
    ]


def insert_edges(conn, iso_id: int, batch_no: str, bal_no: str,
                 edges: list[dict[str, Any]], actor: str) -> int:
    ts = now_iso()
    for e in edges:
        conn.execute(
            "INSERT INTO refclk_edge(iso_id, batch_no, bal_no, edge_no, delta_s,"
            " edge_phase, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (iso_id, batch_no, bal_no, str(e["edge_no"]), float(e["delta_s"]),
             EDGE_PHASE_LIVE, actor, ts, ts),
        )
    return len(edges)


def list_edges(iso_id: int) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM refclk_edge WHERE iso_id=? ORDER BY id", (iso_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def archived_balances() -> set[str]:
    """位差席可读的对照集合：仅有已归档秒差边的摆轮。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT bal_no FROM refclk_edge WHERE edge_phase=?",
            (EDGE_PHASE_ARCHIVED,),
        ).fetchall()
    return {r["bal_no"] for r in rows}


def live_balances() -> set[str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT bal_no FROM refclk_edge WHERE edge_phase=?",
            (EDGE_PHASE_LIVE,),
        ).fetchall()
    return {r["bal_no"] for r in rows}


def archive_edges(conn, iso_id: int, actor: str) -> int:
    """升正：活对照沉入只读归档层（触发器只放行这一种翻转）。"""
    cur = conn.execute(
        "UPDATE refclk_edge SET edge_phase=?, updated_at=? WHERE iso_id=? AND edge_phase=?",
        (EDGE_PHASE_ARCHIVED, now_iso(), iso_id, EDGE_PHASE_LIVE),
    )
    return cur.rowcount


def reconcile() -> dict[str, Any]:
    """秒差边与开测态跨表双写联查对账，账实必须相符。"""
    with connect() as conn:
        orphan_in_progress = [
            r["id"] for r in conn.execute(
                "SELECT i.id FROM isochron_test i LEFT JOIN refclk_edge e ON e.iso_id=i.id"
                " WHERE i.status=? GROUP BY i.id HAVING COUNT(e.id)=0",
                (ISO_IN_PROGRESS,),
            ).fetchall()
        ]
        edge_without_start = [
            dict(r) for r in conn.execute(
                "SELECT e.id, e.iso_id, e.edge_no FROM refclk_edge e"
                " LEFT JOIN iso_start_snapshot s ON s.iso_id=e.iso_id"
                " WHERE s.id IS NULL"
            ).fetchall()
        ]
        snapshot_without_edges = [
            r["iso_id"] for r in conn.execute(
                "SELECT s.iso_id FROM iso_start_snapshot s LEFT JOIN refclk_edge e"
                " ON e.iso_id=s.iso_id GROUP BY s.iso_id HAVING COUNT(e.id)=0"
            ).fetchall()
        ]
        archived_no_formal = [
            r["id"] for r in conn.execute(
                "SELECT i.id FROM isochron_test i JOIN refclk_edge e ON e.iso_id=i.id"
                " WHERE e.edge_phase=? AND i.status!=? GROUP BY i.id",
                (EDGE_PHASE_ARCHIVED, ISO_FORMAL),
            ).fetchall()
        ]
    return {
        "orphan_in_progress": orphan_in_progress,
        "edge_without_start": edge_without_start,
        "snapshot_without_edges": snapshot_without_edges,
        "archived_no_formal": archived_no_formal,
        "ok": not (orphan_in_progress or edge_without_start
                   or snapshot_without_edges or archived_no_formal),
    }


def position_todo_rows() -> list[dict[str, Any]]:
    """位差待办：每个摆轮是否持有可读（已归档）秒差对照集合。"""
    archived = archived_balances()
    live = live_balances()
    with connect() as conn:
        rows = conn.execute(
            "SELECT bal_no, MAX(id) AS iso_id, status FROM isochron_test"
            " GROUP BY bal_no ORDER BY bal_no"
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        bal_no = r["bal_no"]
        reasons: list[str] = []
        if bal_no in archived:
            measurable = True
        else:
            measurable = False
            if bal_no in live:
                reasons.append("秒差对照仍为活对照，未升正归档，位差对照集合空")
            elif r["status"] == ISO_IN_PROGRESS:
                reasons.append("等时开测进行中但缺标准钟秒差边，位差对照集合空")
            else:
                reasons.append("无标准钟秒差对照集合，未开测或未升正，禁止位差测读")
        out.append({
            "bal_no": bal_no,
            "iso_id": r["iso_id"],
            "iso_status": r["status"],
            "measurable": measurable,
            "reasons": reasons,
        })
    return out


def snapshot_payloads(limit: int = 50) -> dict[str, list[dict[str, Any]]]:
    with connect() as conn:
        edges = [dict(r) for r in conn.execute(
            "SELECT * FROM refclk_edge ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()]
        snaps = [dict(r) for r in conn.execute(
            "SELECT * FROM iso_start_snapshot ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()]
    for s in snaps:
        try:
            s["intent"] = json.loads(s.get("intent_json") or "{}")
        except (ValueError, TypeError):
            s["intent"] = {}
    return {"refclk_edges": edges, "iso_snapshots": snaps}
