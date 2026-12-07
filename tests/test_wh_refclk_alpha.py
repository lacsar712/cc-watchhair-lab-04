# -*- coding: utf-8 -*-
"""标准钟秒差 · 甲路红灯：等时册（isochrons 状态机）。

开测落账必须把「进行中态」与「标准钟秒差边」捆死：
秒差边空，则进行中态不写——整笔回滚，正式侧零写入，拒因落在等时详情。
"""
from __future__ import annotations

import pytest

from db import connect


def _iso_count() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) AS c FROM isochron_test").fetchone()["c"]


def _edge_count(iso_id: int) -> int:
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM refclk_edge WHERE iso_id=?", (iso_id,)
        ).fetchone()["c"]


def _status(iso_id: int) -> str:
    with connect() as conn:
        return conn.execute(
            "SELECT status FROM isochron_test WHERE id=?", (iso_id,)
        ).fetchone()["status"]


def test_alpha_空秒差边整笔回滚_进行中态不写(lab, make_iso, monkeypatch):
    """失败测甲：进行中态在而秒差边空——开测必须整笔回滚。"""
    import services.refclk_svc as refclk_svc
    import services.isochrons_svc as iso_svc

    iso_id = make_iso(iso_no="ISO-A-01", bal_no="BAL-A-01")
    before = _iso_count()

    def empty_edges(*_a, **_kw):
        return []

    monkeypatch.setattr(refclk_svc, "generate_edges", empty_edges)

    with pytest.raises(ValueError) as ei:
        iso_svc.start_test(iso_id, {"batch_no": "BATCH-A-01"}, "dispatcher")
    assert "秒差边" in str(ei.value)

    # 正式侧零写入：等时册不增行、状态未被拨到进行中
    assert _iso_count() == before
    assert _status(iso_id) != "进行中"
    assert _edge_count(iso_id) == 0


def test_alpha_拒因落在等时详情(lab, make_iso, monkeypatch):
    """收口：拒因在等时详情（detail/blockers 可见，而非静默失败）。"""
    import services.refclk_svc as refclk_svc
    import services.isochrons_svc as iso_svc

    iso_id = make_iso(iso_no="ISO-A-02", bal_no="BAL-A-02")

    def boom(*_a, **_kw):
        raise RuntimeError("标准钟取数失败")

    monkeypatch.setattr(refclk_svc, "generate_edges", boom)

    with pytest.raises(ValueError):
        iso_svc.start_test(iso_id, {"batch_no": "BATCH-A-02"}, "dispatcher")

    detail = iso_svc.get_detail(iso_id)
    assert detail["status"] != "进行中"
    reasons = detail.get("reject_reasons") or []
    assert any("秒差边" in r for r in reasons)


def test_alpha_正常联开_进行中态与秒差边同生(lab, make_iso):
    """对照正向：成功开测时进行中态、秒差边、开测意图快照三者同批落地。"""
    import services.isochrons_svc as iso_svc

    iso_id = make_iso(iso_no="ISO-A-03", bal_no="BAL-A-03")
    out = iso_svc.start_test(iso_id, {"batch_no": "BATCH-A-03"}, "dispatcher")

    assert out["status"] == "进行中"
    assert _status(iso_id) == "进行中"
    assert _edge_count(iso_id) > 0
    with connect() as conn:
        snaps = conn.execute(
            "SELECT COUNT(*) AS c FROM iso_start_snapshot WHERE iso_id=?", (iso_id,)
        ).fetchone()["c"]
    assert snaps == 1


def test_alpha_禁止只拨进行中态位(lab, make_iso):
    """裸 update_status(进行中) 必须被拒：不允许绕过秒差边只拨状态。"""
    import services.isochrons_svc as iso_svc

    iso_id = make_iso(iso_no="ISO-A-04", bal_no="BAL-A-04")
    with pytest.raises(ValueError) as ei:
        iso_svc.update_status(iso_id, "进行中", "dispatcher")
    assert "开测" in str(ei.value) or "秒差边" in str(ei.value)
    assert _status(iso_id) == "未测"
    assert _edge_count(iso_id) == 0


def test_alpha_半修只改状态机_检定闸仍须挂红(lab, make_iso):
    """半修守卫：手工制造「进行中态在、秒差边空」的坏账，检定闸必须继续红。"""
    from services import hair_gate

    iso_id = make_iso(iso_no="ISO-A-05", bal_no="BAL-A-05")
    with connect() as conn:
        conn.execute(
            "UPDATE isochron_test SET status='进行中' WHERE id=?", (iso_id,)
        )
        conn.commit()

    board = hair_gate.board()
    flat = "|".join(i["ref"] + i["text"] for i in board["triage"]["items"])
    assert "秒差边" in flat or "isochrons" in flat
