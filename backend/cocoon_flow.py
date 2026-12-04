"""茧批分拣与锁定。"""
from __future__ import annotations

from datetime import datetime, timezone
import secrets

from backend import store
from backend.policy import PolicyError
from backend.silk_rules import batch_sort_hints


def list_batches(conn) -> list[dict]:
    return store.fetchall(
        conn, "SELECT * FROM cocoon_batches ORDER BY id DESC"
    )


def get_batch(conn, batch_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM cocoon_batches WHERE id=?", (batch_id,))


def create_batch(
    conn,
    *,
    batch_code: str,
    origin_hall: str,
    gross_kg: float,
    net_kg: float,
    note: str,
    actor: str,
) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    try:
        conn.execute(
            """INSERT INTO cocoon_batches(
                 batch_code, origin_hall, sort_grade, gross_kg, net_kg,
                 locked, note, created_at)
               VALUES (?,?,?,?,?,0,?,?)""",
            (batch_code, origin_hall, "待分", gross_kg, net_kg, note, now),
        )
    except Exception as exc:
        raise PolicyError(f"批号重复或非法：{exc}") from exc
    bid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    store.write_journal(conn, actor, "cocoon.create", f"batch:{bid}", {"batch_code": batch_code})
    conn.commit()
    return get_batch(conn, bid)


def add_sort_line(
    conn,
    batch_id: int,
    *,
    line_no: int,
    cage_count: int,
    upper_grade: str,
    defect_pct: float,
    weighed_kg: float,
    actor: str,
) -> dict:
    batch = get_batch(conn, batch_id)
    if not batch:
        raise LookupError("茧批不存在")
    if batch.get("locked"):
        raise PolicyError("茧批已锁定，禁止改分拣行")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO sort_lines(batch_id, line_no, cage_count, upper_grade,
                                  defect_pct, weighed_kg, recorded_at)
           VALUES (?,?,?,?,?,?,?)""",
        (batch_id, line_no, cage_count, upper_grade, defect_pct, weighed_kg, now),
    )
    hints = {h["grade"]: h for h in batch_sort_hints()}
    grade = upper_grade if upper_grade in hints else batch["sort_grade"]
    conn.execute(
        "UPDATE cocoon_batches SET sort_grade=? WHERE id=?",
        (grade, batch_id),
    )
    store.write_journal(
        conn,
        actor,
        "cocoon.sort_line",
        f"batch:{batch_id}",
        {"line_no": line_no, "upper_grade": upper_grade},
    )
    conn.commit()
    return store.fetchone(
        conn,
        "SELECT * FROM sort_lines WHERE batch_id=? AND line_no=?",
        (batch_id, line_no),
    )


def sort_lines(conn, batch_id: int) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM sort_lines WHERE batch_id=? ORDER BY line_no",
        (batch_id,),
    )


def lock_batch(conn, batch_id: int, actor: str) -> dict:
    batch = get_batch(conn, batch_id)
    if not batch:
        raise LookupError("茧批不存在")
    if batch.get("locked"):
        raise PolicyError("茧批已锁定")
    lines = sort_lines(conn, batch_id)
    if not lines:
        raise PolicyError("尚无分拣行，禁止锁定")
    now = datetime.now(timezone.utc).isoformat()
    token = secrets.token_hex(8)
    conn.execute(
        """UPDATE cocoon_batches
           SET locked=1, lock_token=?, locked_at=?, sorter=?
           WHERE id=?""",
        (token, now, actor, batch_id),
    )
    store.write_journal(conn, actor, "cocoon.lock", f"batch:{batch_id}", {"token": token})
    conn.commit()
    return get_batch(conn, batch_id)


def batch_board(conn) -> dict:
    rows = list_batches(conn)
    locked = sum(1 for r in rows if r["locked"])
    return {"total": len(rows), "locked": locked, "open": len(rows) - locked, "rows": rows[:50]}