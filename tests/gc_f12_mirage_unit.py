"""gridclear-12 页侧：申报闸页不得把停用主体映成可报假通。

页侧假通与表侧脏行分属两端：本文件只验读模型（服务端联查口径），
不依赖 gate_admissions 是否写入；表侧由 gc_f12_unit_gate 把守。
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


def _auth(c: TestClient, user: str = "dispatcher", password: str = "grid123") -> dict:
    tok = c.post(
        "/api/login", json={"username": user, "password": password}
    ).json()["token"]
    return {"Authorization": "Bearer " + tok}


def _period_id(c: TestClient, h: dict) -> int:
    return c.get("/api/market/periods", headers=h).json()["items"][0]["id"]


def _eligibility(c: TestClient, h: dict, pid: int) -> list[dict]:
    return c.get(f"/api/gates/eligibility/{pid}", headers=h).json()["items"]


def test_gate_page_marks_disabled_subject_units_not_eligible():
    """闸页读模型：停用主体的机组 gate_eligible 必须为 false 并给出原因。"""
    c = TestClient(app)
    h = _auth(c)
    pid = _period_id(c, h)

    before = {r["unit_code"]: r for r in _eligibility(c, h, pid)}
    east_codes = {"U-TH-01", "U-TH-02", "U-GAS-04"}
    assert all(before[u]["gate_eligible"] is True for u in east_codes)
    assert all(before[u]["reason"] == "可申报" for u in east_codes)

    assert c.post("/api/market/participants/GEN-EAST/deactivate", headers=h).status_code == 200

    after = {r["unit_code"]: r for r in _eligibility(c, h, pid)}
    for u in east_codes:
        assert after[u]["gate_eligible"] is False, u
        assert "停用" in after[u]["reason"], u
        assert after[u]["owner_status"] == "停用"
    # 未停用主体的机组仍可报，防止一刀切断页
    wind = next(r for r in after.values() if r["unit_code"] == "U-WD-03")
    assert wind["gate_eligible"] is True


def test_eligibility_reflects_closed_gate_independently():
    """闸口关闭与主体停用是两个独立禁报维度，读模型须分别表达。"""
    c = TestClient(app)
    h = _auth(c)
    pid = _period_id(c, h)
    c.post(f"/api/gates/{pid}/close", headers=h)

    rows = {r["unit_code"]: r for r in _eligibility(c, h, pid)}
    live = rows["U-WD-03"]
    assert live["gate_eligible"] is False
    assert "关闸" in live["reason"]
    assert live["owner_status"] == "在册"


def test_bid_curve_read_model_carries_subject_status():
    """申报曲线页数据须带主体状态与可报标记，供页面禁用停用主体的录入。"""
    c = TestClient(app)
    h = _auth(c)
    pid = _period_id(c, h)
    c.post("/api/market/participants/GEN-EAST/deactivate", headers=h)

    items = c.get(f"/api/market/bids/{pid}", headers=h).json()["items"]
    assert items, "夹具时段应已有申报曲线"
    by_unit = {}
    for r in items:
        by_unit.setdefault(r["unit_code"], r)
    east = by_unit["U-TH-01"]
    assert east["owner_key"] == "GEN-EAST"
    assert east["owner_status"] == "停用"
    assert east["gate_eligible"] is False
    wind = by_unit["U-WD-03"]
    assert wind["owner_status"] == "在册"
    assert wind["gate_eligible"] is True


def test_viewer_can_read_gate_page_but_not_fake_eligible():
    """只读角色看闸页：停用主体同样映为不可报，读权限不受角色影响。"""
    c = TestClient(app)
    dh = _auth(c)
    vh = _auth(c, "viewer", "view123")
    pid = _period_id(c, dh)
    c.post("/api/market/participants/GEN-EAST/deactivate", headers=dh)

    rows = {
        r["unit_code"]: r
        for r in c.get(f"/api/gates/eligibility/{pid}", headers=vh).json()["items"]
    }
    assert rows["U-TH-01"]["gate_eligible"] is False
    assert rows["U-WD-03"]["gate_eligible"] is True
