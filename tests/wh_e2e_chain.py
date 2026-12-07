# -*- coding: utf-8 -*-
"""端到端冒烟：五页可达 + 开测联落 + 升正归档 + 位差门闩（HTTP 真口，stdlib）。"""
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
sys.path.insert(0, str(BACKEND))


def req(method, url, token=None, body=None):
    data = json.dumps(body or {}).encode("utf-8")
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("X-Watchhair-Token", token)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"_raw": raw}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8") or "{}"
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"_raw": raw}


def main() -> int:
    import tornado.ioloop
    import main as main_mod
    import db
    from db import connect, now_iso

    tmp = Path(tempfile.mkdtemp(prefix="wh_e2e_"))
    os.environ["WATCHHAIR_DATA"] = str(tmp)
    db.DATA = tmp
    db.DB_PATH = tmp / "watchhair.sqlite3"

    app = main_mod.create_app()
    server = app.listen(0, address="127.0.0.1")
    port = list(server._sockets.values())[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    loop = tornado.ioloop.IOLoop.current()
    th = threading.Thread(target=loop.start, daemon=True)
    th.start()
    failures = []
    try:
        _, login = req("POST", base + "/api/login",
                       body={"username": "dispatcher", "password": "watchhair"})
        token = login["token"]

        # 五页：等时性测→位差测→摆轮装校→温度补偿→出厂检定签（带会话头）
        for page in ("isochrons", "positions", "balances", "temps", "certs"):
            st, body = req("GET", f"{base}/{page}.html", token)
            if st != 200 or page not in body.get("_raw", ""):
                failures.append(f"页面 {page} HTTP {st}")

        with connect() as conn:
            cur = conn.execute(
                "INSERT INTO isochron_test(iso_no, bal_no, delta_s, status, note, actor,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                ("ISO-E2E", "BAL-E2E", 1.0, "未测", "e2e", "tester", now_iso(), now_iso()))
            conn.commit()
            iso_id = int(cur.lastrowid)

        # 1) 位差在无对照时必须被拒
        st, body = req("POST", base + "/api/positions", token,
                       {"pos_no": "POS-E2E-1", "bal_no": "BAL-E2E", "pos_delta": 1.1})
        if st == 200:
            failures.append("无对照位差写入竟被放行")

        # 2) 开测联落
        st, body = req("POST", f"{base}/api/isochrons/{iso_id}/start", token,
                       {"batch_no": "BATCH-E2E"})
        if st != 200 or body["item"]["status"] != "进行中":
            failures.append(f"开测失败 {st} {body}")

        # 3) 同批再开必须 409
        st, _ = req("POST", f"{base}/api/isochrons/{iso_id}/start", token,
                    {"batch_no": "BATCH-E2E"})
        if st != 409:
            failures.append(f"重复开测应 409，实际 {st}")

        # 4) 详情可见拒因历史与秒差边
        st, body = req("GET", f"{base}/api/isochrons/{iso_id}/detail", token)
        if st != 200 or not body["detail"]["refclk_edges"]:
            failures.append("详情缺秒差边")

        # 5) 未升正，位差待办仍阻断
        st, body = req("GET", base + "/api/positions/todos", token)
        hit = [t for t in body["todos"] if t["bal_no"] == "BAL-E2E"][0]
        if hit["measurable"]:
            failures.append("未升正位差竟可测")

        # 6) 升正
        st, body = req("POST", f"{base}/api/isochrons/{iso_id}/promote", token)
        if st != 200 or body["item"]["status"] != "正式":
            failures.append(f"升正失败 {st} {body}")

        # 7) 升正后位差放行
        st, body = req("POST", base + "/api/positions", token,
                       {"pos_no": "POS-E2E-2", "bal_no": "BAL-E2E", "pos_delta": 1.2})
        if st != 200:
            failures.append(f"升正后位差仍被拒 {st} {body}")

        # 8) 检定闸对账灯绿
        st, body = req("GET", base + "/api/gate/snapshot?ref=E2E", token)
        rep = body["reconcile"]
        if not rep["ok"]:
            failures.append(f"对账不平 {rep}")
    finally:
        loop.add_callback(loop.stop)
        server.stop()
        th.join(timeout=5)

    print(json.dumps({"failures": failures, "result": "PASS" if not failures else "FAIL"},
                     ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
