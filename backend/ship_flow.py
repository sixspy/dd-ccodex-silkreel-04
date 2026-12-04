"""出库与扣绞余长。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store
from backend.policy import PolicyError, assert_formal_cohesion
from backend.silk_rules import remaining_after_ship


def list_manifests(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT m.*, l.lot_code, l.remaining_m AS lot_remaining, ch.cert_grade
        FROM ship_manifests m
        JOIN skein_lots l ON l.id=m.lot_id
        JOIN cohesion_checks ch ON ch.id=m.check_id
        ORDER BY m.id DESC
        """,
    )


def get_manifest(conn, manifest_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM ship_manifests WHERE id=?", (manifest_id,))


def create_ship(
    conn,
    *,
    manifest_code: str,
    lot_id: int,
    ship_kg: float,
    consignee: str,
    actor: str,
) -> dict:
    lot = store.fetchone(
        conn,
        """
        SELECT l.*, ch.*
        FROM skein_lots l
        JOIN cohesion_checks ch ON ch.id=l.check_id
        WHERE l.id=?
        """,
        (lot_id,),
    )
    if not lot:
        raise LookupError("丝绞不存在")
    if lot["status"] != "在库":
        raise PolicyError("丝绞非在库状态，禁止出库")
    assert_formal_cohesion(lot)
    if ship_kg <= 0 or ship_kg > lot["net_kg"]:
        raise PolicyError("出库公斤数须大于零且不超过净重")
    denier = store.fetchone(
        conn,
        """
        SELECT c.avg_denier
        FROM cohesion_checks ch
        JOIN denier_curves c ON c.id=ch.curve_id
        WHERE ch.id=?
        """,
        (lot["check_id"],),
    )
    avg = float(denier["avg_denier"]) if denier else 21.0
    remaining_after = remaining_after_ship(lot["remaining_m"], ship_kg, avg)
    deducted_m = round(lot["remaining_m"] - remaining_after, 2)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO ship_manifests(
             manifest_code, lot_id, check_id, ship_kg, deducted_m,
             remaining_m_after, consignee, status, created_at, operator)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            manifest_code,
            lot_id,
            lot["check_id"],
            ship_kg,
            deducted_m,
            remaining_after,
            consignee,
            "已发",
            now,
            actor,
        ),
    )
    mid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.execute(
        "UPDATE skein_lots SET remaining_m=?, status=? WHERE id=?",
        (remaining_after, "部分出库" if remaining_after > 0 else "已出清", lot_id),
    )
    conn.execute(
        "UPDATE ship_manifests SET shipped_at=? WHERE id=?",
        (now, mid),
    )
    store.write_journal(
        conn,
        actor,
        "ship.out",
        f"manifest:{mid}",
        {"ship_kg": ship_kg, "deducted_m": deducted_m, "remaining_after": remaining_after},
    )
    conn.commit()
    return get_manifest(conn, mid)


def ship_board(conn) -> dict:
    rows = list_manifests(conn)
    kg = sum(r["ship_kg"] for r in rows)
    return {"count": len(rows), "total_kg": round(kg, 2), "rows": rows[:40]}