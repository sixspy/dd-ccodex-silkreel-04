"""纤度曲线采样与封存。"""
from __future__ import annotations

from datetime import datetime, timezone
import secrets

from backend import denier_stub, mutex, store
from backend.policy import PolicyError, assert_cook_closed
from backend.silk_rules import denier_stats, explain_grade, grade_from_denier


def list_curves(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT c.*, s.session_code
        FROM denier_curves c
        JOIN cook_sessions s ON s.id=c.session_id
        ORDER BY c.id DESC
        """,
    )


def get_curve(conn, curve_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM denier_curves WHERE id=?", (curve_id,))


def open_curve(
    conn,
    *,
    curve_code: str,
    session_id: int,
    spindle_lane: str,
    as_shadow: bool,
    actor: str,
) -> dict:
    session = store.fetchone(conn, "SELECT * FROM cook_sessions WHERE id=?", (session_id,))
    if not session:
        raise LookupError("煮茧场次不存在")
    if not as_shadow:
        assert_cook_closed(session)
    now = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT INTO denier_curves(
             curve_code, session_id, spindle_lane, avg_denier, cv_pct,
             sealed, is_shadow, status, operator, created_at)
           VALUES (?,?,?,0,0,0,?,?,?,?)""",
        (
            curve_code,
            session_id,
            spindle_lane,
            1 if as_shadow else 0,
            "影子" if as_shadow else "草稿",
            actor,
            now,
        ),
    )
    cid = cur.lastrowid
    store.write_journal(
        conn,
        actor,
        "denier.open",
        f"curve:{cid}",
        {"curve_code": curve_code, "shadow": as_shadow},
    )
    conn.commit()
    return get_curve(conn, cid)


def add_point(
    conn,
    curve_id: int,
    *,
    denier: float,
    tension_cn: float,
    use_stub: bool,
    actor: str,
) -> dict:
    curve = get_curve(conn, curve_id)
    if not curve:
        raise LookupError("曲线不存在")
    if curve.get("sealed"):
        raise PolicyError("曲线已封存，禁止加点")
    source = "人工"
    if use_stub:
        if not denier_stub.is_linked(conn):
            raise PolicyError("纤度仪空桩未接通，禁止伪联机写点")
        live = denier_stub.pull_live(conn)
        if live is None:
            raise PolicyError("纤度仪无实时读数")
        denier = float(live)
        source = "纤度仪"
    now = datetime.now(timezone.utc).isoformat()
    seq_row = store.fetchone(
        conn,
        "SELECT COALESCE(MAX(seq),0) AS mx FROM denier_points WHERE curve_id=?",
        (curve_id,),
    )
    seq = int(seq_row["mx"]) + 1
    conn.execute(
        """INSERT INTO denier_points(curve_id, seq, denier, tension_cn, source, captured_at)
           VALUES (?,?,?,?,?,?)""",
        (curve_id, seq, denier, tension_cn, source, now),
    )
    points = store.fetchall(
        conn, "SELECT denier FROM denier_points WHERE curve_id=?", (curve_id,)
    )
    avg, cv = denier_stats(p["denier"] for p in points)
    conn.execute(
        "UPDATE denier_curves SET avg_denier=?, cv_pct=? WHERE id=?",
        (avg, cv, curve_id),
    )
    store.write_journal(
        conn,
        actor,
        "denier.point",
        f"curve:{curve_id}",
        {"seq": seq, "denier": denier, "source": source},
    )
    conn.commit()
    return store.fetchone(
        conn,
        "SELECT * FROM denier_points WHERE curve_id=? AND seq=?",
        (curve_id, seq),
    )


def curve_points(conn, curve_id: int) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM denier_points WHERE curve_id=? ORDER BY seq",
        (curve_id,),
    )


def seal_curve(conn, curve_id: int, actor: str) -> dict:
    curve = get_curve(conn, curve_id)
    if not curve:
        raise LookupError("曲线不存在")
    if curve.get("sealed"):
        raise PolicyError("曲线已封存")
    if curve.get("is_shadow"):
        raise PolicyError("影子曲线不得正式封存")
    session = store.fetchone(
        conn, "SELECT * FROM cook_sessions WHERE id=?", (curve["session_id"],)
    )
    assert_cook_closed(session)
    pts = curve_points(conn, curve_id)
    if len(pts) < 3:
        raise PolicyError("采样点不足，禁止封存")
    mutex.acquire(conn, f"denier_seal:{curve_id}", actor)
    now = datetime.now(timezone.utc).isoformat()
    token = secrets.token_hex(10)
    grade = grade_from_denier(curve["avg_denier"], curve["cv_pct"])
    conn.execute(
        """UPDATE denier_curves
           SET sealed=1, seal_token=?, sealed_at=?, status=?, operator=?
           WHERE id=?""",
        (token, now, f"已封存·{grade}", actor, curve_id),
    )
    store.write_journal(
        conn,
        actor,
        "denier.seal",
        f"curve:{curve_id}",
        {"token": token, "explain": explain_grade(curve["avg_denier"], curve["cv_pct"])},
    )
    conn.commit()
    mutex.release(conn, f"denier_seal:{curve_id}", actor)
    return get_curve(conn, curve_id)


def curve_board(conn) -> dict:
    rows = list_curves(conn)
    sealed = sum(1 for r in rows if r["sealed"])
    return {"total": len(rows), "sealed": sealed, "draft": len(rows) - sealed}