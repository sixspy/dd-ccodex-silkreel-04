"""丝绞入库。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store
from backend.policy import PolicyError


def list_lots(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT l.*, ch.check_code, ch.cert_grade, ch.qualified, ch.is_formal
        FROM skein_lots l
        JOIN cohesion_checks ch ON ch.id=l.check_id
        ORDER BY l.id DESC
        """,
    )


def get_lot(conn, lot_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM skein_lots WHERE id=?", (lot_id,))


def store_skein(
    conn,
    *,
    lot_code: str,
    check_id: int,
    gross_kg: float,
    net_kg: float,
    remaining_m: float,
    warehouse_slot: str,
    actor: str,
) -> dict:
    check = store.fetchone(conn, "SELECT * FROM cohesion_checks WHERE id=?", (check_id,))
    if not check:
        raise LookupError("抱合检不存在")
    if not check.get("qualified"):
        raise PolicyError("抱合检未合格，禁止入库")
    if gross_kg < net_kg:
        raise PolicyError("净重不能大于毛重")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO skein_lots(
             lot_code, check_id, gross_kg, net_kg, remaining_m,
             warehouse_slot, status, stored_at, operator)
           VALUES (?,?,?,?,?,?, '在库', ?, ?)""",
        (lot_code, check_id, gross_kg, net_kg, remaining_m, warehouse_slot, now, actor),
    )
    lid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    store.write_journal(
        conn,
        actor,
        "skein.store",
        f"lot:{lid}",
        {"lot_code": lot_code, "slot": warehouse_slot, "remaining_m": remaining_m},
    )
    conn.commit()
    return get_lot(conn, lid)


def lot_board(conn) -> dict:
    rows = list_lots(conn)
    in_stock = sum(1 for r in rows if r["status"] == "在库")
    return {"in_stock": in_stock, "total": len(rows), "rows": rows[:40]}