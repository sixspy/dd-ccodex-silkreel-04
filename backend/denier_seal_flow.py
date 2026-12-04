"""纤度曲线采样与封存。"""
from __future__ import annotations

from datetime import datetime, timezone
import secrets

from backend import denier_stub, mutex, store
from backend.policy import PolicyError, assert_cook_closed
from backend.silk_rules import denier_stats, explain_grade, grade_from_denier

# 封存至少需要的采样点数。
MIN_SEAL_POINTS = 3


def _noop_concurrency_seam(conn, curve_id: int, actor: str) -> None:
    """并发缝：生产环境为空操作，无任何行为变化。

    测试可替换本模块属性，在「已抢写锁、未写正式封存行」的窗口内同步另一个
    并发请求，使收锅封存卡争用确定性发生，而不依赖操作系统线程调度的运气。
    """
    return None


# 模块级属性，便于测试 monkeypatch；默认空操作。
concurrency_seam = _noop_concurrency_seam


def _seal_verdict(curve: dict, session: dict | None, point_count: int) -> tuple[bool, str]:
    """统一可封口径，列表 API、详情 API、封存写口共用，禁止各页各猜。

    返回 (sealable, seal_block_reason)。未收锅一律不可封——铜锣未响不得盖章；
    影子曲线永不可正式封存（乙路径静默升正被禁，本仓择甲）。
    """
    if not session:
        return False, "煮茧场次不存在"
    if not session.get("closed"):
        return False, "煮茧场次未收锅，铜锣未响，禁止盖正式封存章"
    if curve.get("is_shadow"):
        return False, "影子曲线不得正式封存"
    if curve.get("sealed"):
        return False, "曲线已封存"
    if point_count < MIN_SEAL_POINTS:
        return False, f"采样点不足（须≥{MIN_SEAL_POINTS}点），禁止封存"
    return True, ""


def _attach_seal_view(conn, row: dict) -> dict:
    """给曲线行附上收锅态与可封态，供纤度封存页如实渲染，杜绝假绿。"""
    # 双侧落笔：收锅态以煮茧场次服务的同源口径为准，封存侧不自行猜。
    from backend import cook_flow

    pot = cook_flow.pot_close_state(conn, row["session_id"])
    session = store.fetchone(
        conn,
        "SELECT id, closed, closed_at, status AS session_status FROM cook_sessions WHERE id=?",
        (row["session_id"],),
    )
    point_count = store.fetchone(
        conn,
        "SELECT COUNT(*) AS n FROM denier_points WHERE curve_id=?",
        (row["id"],),
    )["n"]
    row["session_closed"] = int(session["closed"]) if session else 0
    row["session_closed_at"] = session["closed_at"] if session else ""
    # 铜锣态：收锅戳在案才算响，未响不得盖正式封存章。
    row["gong_rung"] = bool(pot and pot["gong_rung"])
    sealable, reason = _seal_verdict(row, session, point_count)
    row["sealable"] = sealable
    row["seal_block_reason"] = reason
    row["point_count"] = point_count
    return row


def list_curves(conn) -> list[dict]:
    rows = store.fetchall(
        conn,
        """
        SELECT c.*, s.session_code, s.closed AS session_closed_join, s.closed_at
        FROM denier_curves c
        JOIN cook_sessions s ON s.id=c.session_id
        ORDER BY c.id DESC
        """,
    )
    return [_attach_seal_view(conn, r) for r in rows]


def get_curve(conn, curve_id: int) -> dict | None:
    row = store.fetchone(conn, "SELECT * FROM denier_curves WHERE id=?", (curve_id,))
    if row is None:
        return None
    return _attach_seal_view(conn, row)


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
    """正式封存：甲路径——收锅态核验与封存写入在同一数据库事务内完成。

    时序：
      0. 事务外快速口径核验（铜锣未响直接拒，不必占卡）；
      1. 免等待 BEGIN IMMEDIATE 抢库写锁，抢不到即收锅封存卡落败 409，
         并发双请求在此立刻分出胜负，不会双双进入封存写入；
      2. 同事务登记收锅封存卡 pot_seal:{session_id} 并重读收锅态/曲线态再断言；
      3. 同事务写 sealed=1 + 封存号 + 封存戳 + 流水；库触发器再兜底：
         未收锅/影子当场 RAISE，整笔回滚，正式区无新行；
      4. commit 后还卡。任何一步失败：事务回滚且占卡释放，正式区无新行、不留占锁。
    """
    curve = store.fetchone(conn, "SELECT * FROM denier_curves WHERE id=?", (curve_id,))
    if not curve:
        raise LookupError("曲线不存在")
    if curve.get("sealed"):
        raise PolicyError("曲线已封存")
    if curve.get("is_shadow"):
        raise PolicyError("影子曲线不得正式封存")
    session_id = curve["session_id"]
    pts = curve_points(conn, curve_id)
    if len(pts) < MIN_SEAL_POINTS:
        raise PolicyError("采样点不足，禁止封存")

    # 0. 事务外快速核验（铜锣未响不得封）。
    session = store.fetchone(
        conn, "SELECT * FROM cook_sessions WHERE id=?", (session_id,)
    )
    assert_cook_closed(session)

    # 仅封存窗口临时转自动提交，使 BEGIN IMMEDIATE 为真正的显式事务边界；
    # 其余流程仍走连接默认的隐式事务，互不影响。结束后一律恢复原隔离级别。
    prev_isolation = conn.isolation_level
    conn.isolation_level = None
    txn_started = False
    try:
        # 1. 免等待抢写锁：落败即 PotSealCardBusy(409)，并已留 lost 痕迹。
        mutex.begin_pot_seal_transaction(conn, session_id, actor)
        txn_started = True
        # 2. 同事务登记封存卡，再重读收锅态防并发改态。
        mutex.acquire_pot_seal_card(conn, session_id, actor)
        # 并发缝（生产 no-op）：此处已持写锁、尚未写正式封存行，是争用观察点。
        concurrency_seam(conn, curve_id, actor)
        session_locked = store.fetchone(
            conn, "SELECT * FROM cook_sessions WHERE id=?", (session_id,)
        )
        assert_cook_closed(session_locked)
        curve_locked = store.fetchone(
            conn, "SELECT * FROM denier_curves WHERE id=?", (curve_id,)
        )
        if curve_locked.get("sealed"):
            raise PolicyError("曲线已封存")
        if curve_locked.get("is_shadow"):
            raise PolicyError("影子曲线不得正式封存")

        # 3. 同事务落正式封存行（触发器兜底库边界）。
        now = datetime.now(timezone.utc).isoformat()
        token = secrets.token_hex(10)
        grade = grade_from_denier(
            curve_locked["avg_denier"], curve_locked["cv_pct"]
        )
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
            {
                "token": token,
                "pot_seal_card": mutex.pot_seal_card_name(session_id),
                "closed_at": session_locked["closed_at"],
                "explain": explain_grade(
                    curve_locked["avg_denier"], curve_locked["cv_pct"]
                ),
            },
        )
        conn.commit()
        txn_started = False
    except Exception:
        if txn_started:
            conn.rollback()
        raise
    finally:
        # 4. 无论成败都还卡（自动提交态立即生效），再恢复连接默认隔离级别。
        mutex.release_pot_seal_card(conn, session_id, actor)
        conn.isolation_level = prev_isolation
    return get_curve(conn, curve_id)


def curve_board(conn) -> dict:
    rows = list_curves(conn)
    sealed = sum(1 for r in rows if r["sealed"])
    return {"total": len(rows), "sealed": sealed, "draft": len(rows) - sealed}