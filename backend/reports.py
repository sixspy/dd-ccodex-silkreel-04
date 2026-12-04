"""缫丝台汇总看板。"""
from __future__ import annotations

from backend import (
    bobbin_flow,
    cocoon_flow,
    cohesion_flow,
    cook_flow,
    denier_seal_flow,
    denier_stub,
    bath_stub,
    ship_flow,
    skein_flow,
    store,
)
from backend.silk_rules import process_steps, warehouse_slots


def pipeline_health(conn) -> list[dict]:
    batches = cocoon_flow.list_batches(conn)
    sessions = cook_flow.list_sessions(conn)
    curves = denier_seal_flow.list_curves(conn)
    checks = cohesion_flow.list_checks(conn)
    lots = skein_flow.list_lots(conn)
    locked_batches = sum(1 for b in batches if b["locked"])
    open_cook = sum(1 for s in sessions if not s["closed"])
    sealed_curves = sum(1 for c in curves if c["sealed"])
    formal_ok = sum(1 for ch in checks if ch["is_formal"] and ch["qualified"])
    in_stock = sum(1 for lot in lots if lot["status"] == "在库")
    steps = process_steps()
    counters = [
        locked_batches,
        len(sessions) - open_cook,
        sealed_curves,
        len(bobbin_flow.list_spools(conn)),
        formal_ok,
        in_stock,
        len(ship_flow.list_manifests(conn)),
    ]
    out = []
    for step, count in zip(steps, counters):
        row = dict(step)
        row["count"] = count
        out.append(row)
    return out


def dashboard(conn) -> dict:
    return {
        "cocoon": cocoon_flow.batch_board(conn),
        "cook": cook_flow.session_board(conn),
        "denier": denier_seal_flow.curve_board(conn),
        "bobbin": bobbin_flow.spool_board(conn),
        "cohesion": cohesion_flow.check_board(conn),
        "skein": skein_flow.lot_board(conn),
        "ship": ship_flow.ship_board(conn),
        "pipeline": pipeline_health(conn),
        "stubs": {
            "denier_meter": denier_stub.read(conn),
            "cook_bath": bath_stub.read(conn),
        },
        "warehouse_slots_free": _free_slots(conn),
    }


def _free_slots(conn) -> list[str]:
    used = {
        r["warehouse_slot"]
        for r in store.fetchall(conn, "SELECT warehouse_slot FROM skein_lots WHERE status='在库'")
    }
    return [s for s in warehouse_slots() if s not in used][:24]


def trace_recent(conn, limit: int = 40) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM event_journal ORDER BY id DESC LIMIT ?",
        (limit,),
    )