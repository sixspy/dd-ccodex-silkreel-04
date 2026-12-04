"""煮茧槽温探针空桩。"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import store


def ensure(conn) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO stub_cook_bath(id, linked, last_temp_c, updated_at) VALUES (1,0,NULL,NULL)"
    )
    conn.commit()


def read(conn) -> dict:
    ensure(conn)
    row = store.fetchone(conn, "SELECT * FROM stub_cook_bath WHERE id=1")
    return dict(row) if row else {"linked": 0, "last_temp_c": None}


def is_linked(conn) -> bool:
    return bool(read(conn).get("linked"))


def patch(conn, *, linked: bool | None = None, last_temp_c: float | None = None) -> dict:
    ensure(conn)
    row = read(conn)
    now = datetime.now(timezone.utc).isoformat()
    linked_v = int(linked) if linked is not None else int(row.get("linked", 0))
    temp = last_temp_c if last_temp_c is not None else row.get("last_temp_c")
    conn.execute(
        "UPDATE stub_cook_bath SET linked=?, last_temp_c=?, updated_at=? WHERE id=1",
        (linked_v, temp, now),
    )
    conn.commit()
    return read(conn)


def pull_live(conn) -> float | None:
    row = read(conn)
    if not row.get("linked"):
        return None
    return row.get("last_temp_c")