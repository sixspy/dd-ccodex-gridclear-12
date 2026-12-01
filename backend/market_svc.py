"""交易日历、主体、机组与申报曲线查询。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher, require_trader_or_dispatcher, require_user
from db import connect, gate_is_closed, now_iso, write_audit, write_history

router = APIRouter(tags=["market"])


class BidSegmentIn(BaseModel):
    period_id: int
    unit_code: str
    segment_no: int
    price_yuan_mwh: float
    quantity_mwh: float


@router.get("/api/market/days")
def market_days(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM market_days ORDER BY trade_date DESC"
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/market/periods")
def delivery_periods(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT dp.*, md.trade_date
               FROM delivery_periods dp
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY md.trade_date, dp.hour_start"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/market/participants")
def participants(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM participants ORDER BY participant_key"
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/market/units")
def generating_units(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT gu.*, p.participant_name AS owner_name
               FROM generating_units gu
               LEFT JOIN participants p ON p.participant_key=gu.owner_key
               ORDER BY gu.unit_code"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/market/bids/{period_id}")
def bids_for_period(period_id: int, authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT bs.*, gu.unit_name, gu.fuel_type, gu.owner_key,
                      p.status AS owner_status
               FROM bid_segments bs
               JOIN generating_units gu ON gu.unit_code=bs.unit_code
               JOIN participants p ON p.participant_key=gu.owner_key
               WHERE bs.period_id=?
               ORDER BY bs.unit_code, bs.segment_no""",
            (period_id,),
        ).fetchall()
        closed = gate_is_closed(conn, period_id)
    items = []
    for r in rows:
        d = dict(r)
        d["gate_eligible"] = (d["owner_status"] != "停用") and not closed
        items.append(d)
    return {"period_id": period_id, "items": items}


@router.post("/api/market/participants/{participant_key}/deactivate")
def deactivate_participant(participant_key: str, authorization: AuthHeader):
    """机组主体停用：调度专属，留变更痕与审计；闸口据此联查禁报。"""
    user = require_dispatcher(authorization)
    with connect() as conn:
        row = conn.execute(
            "SELECT participant_key, status FROM participants WHERE participant_key=?",
            (participant_key,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "市场主体不存在")
        old_status = row["status"]
        if old_status == "停用":
            raise HTTPException(409, "主体已停用")
        conn.execute(
            "UPDATE participants SET status='停用' WHERE participant_key=?",
            (participant_key,),
        )
        row_id = conn.execute(
            "SELECT id FROM participants WHERE participant_key=?", (participant_key,)
        ).fetchone()["id"]
        write_history(
            conn, "participants", row_id, "status", old_status, "停用", user
        )
        write_audit(
            conn,
            user,
            "停用市场主体",
            participant_key,
            {"old_status": old_status, "new_status": "停用"},
        )
        conn.commit()
    return {"participant_key": participant_key, "status": "停用"}


@router.post("/api/market/bids")
def submit_bid(body: BidSegmentIn, authorization: AuthHeader):
    user = require_trader_or_dispatcher(authorization)
    with connect() as conn:
        if not conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (body.period_id,)
        ).fetchone():
            raise HTTPException(404, "交割时段不存在")
        gate = conn.execute(
            "SELECT state FROM gate_states WHERE period_id=?", (body.period_id,)
        ).fetchone()
        if gate and gate["state"] == "closed":
            raise HTTPException(409, "申报闸已关，不可再报")
        # 与闸班单写口同一套路径甲规则：停用主体禁再改申报曲线
        owner = conn.execute(
            """SELECT p.status
               FROM generating_units gu
               JOIN participants p ON p.participant_key = gu.owner_key
               WHERE gu.unit_code=?""",
            (body.unit_code,),
        ).fetchone()
        if not owner:
            raise HTTPException(404, "机组不存在")
        if owner["status"] == "停用":
            write_audit(
                conn,
                user,
                "申报闸拒放",
                body.unit_code,
                {"period_id": body.period_id, "segment_no": body.segment_no,
                 "reason": "主体已停用，禁再改申报曲线"},
            )
            conn.commit()
            raise HTTPException(409, "主体已停用，禁再改申报曲线")
        conn.execute(
            """INSERT INTO bid_segments(period_id,unit_code,segment_no,price_yuan_mwh,
               quantity_mwh,bid_status,submitted_by,submitted_at)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(period_id,unit_code,segment_no) DO UPDATE SET
                 price_yuan_mwh=excluded.price_yuan_mwh,
                 quantity_mwh=excluded.quantity_mwh,
                 submitted_by=excluded.submitted_by,
                 submitted_at=excluded.submitted_at""",
            (
                body.period_id,
                body.unit_code,
                body.segment_no,
                body.price_yuan_mwh,
                body.quantity_mwh,
                "submitted",
                user,
                now_iso(),
            ),
        )
        write_audit(conn, user, "提交报价段", body.unit_code, body.model_dump())
        conn.commit()
    return {"saved": True}


@router.get("/api/market/dashboard/{period_id}")
def period_dashboard(period_id: int, authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        per = conn.execute(
            """SELECT dp.*, md.trade_date
               FROM delivery_periods dp
               JOIN market_days md ON md.id=dp.market_day_id
               WHERE dp.id=?""",
            (period_id,),
        ).fetchone()
        if not per:
            raise HTTPException(404, "交割时段不存在")
        snap = conn.execute(
            """SELECT * FROM clearing_snapshots WHERE period_id=?
               ORDER BY id DESC LIMIT 1""",
            (period_id,),
        ).fetchone()
        gate = conn.execute(
            "SELECT state FROM gate_states WHERE period_id=?", (period_id,)
        ).fetchone()
        lock = conn.execute(
            "SELECT locked FROM congestion_locks WHERE period_id=?", (period_id,)
        ).fetchone()
        formal_sum = conn.execute(
            """SELECT COALESCE(SUM(energy_mwh),0) s FROM settlement_entries
               WHERE period_id=? AND entry_kind='formal'""",
            (period_id,),
        ).fetchone()["s"]
    return {
        "period": dict(per),
        "gate_state": gate["state"] if gate else "open",
        "congestion_locked": bool(lock and lock["locked"]),
        "latest_snapshot": dict(snap) if snap else None,
        "formal_settlement_mwh": formal_sum,
    }