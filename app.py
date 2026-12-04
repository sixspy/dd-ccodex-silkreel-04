"""silkreel · 缫丝煮茧纤度封存与丝绞发运台。"""
from __future__ import annotations

import threading
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import (
    bath_stub,
    bobbin_flow,
    cocoon_flow,
    cohesion_flow,
    cook_flow,
    denier_seal_flow,
    denier_stub,
    identity,
    mutex,
    policy,
    reports,
    ship_flow,
    skein_flow,
    silk_rules,
    store,
)

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"

app = FastAPI(title="silkreel", version="1.0.0")
_CONN = None
_TLS = threading.local()


def db():
    """返回当前线程的库连接。

    并发封存请求跑在不同线程上，若共用一个连接，一线程 BEGIN IMMEDIATE 后
    另一线程会看到「transaction within a transaction」。线程局部连接让争用
    真正下沉到 SQLite 文件写锁与「收锅封存卡」，同库文件、同一份表与触发器。
    """
    global _CONN
    conn = getattr(_TLS, "conn", None)
    if conn is not None:
        return conn
    if _CONN is None:
        _CONN = store.bootstrap()
        identity.ensure_demo_staff(_CONN)
        denier_stub.ensure(_CONN)
        bath_stub.ensure(_CONN)
        _CONN.commit()
    # 同库文件再开一路连接（schema/触发器已由首连建立，文件库全局可见）。
    conn = store.open_db()
    _TLS.conn = conn
    return conn


@app.on_event("startup")
def _startup():
    db()


def actor_from(authorization: str | None, *, write: bool = False) -> dict:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    try:
        return identity.require(token, write=write)
    except PermissionError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e


def map_err(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, mutex.PotSealCardBusy):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, policy.PolicyError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, HTTPException):
        return exc
    return HTTPException(status_code=500, detail=str(exc))


class LoginBody(BaseModel):
    login_name: str
    password: str


@app.post("/api/login")
def api_login(body: LoginBody):
    try:
        return identity.login(db(), body.login_name, body.password)
    except PermissionError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e


@app.get("/api/me")
def api_me(authorization: str | None = Header(default=None)):
    return actor_from(authorization)


@app.get("/api/meta")
def api_meta():
    return {
        "product": "silkreel",
        "domain": "其它垂类",
        "sub": "缫丝·煮茧纤度封存与丝绞发运",
        "blurb": policy.DOMAIN_BLURB,
        "handbook": policy.handbook_blocks(),
        "denier_targets": silk_rules.DENIER_TARGETS,
        "process_steps": silk_rules.process_steps(),
        "sort_hints": silk_rules.batch_sort_hints(),
    }


class DenierExplainBody(BaseModel):
    avg_denier: float
    cv_pct: float


