"""silkreel-04 · 失败测甲（主路径：同库事务）。

主链路「收锅前禁正式曲线封存」——甲路径口径：
收锅态核验与正式曲线封存写入进入同一数据库事务，败则正式区保持无新行。

事故夹具「未收锅却正式封存曲-04」复现丁班锅未收、铜锣未响现场。本测在两层
钉死落库边界：
  1. 服务/API 层：正式封存写口对未收锅场次回 400，且不写正式行、不留占锁；
  2. 存储边界层：绕过服务直接把 sealed 置 1 也必须被库本身拒绝（触发器），
     使「未收锅不得存在正式封存行」成为可断言的库内不变量，而非仅靠应用自觉。
"""
from __future__ import annotations

import sqlite3

import pytest


def _formal_sealed_rows(conn, curve_id: int) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM denier_curves WHERE id=? AND sealed=1",
            (curve_id,),
        ).fetchall()
    ]


def _seal_journal_rows(conn, curve_id: int) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM event_journal WHERE verb='denier.seal' AND subject=?",
            (f"curve:{curve_id}",),
        ).fetchall()
    ]


def test_f04_unclosed_pot_api_rejects_and_leaves_no_formal_row(unclosed_pot_formal_seal_f04):
    """服务层口径：未收锅打正式封存口 → 400，正式区无新行、无封存号、无占锁。"""
    fx = unclosed_pot_formal_seal_f04
    client, auth = fx["client"], fx["auth"]
    sid, cid = fx["session_id"], fx["curve_id"]

    import app as app_mod

    conn = app_mod.db()
    session_before = conn.execute(
        "SELECT closed, closed_at FROM cook_sessions WHERE id=?", (sid,)
    ).fetchone()
    # 前置：铜锣未响——收锅戳缺失。
    assert session_before["closed"] == 0
    assert not session_before["closed_at"]
    assert _formal_sealed_rows(conn, cid) == []
    assert _seal_journal_rows(conn, cid) == []

    resp = fx["seal"]()
    assert resp.status_code == 400, resp.text
    assert "收锅" in resp.json()["detail"]

    conn = app_mod.db()
    curve = conn.execute("SELECT * FROM denier_curves WHERE id=?", (cid,)).fetchone()
    assert curve["sealed"] == 0, "未收锅不得写正式封存行"
    assert not curve["seal_token"], "未收锅不得生成正式封存号"
    assert not curve["sealed_at"], "未收锅不得落封存时间戳"
    assert _formal_sealed_rows(conn, cid) == []
    assert _seal_journal_rows(conn, cid) == []
    holders = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM mutex_holders WHERE lock_name LIKE 'pot_seal:%'"
        ).fetchall()
    ]
    assert holders == [], "失败后不得残留收锅封存卡占锁"


def test_f04_storage_boundary_blocks_seal_on_unclosed_pot(unclosed_pot_formal_seal_f04):
    """落库边界（红→绿核心）：库本身须拒绝「未收锅场次上的正式封存行」。

    现状没有库内约束，绕过服务直接 UPDATE 即可盖章 → 本测先红；
    甲路径落地后由触发器在同一事务内 RAISE，UPDATE 必须 IntegrityError 回滚。
    """
    fx = unclosed_pot_formal_seal_f04
    sid, cid = fx["session_id"], fx["curve_id"]
    import app as app_mod

    conn = app_mod.db()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE denier_curves SET sealed=1, seal_token='越权章', sealed_at=? WHERE id=?",
                ("2026-12-04T00:00:00+00:00", cid),
            )
    finally:
        conn.rollback()

    # 越权写被库边界挡回后，正式区依旧无新行。
    conn = app_mod.db()
    row = conn.execute("SELECT sealed, seal_token FROM denier_curves WHERE id=?", (cid,)).fetchone()
    assert row["sealed"] == 0
    assert not row["seal_token"]
    assert _formal_sealed_rows(conn, cid) == []


def test_f04_closed_pot_seals_in_one_transaction_window(client, auth):
    """收锅后正路：收锅戳与封存号同窗落账，一次事务同时可见，赛后卡释放。"""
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
            "session_code": "煮-丁班-04-正路",
            "batch_id": 2,
            "bath_lane": "丁列",
            "target_cycles": 3,
            "note": "",
        },
    )
    opened.raise_for_status()
    sid = opened.json()["id"]

    curve = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "曲-04-正路",
            "session_id": sid,
            "spindle_lane": "丁列",
            "as_shadow": False,
        },
    )
    assert curve.status_code == 400  # 未收锅正式曲线开口即拒

    closed = client.post(f"/api/cook-sessions/{sid}/close", headers=auth)
    closed.raise_for_status()
    closed_at = closed.json()["closed_at"]
    assert closed.json()["closed"] == 1 and closed_at

    curve = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "曲-04-正路",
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

    sealed = client.post(f"/api/curves/{cid}/seal", headers=auth)
    assert sealed.status_code == 200, sealed.text
    body = sealed.json()
    assert body["sealed"] == 1
    assert body["seal_token"], "正式封存号须生成"
    assert body["sealed_at"], "封存戳须落账"

    import app as app_mod

    conn = app_mod.db()
    row = conn.execute(
        """
        SELECT c.sealed, c.seal_token, c.sealed_at, s.closed, s.closed_at
        FROM denier_curves c JOIN cook_sessions s ON s.id=c.session_id
        WHERE c.id=?
        """,
        (cid,),
    ).fetchone()
    # 收锅戳与封存号同窗：先有收锅戳，后有封存号，二者皆在且封存不早于收锅。
    assert row["closed"] == 1 and row["closed_at"]
    assert row["sealed"] == 1 and row["seal_token"] and row["sealed_at"]
    assert row["sealed_at"] >= row["closed_at"]
    assert conn.execute(
        "SELECT COUNT(*) AS n FROM mutex_holders WHERE lock_name=?",
        (f"pot_seal:{sid}",),
    ).fetchone()["n"] == 0
