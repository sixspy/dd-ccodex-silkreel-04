"""silkreel-04 · 争用失败测：占锁「收锅封存卡」，双成须红。

争用面钉死为按场次的收锅封存卡（lock_name = pot_seal:{session_id}）。
两个工位对同一口锅并发请求正式封存时：
  - 至多一个成（200 且 sealed=1）；
  - 另一个必须 409 落败并留 mutex_traces(outcome='lost')；
  - 正式封存区只许有一行 sealed=1，封存号只许一个；
  - 赛后封存卡必须释放，不得遗留占锁。

争用由封存服务的并发缝确定性压入「已抢写锁、未写正式行」窗口，
不依赖线程调度运气；生产环境该缝为空操作。
"""
from __future__ import annotations

import threading

from backend import denier_seal_flow


def _setup_closed_pot_with_draft_curve(client, auth) -> tuple[int, int]:
    client.patch(
        "/api/stubs/bath", headers=auth, json={"linked": True, "last_temp_c": 96.8}
    ).raise_for_status()
    client.patch(
        "/api/stubs/denier", headers=auth, json={"linked": True, "last_denier": 21.2}
    ).raise_for_status()
    client.post("/api/batches/2/lock", headers=auth)
    opened = client.post(
        "/api/cook-sessions",
        headers=auth,
        json={
            "session_code": "煮-争用-04",
            "batch_id": 2,
            "bath_lane": "丁列",
            "target_cycles": 3,
            "note": "封存卡争用",
        },
    )
    opened.raise_for_status()
    sid = opened.json()["id"]
    client.post(f"/api/cook-sessions/{sid}/close", headers=auth).raise_for_status()

    curve = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "曲-争用-04",
            "session_id": sid,
            "spindle_lane": "丁列",
            "as_shadow": False,
        },
    )
    curve.raise_for_status()
    cid = curve.json()["id"]
    for den, ten in [(21.0, 3.2), (21.4, 3.1), (21.2, 3.0)]:
        client.post(
            f"/api/curves/{cid}/points",
            headers=auth,
            json={"denier": den, "tension_cn": ten, "use_stub": False},
        ).raise_for_status()
    return sid, cid


def test_f04_race_pot_seal_card_double_success_must_be_red(client, auth):
    """争用失败测：收锅封存卡双成须红——同卡并发只许一胜一败。"""
    sid, cid = _setup_closed_pot_with_draft_curve(client, auth)

    # 并发缝：胜者抢到写锁后在缝内等败者先撞锁落败，再放行自己提交。
    loser_started = threading.Event()
    winner_may_finish = threading.Event()
    original_seam = denier_seal_flow.concurrency_seam

    def seam(conn, curve_id, actor):
        loser_started.set()
        winner_may_finish.wait(timeout=5)

    results: list[dict] = []

    def winner():
        # 先把缝装上，保证本请求进事务后会在窗口内停住等败者。
        denier_seal_flow.concurrency_seam = seam
        r = client.post(f"/api/curves/{cid}/seal", headers=auth)
        results.append({"status": r.status_code, "body": r.json()})

    def loser():
        # 等胜者进入封存事务窗口后再发起，必然撞上已被持有的写锁/封存卡。
        loser_started.wait(timeout=5)
        r = client.post(f"/api/curves/{cid}/seal", headers=auth)
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text}
        results.append({"status": r.status_code, "body": body})
        winner_may_finish.set()

    tw = threading.Thread(target=winner)
    tl = threading.Thread(target=loser)
    tw.start()
    tl.start()
    tl.join(timeout=10)
    tw.join(timeout=10)
    denier_seal_flow.concurrency_seam = original_seam

    # 并发返回顺序不保证，用多重集比较：钉死争用面为一胜一败，禁止双成。
    assert sorted(r["status"] for r in results) == sorted((200, 409)), (
        f"收锅封存卡须一胜一败，实际 {sorted(r['status'] for r in results)}"
    )
    loser_body = next(r for r in results if r["status"] == 409)["body"]
    assert "互斥" in loser_body["detail"] or "锁" in loser_body["detail"] or "卡" in loser_body["detail"]

    import app as app_mod

    conn = app_mod.db()
    # 正式封存区只许一行、一个封存号。
    sealed_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM denier_curves WHERE id=? AND sealed=1", (cid,)
        ).fetchall()
    ]
    assert len(sealed_rows) == 1
    tokens = {r["seal_token"] for r in sealed_rows}
    assert len(tokens) == 1 and "" not in tokens

    # 落败工位须在收锅封存卡上留 lost 痕迹，胜者留 won。
    traces = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM mutex_traces WHERE lock_name=? ORDER BY id",
            (f"pot_seal:{sid}",),
        ).fetchall()
    ]
    outcomes = [t["outcome"] for t in traces]
    assert outcomes.count("lost") == 1, f"落败工位须留一次 lost，实际 {outcomes}"
    assert outcomes.count("won") == 1, f"得胜工位须留一次 won，实际 {outcomes}"
    holders = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM mutex_holders WHERE lock_name=?", (f"pot_seal:{sid}",)
        ).fetchall()
    ]
    assert holders == [], "赛后收锅封存卡须释放，不得遗留占锁"

    # 二次封存幂等拒绝（已封存），不得再写新行。
    again = client.post(f"/api/curves/{cid}/seal", headers=auth)
    assert again.status_code == 400
    assert "已封存" in again.json()["detail"]
