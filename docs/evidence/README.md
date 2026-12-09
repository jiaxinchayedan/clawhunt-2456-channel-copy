# 实跑证据（容器环境）

本目录是**交付前的实际运行记录**，采集环境为 Docker Compose（PostgreSQL 16 + API 容器），
采集时间 `2026-12-09T16:05Z`（UTC，即北京时间 2026-12-10 00:05）。

## 采集环境

```
ch2456-api-1  ch2456-api     Up
ch2456-db-1   postgres:16    Up (healthy)
alembic current → 0001_initial (head)
```

## 文件对应关系

| 文件 | 覆盖内容 |
|---|---|
| `01_env.log` | 容器状态、healthz、alembic 版本、seed 输出、建表清单 |
| `02_c1_source_unchanged.log` | 标准 1：改写前后源稿 `md5(content)` 与 `updated_at` 完全一致，草稿总数 3→4，新草稿 `parent_job_id` 指向源 `job_id` |
| `03_c2_fact_mismatch.log` | 标准 2：`drop_time` 模式入队快照 `attempts=2 error_codes=['FACT_MISMATCH'] missing=['time']`；边界 b、shorten 丢场地、正常模式反例 |
| `04_c3_target_length.log` | 标准 3：301 超限 → 422 `TARGET_LENGTH_EXCEEDED`；等于 300 → 200；不传 → 200 |
| `05_c4_rejected.log` | 标准 4：rejected 源稿 → 409 `DRAFT_NOT_REWRITABLE`；同请求对 pending_review → 200 |
| `06_hard_requirements.log` | 只进队列/零发送/不计算金额；六类事实提取 |
| `07_deliverables.log` | 全量 41 用例、junit `tests=41 failures=0 errors=0`、OpenAPI 校验退出码 0、交付物目录 |

## 复现方式

```bash
docker compose up -d --build
until curl -sf localhost:8000/healthz; do sleep 1; done
docker compose exec api python scripts/seed.py    # drafts=3
docker compose exec api python -m pytest -q tests/
```

日志为采集时的原始输出，未做删改。种子草稿为虚构数据。
