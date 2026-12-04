"""抱合与切断检。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import mutex, store
from backend.policy import PolicyError, assert_curve_sealed
from backend.silk_rules import cohesion_qualified, grade_from_denier


def list_checks(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT ch.*, sp.spool_code, c.curve_code, c.avg_denier, c.cv_pct, c.sealed
        FROM cohesion_checks ch
        JOIN bobbin_spools sp ON sp.id=ch.spool_id
        JOIN denier_curves c ON c.id=ch.curve_id
        ORDER BY ch.id DESC
        """,
    )


def get_check(conn, check_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM cohesion_checks WHERE id=?", (check_id,))


def record_check(
    conn,
    *,
    check_code: str,
    spool_id: int,
    curve_id: int,
    cohesion_n: float,
    cut_mm: float,
    as_shadow: bool,
    actor: str,
) -> dict:
    spool = store.fetchone(conn, "SELECT * FROM bobbin_spools WHERE id=?", (spool_id,))
    if not spool:
        raise LookupError("筒管不存在")
    curve = store.fetchone(conn, "SELECT * FROM denier_curves WHERE id=?", (curve_id,))
    if not curve:
        raise LookupError("纤度曲线不存在")
    if spool.get("curve_id") and spool["curve_id"] != curve_id:
        raise PolicyError("筒管已绑其它曲线")
    is_formal = 0 if as_shadow else 1
    if is_formal:
        assert_curve_sealed(curve)
        mutex.acquire(conn, f"cohesion_formal:{curve_id}", actor)
    grade = grade_from_denier(curve["avg_denier"], curve["cv_pct"])
    qualified = 1 if cohesion_qualified(cohesion_n, cut_mm, grade) else 0
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO cohesion_checks(
             check_code, spool_id, curve_id, cohesion_n, cut_mm,
             qualified, is_formal, is_shadow, cert_grade, operator, checked_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            check_code,
            spool_id,
            curve_id,
            cohesion_n,
            cut_mm,
            qualified,
            is_formal,
            1 if as_shadow else 0,
            grade,
            actor,
            now,
        ),
    )
    cid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    if not spool.get("curve_id"):
        conn.execute(
            "UPDATE bobbin_spools SET curve_id=? WHERE id=?",
            (curve_id, spool_id),
        )
    store.write_journal(
        conn,
        actor,
        "cohesion.check",
        f"check:{cid}",
        {"qualified": qualified, "formal": is_formal, "grade": grade},
    )
    conn.commit()
    if is_formal:
        mutex.release(conn, f"cohesion_formal:{curve_id}", actor)
    return get_check(conn, cid)


def check_board(conn) -> dict:
    rows = list_checks(conn)
    formal_ok = sum(1 for r in rows if r["is_formal"] and r["qualified"])
    return {"total": len(rows), "formal_ok": formal_ok, "rows": rows[:40]}