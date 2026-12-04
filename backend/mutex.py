"""缫丝写口互斥。"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from backend import store


def acquire(conn, lock_name: str, actor: str, ttl_seconds: int = 120) -> dict:
    now = datetime.now(timezone.utc)
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if held and held["holder"] != actor:
        exp = held.get("expires_at")
        if exp and datetime.fromisoformat(exp) > now:
            conn.execute(
                "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
                (lock_name, actor, "lost", now.isoformat()),
            )
            conn.commit()
            raise HTTPException(status_code=409, detail="互斥锁被占用")
    gen = (int(held["generation"]) + 1) if held else 1
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    conn.execute(
        """
        INSERT INTO mutex_holders(lock_name, holder, generation, expires_at)
        VALUES (?,?,?,?)
        ON CONFLICT(lock_name) DO UPDATE SET
          holder=excluded.holder,
          generation=excluded.generation,
          expires_at=excluded.expires_at
        """,
        (lock_name, actor, gen, expires),
    )
    conn.execute(
        "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
        (lock_name, actor, "won", now.isoformat()),
    )
    conn.commit()
    return {"lock_name": lock_name, "holder": actor, "generation": gen, "expires_at": expires}


def release(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held:
        return {"ok": True}
    if held["holder"] != actor:
        raise HTTPException(status_code=403, detail="非持锁人")
    conn.execute("DELETE FROM mutex_holders WHERE lock_name=?", (lock_name,))
    conn.commit()
    return {"ok": True}


def require_holder(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held or held["holder"] != actor:
        raise HTTPException(status_code=409, detail="未持锁不得写正式行")
    return held


def list_state(conn) -> dict:
    return {
        "holders": store.fetchall(conn, "SELECT * FROM mutex_holders"),
        "traces": store.fetchall(
            conn, "SELECT * FROM mutex_traces ORDER BY id DESC LIMIT 80"
        ),
    }


# ---------- silkreel-04 · 收锅封存卡（按场次，单事务） ----------
class PotSealCardBusy(Exception):
    """收锅封存卡被另一工位持有（映射 HTTP 409）。"""


def pot_seal_card_name(session_id: int) -> str:
    """争用面钉死：一口锅一张卡 pot_seal:{session_id}，同场次全部封存写口串行。"""
    return f"pot_seal:{session_id}"


def begin_pot_seal_transaction(conn, session_id: int, actor: str) -> None:
    """免等待抢库写锁开启封存事务；抢不到即收锅封存卡落败（409）。

    BEGIN IMMEDIATE 立即申请 RESERVED 写锁：同一时刻只许一个封存事务成立，
    第二个请求当场收到 SQLITE_BUSY 而不是排队等胜者完工（排队会把争用稀释成
    「已封存」400，封存卡便失去判负作用）。落败痕迹在自动提交态补记。
    """
    lock_name = pot_seal_card_name(session_id)
    now = datetime.now(timezone.utc).isoformat()
    prev_timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    try:
        conn.execute("PRAGMA busy_timeout=0")
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc).lower():
            raise
        # 落败留痕：本连接无未结事务。胜者事务可能仍持写锁（含被并发缝按住的
        # 极端窗口），痕迹写入做有界忙等重试；判负结论不依赖痕迹是否写成。
        conn.execute(f"PRAGMA busy_timeout={int(prev_timeout)}")
        deadline = time.monotonic() + 10.0
        while True:
            try:
                conn.execute(
                    "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
                    (lock_name, actor, "lost", now),
                )
                break
            except sqlite3.OperationalError as trace_exc:
                if "locked" not in str(trace_exc).lower() or time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
        raise PotSealCardBusy("收锅封存卡被占用，本工位落败，禁止写正式封存行") from exc
    finally:
        conn.execute(f"PRAGMA busy_timeout={int(prev_timeout)}")


def acquire_pot_seal_card(conn, session_id: int, actor: str, *, ttl_seconds: int = 120) -> dict:
    """在已持写锁的封存事务内登记收锅封存卡（调用方须已 BEGIN IMMEDIATE）。

    并发串行性已由 begin_pot_seal_transaction 的写锁保证，此处只负责把占卡
    事实与 won 痕迹落在同一事务里：事务回滚则占卡与正式封存行一同消失。
    TTL 仅用于识别崩溃遗留的过期卡。
    """
    lock_name = pot_seal_card_name(session_id)
    now = datetime.now(timezone.utc)
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if held and held["holder"] != actor:
        exp = held.get("expires_at")
        if exp and datetime.fromisoformat(exp) > now:
            conn.execute(
                "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
                (lock_name, actor, "lost", now.isoformat()),
            )
            raise PotSealCardBusy("收锅封存卡被占用，本工位落败，禁止写正式封存行")
    gen = (int(held["generation"]) + 1) if held else 1
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    conn.execute(
        "INSERT INTO mutex_holders(lock_name, holder, generation, expires_at) VALUES (?,?,?,?)",
        (lock_name, actor, gen, expires),
    )
    conn.execute(
        "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
        (lock_name, actor, "won", now.isoformat()),
    )
    return {"lock_name": lock_name, "holder": actor, "generation": gen, "expires_at": expires}


def release_pot_seal_card(conn, session_id: int, actor: str) -> None:
    """同事务内还卡；非持锁人不抛错，由调用方事务统一收口。"""
    lock_name = pot_seal_card_name(session_id)
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held:
        return
    if held["holder"] == actor:
        conn.execute("DELETE FROM mutex_holders WHERE lock_name=?", (lock_name,))