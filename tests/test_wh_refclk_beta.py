# -*- coding: utf-8 -*-
"""标准钟秒差 · 乙路红灯：位差席（positions 对照集合）。

开测意图写入快照表作不可变对照文件，正式侧零写入；升正完成后位差改读秒差集合，
活对照沉入只读归档层。无对照的开测不得被刷成可测位差。
"""
from __future__ import annotations

import pytest

from db import connect


def _start_ok(iso_id: int, batch_no: str, bal_no: str):
    import services.isochrons_svc as iso_svc
    return iso_svc.start_test(iso_id, {"batch_no": batch_no}, "dispatcher")


def _promote(iso_id: int):
    import services.isochrons_svc as iso_svc
    return iso_svc.promote_test(iso_id, "dispatcher")


def test_beta_开测意图入不可变快照表_正式侧零写入(lab, make_iso):
    """开测意图只落快照表：正式等时册行数不增，快照不可改不可删。"""
    import services.isochrons_svc as iso_svc

    iso_id = make_iso(iso_no="ISO-B-01", bal_no="BAL-B-01")
    formal_before = connect().execute(
        "SELECT COUNT(*) AS c FROM isochron_test"
    ).fetchone()["c"]

    _start_ok(iso_id, "BATCH-B-01", "BAL-B-01")

    formal_after = connect().execute(
        "SELECT COUNT(*) AS c FROM isochron_test"
    ).fetchone()["c"]
    assert formal_after == formal_before  # 正式侧零写入（只改既有行状态，不增行）

    with connect() as conn:
        snap = conn.execute(
            "SELECT * FROM iso_start_snapshot WHERE iso_id=?", (iso_id,)
        ).fetchone()
    assert snap is not None and snap["intent_json"]

    # 快照表不可变：UPDATE/DELETE 均被库内触发器拒绝
    with pytest.raises(Exception):
        with connect() as conn:
            conn.execute(
                "UPDATE iso_start_snapshot SET intent_json='x' WHERE id=?",
                (snap["id"],),
            )
            conn.commit()
    with pytest.raises(Exception):
        with connect() as conn:
            conn.execute("DELETE FROM iso_start_snapshot WHERE id=?", (snap["id"],))
            conn.commit()


def test_beta_未升正_位差对照集合空_不可测(lab, make_iso):
    """失败测乙：只开测不升正时，positions 不得把无对照开测刷成可测位差。"""
    import services.positions_svc as pos_svc

    iso_id = make_iso(iso_no="ISO-B-02", bal_no="BAL-B-02")
    _start_ok(iso_id, "BATCH-B-02", "BAL-B-02")

    todo = pos_svc.position_todos()
    hit = [t for t in todo if t["bal_no"] == "BAL-B-02"]
    assert hit and hit[0]["measurable"] is False
    assert any("秒差" in r or "对照" in r for r in hit[0]["reasons"])

    with pytest.raises(ValueError):
        pos_svc.create_item(
            {"pos_no": "POS-B-02", "bal_no": "BAL-B-02", "pos_delta": 2.0},
            "dispatcher",
        )


def test_beta_升正后位差改读秒差集合_才可测(lab, make_iso):
    """升正完成：活对照沉入只读归档，位差改读归档秒差集合后方可测。"""
    import services.positions_svc as pos_svc
    import services.refclk_svc as refclk_svc

    iso_id = make_iso(iso_no="ISO-B-03", bal_no="BAL-B-03")
    _start_ok(iso_id, "BATCH-B-03", "BAL-B-03")
    _promote(iso_id)

    # 秒差边已沉入只读归档层
    edges = refclk_svc.list_edges(iso_id)
    assert edges and all(e["edge_phase"] == "只读归档" for e in edges)

    todo = pos_svc.position_todos()
    hit = [t for t in todo if t["bal_no"] == "BAL-B-03"]
    assert hit and hit[0]["measurable"] is True

    item = pos_svc.create_item(
        {"pos_no": "POS-B-03", "bal_no": "BAL-B-03", "pos_delta": 2.5},
        "dispatcher",
    )
    assert item["pos_no"] == "POS-B-03"


def test_beta_归档秒差边不可改不可删(lab, make_iso):
    """只读归档层：归档后的秒差边禁止 UPDATE/DELETE。"""
    import services.refclk_svc as refclk_svc

    iso_id = make_iso(iso_no="ISO-B-04", bal_no="BAL-B-04")
    _start_ok(iso_id, "BATCH-B-04", "BAL-B-04")
    _promote(iso_id)
    edge_id = refclk_svc.list_edges(iso_id)[0]["id"]

    with pytest.raises(Exception):
        with connect() as conn:
            conn.execute(
                "UPDATE refclk_edge SET edge_phase='活对照' WHERE id=?", (edge_id,)
            )
            conn.commit()
    with pytest.raises(Exception):
        with connect() as conn:
            conn.execute("DELETE FROM refclk_edge WHERE id=?", (edge_id,))
            conn.commit()


def test_beta_活对照未归档时位差同样不可测(lab, make_iso):
    """活对照仍在等时册（未升正）时，位差席读到的对照集合为空。"""
    import services.positions_svc as pos_svc
    import services.refclk_svc as refclk_svc

    iso_id = make_iso(iso_no="ISO-B-05", bal_no="BAL-B-05")
    _start_ok(iso_id, "BATCH-B-05", "BAL-B-05")

    edges = refclk_svc.list_edges(iso_id)
    assert edges and all(e["edge_phase"] == "活对照" for e in edges)
    todo = pos_svc.position_todos()
    hit = [t for t in todo if t["bal_no"] == "BAL-B-05"]
    assert hit and hit[0]["measurable"] is False


def test_beta_无任何开测的摆轮_位差待办挂因(lab, make_iso):
    """位差待办对无对照摆轮给出明确挂因，不静默放行。"""
    import services.positions_svc as pos_svc

    make_iso(iso_no="ISO-B-06", bal_no="BAL-B-06")  # 仅未测等时行，未开测
    todo = pos_svc.position_todos()
    hit = [t for t in todo if t["bal_no"] == "BAL-B-06"]
    assert hit and hit[0]["measurable"] is False
    assert hit[0]["reasons"]
