# -*- coding: utf-8 -*-
"""标准钟秒差 · 争用红灯：检定闸（hair_gate）与同批双开测。

同批双开测只一路；秒差边与开测态跨表双写须账实相符；
等时册/位差席/检定闸三处假绿分席面救回，半修不得冒充三灯齐绿。
"""
from __future__ import annotations

import threading

import pytest

from db import connect


def test_race_同装校批双开测只一路(lab, make_iso):
    """同批双开测并发：只允许一路成功，且只有一路秒差边/快照。"""
    import services.isochrons_svc as iso_svc

    iso_id = make_iso(iso_no="ISO-R-01", bal_no="BAL-R-01")
    results: list[Exception | object] = []

    def worker() -> None:
        try:
            results.append(iso_svc.start_test(iso_id, {"batch_no": "BATCH-R-01"}, "dispatcher"))
        except Exception as exc:  # noqa: BLE001 - 争用负路径需要留存异常
            results.append(exc)

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start(); t2.start()
    t1.join(); t2.join()

    oks = [r for r in results if not isinstance(r, Exception)]
    errs = [r for r in results if isinstance(r, Exception)]
    assert len(oks) == 1, f"同批双开测应只一路成功，实际成功 {len(oks)} 路"
    assert len(errs) == 1

    with connect() as conn:
        n_edge = conn.execute(
            "SELECT COUNT(*) AS c FROM refclk_edge WHERE iso_id=?", (iso_id,)
        ).fetchone()["c"]
        n_snap = conn.execute(
            "SELECT COUNT(*) AS c FROM iso_start_snapshot WHERE iso_id=?", (iso_id,)
        ).fetchone()["c"]
        status = conn.execute(
            "SELECT status FROM isochron_test WHERE id=?", (iso_id,)
        ).fetchone()["status"]
    assert n_edge > 0
    assert n_snap == 1
    assert status == "进行中"


def test_race_跨表双写联查_账实相符(lab, make_iso):
    """秒差边与开测态跨表双写联查：每个进行中态都必须能联到秒差边与快照。"""
    import services.isochrons_svc as iso_svc
    from services.refclk_svc import reconcile

    for i in range(3):
        iso_id = make_iso(iso_no=f"ISO-R-{i+2:02d}", bal_no=f"BAL-R-{i+2:02d}")
        iso_svc.start_test(iso_id, {"batch_no": f"BATCH-R-{i+2:02d}"}, "dispatcher")

    rep = reconcile()
    assert rep["orphan_in_progress"] == []
    assert rep["edge_without_start"] == []
    assert rep["snapshot_without_edges"] == []


def test_race_坏账联查必报_等时册灯红(lab, make_iso):
    """手工坏账（进行中态在、秒差边空）必须被联查与检定闸双双识别。"""
    from services import hair_gate
    from services.refclk_svc import reconcile

    iso_id = make_iso(iso_no="ISO-R-05", bal_no="BAL-R-05")
    with connect() as conn:
        conn.execute("UPDATE isochron_test SET status='进行中' WHERE id=?", (iso_id,))
        conn.commit()

    rep = reconcile()
    assert iso_id in rep["orphan_in_progress"]

    board = hair_gate.board()
    flat = "|".join(i["ref"] + i.get("text", "") for i in board["triage"]["items"])
    assert "秒差边" in flat


def test_race_位差席灯独立_不随等时状态机修补变绿(lab, make_iso):
    """半修守卫：即便等时册修好，位差席对未升正对照仍须保持红灯。"""
    import services.isochrons_svc as iso_svc
    import services.positions_svc as pos_svc

    iso_id = make_iso(iso_no="ISO-R-06", bal_no="BAL-R-06")
    iso_svc.start_test(iso_id, {"batch_no": "BATCH-R-06"}, "dispatcher")  # 等时册已合规

    todo = pos_svc.position_todos()
    hit = [t for t in todo if t["bal_no"] == "BAL-R-06"]
    assert hit and hit[0]["measurable"] is False  # 位差席灯仍红，不许冒充三灯齐绿


def test_race_检定闸三席面齐备(lab, make_iso):
    """检定闸输出须同时覆盖等时册、位差席、秒差边三个席面。"""
    from services import hair_gate

    make_iso(iso_no="ISO-R-07", bal_no="BAL-R-07")  # 未开测
    snap = hair_gate.snapshot("BATCH-R-07")
    assert "refclk_edges" in snap["pages"]
    assert "iso_snapshots" in snap["pages"]

    checks = {c["title"]: c for c in snap["readiness"]["checks"]}
    for name in ("isochrons-refclk", "positions-refclk"):
        assert name in checks
