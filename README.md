# 电力现货出清台（22-gridclear）

- **所属领域**：其它垂类行业  
- **子方向**：电力现货市场出清与结算  
- **端口**：`12540:8000`（`docker compose up -d --build`）

## 骨架一句话

交易日申报截止后须先封存边际出清快照，才能回写正式结算电量；未封存出清快照则正式结算电量零增；阻塞管理锁定后才能入账偏差考核。

## H3 备择写路径

| 链路 | 路径甲 | 路径乙 |
| --- | --- | --- |
| 出清快照→结算 | 未封存整笔拒写正式结算 | 影子结算草案待封存后原子升正 |
| 阻塞锁→偏差考核 | 缺阻塞锁整笔拒写考核 | 影子考核草案 |
| 闸门→出清演算 | 未关闸禁跑正式出清 | 试算出清不落正式封存链 |
| 停用主体→申报闸（gridclear-12） | 停用核验与放行记录同事务，停用则整笔失败、正式放行表 gate_admissions 零增 | （未采用）停用意图进影子拒放清单，升正前不增行 |

## 账号

| 用户名 | 密码 | 角色 |
| --- | --- | --- |
| dispatcher | grid123 | 出清调度 |
| trader | bid123 | 申报员 |
| viewer | view123 | 只读 |

## 一键起栈

```bash
cd projects/22-gridclear
docker compose up -d --build
# 浏览器 http://127.0.0.1:12522
```

## 本地开发

```bash
cd projects/22-gridclear
pip install -r requirements.txt
python -m uvicorn app:app --app-dir backend --reload --port 8000
pytest
python scripts/count_loc.py
```

## 业务模块（后端）

`clearing_engine` · `gates_svc` · `clearing_svc` · `snapshots_svc` · `settlements_svc` · `congestion_svc` · `imbalance_svc` · `market_svc` · `audit_svc` · `locks_svc` · `stubs_scada` · `stubs_cim`

## 前端视图

出清看板 · 申报曲线 · 结算流水 · 阻塞锁 · 偏差考核 · 交易日历 · 机组 · 主体 · 空桩桥 · 操作审计 · 申报闸

## gridclear-12 停用主体禁再过申报闸（路径甲）

- 正式放行表 `gate_admissions`：`/api/gates/admit` 在单一 IMMEDIATE 事务内联查机组属主状态（participants.status）与闸口态，停用/关闸/卡位占用即整笔回滚，正式放行表不增行。
- 拒放（`申报闸拒放`）与争用（`闸口争用失败`）审计由回滚后的独立短事务原子写入；争用键 `gate-admit:period:{p}:unit:{u}:seg:{s}` 借 `row_locks` 原子占卡位，双路并发仅一成一败。
- 主体停用口 `/api/market/participants/{key}/deactivate` 为调度专属，留变更痕与审计；遗留 `/api/market/bids` 同步封堵停用主体。
- 闸页读模型 `/api/gates/eligibility/{period_id}` 服务端联查可报标记，页面不假通；页侧假通与表侧脏行分两端治理。