# -*- coding: utf-8 -*-
"""标准钟秒差并发双请求脚本（HTTP 真口）。

独立运行：
    python tests/wh_refclk_double_open.py
或：
    pytest tests/wh_refclk_double_open.py -q

同一装校批对同一等时册行并发双开测，HTTP 层只允许一路 200，另一路必须 4xx。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _request(method: str, url: str, token: str | None = None, body: dict | None = None):
    data = json.dumps(body or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Watchhair-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def run_double_open() -> dict:
    import tornado.ioloop

    import main as main_mod
    from db import connect, now_iso

    tmp = Path(tempfile.mkdtemp(prefix="wh_refclk_race_"))
    os.environ["WATCHHAIR_DATA"] = str(tmp)
    import db
    db.DATA = tmp
    db.DB_PATH = tmp / "watchhair.sqlite3"

    app = main_mod.create_app()
    server = app.listen(0, address="127.0.0.1")
    port = list(server._sockets.values())[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    loop = tornado.ioloop.IOLoop.current()
    thread = threading.Thread(target=loop.start, daemon=True)
    thread.start()

    try:
        _, login = _request("POST", base + "/api/login",
                            body={"username": "dispatcher", "password": "watchhair"})
        token = login["token"]

        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO isochron_test(iso_no, bal_no, delta_s, status, note, actor,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                ("ISO-RACE-1", "BAL-RACE-1", 1.25, "未测", "race", "tester",
                 now_iso(), now_iso()),
            )
            conn.commit()
            iso_id = int(cur.lastrowid)

        outcomes: list[tuple[int, dict]] = []
        barrier = threading.Barrier(2)

        def fire() -> None:
            barrier.wait()
            outcomes.append(_request(
                "POST", f"{base}/api/isochrons/{iso_id}/start", token,
                {"batch_no": "BATCH-RACE-1"},
            ))

        t1 = threading.Thread(target=fire)
        t2 = threading.Thread(target=fire)
        t1.start(); t2.start()
        t1.join(); t2.join()

        codes = sorted(code for code, _ in outcomes)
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

        return {
            "codes": codes,
            "edge_rows": n_edge,
            "snapshot_rows": n_snap,
            "final_status": status,
        }
    finally:
        loop.add_callback(loop.stop)
        server.stop()
        thread.join(timeout=5)


def test_http_同批双开测只一路_200():
    rep = run_double_open()
    assert rep["codes"] == [200, 409], rep
    assert rep["snapshot_rows"] == 1, rep
    assert rep["edge_rows"] > 0, rep
    assert rep["final_status"] == "进行中", rep


if __name__ == "__main__":
    result = run_double_open()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    ok = result["codes"] == [200, 409] and result["snapshot_rows"] == 1
    print("DOUBLE_OPEN_RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
