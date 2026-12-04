#!/usr/bin/env python3
"""race_sr_f04_pot_seal · silkreel-04 收锅封存卡并发双请求脚本。

对同一口已收锅场次的同一条曲线并发打两次正式封存写口，验证争用面钉死的
「收锅封存卡」pot_seal:{session_id}：双成即事故，期望一胜(200)一败(409)，
正式封存区只许一行、一个封存号，落败留 mutex_traces(outcome='lost')。

两种跑法：
  1. 进程内自测（默认，无需起服务，临时库，跑完即弃）：
       python3 race_sr_f04_pot_seal
  2. 打真实在跑的服务（HTTP 双线程）：
       SILKREEL_BASE=http://localhost:13340 \
       SILKREEL_TOKEN=<reeler 登录令牌> \
       python3 race_sr_f04_pot_seal --http

退出码 0 表示争用口径正确（无并发双成）；非 0 表示复现了双成事故。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def _link_and_setup_http(base: str, headers: dict) -> tuple[int, int]:
    import time
    import httpx

    def call(method, path, **kw):
        r = httpx.request(method, base.rstrip("/") + path, headers=headers, timeout=10, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text}")
        return r

    call("PATCH", "/api/stubs/bath", json={"linked": True, "last_temp_c": 96.8})
    call("PATCH", "/api/stubs/denier", json={"linked": True, "last_denier": 21.2})
    # 种子批次 2 可能已锁；已锁（400）属预期，不视为失败。
    lock = httpx.post(base.rstrip("/") + "/api/batches/2/lock", headers=headers, timeout=10)
    if lock.status_code not in (200, 400):
        raise RuntimeError(f"lock batch -> {lock.status_code} {lock.text}")
    stamp = str(int(time.time() * 1000))
    sid = call(
        "POST",
        "/api/cook-sessions",
        json={
            "session_code": f"煮-并发-04-{stamp}",
            "batch_id": 2,
            "bath_lane": "丁列",
            "target_cycles": 3,
            "note": "race_sr_f04_pot_seal",
        },
    ).json()["id"]
    call("POST", f"/api/cook-sessions/{sid}/close")
    cid = call(
        "POST",
        "/api/curves",
        json={
            "curve_code": f"曲-并发-04-{stamp}",
            "session_id": sid,
            "spindle_lane": "丁列",
            "as_shadow": False,
        },
    ).json()["id"]
    for den, ten in [(21.0, 3.2), (21.4, 3.1), (21.2, 3.0)]:
        call(
            "POST",
            f"/api/curves/{cid}/points",
            json={"denier": den, "tension_cn": ten, "use_stub": False},
        )
    return sid, cid


def run_http(base: str, token: str) -> int:
    import httpx

    headers = {"Authorization": f"Bearer {token}"}
    sid, cid = _link_and_setup_http(base, headers)
    barrier = threading.Barrier(2)
    results: list[dict] = []

    def worker():
        barrier.wait()
        r = httpx.post(
            base.rstrip("/") + f"/api/curves/{cid}/seal",
            headers=headers,
            timeout=15,
        )
        results.append({"status": r.status_code, "detail": r.text[:200]})

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return _report("HTTP", sid, cid, results)


def run_inprocess() -> int:
    # 独立临时库，不触碰 data/silkreel.db。
    tmp_dir = tempfile.mkdtemp(prefix="sr04_race_")
    os.environ["SILKREEL_DB"] = str(Path(tmp_dir) / "race.db")
    from fastapi.testclient import TestClient

    import app as app_mod
    from backend import denier_seal_flow, identity

    app_mod._CONN = None
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as client:
        token = client.post(
            "/api/login", json={"login_name": "reeler", "password": "silk-demo"}
        ).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        client.patch(
            "/api/stubs/bath", headers=headers, json={"linked": True, "last_temp_c": 96.8}
        ).raise_for_status()
        client.patch(
            "/api/stubs/denier", headers=headers, json={"linked": True, "last_denier": 21.2}
        ).raise_for_status()
        client.post("/api/batches/2/lock", headers=headers)
        sid = client.post(
            "/api/cook-sessions",
            headers=headers,
            json={
                "session_code": "煮-并发-04",
                "batch_id": 2,
                "bath_lane": "丁列",
                "target_cycles": 3,
                "note": "race_sr_f04_pot_seal",
            },
        ).json()["id"]
        client.post(f"/api/cook-sessions/{sid}/close", headers=headers).raise_for_status()
        cid = client.post(
            "/api/curves",
            headers=headers,
            json={
                "curve_code": "曲-并发-04",
                "session_id": sid,
                "spindle_lane": "丁列",
                "as_shadow": False,
            },
        ).json()["id"]
        for den, ten in [(21.0, 3.2), (21.4, 3.1), (21.2, 3.0)]:
            client.post(
                f"/api/curves/{cid}/points",
                headers=headers,
                json={"denier": den, "tension_cn": ten, "use_stub": False},
            ).raise_for_status()

        # 并发缝把两请求确定性压在同一写锁窗口（生产环境该缝为 no-op）。
        loser_started = threading.Event()
        winner_may_finish = threading.Event()
        original = denier_seal_flow.concurrency_seam

        def seam(conn, curve_id, actor):
            loser_started.set()
            winner_may_finish.wait(timeout=10)

        results: list[dict] = []

        def winner():
            denier_seal_flow.concurrency_seam = seam
            r = client.post(f"/api/curves/{cid}/seal", headers=headers)
            results.append({"status": r.status_code, "detail": r.text[:200]})

        def loser():
            loser_started.wait(timeout=10)
            r = client.post(f"/api/curves/{cid}/seal", headers=headers)
            results.append({"status": r.status_code, "detail": r.text[:200]})
            winner_may_finish.set()

        tw = threading.Thread(target=winner)
        tl = threading.Thread(target=loser)
        tw.start()
        tl.start()
        tl.join(timeout=15)
        tw.join(timeout=15)
        denier_seal_flow.concurrency_seam = original

        conn = app_mod.db()
        sealed_n = conn.execute(
            "SELECT COUNT(*) AS n FROM denier_curves WHERE id=? AND sealed=1", (cid,)
        ).fetchone()["n"]
        token_n = conn.execute(
            "SELECT COUNT(DISTINCT seal_token) AS n FROM denier_curves WHERE id=? AND sealed=1",
            (cid,),
        ).fetchone()["n"]
        lost_n = conn.execute(
            "SELECT COUNT(*) AS n FROM mutex_traces WHERE lock_name=? AND outcome='lost'",
            (f"pot_seal:{sid}",),
        ).fetchone()["n"]
        holders = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM mutex_holders WHERE lock_name=?", (f"pot_seal:{sid}",)
            ).fetchall()
        ]

    statuses = sorted(r["status"] for r in results)
    print("== race_sr_f04_pot_seal（进程内）==")
    print("响应状态多重集:", statuses)
    print("正式封存行数:", sealed_n, " 封存号数:", token_n)
    print("lost 痕迹数:", lost_n, " 赛后残留占锁:", holders)
    ok = (
        statuses == [200, 409]
        and sealed_n == 1
        and token_n == 1
        and lost_n == 1
        and holders == []
    )
    print("结论:", "✔ 一胜一败，收锅封存卡口径正确" if ok else "✗ 复现并发双成/留痕异常事故")
    return 0 if ok else 1


def _report(mode: str, sid: int, cid: int, results: list[dict]) -> int:
    statuses = sorted(r["status"] for r in results)
    double_success = statuses == [200, 200]
    print(f"== race_sr_f04_pot_seal（{mode}）session={sid} curve={cid} ==")
    print("响应状态多重集:", statuses)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if double_success:
        print("结论: ✗ 收锅封存卡双成，复现 silkreel-04 事故（正式区被写两次）")
        return 1
    if statuses == [200, 409]:
        print("结论: ✔ 一胜一败，败者被收锅封存卡当场判负并留 lost 痕")
        return 0
    if statuses == [200, 400]:
        # 无并发缝的真实 HTTP 下，毫秒级事务常被 SQLite 写锁串行化：
        # 后者看到前者已提交的 sealed=1，走幂等「已封存」拒绝。仍无双成，安全。
        print("结论: ✔ 无并发双成（写锁串行化，后者幂等拒绝「已封存」）")
        return 0
    print("结论: ? 非预期状态组合，需人工核查")
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description="silkreel-04 收锅封存卡并发双请求")
    parser.add_argument("--http", action="store_true", help="打真实在跑的服务（需环境变量令牌）")
    args = parser.parse_args()
    if args.http:
        base = os.environ.get("SILKREEL_BASE", "http://localhost:13340")
        token = os.environ.get("SILKREEL_TOKEN", "")
        if not token:
            print("HTTP 模式须提供 SILKREEL_TOKEN（reeler 登录令牌）", file=sys.stderr)
            return 2
        return run_http(base, token)
    return run_inprocess()


if __name__ == "__main__":
    raise SystemExit(main())
