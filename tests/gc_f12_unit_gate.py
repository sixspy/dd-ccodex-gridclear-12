"""gridclear-12 路径甲（表侧）：停用主体禁再过申报闸。

盯正式放行表 gate_admissions：主体停用核验与闸口放行记录必须同事务，
停用则整笔事务失败、正式放行表无新行；并验证多角色鉴权与联查口径。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import app


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    from db import init_db

    init_db()
    yield


def _auth(c: TestClient, user: str, password: str) -> dict:
    tok = c.post(
        "/api/login", json={"username": user, "password": password}
    ).json()["token"]
    return {"Authorization": "Bearer " + tok}


def _period_id(c: TestClient, h: dict) -> int:
    return c.get("/api/market/periods", headers=h).json()["items"][0]["id"]


def _admission_rows(c: TestClient, h: dict, period_id: int) -> list[dict]:
    return c.get("/api/gates/admissions", headers=h).json()["items"]


def _deactivate(c: TestClient, h: dict, key: str) -> None:
    assert c.post(f"/api/market/participants/{key}/deactivate", headers=h).status_code == 200


def test_disabled_subject_cannot_pass_gate_no_formal_row():
    """夹具：停用主体仍过申报闸。停用后过闸必须 409 且正式放行表零增。"""
    c = TestClient(app)
    h = _auth(c, "dispatcher", "grid123")
    pid = _period_id(c, h)
    before = len(_admission_rows(c, h, pid))

    # 停用前，在册主体的机组可正常过闸，正式放行表增行
    ok = c.post(
        "/api/gates/admit",
        headers=h,
        json={"period_id": pid, "unit_code": "U-TH-01", "segment_no": 3,
              "price_yuan_mwh": 330, "quantity_mwh": 25},
    )
    assert ok.status_code == 200
    assert len(_admission_rows(c, h, pid)) == before + 1

    # 停用东部发电集团（U-TH-01 属主）
    _deactivate(c, h, "GEN-EAST")

    blocked = c.post(
        "/api/gates/admit",
        headers=h,
        json={"period_id": pid, "unit_code": "U-TH-01", "segment_no": 4,
              "price_yuan_mwh": 340, "quantity_mwh": 20},
    )
    assert blocked.status_code == 409
    assert "停用" in blocked.json()["detail"]
    # 关键红断言：正式放行表无新行
    assert len(_admission_rows(c, h, pid)) == before + 1


def test_disabled_subject_admit_and_audit_are_one_transaction():
    """停用核验与放行记录同事务：拒放不留半截放行行，但须留拒放审计。"""
    c = TestClient(app)
    h = _auth(c, "dispatcher", "grid123")
    pid = _period_id(c, h)
    _deactivate(c, h, "GEN-EAST")

    resp = c.post(
        "/api/gates/admit",
        headers=h,
        json={"period_id": pid, "unit_code": "U-GAS-04", "segment_no": 2,
              "price_yuan_mwh": 350, "quantity_mwh": 15},
    )
    assert resp.status_code == 409

    rows = _admission_rows(c, h, pid)
    assert all(r["unit_code"] != "U-GAS-04" or r["segment_no"] != 2 for r in rows)

    logs = c.get("/api/audit/logs", headers=h, params={"action": "申报闸拒放"}).json()["items"]
    assert any("U-GAS-04" in (r["target"] or "") for r in logs)
    rej = next(r for r in logs if "U-GAS-04" in (r["target"] or ""))
    assert rej["actor"] == "dispatcher"


def test_gate_closed_subject_admission_rejected():
    """关闸后过闸亦须整笔拒写，正式放行表不增行。"""
    c = TestClient(app)
    h = _auth(c, "dispatcher", "grid123")
    pid = _period_id(c, h)
    assert c.post(f"/api/gates/{pid}/close", headers=h).status_code == 200
    before = len(_admission_rows(c, h, pid))

    resp = c.post(
        "/api/gates/admit",
        headers=h,
        json={"period_id": pid, "unit_code": "U-WD-03", "segment_no": 2,
              "price_yuan_mwh": 260, "quantity_mwh": 30},
    )
    assert resp.status_code == 409
    assert len(_admission_rows(c, h, pid)) == before


def test_unknown_unit_rejected_without_formal_row():
    """不存在的机组不得写入正式放行表。"""
    c = TestClient(app)
    h = _auth(c, "dispatcher", "grid123")
    pid = _period_id(c, h)
    before = len(_admission_rows(c, h, pid))
    resp = c.post(
        "/api/gates/admit",
        headers=h,
        json={"period_id": pid, "unit_code": "U-NOPE-99", "segment_no": 1,
              "price_yuan_mwh": 300, "quantity_mwh": 10},
    )
    assert resp.status_code == 404
    assert len(_admission_rows(c, h, pid)) == before


def test_viewer_cannot_admit_and_trader_can():
    """多角色登录：只读禁写；申报员可过闸，停用后同样被拒。"""
    c = TestClient(app)
    dh = _auth(c, "dispatcher", "grid123")
    vh = _auth(c, "viewer", "view123")
    th = _auth(c, "trader", "bid123")
    pid = _period_id(c, dh)

    denied = c.post(
        "/api/gates/admit",
        headers=vh,
        json={"period_id": pid, "unit_code": "U-TH-02", "segment_no": 2,
              "price_yuan_mwh": 305, "quantity_mwh": 20},
    )
    assert denied.status_code == 403

    trader_ok = c.post(
        "/api/gates/admit",
        headers=th,
        json={"period_id": pid, "unit_code": "U-TH-02", "segment_no": 2,
              "price_yuan_mwh": 305, "quantity_mwh": 20},
    )
    assert trader_ok.status_code == 200

    _deactivate(c, dh, "GEN-EAST")
    blocked = c.post(
        "/api/gates/admit",
        headers=th,
        json={"period_id": pid, "unit_code": "U-TH-02", "segment_no": 3,
              "price_yuan_mwh": 315, "quantity_mwh": 20},
    )
    assert blocked.status_code == 409


def test_only_dispatcher_can_deactivate_subject():
    """停用主体是调度动作：申报员、只读均无权。"""
    c = TestClient(app)
    dh = _auth(c, "dispatcher", "grid123")
    th = _auth(c, "trader", "bid123")
    vh = _auth(c, "viewer", "view123")
    assert c.post("/api/market/participants/GEN-WIND/deactivate", headers=th).status_code == 403
    assert c.post("/api/market/participants/GEN-WIND/deactivate", headers=vh).status_code == 403
    assert c.post("/api/market/participants/GEN-WIND/deactivate", headers=dh).status_code == 200

    rows = c.get("/api/market/participants", headers=dh).json()["items"]
    wind = next(r for r in rows if r["participant_key"] == "GEN-WIND")
    assert wind["status"] == "停用"


def test_legacy_bid_endpoint_also_blocks_disabled_subject():
    """旁路封堵：遗留申报口 /api/market/bids 同样不得放过停用主体。"""
    c = TestClient(app)
    h = _auth(c, "dispatcher", "grid123")
    pid = _period_id(c, h)
    _deactivate(c, h, "GEN-EAST")
    resp = c.post(
        "/api/market/bids",
        headers=h,
        json={"period_id": pid, "unit_code": "U-TH-01", "segment_no": 5,
              "price_yuan_mwh": 330, "quantity_mwh": 25},
    )
    assert resp.status_code == 409
    # 原报价段未被改写
    items = c.get(f"/api/market/bids/{pid}", headers=h).json()["items"]
    seg5 = [r for r in items if r["unit_code"] == "U-TH-01" and r["segment_no"] == 5]
    assert seg5 == []


def test_admission_row_carries_live_subject_status():
    """放行记录须留存过闸当刻的主体状态联查结果，供审计回放。"""
    c = TestClient(app)
    h = _auth(c, "dispatcher", "grid123")
    pid = _period_id(c, h)
    c.post(
        "/api/gates/admit",
        headers=h,
        json={"period_id": pid, "unit_code": "U-WD-03", "segment_no": 2,
              "price_yuan_mwh": 260, "quantity_mwh": 30},
    )
    rows = _admission_rows(c, h, pid)
    row = next(r for r in rows if r["unit_code"] == "U-WD-03" and r["segment_no"] == 2)
    assert row["owner_key"] == "GEN-WIND"
    assert row["owner_status_at_admit"] == "在册"
    assert row["gate_state_at_admit"] == "open"
    assert row["admitted_by"] == "dispatcher"
