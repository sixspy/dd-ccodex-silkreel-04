"""主链路：锁批 → 煮茧 → 封存纤度 → 落丝 → 抱合 → 入库 → 出库扣余。"""
from __future__ import annotations


def _link_stubs(client, auth):
    assert (
        client.patch(
            "/api/stubs/bath",
            headers=auth,
            json={"linked": True, "last_temp_c": 96.8},
        ).status_code
        == 200
    )
    assert (
        client.patch(
            "/api/stubs/denier",
            headers=auth,
            json={"linked": True, "last_denier": 21.2},
        ).status_code
        == 200
    )


def test_login_and_meta(client):
    r = client.post("/api/login", json={"login_name": "reeler", "password": "silk-demo"})
    assert r.status_code == 200
    token = r.json()["token"]
    me = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    meta = client.get("/api/meta")
    assert meta.status_code == 200
    assert meta.json()["domain"] == "其它垂类"


def test_reject_cook_without_lock(client, auth):
    _link_stubs(client, auth)
    r = client.post(
        "/api/cook-sessions",
        headers=auth,
        json={
            "session_code": "煮-拒锁",
            "batch_id": 1,
            "bath_lane": "甲列",
            "target_cycles": 3,
            "note": "",
        },
    )
    assert r.status_code == 400
    assert "未锁定" in r.json()["detail"]


def test_full_happy_path(client, auth):
    _link_stubs(client, auth)
    # batch 3 有分拣行但未锁
    client.post(
        "/api/batches/3/lock",
        headers=auth,
    ).raise_for_status()

    r = client.post(
        "/api/cook-sessions",
        headers=auth,
        json={
            "session_code": "煮-HP",
            "batch_id": 3,
            "bath_lane": "乙列",
            "target_cycles": 3,
            "note": "全链路",
        },
    )
    assert r.status_code == 200, r.text
    session_id = r.json()["id"]

    curve = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "纤-HP",
            "session_id": session_id,
            "spindle_lane": "乙列",
            "as_shadow": False,
        },
    )
    assert curve.status_code == 400
    assert "收锅" in curve.json()["detail"]

    client.post(f"/api/cook-sessions/{session_id}/close", headers=auth).raise_for_status()

    curve = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "纤-HP",
            "session_id": session_id,
            "spindle_lane": "乙列",
            "as_shadow": False,
        },
    )
    assert curve.status_code == 200, curve.text
    curve_id = curve.json()["id"]

    for den, ten in [(21.0, 3.2), (21.5, 3.1), (21.3, 3.0)]:
        client.post(
            f"/api/curves/{curve_id}/points",
            headers=auth,
            json={"denier": den, "tension_cn": ten, "use_stub": False},
        ).raise_for_status()

    cohesion_early = client.post(
        "/api/cohesion-checks",
        headers=auth,
        json={
            "check_code": "抱-早",
            "spool_id": 1,
            "curve_id": curve_id,
            "cohesion_n": 27.0,
            "cut_mm": 0.5,
            "as_shadow": False,
        },
    )
    assert cohesion_early.status_code in (400, 404)

    client.post(f"/api/curves/{curve_id}/seal", headers=auth).raise_for_status()

    spool = client.post(
        "/api/spools",
        headers=auth,
        json={
            "spool_code": "筒-HP",
            "session_id": session_id,
            "curve_id": curve_id,
            "gross_g": 520.0,
            "tare_g": 45.0,
            "length_m": 3200.0,
        },
    )
    assert spool.status_code == 200, spool.text
    spool_id = spool.json()["id"]

    check = client.post(
        "/api/cohesion-checks",
        headers=auth,
        json={
            "check_code": "抱-HP",
            "spool_id": spool_id,
            "curve_id": curve_id,
            "cohesion_n": 28.5,
            "cut_mm": 0.55,
            "as_shadow": False,
        },
    )
    assert check.status_code == 200, check.text
    check_id = check.json()["id"]
    assert check.json()["qualified"] == 1

    lot = client.post(
        "/api/skein-lots",
        headers=auth,
        json={
            "lot_code": "绞-HP",
            "check_id": check_id,
            "gross_kg": 12.5,
            "net_kg": 12.0,
            "remaining_m": 3000.0,
            "warehouse_slot": "南缫-01-上",
        },
    )
    assert lot.status_code == 200, lot.text
    lot_id = lot.json()["id"]

    ship = client.post(
        "/api/ship-manifests",
        headers=auth,
        json={
            "manifest_code": "运-HP",
            "lot_id": lot_id,
            "ship_kg": 2.0,
            "consignee": "杭纺丝绸厂",
        },
    )
    assert ship.status_code == 200, ship.text
    assert ship.json()["deducted_m"] > 0