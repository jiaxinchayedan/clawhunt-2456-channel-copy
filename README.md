# 渠道文案改写接口（channel-copy rewrite）

`POST /api/ops/channel-copy/{draft_id}/rewrite` —— 对 L2 渠道文案草稿做**语气切换**与**长度伸缩**，
并对改写结果做**事实保持校验**。结果总是另起一份 L2 草稿进入复核队列，不覆盖源稿、不对外发送。

- 后端：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16
- 提示词：`prompts/ops/copy_rewrite/v1.md`（`feature_code=ops.copy.rewrite`）
- 依赖桩：模型网关与 AI 复核队列均为桩实现，替换契约见[「对接点」](#对接点)

---

## 1. 快速开始

### 1.1 Docker Compose（PostgreSQL 16 + API）

```bash
docker compose up -d --build
until curl -sf localhost:8000/healthz; do sleep 1; done   # 等到 {"status":"ok"}
docker compose exec api python scripts/seed.py            # 期望第一行 drafts=3
```

`docker compose` 里 `api` 的启动命令是 `alembic upgrade head && uvicorn ...`，
迁移成功后才拉起服务。

`seed.py` 幂等：已存在的种子草稿会跳过。输出第一行固定是 `drafts=3`（种子数），
第二行 `total=... (seeded=3, rewritten=..., created_now=...)` 区分种子稿与改写产生的子稿 ——
跑过改写后总数会变大，这是预期行为，不是种子数据被改坏。

### 1.2 本地直跑（sqlite，无需数据库）

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
mkdir -p data
python scripts/seed.py                            # 期望 drafts=3
uvicorn app.main:app --port 8000
```

sqlite 模式下应用启动会自动建表（`AUTO_CREATE_TABLES` 默认对 sqlite 为真）；
PostgreSQL 模式必须显式 `alembic upgrade head`，避免与迁移撞表。

### 1.3 测试

```bash
pytest -q                                              # 全部用例（115 个）
pytest --junitxml=out/junit.xml -q tests/              # 带 junit 报告
python -m openapi_spec_validator openapi.yaml          # OpenAPI 结构校验
```

**关于 `MOCK_MODEL_MODE`**：这是模型桩的行为开关，只在**单元测试内部**使用，不影响默认运行。

- 默认值 `ok`：正常改写、保留全部事实。全部 115 个用例在默认值下即可通过，无需设置任何环境变量。
- `tests/conftest.py` 的 `make_client(gateway_mode)` 夹具会**在用例内显式传入**模式，
  所以 `pytest -q tests/` 一条命令就能跑全绿，不依赖 shell 环境变量。
- 若想在 shell 里手动复现某一种桩行为（例如验证「丢失时间 → 重试 → FACT_MISMATCH」），
  可以设环境变量，再跑对应用例：

```bash
MOCK_MODEL_MODE=drop_time pytest -q -s tests/test_fact_mismatch.py::test_retry_then_enqueue
```

Windows PowerShell 写法：`$env:MOCK_MODEL_MODE="drop_time"; pytest -q -s tests/test_fact_mismatch.py::test_retry_then_enqueue`
（等价用例 `tests/test_fact_mismatch.py::test_env_mode_drop_time` 已覆盖「环境变量驱动」这条路径，
不设变量也能验证该机制。）

### 1.4 已采集的实跑证据

`docs/evidence/` 保留了在 Docker Compose（PostgreSQL 16）环境下的实际运行日志，
含四条验收标准逐条的请求/响应与数据库前后对比。对应关系见 `docs/evidence/README.md`。

---

## 2. 接口契约

### 2.1 请求

```
POST /api/ops/channel-copy/{draft_id}/rewrite
X-Agent-Id: 1001
Content-Type: application/json
```

```json
{
  "operation": "shorten",
  "target_path": "/variants/medium",
  "target_length": 300
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `operation` | 是 | `formalize` 更正式 / `casualize` 更轻松 / `shorten` 缩短 / `expand` 扩写 |
| `target_path` | 否 | JSON Pointer（RFC 6901），指向 `content_json` 内的文本节点；缺省改写全文 |
| `target_length` | 否 | 改写后字符上限，**必须 ≤ 该渠道上限**，否则 422 |

### 2.2 身份与租户隔离（重要）

组织（org）**只能由服务端映射得出**，接口不接受客户端指定：

| 部署形态 | 认证方式 | 说明 |
|---|---|---|
| 生产（推荐） | `X-Gateway-Auth: <agent_id>:<ts>:<hmac_sha256>` | 网关与接口共享 `GATEWAY_SHARED_SECRET`；接口校验签名与 ±300 秒时间窗。客户端伪造 `X-Agent-Id` 无效 |
| 本地开发 / 演示 | `X-Agent-Id: 1001` | 仅在 `APP_ENV` 为 `local`/`dev`/`test`/`docker`/`demo` **且**未配置密钥时生效 |

> **fail-closed**：`APP_ENV` 为 `production`/`prod`/`staging` 等非开发值时，未配 `GATEWAY_SHARED_SECRET` 会直接返回 500 `AUTH_MISCONFIGURED`，不会静默降级为明文信任。
> 仓库自带的 `docker-compose.yml` 设 `APP_ENV=docker`，属于演示栈，默认可直接跑通。

- `AGENT_ORG_MAP` 决定 `agent_id → org_id`。未登记的 agent 一律 401。
- **生产必须显式配置 `AGENT_ORG_MAP`**：未配置时映射为空，所有 agent 一律 401（安全默认，不内置任何真实映射）。
  仅 `APP_ENV=local/dev/test` 且未配置时才退回开发兜底映射，便于本地跑通。
- 携带 `X-Org-Id` 的请求一律 401（`CLIENT_ORG_FORBIDDEN`），杜绝「传什么就信什么」。
- 跨 org 访问草稿按 404 处理，不暴露其他组织的草稿是否存在。**租户隔离在数据层实现**：
  `RewriteService._load_source` 的查询同时限定 `id == draft_id` 与 `org_id == org_id`，
  取不到即 404；跨租户尝试不会新增草稿、不会调用模型、不会入队，也不改动源稿
  （`test_cross_org_attempt_has_no_side_effects` 断言四者皆为零变化）。
- 签名比较使用 `hmac.compare_digest`（常量时间），不通过响应耗时泄露签名信息。
- **提示词注入防护**：源稿里若出现 `<<<SOURCE_END>>>` 这类围栏标记，渲染时会被中和成
  `《SOURCE_END》`，防止提前闭合围栏、让「围栏外」文本变成指令（`tests/test_prompt_injection.py`）。

签名计算（网关侧与 `app/auth.py::sign` 完全一致）：

```python
hmac.new(secret.encode(), f"{agent_id}:{timestamp}".encode(), hashlib.sha256).hexdigest()
```

### 2.3 网络暴露面

| 组件 | 绑定 | 说明 |
|---|---|---|
| `api` | `127.0.0.1:8000` | 只绑宿主机回环，容器不对外暴露；跨主机访问须经前置网关终止 TLS 并做认证 |
| `db` | 不映射端口 | 仅与 `api` 在同一 compose 网络内互连；调试用 `docker compose exec db psql` |

容器内 uvicorn 监听 `0.0.0.0` 是必要的（否则宿主机端口映射不可达），
实际对外边界由 `ports` 绑定到 `127.0.0.1` 决定。

### 2.3 响应（200）

```json
{
  "draft_id": "e5b296a9-6395-4cf3-bcba-725e6d97767c",
  "parent_job_id": "job-0000-0000-0000-0000000007",
  "status": "pending_review",
  "channel": "wechat_article",
  "attempts": 1,
  "error_codes": [],
  "missing_facts": {},
  "enqueued": true
}
```

- `attempts`：模型调用次数，1 表示一次通过，2 表示触发了一次重试
- `error_codes`：含 `FACT_MISMATCH` 表示事实校验两次都没过，草稿已带 error 级问题入队
- 响应**不含任何金额字段**：AI 不计算金额，`fee_text` 只原样引用

### 2.4 错误码

| HTTP | code | 触发条件 |
|---|---|---|
| 401 | `UNAUTHORIZED_AGENT` | 缺少 `X-Agent-Id`，或该 agent 未在 `AGENT_ORG_MAP` 登记 |
| 401 | `CLIENT_ORG_FORBIDDEN` | 请求带了 `X-Org-Id`（组织只能服务端映射） |
| 401 | `MISSING_GATEWAY_AUTH` | 已启用签名模式但缺 `X-Gateway-Auth` |
| 401 | `INVALID_GATEWAY_AUTH` | 签名格式错或签名不匹配 |
| 401 | `STALE_GATEWAY_AUTH` | 签名时间戳超出 ±300 秒窗口（重放） |
| 401 | `AGENT_ID_MISMATCH` | `X-Agent-Id` 与网关签名中的身份不一致 |
| 500 | `AUTH_MISCONFIGURED` | 非开发环境未配置 `GATEWAY_SHARED_SECRET`（fail-closed，不带病上线） |
| 404 | `DRAFT_NOT_FOUND` | 草稿不存在，或不属于当前组织 |
| 409 | `DRAFT_NOT_REWRITABLE` | 源草稿状态不是 `pending_review` / `effective` |
| 422 | `INVALID_OPERATION` | `operation` 不在四个取值内 |
| 422 | `INVALID_TARGET_PATH` | 指针语法错、路径不存在、指向非文本节点、指向数组元素（不可写）、源稿无 `content_json` |
| 422 | `INVALID_TARGET_LENGTH` | `target_length` 非正整数 |
| 422 | `TARGET_LENGTH_EXCEEDED` | `target_length` 超过渠道上限 |
| 422 | `CHANNEL_NOT_CONFIGURED` | 渠道未在 `config/channels.yaml` 配置上限 |
| 502 | `MODEL_GATEWAY_ERROR` | 模型网关调用失败（桩模式不产生） |

> `CHANNEL_NOT_CONFIGURED`、`MODEL_GATEWAY_ERROR` 标「待 S5-GW 确认」，联调时以网关侧枚举为准。

**校验顺序固定**：认证（401）→ 404 → 409 → 422 → 调模型。参数错误不会产生新草稿、不会调用模型、不会入队。

---

## 3. 事实保持校验

### 3.1 六类事实

| 类别 | 提取方式 | 归一化 |
|---|---|---|
| 日期 | `content_json.date` / 正文正则 | `2026年3月18日` → `2026-03-18`；无年份 → `--03-18` |
| 时间 | `content_json.time` / 正文正则 | 区间保留 `14:30-17:00`；`下午两点` → `14:00` |
| 场地 | `content_json.venue` / `场地:` 标签 / `在…举办` | 去掉楼层与厅室后缀，只留场地主体 |
| 费用原文 | `content_json.fee_text` / `费用:` 标签 | 原样保留，不换算 |
| 报名占位符 | 正文出现 `{{signup_link}}` | 字面量 |
| 嘉宾 | `content_json.guests` / `嘉宾:` 标签 / `X老师` | 按顿号逗号切分 |

提取顺序：**优先 `content_json` 结构化字段，缺失才回退正则**。日期与时间两类的结构化值会与正文值合并，避免正文里的额外日期被漏掉。

### 3.2 判定规则

- `formalize` / `casualize` / `expand`：六类事实**全部**保留
- `shorten`：只强制**日期、时间、报名占位符**（场地、费用、嘉宾允许丢）
- 判定为「命中」需同时满足：① 不在否定语境中；② 结果提取集合里有该值，或结果全文包含源值原文
  —— 换措辞不算丢事实，真正删掉才会暴露
- **否定语境检测**：事实值若只出现在「已取消 / 已作废 / 已改期 / 不再使用 / 旧信息」等标记的
  前后 20 字符窗口内，视为该事实已被推翻，判为丢失。否则把源值抄进作废句就能骗过校验
- **日期等价规则**：只允许「无年份 → 补全年份」这一个方向（`3月18日` 与 `2026年3月18日` 等价）；
  反过来丢年份、或年份被改，仍判丢失
- **场地定位单独校验**：楼层/厅室（`3 层 A 厅`、`2 号馆`）单独成项比对，不并入场馆主体名。
  只比主体名会漏掉「同一场馆换厅」——`厦门国际会展中心 3 层 A 厅` 改成 `5 层 B 厅` 必须判丢失；
  `3 层` 与 `三楼` 归一后视为等价
- 不通过 → 自动重试 **1 次**（共 2 次调用）→ 仍不通过 → 草稿写入 error 级
  `FACT_MISMATCH` 检查问题（`detail.missing_facts` 列出缺失项）并入复核队列

### 3.3 反例

| 场景 | 期望 |
|---|---|
| 改写把「2026-03-18 14:30-17:00」整段删掉 | 两次都失败 → `FACT_MISMATCH`，`missing_facts.time` 非空 |
| 第一次丢时间、第二次补回 | `attempts=2`、`error_codes=[]` |
| `shorten` 丢了场地但日期时间还在 | 通过，不报 `FACT_MISMATCH` |
| 把「活动定于 3 月 18 日」改写成「活动定于 2026-03-18」 | 通过（归一化后同值） |
| 费用「￥199/人」改写成「共计 1990 元」 | 事实比对可能通过，但违反「不计算金额」——由提示词约束 + `test_fee_text_quoted_not_computed` 兜底 |

---

## 4. 渠道字数上限

`config/channels.yaml`：

| channel | 说明 | limit |
|---|---|---|
| `wechat_article` | 公众号正文 | 1000 |
| `xiaohongshu` | 小红书正文 | 1000 |
| `community` | 社群消息 | 300 |
| `subscribe_message` | 订阅消息单字段 | 20 |

> ⚠️ **这组数值是占位值，标 `status: pending_confirmation`**，需与客户内容运营口径核对后锁定。
> 锁定前接口只按本文件校验，不对具体数字做对外承诺。修改后请同步本节与 `tests/test_target_length.py` 的边界用例。

配置缺失、`channels` 节点为空、`limit` 非正整数 → **服务启动直接失败**，不带病上线。

---

## 5. 对接点

### 5.1 模型网关（替换 `stubs/model_gateway.py`）

契约：

```python
class ModelGateway(Protocol):
    def rewrite(self, request: RewriteRequest) -> RewriteResult: ...
```

`RewriteRequest` 携带 `operation / source_text / target_path / target_length /
feature_code / template_version / attempt`。真实实现应：

1. 用 `app/services/prompt_loader.py` 渲染 `prompts/ops/copy_rewrite/v1.md` 得到 prompt；
2. 调 S5-GW 的改写能力（`feature_code=ops.copy.rewrite`）；
3. 失败时抛 `ModelGatewayError`，由服务层映射为 502。

`attempt` 字段用于让网关侧区分首次与重试（重试时可在 prompt 里加「上次丢了事实」的提示）。

### 5.2 AI 复核队列（替换 `stubs/review_queue.py`）

入队 payload 字段：

| 字段 | 含义 |
|---|---|
| `source_draft_id` | 源草稿 ID |
| `parent_job_id` | 源草稿的 `job_id` |
| `new_draft_id` | 新建的 L2 草稿 ID |
| `org_id` / `channel` | 组织与渠道 |
| `status` | 新草稿状态（固定 `pending_review`） |
| `operation` | 本次改写操作 |
| `error_codes[]` | 检查问题码，事实校验失败时为 `["FACT_MISMATCH"]` |
| `missing_facts` | 缺失事实明细，按类别列出源值 |
| `enqueued_at` / `payload_version` | 入队时间与载荷版本 |

真实实现只需把 `enqueue(item)` 换成向 S5-GW 队列投递，字段保持不变即可。

### 5.3 数据库

三张表：`drafts`（草稿，含 `job_id` / `parent_job_id` 串起改写链路）、
`lint_issues`（检查问题）、`rewrite_audits`（每次改写的留痕：调用次数、事实比对结果）。
业务表统一含 `id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at`。
迁移：`alembic upgrade head`（初始版本 `0001_initial`）。

---

## 6. 目录结构

```
app/
  api/ops/channel_copy.py     接口路由
  api/errors.py               异常映射
  auth.py                     网关签名校验与租户隔离
  services/rewrite.py         改写主流程（校验→取源→渲染→调模型→校验→重试→建草稿→入队）
  services/fact_check.py      六类事实提取与保持校验
  services/prompt_loader.py   模板加载与变量校验
  services/json_pointer.py    JSON Pointer（RFC 6901）
  contract.py                 错误码 / 渠道上限加载 / 事实类别
  models.py                   ORM 模型
  db.py                       引擎与会话
  config.py                   环境变量与默认值
prompts/ops/copy_rewrite/v1.md  改写提示词模板
config/channels.yaml            渠道字数上限（标待确认）
stubs/model_gateway.py          模型网关桩（含丢失事实的可控模式）
stubs/review_queue.py           复核队列桩 + 对外发送桩（用于断言零发送）
scripts/seed.py                 种子数据（3 份草稿，三种状态）
tests/                          16 个测试文件、115 个用例
alembic/                        迁移
openapi.yaml                    接口契约
docker-compose.yml / Dockerfile
docs/evidence/                  容器环境实跑日志
```

---

## 7. 数据与保密

- 全部为**虚构测试数据**，不含真实个人信息或企业信息
- 交付物与代码中不出现客户名称
- 配置与密钥只从环境变量读取；仓库不含任何密钥
- 不引入向境外发送数据的第三方 SDK

## 8. 范围外

- 真实模型网关与复核队列实现（本仓库为桩，提供替换契约）
- 前端复核界面、真实发送通道、生产部署
- 渠道文案的首次生成（本单只做改写）
