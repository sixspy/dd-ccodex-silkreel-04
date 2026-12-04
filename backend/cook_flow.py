"""煮茧场次与循环。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import bath_stub, store
from backend.policy import PolicyError, assert_batch_locked
from backend.silk_rules import reel_rpm_for_lane, soak_minutes_for_grade, steam_setpoint


def list_sessions(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT s.*, b.batch_code, b.sort_grade, b.locked AS batch_locked
        FROM cook_sessions s
        JOIN cocoon_batches b ON b.id=s.batch_id
        ORDER BY s.id DESC
        """,
    )


def get_session(conn, session_id: int) -> dict | None:
    return store.fetchone(
        conn,
        """
        SELECT s.*, b.batch_code, b.sort_grade, b.locked AS batch_locked
        FROM cook_sessions s
        JOIN cocoon_batches b ON b.id=s.batch_id
        WHERE s.id=?
        """,
        (session_id,),
    )


def open_session(
    conn,
    *,
    session_code: str,
    batch_id: int,
    bath_lane: str,
    target_cycles: int,
    note: str,
    actor: str,
) -> dict:
    batch = store.fetchone(conn, "SELECT * FROM cocoon_batches WHERE id=?", (batch_id,))
    if not batch:
        raise LookupError("茧批不存在")
    assert_batch_locked(batch)
    if not bath_stub.is_linked(conn):
        raise PolicyError("煮茧槽温空桩未接通，禁止开煮茧场次")
    live = bath_stub.pull_live(conn)
    if live is None or live < 90.0:
        raise PolicyError("槽温读数无效或偏低，禁止开场")
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO cook_sessions(
             session_code, batch_id, bath_lane, status, closed,
             target_cycles, operator, note, created_at)
           VALUES (?, ?, ?, '煮茧中', 0, ?, ?, ?, ?)""",
        (session_code, batch_id, bath_lane, target_cycles, actor, note, now),
    )
    sid = cur.lastrowid
    grade = batch.get("sort_grade") or "次中"
    for cycle_no in range(1, target_cycles + 1):
        conn.execute(
            """INSERT INTO cook_cycles(session_id, cycle_no, soak_minutes, steam_c, reel_rpm, recorded_at)
               VALUES (?,?,?,?,?,?)""",
            (
                sid,
                cycle_no,
                soak_minutes_for_grade(grade, cycle_no),
                steam_setpoint(grade, cycle_no),
                reel_rpm_for_lane(bath_lane),
                now,
            ),
        )
    store.write_journal(
        conn,
        actor,
        "cook.open",
        f"session:{sid}",
        {"session_code": session_code, "bath_lane": bath_lane},
    )
    conn.commit()
    return get_session(conn, sid)


def close_session(conn, session_id: int, actor: str) -> dict:
    row = get_session(conn, session_id)
    if not row:
        raise LookupError("场次不存在")
    if row["closed"]:
        raise PolicyError("场次已收锅")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "UPDATE cook_sessions SET closed=1, closed_at=?, status='已收锅' WHERE id=?",
        (now, session_id),
    )
    store.write_journal(conn, actor, "cook.close", f"session:{session_id}", {})
    conn.commit()
    return get_session(conn, session_id)


def session_cycles(conn, session_id: int) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM cook_cycles WHERE session_id=? ORDER BY cycle_no",
        (session_id,),
    )


def pot_close_state(conn, session_id: int) -> dict | None:
    """煮茧侧落笔的收锅状态：封存页/总览同源读取，禁止各端自行猜收锅态。

    silkreel-04 双侧落笔之一（煮茧场次服务侧）：铜锣（收锅戳）未响时
    closed=0 且 closed_at 为空，纤度封存服务据此禁盖正式封存章。
    """
    row = store.fetchone(
        conn,
        """
        SELECT s.id, s.session_code, s.status, s.closed, s.closed_at,
               b.batch_code
        FROM cook_sessions s
        JOIN cocoon_batches b ON b.id=s.batch_id
        WHERE s.id=?
        """,
        (session_id,),
    )
    if row is None:
        return None
    row = dict(row)
    row["gong_rung"] = bool(row["closed"]) and bool(row["closed_at"])
    return row


def session_board(conn) -> dict:
    rows = list_sessions(conn)
    open_n = sum(1 for r in rows if not r["closed"])
    return {"open": open_n, "closed": len(rows) - open_n, "rows": rows[:40]}