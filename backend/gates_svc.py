"""申报闸关闸与闸班单写口（gridclear-12 路径甲）。

写路径甲（唯一落库写法，禁止与影子拒放清单混修）：
主体停用核验与闸口放行记录在同一 IMMEDIATE 事务内联查同写；
主体停用 / 已关闸 / 卡位被占则整笔事务失败，正式放行表 gate_admissions
不增任何新行；拒放与争用审计在回滚后由独立短事务原子写入。
"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from auth import AuthHeader, require_dispatcher, require_trader_or_dispatcher, require_user
from db import connect, gate_is_closed, now_iso, write_audit, write_history

router = APIRouter(tags=["gates"])


class GateAdmissionIn(BaseModel):
    period_id: int
    unit_code: str
    segment_no: int
    price_yuan_mwh: float
    quantity_mwh: float


def _slot_lock_key(period_id: int, unit_code: str, segment_no: int) -> str:
    return f"gate-admit:period:{period_id}:unit:{unit_code}:seg:{segment_no}"


def _record_audit(actor: str, action: str, target: str, payload: dict) -> None:
    """回滚后的独立审计短事务：拒放/争用痕不随主事务一起回滚。"""
    with connect() as audit_conn:
        write_audit(audit_conn, actor, action, target, payload)
        audit_conn.commit()


def admit_bid(
    *,
    actor: str,
    period_id: int,
    unit_code: str,
    segment_no: int,
    price_yuan_mwh: float,
    quantity_mwh: float,
) -> dict:
    """闸班单写口：主体状态联查与正式放行记录同事务（路径甲）。"""
    lock_key = _slot_lock_key(period_id, unit_code, segment_no)
    contention_holder: str | None = None
    with connect() as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            per = conn.execute(
                "SELECT id FROM delivery_periods WHERE id=?", (period_id,)
            ).fetchone()
            if not per:
                raise HTTPException(404, "交割时段不存在")

            # 主体状态与闸口状态在同一事务内联查
            unit = conn.execute(
                """SELECT gu.unit_code, gu.owner_key, p.status AS owner_status
                   FROM generating_units gu
                   JOIN participants p ON p.participant_key = gu.owner_key
                   WHERE gu.unit_code=?""",
                (unit_code,),
            ).fetchone()
            if not unit:
                raise HTTPException(404, "机组不存在")

            gate_state = "closed" if gate_is_closed(conn, period_id) else "open"

            if unit["owner_status"] == "停用":
                raise HTTPException(409, f"主体已停用，机组 {unit_code} 禁再过申报闸")
            if gate_state == "closed":
                raise HTTPException(409, "申报闸已关，不可再报")

            # 争用键「停用放行卡位」：INSERT 原子占卡位，败方拿不到正式放行位
            try:
                conn.execute(
                    """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                       VALUES (?,?,?,?)""",
                    (lock_key, actor, now_iso(), 300),
                )
            except sqlite3.IntegrityError:
                contention_holder = conn.execute(
                    "SELECT holder FROM row_locks WHERE lock_key=?", (lock_key,)
                ).fetchone()["holder"]
                raise HTTPException(409, "卡位已被占用，争用失败") from None

            cur = conn.execute(
                """INSERT INTO gate_admissions(period_id,unit_code,segment_no,price_yuan_mwh,
                   quantity_mwh,owner_key,owner_status_at_admit,gate_state_at_admit,
                   admitted_by,admitted_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    period_id,
                    unit_code,
                    segment_no,
                    price_yuan_mwh,
                    quantity_mwh,
                    unit["owner_key"],
                    unit["owner_status"],
                    gate_state,
                    actor,
                    now_iso(),
                ),
            )
            admission_id = cur.lastrowid
            write_audit(
                conn,
                actor,
                "申报闸放行",
                unit_code,
                {"period_id": period_id, "segment_no": segment_no, "lock_key": lock_key},
            )
            conn.commit()
        except HTTPException as exc:
            conn.rollback()
            if exc.status_code == 409 and exc.detail == "卡位已被占用，争用失败":
                _record_audit(
                    actor,
                    "闸口争用失败",
                    unit_code,
                    {"period_id": period_id, "segment_no": segment_no,
                     "lock_key": lock_key, "holder": contention_holder},
                )
            elif exc.status_code == 409:
                _record_audit(
                    actor,
                    "申报闸拒放",
                    unit_code,
                    {"period_id": period_id, "segment_no": segment_no,
                     "reason": exc.detail},
                )
            raise
        except sqlite3.IntegrityError:
            conn.rollback()
            _record_audit(
                actor,
                "闸口争用失败",
                unit_code,
                {"period_id": period_id, "segment_no": segment_no,
                 "lock_key": lock_key, "reason": "放行位唯一约束冲突"},
            )
            raise HTTPException(409, "卡位已被占用，争用失败") from None

    return {
        "admission_id": admission_id,
        "period_id": period_id,
        "unit_code": unit_code,
        "segment_no": segment_no,
        "owner_key": unit["owner_key"],
        "owner_status_at_admit": unit["owner_status"],
        "gate_state_at_admit": gate_state,
        "admitted_by": actor,
    }


