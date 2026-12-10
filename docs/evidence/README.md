# 实跑证据（容器环境）

本目录是**交付前的实际运行记录**，采集环境为 Docker Compose（PostgreSQL 16 + API 容器），
采集时间 `2026-12-10T03:38:54Z`（UTC，即北京时间 2026-12-10 11:38）。
代码版本：commit `dd675ad`（受控文件 66 个，`SHA256SUMS.txt` 64 条）。

## 采集环境

```
ch2456verify-api-1  ch2456verify-api   Up
ch2456verify-db-1   postgres:16        Up (healthy)
alembic current → 0001_initial (head)
```

## 文件对应关系

| 文件 | 覆盖内容 |
|---|---|
| `01_env.log` | 代码版本（完整 commit）、受控文件数、哈希条目数、容器状态、healthz、alembic 版本、seed 输出、建表清单 |
| `02_auth.log` | 认证与租户隔离：`X-Org-Id`（含空值）→ 401、未登记 agent → 401、无身份头 → 401、不存在/跨组织 → 404、`target_length=true` → 422 |
| `03_c1_source_unchanged.log` | 标准 1：改写前后源稿 `md5(content)` 与 `updated_at` 完全一致，草稿总数 3→4，新草稿 `parent_job_id` 指向源 `job_id` |
| `04_c2_fact_mismatch.log` | 标准 2：`drop_time` 入队快照 `attempts=2 error_codes=['FACT_MISMATCH'] missing=['time']`；边界 b、shorten 丢场地、正常模式反例 |
| `05_c3_target_length.log` | 标准 3：301 超限 → 422 `TARGET_LENGTH_EXCEEDED`；等于 300 → 200；不传 → 200 |
| `06_c4_rejected.log` | 标准 4：rejected 源稿 → 409 `DRAFT_NOT_REWRITABLE`；同请求对 pending_review → 200 |
| `07_hard_requirements.log` | 11 个测试文件逐个跑：队列/零发送/金额、租户隔离、六类事实、模板校验、组织映射、落库顺序、请求体边界、事实质量、审核回归、场地定位、提示词注入 |
| `08_deliverables.log` | 全量 115 用例、junit `tests=115 failures=0 errors=0`、OpenAPI 退出码 0、受控文件数与哈希条目数 |
| `09_verify.log` | 在**全新匿名克隆**上执行 `bash scripts/verify.sh` 的完整输出，退出码 0，14 项断言全 PASS |

## 复现方式

```bash
git clone https://github.com/jiaxinchayedan/clawhunt-2456-channel-copy.git
cd clawhunt-2456-channel-copy
bash scripts/verify.sh          # 一键跑完全部检查（需 docker）
bash scripts/verify.sh --local  # 无 docker 时用 sqlite
```

日志为采集时的原始输出，未做删改。种子草稿为虚构数据。
