# -*- coding: utf-8 -*-
"""联读门闩 · 钟表游丝校准台。"""
from __future__ import annotations
from typing import Any
from db import connect
from services import refclk_svc


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
            "movements": conn.execute("SELECT * FROM movement_in ORDER BY id DESC LIMIT 8").fetchall(),
            "hairs": conn.execute("SELECT * FROM hairspring_pick ORDER BY id DESC LIMIT 8").fetchall(),
            "balances": conn.execute("SELECT * FROM balance_fit ORDER BY id DESC LIMIT 8").fetchall(),
            "isochrons": conn.execute("SELECT * FROM isochron_test ORDER BY id DESC LIMIT 8").fetchall(),
            "positions": conn.execute("SELECT * FROM position_test ORDER BY id DESC LIMIT 8").fetchall(),
            "temps": conn.execute("SELECT * FROM temp_comp ORDER BY id DESC LIMIT 8").fetchall(),
            "rates": conn.execute("SELECT * FROM rate_run ORDER BY id DESC LIMIT 8").fetchall(),
            "certs": conn.execute("SELECT * FROM final_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
        ref_packs = {
            "refclk_edges": conn.execute(
                "SELECT * FROM refclk_edge ORDER BY id DESC LIMIT 20"
            ).fetchall(),
            "iso_snapshots": conn.execute(
                "SELECT * FROM iso_start_snapshot ORDER BY id DESC LIMIT 20"
            ).fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    out.update({k: [dict(r) for r in rows] for k, rows in ref_packs.items()})

    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })

    # 等时册灯：每个进行中态必须联到标准钟秒差边。
    rep = refclk_svc.reconcile()
    iso_ok = not rep["orphan_in_progress"] and not rep["snapshot_without_edges"]
    checks.append({
        "title": "isochrons-refclk",
        "ok": iso_ok,
        "detail": ("进行中态与标准钟秒差边账实相符" if iso_ok
                   else f"等时册坏账：进行中无秒差边={rep['orphan_in_progress']} "
                        f"快照无秒差边={rep['snapshot_without_edges']}"),
    })
    # 位差席灯：可测摆轮必须持有只读归档秒差对照集合。
    todos = refclk_svc.position_todo_rows()
    blocked = [t for t in todos if not t["measurable"]]
    pos_ok = not blocked
    checks.append({
        "title": "positions-refclk",
        "ok": pos_ok,
        "detail": ("位差测读对照集合齐备" if pos_ok
                   else "位差对照集合空：" + "；".join(
                       f"{t['bal_no']}({'/'.join(t['reasons'])})" for t in blocked[:5])),
    })

    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "reconcile": rep,
        "position_todos": todos,
        "readiness": {
            "summary_zh": "联读齐套概览（含标准钟秒差边联开门闩）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})

    # 三席面专项：等时册坏账、位差对照空、秒差边账实。
    rep = snap["reconcile"]
    for iso_id in rep["orphan_in_progress"]:
        items.append({
            "kind": "等时册",
            "ref": "isochrons",
            "text": f"等时册行 {iso_id} 处于进行中却无标准钟秒差边，开测联开账实不符",
        })
    for iso_id in rep["snapshot_without_edges"]:
        items.append({
            "kind": "秒差边",
            "ref": "refclk",
            "text": f"开测快照 {iso_id} 无对应秒差边，对照文件不完整",
        })
    for row in rep["edge_without_start"]:
        items.append({
            "kind": "秒差边",
            "ref": "refclk",
            "text": f"秒差边 {row.get('edge_no')} 缺开测快照来源",
        })
    for t in snap["position_todos"]:
        if not t["measurable"]:
            items.append({
                "kind": "位差席",
                "ref": "positions",
                "text": f"摆轮 {t['bal_no']} 位差对照集合空：{'；'.join(t['reasons'])}",
            })

    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '钟表游丝校准台', "triage": t, "chain": '机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签', "rules": rules_bundle()}