@app.post("/api/denier/explain")
def api_denier_explain(body: DenierExplainBody, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return {
        "grade": silk_rules.grade_from_denier(body.avg_denier, body.cv_pct),
        "text": silk_rules.explain_grade(body.avg_denier, body.cv_pct),
    }


@app.get("/api/dashboard")
def api_dashboard(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return reports.dashboard(db())


@app.get("/api/journal")
def api_journal(
    authorization: str | None = Header(default=None),
    limit: int = Query(60, ge=1, le=200),
):
    actor_from(authorization)
    return store.fetchall(
        db(),
        "SELECT * FROM event_journal ORDER BY id DESC LIMIT ?",
        (limit,),
    )


@app.get("/api/mutex")
def api_mutex(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return mutex.list_state(db())


# ---------- cocoon ----------
class BatchBody(BaseModel):
    batch_code: str
    origin_hall: str
    gross_kg: float
    net_kg: float
    note: str = ""


class SortLineBody(BaseModel):
    line_no: int
    cage_count: int
    upper_grade: str
    defect_pct: float = 0
    weighed_kg: float


@app.get("/api/batches")
def api_batches(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return cocoon_flow.list_batches(db())


@app.post("/api/batches")
def api_create_batch(body: BatchBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cocoon_flow.create_batch(
            db(),
            batch_code=body.batch_code,
            origin_hall=body.origin_hall,
            gross_kg=body.gross_kg,
            net_kg=body.net_kg,
            note=body.note,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.get("/api/batches/{batch_id}")
def api_batch(batch_id: int, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    row = cocoon_flow.get_batch(db(), batch_id)
    if not row:
        raise HTTPException(status_code=404, detail="茧批不存在")
    row = dict(row)
    row["sort_lines"] = cocoon_flow.sort_lines(db(), batch_id)
    return row


@app.post("/api/batches/{batch_id}/sort-lines")
def api_add_sort_line(
    batch_id: int, body: SortLineBody, authorization: str | None = Header(default=None)
):
    user = actor_from(authorization, write=True)
    try:
        return cocoon_flow.add_sort_line(
            db(),
            batch_id,
            line_no=body.line_no,
            cage_count=body.cage_count,
            upper_grade=body.upper_grade,
            defect_pct=body.defect_pct,
            weighed_kg=body.weighed_kg,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/batches/{batch_id}/lock")
def api_lock_batch(batch_id: int, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cocoon_flow.lock_batch(db(), batch_id, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


# ---------- cook ----------
class CookSessionBody(BaseModel):
    session_code: str
    batch_id: int
    bath_lane: str
    target_cycles: int = 3
    note: str = ""


@app.get("/api/cook-sessions")
def api_cook_sessions(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return cook_flow.list_sessions(db())


@app.get("/api/cook-sessions/{session_id}")
def api_cook_session(session_id: int, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    row = cook_flow.get_session(db(), session_id)
    if not row:
        raise HTTPException(status_code=404, detail="场次不存在")
    row = dict(row)
    row["cycles"] = cook_flow.session_cycles(db(), session_id)
    return row


@app.post("/api/cook-sessions")
def api_open_cook(body: CookSessionBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cook_flow.open_session(
            db(),
            session_code=body.session_code,
            batch_id=body.batch_id,
            bath_lane=body.bath_lane,
            target_cycles=body.target_cycles,
            note=body.note,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/cook-sessions/{session_id}/close")
def api_close_cook(session_id: int, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cook_flow.close_session(db(), session_id, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


# ---------- denier ----------
class CurveBody(BaseModel):
    curve_code: str
    session_id: int
    spindle_lane: str
    as_shadow: bool = False


class PointBody(BaseModel):
    denier: float
    tension_cn: float
    use_stub: bool = False


@app.get("/api/curves")
def api_curves(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return denier_seal_flow.list_curves(db())


@app.post("/api/curves")
def api_open_curve(body: CurveBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return denier_seal_flow.open_curve(
            db(),
            curve_code=body.curve_code,
            session_id=body.session_id,
            spindle_lane=body.spindle_lane,
            as_shadow=body.as_shadow,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.get("/api/curves/{curve_id}")
def api_curve(curve_id: int, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    row = denier_seal_flow.get_curve(db(), curve_id)
    if not row:
        raise HTTPException(status_code=404, detail="曲线不存在")
    row = dict(row)
    row["points"] = denier_seal_flow.curve_points(db(), curve_id)
    return row


@app.post("/api/curves/{curve_id}/points")
def api_curve_point(
    curve_id: int, body: PointBody, authorization: str | None = Header(default=None)
):
    user = actor_from(authorization, write=True)
    try:
        return denier_seal_flow.add_point(
            db(),
            curve_id,
            denier=body.denier,
            tension_cn=body.tension_cn,
            use_stub=body.use_stub,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/curves/{curve_id}/seal")
def api_seal_curve(curve_id: int, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return denier_seal_flow.seal_curve(db(), curve_id, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


# ---------- bobbin ----------
class SpoolBody(BaseModel):
    spool_code: str
    session_id: int
    curve_id: int | None = None
    gross_g: float
    tare_g: float
    length_m: float


@app.get("/api/spools")
def api_spools(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return bobbin_flow.list_spools(db())


@app.post("/api/spools")
def api_wind_spool(body: SpoolBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return bobbin_flow.wind_spool(
            db(),
            spool_code=body.spool_code,
            session_id=body.session_id,
            curve_id=body.curve_id,
            gross_g=body.gross_g,
            tare_g=body.tare_g,
            length_m=body.length_m,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- cohesion ----------
class CohesionBody(BaseModel):
    check_code: str
    spool_id: int
    curve_id: int
    cohesion_n: float
    cut_mm: float
    as_shadow: bool = False


@app.get("/api/cohesion-checks")
def api_cohesion_checks(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return cohesion_flow.list_checks(db())


@app.post("/api/cohesion-checks")
def api_cohesion_check(body: CohesionBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cohesion_flow.record_check(
            db(),
            check_code=body.check_code,
            spool_id=body.spool_id,
            curve_id=body.curve_id,
            cohesion_n=body.cohesion_n,
            cut_mm=body.cut_mm,
            as_shadow=body.as_shadow,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- skein ----------
class SkeinBody(BaseModel):
    lot_code: str
    check_id: int
    gross_kg: float
    net_kg: float
    remaining_m: float
    warehouse_slot: str


@app.get("/api/skein-lots")
def api_skein_lots(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return skein_flow.list_lots(db())


@app.post("/api/skein-lots")
def api_store_skein(body: SkeinBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return skein_flow.store_skein(
            db(),
            lot_code=body.lot_code,
            check_id=body.check_id,
            gross_kg=body.gross_kg,
            net_kg=body.net_kg,
            remaining_m=body.remaining_m,
            warehouse_slot=body.warehouse_slot,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- ship ----------
class ShipBody(BaseModel):
    manifest_code: str
    lot_id: int
    ship_kg: float
    consignee: str


@app.get("/api/ship-manifests")
def api_ship_manifests(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return ship_flow.list_manifests(db())


@app.post("/api/ship-manifests")
def api_ship(body: ShipBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return ship_flow.create_ship(
            db(),
            manifest_code=body.manifest_code,
            lot_id=body.lot_id,
            ship_kg=body.ship_kg,
            consignee=body.consignee,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- stubs ----------
class StubPatch(BaseModel):
    linked: bool | None = None
    last_denier: float | None = None
    last_temp_c: float | None = None


@app.get("/api/stubs/denier")
def api_stub_denier(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return denier_stub.read(db())


@app.patch("/api/stubs/denier")
def api_patch_denier(body: StubPatch, authorization: str | None = Header(default=None)):
    actor_from(authorization, write=True)
    return denier_stub.patch(
        db(), linked=body.linked, last_denier=body.last_denier
    )


@app.get("/api/stubs/bath")
def api_stub_bath(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return bath_stub.read(db())


@app.patch("/api/stubs/bath")
def api_patch_bath(body: StubPatch, authorization: str | None = Header(default=None)):
    actor_from(authorization, write=True)
    return bath_stub.patch(db(), linked=body.linked, last_temp_c=body.last_temp_c)


@app.get("/api/health")
def api_health():
    return {"ok": True, "product": "silkreel"}


@app.get("/")
def index():
    return FileResponse(FRONTEND / "login.html")


@app.get("/{page_name}.html")
def html_page(page_name: str):
    path = FRONTEND / f"{page_name}.html"
    if path.is_file():
        return FileResponse(path)
    raise HTTPException(status_code=404, detail="页面不存在")


app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")