@router.get("/api/gates")
def list_gates(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT gs.period_id, dp.period_code, md.trade_date, gs.state, gs.closed_by, gs.closed_at,
                      dp.demand_mwh, dp.hour_start, dp.hour_end
               FROM gate_states gs
               JOIN delivery_periods dp ON dp.id=gs.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY md.trade_date, dp.hour_start"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/gates/admit")
def gate_admit(body: GateAdmissionIn, authorization: AuthHeader):
    user = require_trader_or_dispatcher(authorization)
    return admit_bid(actor=user, **body.model_dump())


@router.get("/api/gates/admissions")
def list_admissions(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT ga.*, dp.period_code, md.trade_date
               FROM gate_admissions ga
               JOIN delivery_periods dp ON dp.id=ga.period_id
               JOIN market_days md ON md.id=dp.market_day_id
               ORDER BY ga.id DESC LIMIT 200"""
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/gates/eligibility/{period_id}")
def gate_eligibility(period_id: int, authorization: AuthHeader):
    """闸页读模型：服务端联查机组属主状态与闸口态，杜绝页面假通。"""
    require_user(authorization)
    with connect() as conn:
        per = conn.execute(
            "SELECT id FROM delivery_periods WHERE id=?", (period_id,)
        ).fetchone()
        if not per:
            raise HTTPException(404, "交割时段不存在")
        closed = gate_is_closed(conn, period_id)
        rows = conn.execute(
            """SELECT gu.unit_code, gu.unit_name, gu.owner_key,
                      p.participant_name AS owner_name, p.status AS owner_status
               FROM generating_units gu
               JOIN participants p ON p.participant_key = gu.owner_key
               ORDER BY gu.unit_code"""
        ).fetchall()
    items = []
    for r in rows:
        eligible = True
        if r["owner_status"] == "停用":
            eligible = False
            reason = "主体停用，禁报"
        elif closed:
            eligible = False
            reason = "申报闸已关闸"
        else:
            reason = "可申报"
        items.append({**dict(r), "gate_eligible": eligible, "reason": reason})
    return {"period_id": period_id, "gate_closed": closed, "items": items}


@router.post("/api/gates/{period_id}/close")
def close_gate(period_id: int, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        per = conn.execute(
            "SELECT id, gate_state FROM delivery_periods WHERE id=?", (period_id,)
        ).fetchone()
        if not per:
            raise HTTPException(404, "交割时段不存在")
        if gate_is_closed(conn, period_id):
            raise HTTPException(409, "申报闸已关闭")
        conn.execute(
            "UPDATE delivery_periods SET gate_state='closed' WHERE id=?",
            (period_id,),
        )
        conn.execute(
            """INSERT INTO gate_states(period_id,state,closed_by,closed_at)
               VALUES (?,?,?,?)
               ON CONFLICT(period_id) DO UPDATE SET state='closed', closed_by=excluded.closed_by,
                 closed_at=excluded.closed_at""",
            (period_id, "closed", user, now_iso()),
        )
        write_history(conn, "gate_states", period_id, "state", "open", "closed", user)
        write_audit(conn, user, "关申报闸", f"period:{period_id}", {})
        conn.commit()
    return {"period_id": period_id, "state": "closed"}
