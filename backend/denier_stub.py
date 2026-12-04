"""外置纤度仪空桩。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store


def ensure(conn) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO stub_denier_meter(id, linked, last_denier, updated_at) VALUES (1,0,NULL,NULL)"
    )
    conn.commit()


def read(conn) -> dict:
    ensure(conn)
    row = store.fetchone(conn, "SELECT * FROM stub_denier_meter WHERE id=1")
    return dict(row) if row else {"linked": 0, "last_denier": None}


def is_linked(conn) -> bool:
    return bool(read(conn).get("linked"))


def patch(conn, *, linked: bool | None = None, last_denier: float | None = None) -> dict:
    ensure(conn)
    row = read(conn)
    now = datetime.now(timezone.utc).isoformat()
    linked_v = int(linked) if linked is not None else int(row.get("linked", 0))
    denier = last_denier if last_denier is not None else row.get("last_denier")
    conn.execute(
        "UPDATE stub_denier_meter SET linked=?, last_denier=?, updated_at=? WHERE id=1",
        (linked_v, denier, now),
    )
    conn.commit()
    return read(conn)


def pull_live(conn) -> float | None:
    row = read(conn)
    if not row.get("linked"):
        return None
    return row.get("last_denier")