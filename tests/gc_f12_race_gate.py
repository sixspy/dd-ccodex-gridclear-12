"""gridclear-12 争用键「停用放行卡位」：双路抢卡位，禁无锁双成。

败方记争用痕（审计 + row_locks 留痕），正式放行位 gate_admissions 禁写第二行。
含服务层多连接并发与真实 uvicorn 双请求两轮压测。
"""
from __future__ import annotations

import threading

import httpx
import pytest
from fastapi import HTTPException

from app import app
from db import connect
from gates_svc import admit_bid


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr("db.DB_PATH", tmp_path / "t.db")
    from db import init_db

    init_db()
    yield


def _period_id() -> int:
    with connect() as conn:
        return conn.execute(
            "SELECT id FROM delivery_periods ORDER BY id LIMIT 1"
        ).fetchone()["id"]


def _formal_slot_rows(pid: int, unit: str, seg: int) -> int:
    with connect() as conn:
        return conn.execute(
            """SELECT COUNT(*) c FROM gate_admissions
               WHERE period_id=? AND unit_code=? AND segment_no=?""",
            (pid, unit, seg),
        ).fetchone()["c"]


def _audit_actions(action: str) -> list[dict]:
    with connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM audit_logs WHERE action=? ORDER BY id", (action,)
            ).fetchall()
        ]


def _payload(pid: int, *, unit: str = "U-TH-01", seg: int = 9) -> dict:
    return {
        "period_id": pid,
        "unit_code": unit,
        "segment_no": seg,
        "price_yuan_mwh": 330,
        "quantity_mwh": 25,
    }


def test_concurrent_admit_single_slot_only_one_winner():
    """双路同抢一个卡位：一成一败，正式放行位仅一行，败方留争用痕。"""
    pid = _period_id()
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str]] = []

    def worker(actor: str) -> None:
        barrier.wait()
        try:
            admit_bid(actor=actor, **_payload(pid))
            outcomes.append((actor, "ok"))
        except HTTPException as exc:
            outcomes.append((actor, f"http:{exc.status_code}"))

    t1 = threading.Thread(target=worker, args=("dispatcher",))
    t2 = threading.Thread(target=worker, args=("trader",))
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    assert len(outcomes) == 2
    assert sorted(status for _, status in outcomes) == ["http:409", "ok"]

    # 正式放行位禁写第二行
    assert _formal_slot_rows(pid, "U-TH-01", 9) == 1

    winner = next(actor for actor, status in outcomes if status == "ok")
    loser = next(actor for actor, status in outcomes if status == "http:409")

    # 败方争用痕：审计记录且指向同一卡位
    marks = _audit_actions("闸口争用失败")
    assert len(marks) == 1
    assert marks[0]["actor"] == loser
    assert f"U-TH-01" in marks[0]["target"]

    # row_locks 留痕：持有人只能是胜方，败方未占正式放行位
    with connect() as conn:
        lock_row = conn.execute(
            "SELECT holder FROM row_locks WHERE lock_key LIKE ?",
            (f"%period:{pid}:unit:U-TH-01:seg:9",),
        ).fetchone()
    assert lock_row is not None
    assert lock_row["holder"] == winner


def test_concurrent_admit_when_subject_disabled_both_lose():
    """停用主体双路抢闸：两路皆拒，正式放行位零行，且不占卡位锁。"""
    pid = _period_id()
    with connect() as conn:
        conn.execute(
            "UPDATE participants SET status='停用' WHERE participant_key='GEN-EAST'"
        )
        conn.commit()

    barrier = threading.Barrier(2)
    outcomes: list[int] = []

    def worker(actor: str) -> None:
        barrier.wait()
        try:
            admit_bid(actor=actor, **_payload(pid, seg=10))
            outcomes.append(200)
        except HTTPException as exc:
            outcomes.append(exc.status_code)

    t1 = threading.Thread(target=worker, args=("dispatcher",))
    t2 = threading.Thread(target=worker, args=("trader",))
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    assert sorted(outcomes) == [409, 409]
    assert _formal_slot_rows(pid, "U-TH-01", 10) == 0
    assert len(_audit_actions("申报闸拒放")) == 2
    with connect() as conn:
        locked = conn.execute(
            "SELECT COUNT(*) c FROM row_locks WHERE lock_key LIKE ?",
            (f"%period:{pid}:unit:U-TH-01:seg:10",),
        ).fetchone()["c"]
    assert locked == 0


def test_http_double_request_single_slot_no_double_success():
    """真实 uvicorn 起栈，并发双请求再压一轮：禁无锁双成。"""
    import uvicorn
    from uvicorn import Config, Server

    config = Config(app=app, host="127.0.0.1", port=0, log_level="error")
    server = Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            threading.Event().wait(0.05)
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        def token(username: str, password: str) -> str:
            r = httpx.post(
                f"{base}/api/login", json={"username": username, "password": password}
            )
            return r.json()["token"]

        tok_d = token("dispatcher", "grid123")
        tok_t = token("trader", "bid123")
        pid = _period_id()
        body = _payload(pid, seg=11)
        barrier = threading.Barrier(2)
        results: list[int] = []

        def fire(tok: str) -> None:
            barrier.wait()
            r = httpx.post(
                f"{base}/api/gates/admit",
                headers={"Authorization": "Bearer " + tok},
                json=body,
                timeout=30,
            )
            results.append(r.status_code)

        th1 = threading.Thread(target=fire, args=(tok_d,))
        th2 = threading.Thread(target=fire, args=(tok_t,))
        th1.start()
        th2.start()
        th1.join(timeout=30)
        th2.join(timeout=30)

        assert sorted(results) == [200, 409]
        assert _formal_slot_rows(pid, "U-TH-01", 11) == 1
        assert len(_audit_actions("闸口争用失败")) == 1
    finally:
        server.should_exit = True
        thread.join(timeout=10)
