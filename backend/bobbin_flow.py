"""落丝筒管。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store
from backend.policy import PolicyError


def list_spools(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT sp.*, s.session_code
        FROM bobbin_spools sp
        JOIN cook_sessions s ON s.id=sp.session_id
        ORDER BY sp.id DESC
        """,
    )


def get_spool(conn, spool_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM bobbin_spools WHERE id=?", (spool_id,))


def wind_spool(
    conn,
    *,
    spool_code: str,
    session_id: int,
    curve_id: int | None,
    gross_g: float,
    tare_g: float,
    length_m: float,
    actor: str,
) -> dict:
    session = store.fetchone(conn, "SELECT * FROM cook_sessions WHERE id=?", (session_id,))
    if not session:
        raise LookupError("场次不存在")
    if not session.get("closed"):
        raise PolicyError("场次未收锅，禁止落丝入账")
    if gross_g <= tare_g:
        raise PolicyError("毛重须大于皮重")
    net_g = round(gross_g - tare_g, 2)
    if curve_id:
        curve = store.fetchone(conn, "SELECT * FROM denier_curves WHERE id=?", (curve_id,))
        if not curve or curve["session_id"] != session_id:
            raise PolicyError("纤度曲线与场次不匹配")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO bobbin_spools(
             spool_code, session_id, curve_id, gross_g, tare_g, net_g,
             length_m, status, wound_at, operator)
           VALUES (?,?,?,?,?,?,?, '已落丝', ?, ?)""",
        (spool_code, session_id, curve_id, gross_g, tare_g, net_g, length_m, now, actor),
    )
    sid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    store.write_journal(
        conn,
        actor,
        "bobbin.wind",
        f"spool:{sid}",
        {"spool_code": spool_code, "net_g": net_g, "length_m": length_m},
    )
    conn.commit()
    return get_spool(conn, sid)


def spool_board(conn) -> dict:
    rows = list_spools(conn)
    total_m = sum(r["length_m"] for r in rows)
    return {"count": len(rows), "total_length_m": round(total_m, 1), "rows": rows[:40]}