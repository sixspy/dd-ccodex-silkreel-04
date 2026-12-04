"""测试：独立临时库。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_silkreel.db"
    monkeypatch.setenv("SILKREEL_DB", str(db_path))
    import app as app_mod
    import backend.identity as identity

    app_mod._CONN = None
    # 线程局部连接同样须清空，否则同 worker 线程的后续测试会拿到指向旧临时库的连接。
    if hasattr(app_mod._TLS, "conn"):
        del app_mod._TLS.conn
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as c:
        yield c
    app_mod._CONN = None
    if hasattr(app_mod._TLS, "conn"):
        del app_mod._TLS.conn
    identity._TOKENS.clear()


@pytest.fixture()
def auth(client):
    r = client.post("/api/login", json={"login_name": "reeler", "password": "silk-demo"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _link_stubs(client, headers):
    assert (
        client.patch(
            "/api/stubs/bath",
            headers=headers,
            json={"linked": True, "last_temp_c": 96.8},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/api/stubs/denier",
            headers=headers,
            json={"linked": True, "last_denier": 21.2},
        ).status_code
        == 200
    )


def _open_running_session(client, headers, session_code: str) -> int:
    """开一场「煮茧中、未收锅」场次并返回场次 ID（铜锣未响）。"""
    _link_stubs(client, headers)
    client.post("/api/batches/2/lock", headers=headers)  # 已锁则 400，无妨
    r = client.post(
        "/api/cook-sessions",
        headers=headers,
        json={
            "session_code": session_code,
            "batch_id": 2,
            "bath_lane": "丁列",
            "target_cycles": 3,
            "note": "丁班·未收锅",
        },
    )
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    # 不调用 /close：场次保持「煮茧中」，收锅戳缺失。
    assert r.json()["closed"] == 0
    return sid


def _open_draft_curve(client, headers, curve_code: str, session_id: int) -> int:
    """在未收锅场次上备出带 3 个采样点的正式草稿曲线（保持未封存）。

    未收锅时正式曲线开不了口，故先借影子匣建曲线写点，再经库连接翻正为
    正式草稿（is_shadow=0、status=草稿），模拟丁班现场那条等着被违规盖章的曲-04。
    """
    r = client.post(
        "/api/curves",
        headers=headers,
        json={
            "curve_code": curve_code,
            "session_id": session_id,
            "spindle_lane": "丁列",
            "as_shadow": True,
        },
    )
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    for den, ten in [(21.0, 3.2), (21.4, 3.1), (21.2, 3.0)]:
        pr = client.post(
            f"/api/curves/{cid}/points",
            headers=headers,
            json={"denier": den, "tension_cn": ten, "use_stub": False},
        )
        assert pr.status_code == 200, pr.text
    import app as app_mod

    conn = app_mod.db()
    conn.execute(
        "UPDATE denier_curves SET is_shadow=0, status='草稿' WHERE id=?",
        (cid,),
    )
    conn.commit()
    row = conn.execute("SELECT is_shadow, sealed FROM denier_curves WHERE id=?", (cid,)).fetchone()
    assert row["is_shadow"] == 0 and row["sealed"] == 0
    return cid


@pytest.fixture()
def unclosed_pot_formal_seal_f04(client, auth):
    """夹具「未收锅却正式封存曲-04」：复现丁班锅未收、铜锣未响的事故现场。

    产出：
      session_id —— 未收锅（closed=0、closed_at 为空）的煮茧场次；
      curve_id   —— 挂在该场次下、带 3 个采样点、可被正式封存口盯上的曲线；
      seal()     —— 直接打正式封存写口，返回响应对象。
    落库边界断言由各失败测自行下钉。
    """
    session_id = _open_running_session(client, auth, "煮-丁班-04")
    curve_id = _open_draft_curve(client, auth, "曲-04-未收锅", session_id)

    def seal():
        return client.post(f"/api/curves/{curve_id}/seal", headers=auth)

    return {
        "client": client,
        "auth": auth,
        "session_id": session_id,
        "curve_id": curve_id,
        "seal": seal,
    }