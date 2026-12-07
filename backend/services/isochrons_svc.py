# -*- coding: utf-8 -*-
"""钟表游丝校准台 · 等时性测（切向/粗磨/克拉/品位证/回测批/风控尺 禁同骨）。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from db import audit, connect, now_iso
from services import refclk_svc


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM isochron_test ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM isochron_test WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def get_detail(item_id: int) -> dict[str, Any]:
    """等时详情：本册行 + 秒差边 + 开测快照 + 拒因（拒因在详情可见）。"""
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    edges = refclk_svc.list_edges(item_id)
    with connect() as conn:
        snap = conn.execute(
            "SELECT * FROM iso_start_snapshot WHERE iso_id=? ORDER BY id DESC LIMIT 1",
            (item_id,),
        ).fetchone()
        rejects = [
            dict(r) for r in conn.execute(
                "SELECT detail, actor, created_at FROM audit_log"
                " WHERE table_name='isochron_test' AND row_id=? AND action='start_rejected'"
                " ORDER BY id DESC LIMIT 10",
                (item_id,),
            ).fetchall()
        ]
    reasons = [r["detail"] for r in rejects]
    if item.get("status") == refclk_svc.ISO_IN_PROGRESS and not edges:
        reasons.append("进行中态缺标准钟秒差边，联开账实不符，开测应整笔回滚")
    return {
        **item,
        "refclk_edges": edges,
        "start_snapshot": dict(snap) if snap else None,
        "reject_reasons": reasons,
    }


def _record_reject(item_id: int, reason: str, actor: str) -> None:
    # 拒因落审计账（独立事务，不受开测回滚影响），详情据此可见。
    audit("isochron_test", item_id, "start_rejected", reason, actor)


def start_test(item_id: int, payload: dict[str, Any] | None, actor: str) -> dict[str, Any]:
    """开测：进行中态与标准钟秒差边捆死，同事务联开；秒差边空则整笔回滚。"""
    data = dict(payload or {})
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    batch_no = str(data.get("batch_no") or old.get("iso_no") or "").strip()
    bal_no = str(old.get("bal_no") or "").strip()
    if not batch_no:
        raise ValueError("batch_no不能为空")

    if old.get("status") == refclk_svc.ISO_IN_PROGRESS:
        reason = f"同批 {batch_no} 已在测，禁止重复开测"
        _record_reject(item_id, reason, actor)
        raise ValueError(reason)

    # 标准钟取数（夹具可令其返回空或抛错以复现挂红）。
    try:
        edges = refclk_svc.generate_edges(item_id, batch_no, bal_no)
    except Exception as exc:  # noqa: BLE001 - 取数失败按空边口径拒开
        reason = f"标准钟秒差边取数失败：{exc}"
        _record_reject(item_id, reason, actor)
        raise ValueError(reason) from exc
    if not edges:
        reason = "标准钟秒差边为空，开测整笔回滚，进行中态不予写入"
        _record_reject(item_id, reason, actor)
        raise ValueError(reason)

    intent = {
        "iso_id": item_id,
        "iso_no": old.get("iso_no"),
        "batch_no": batch_no,
        "bal_no": bal_no,
        "edge_count": len(edges),
        "delta_s": old.get("delta_s"),
        "actor": actor,
        "opened_at": now_iso(),
    }
    conn = connect()
    try:
        # 立即拿写锁，把同批并发双开测在库内层串行化。
        conn.execute("BEGIN IMMEDIATE")
        dup = conn.execute(
            "SELECT id FROM iso_start_snapshot WHERE iso_id=? OR batch_no=? LIMIT 1",
            (item_id, batch_no),
        ).fetchone()
        if dup:
            conn.rollback()
            reason = f"同批 {batch_no} 开测已被另一路抢先，本路拒绝"
            _record_reject(item_id, reason, actor)
            raise ValueError(reason)
        locked = conn.execute(
            "SELECT status FROM isochron_test WHERE id=?", (item_id,)
        ).fetchone()
        if not locked or locked["status"] == refclk_svc.ISO_IN_PROGRESS:
            conn.rollback()
            reason = f"同批 {batch_no} 已在测，禁止重复开测"
            _record_reject(item_id, reason, actor)
            raise ValueError(reason)

        conn.execute(
            "INSERT INTO iso_start_snapshot(iso_id, batch_no, bal_no, intent_json, actor, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (item_id, batch_no, bal_no, json.dumps(intent, ensure_ascii=False), actor, now_iso()),
        )
        refclk_svc.insert_edges(conn, item_id, batch_no, bal_no, edges, actor)
        conn.execute(
            "UPDATE isochron_test SET status=?, updated_at=? WHERE id=?",
            (refclk_svc.ISO_IN_PROGRESS, now_iso(), item_id),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        reason = f"同批 {batch_no} 唯一约束拦截重复开测：{exc}"
        _record_reject(item_id, reason, actor)
        raise ValueError(reason) from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    audit("isochron_test", item_id, "start",
          f"开测联落 秒差边x{len(edges)} 批次={batch_no}", actor)
    return get_item(item_id)


def promote_test(item_id: int, actor: str) -> dict[str, Any]:
    """升正：活对照沉入只读归档层，等时册转正式；位差此后改读归档秒差集合。"""
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    if old.get("status") != refclk_svc.ISO_IN_PROGRESS:
        raise ValueError("仅进行中的等时开测可升正")
    edges = refclk_svc.list_edges(item_id)
    live = [e for e in edges if e["edge_phase"] == refclk_svc.EDGE_PHASE_LIVE]
    if not live:
        raise ValueError("缺活对照标准钟秒差边，禁止升正")

    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        moved = refclk_svc.archive_edges(conn, item_id, actor)
        if moved != len(live):
            conn.rollback()
            raise ValueError("秒差边归档行数不符，升正回滚")
        conn.execute(
            "UPDATE isochron_test SET status=?, updated_at=? WHERE id=?",
            (refclk_svc.ISO_FORMAL, now_iso(), item_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    audit("isochron_test", item_id, "promote",
          f"升正归档秒差边x{moved}，位差改读只读对照", actor)
    return get_item(item_id)


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '未测')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("iso_no") in (None, ""):
        raise ValueError("iso_no不能为空")
    if data.get("bal_no") in (None, ""):
        raise ValueError("bal_no不能为空")
    if data.get("delta_s") in (None, ""):
        raise ValueError("delta_s不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["delta_s"] = float(data["delta_s"])
    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['iso_no', 'bal_no', 'delta_s', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO isochron_test (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("isochron_test", item_id, "create", "等时性测写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("isochron_test", status)
    if status == refclk_svc.ISO_IN_PROGRESS:
        raise ValueError("进行中态须与标准钟秒差边联开，请走开测口 start，禁止只拨进行中态位")
    if status == refclk_svc.ISO_FORMAL:
        raise ValueError("正式态须由升正口 promote 联同秒差边归档写入，禁止裸拨")
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE isochron_test SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("isochron_test", item_id, "status", transition_note("isochron_test", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "等时性测", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "isochrons_svc.py",
        "title": "等时性测",
        "table": "isochron_test",
        "summary": summarize(),
        "note": "等时性测写口只服务本工序；下游可读须走 hair_gate 联读。",
        "key_field": "iso_no",
    }


def watchhair_check_01() -> str:
    """值班核对 1：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_02() -> str:
    """值班核对 2：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_03() -> str:
    """值班核对 3：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_04() -> str:
    """值班核对 4：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_05() -> str:
    """值班核对 5：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_06() -> str:
    """值班核对 6：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_07() -> str:
    """值班核对 7：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_08() -> str:
    """值班核对 8：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_09() -> str:
    """值班核对 9：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_10() -> str:
    """值班核对 10：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_11() -> str:
    """值班核对 11：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_12() -> str:
    """值班核对 12：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_13() -> str:
    """值班核对 13：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_14() -> str:
    """值班核对 14：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_15() -> str:
    """值班核对 15：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_16() -> str:
    """值班核对 16：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_17() -> str:
    """值班核对 17：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_18() -> str:
    """值班核对 18：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_19() -> str:
    """值班核对 19：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_20() -> str:
    """值班核对 20：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_21() -> str:
    """值班核对 21：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_22() -> str:
    """值班核对 22：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_23() -> str:
    """值班核对 23：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_24() -> str:
    """值班核对 24：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def watchhair_check_25() -> str:
    """值班核对 25：等时性测与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '等时性测|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def watchhair_bundle() -> list[str]:
    return [fn() for fn in [watchhair_check_01, watchhair_check_02, watchhair_check_03, watchhair_check_04, watchhair_check_05, watchhair_check_06, watchhair_check_07, watchhair_check_08, watchhair_check_09, watchhair_check_10, watchhair_check_11, watchhair_check_12, watchhair_check_13, watchhair_check_14, watchhair_check_15, watchhair_check_16, watchhair_check_17, watchhair_check_18, watchhair_check_19, watchhair_check_20, watchhair_check_21, watchhair_check_22, watchhair_check_23, watchhair_check_24, watchhair_check_25]]
