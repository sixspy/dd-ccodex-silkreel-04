"""silkreel-04 · 失败测乙（影子匣口径对照页断言）。

乙路径口径（本仓择甲不用乙，此测只钉死乙口径最易造假的那一环）：
纤度封存页把「未收锅」映成「可封」即为假绿。页面/列表 API 必须如实暴露
收锅态与可封态，未收锅场次上的曲线 sealable 必须为假，影子曲线同样不可封。

注意：失败测乙不允许靠把数据沉进影子匣再静默升正来转绿——正式封存栏
升正前静默即事故。择路为甲，影子曲线永远不得直接正式封存。
"""
from __future__ import annotations


def test_f04_mirage_page_must_not_paint_unclosed_pot_sealable(unclosed_pot_formal_seal_f04):
    """失败测乙：纤度封存页把未收锅映成可封假绿 → 红。"""
    fx = unclosed_pot_formal_seal_f04
    client, auth = fx["client"], fx["auth"]
    sid, cid = fx["session_id"], fx["curve_id"]

    # 列表 API 是封存页渲染的唯一数据源，必须自带收锅态与可封态，不许前端猜。
    resp = client.get("/api/curves", headers=auth)
    assert resp.status_code == 200, resp.text
    rows = {r["id"]: r for r in resp.json()}
    assert cid in rows
    row = rows[cid]

    # 未收锅事实必须透传到页。
    assert row["session_closed"] == 0, "未收锅场次不得在封存页被映成已收锅"
    # 可封态必须为假：未收锅 = 铜锣未响 = 不得盖正式封存章。
    assert row.get("sealable") is False, "未收锅曲线被映成可封，即假绿"
    assert row["sealed"] == 0

    detail = client.get(f"/api/curves/{cid}", headers=auth)
    assert detail.status_code == 200, detail.text
    d = detail.json()
    assert d.get("sealable") is False
    assert d.get("seal_block_reason"), "须给出禁封原因，页面不得静默"
    assert "收锅" in d["seal_block_reason"]

    # 影子曲线即便落在已收锅场次上，也永远 sealable=False（乙口径静默升正被禁）。
    client.post(f"/api/cook-sessions/{sid}/close", headers=auth).raise_for_status()
    shadow = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "曲-04-影子",
            "session_id": sid,
            "spindle_lane": "丁列",
            "as_shadow": True,
        },
    )
    assert shadow.status_code == 200, shadow.text
    shadow_id = shadow.json()["id"]
    rows2 = {r["id"]: r for r in client.get("/api/curves", headers=auth).json()}
    assert rows2[shadow_id]["session_closed"] == 1
    assert rows2[shadow_id].get("sealable") is False, "影子曲线不得被映成可正式封存"

    seal_shadow = client.post(f"/api/curves/{shadow_id}/seal", headers=auth)
    assert seal_shadow.status_code == 400
    assert "影子" in seal_shadow.json()["detail"]


def test_f04_closed_pot_page_paints_sealable_green(client, auth):
    """对照：已收锅且点足的正式草稿，页面才可亮可封真绿。"""
    client.patch(
        "/api/stubs/bath", headers=auth, json={"linked": True, "last_temp_c": 96.8}
    ).raise_for_status()
    client.patch(
        "/api/stubs/denier", headers=auth, json={"linked": True, "last_denier": 21.2}
    ).raise_for_status()
    client.post("/api/batches/2/lock", headers=auth)
    opened = client.post(
        "/api/cook-sessions",
        headers=auth,
        json={
            "session_code": "煮-乙-对照",
            "batch_id": 2,
            "bath_lane": "丁列",
            "target_cycles": 3,
            "note": "",
        },
    )
    opened.raise_for_status()
    sid = opened.json()["id"]
    client.post(f"/api/cook-sessions/{sid}/close", headers=auth).raise_for_status()

    curve = client.post(
        "/api/curves",
        headers=auth,
        json={
            "curve_code": "曲-乙-对照",
            "session_id": sid,
            "spindle_lane": "丁列",
            "as_shadow": False,
        },
    )
    curve.raise_for_status()
    cid = curve.json()["id"]

    # 点不足时仍不可封，原因须如实。
    rows = {r["id"]: r for r in client.get("/api/curves", headers=auth).json()}
    assert rows[cid].get("sealable") is False
    for den, ten in [(21.0, 3.2), (21.4, 3.1), (21.2, 3.0)]:
        client.post(
            f"/api/curves/{cid}/points",
            headers=auth,
            json={"denier": den, "tension_cn": ten, "use_stub": False},
        ).raise_for_status()
    rows = {r["id"]: r for r in client.get("/api/curves", headers=auth).json()}
    assert rows[cid].get("sealable") is True, "已收锅且点足的正式草稿才是可封真绿"
    assert rows[cid]["session_closed"] == 1
