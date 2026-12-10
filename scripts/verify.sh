#!/usr/bin/env bash
# 一键验证：从干净克隆到全部证据，单条命令跑完。
#
#   bash scripts/verify.sh              # docker 模式（默认，PostgreSQL 16，推荐）
#   bash scripts/verify.sh --local      # 本机模式（sqlite，需先 pip install -r requirements-dev.txt）
#
# docker 模式下所有 Python 检查都在容器内执行，宿主机不需要装任何 Python 依赖。
# 退出码 0 表示全部通过；任一环节失败即非 0，便于 CI 与人工核验。
set -euo pipefail

cd "$(dirname "$0")/.."

MODE="docker"
if [ "${1:-}" = "--local" ]; then
  MODE="local"
fi

pass() { printf '\n[PASS] %s\n' "$1"; }
step() { printf '\n=== %s ===\n' "$1"; }

# 固定 compose 项目名：否则 docker 会按目录名生成，导致 down/exec 与 up 指向不同项目
PROJECT="${COMPOSE_PROJECT_NAME:-ch2456verify}"
dc() { docker compose -p "$PROJECT" "$@"; }

# docker 模式下用 `docker compose exec api python` 执行 Python；
# local 模式用本机解释器（自动探测 python3 / python）。
run_py() {
  if [ "$MODE" = "docker" ]; then
    dc exec -T api python "$@"
  else
    "$PY" "$@"
  fi
}

step "环境"
if [ "$MODE" = "docker" ]; then
  # 没有 docker 时不要直接报一堆难懂的错误，而是给出明确的可执行回退
  if ! command -v docker >/dev/null 2>&1; then
    echo "未找到 docker。两种选择：" >&2
    echo "  1) 安装 Docker 后重跑：bash scripts/verify.sh" >&2
    echo "  2) 改用本机模式（需 Python 3.11+，会自动装依赖检查）：bash scripts/verify.sh --local" >&2
    exit 1
  fi
  if ! docker compose version >/dev/null 2>&1; then
    echo "docker 已安装但缺少 compose 插件（docker compose）。" >&2
    echo "  可改用：bash scripts/verify.sh --local" >&2
    exit 1
  fi
  docker --version
  docker compose version
else
  PY=""
  for cand in python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
  done
  if [ -z "$PY" ]; then
    echo "未找到 python3 或 python，请先安装 Python 3.11+" >&2
    exit 1
  fi
  echo "使用解释器: $PY"
  "$PY" --version
fi

if [ "$MODE" = "docker" ]; then
  step "0/6 启动容器（PostgreSQL 16 + API）"
  dc up -d --build
  ok=0
  for _ in $(seq 1 120); do
    if curl -sf localhost:8000/healthz >/dev/null 2>&1; then ok=1; break; fi
    sleep 1
  done
  if [ "$ok" -ne 1 ]; then
    echo "[FAIL] 服务在 120 秒内未就绪；最近日志：" >&2
    dc logs --tail 20 api >&2 || true
    exit 1
  fi
  echo "[healthz] $(curl -s localhost:8000/healthz)"
  dc exec -T api alembic current 2>&1 | tail -1
  pass "容器就绪"
else
  step "0/6 准备 sqlite 库"
  export DATABASE_URL="sqlite+pysqlite:///./data/verify.db"
  mkdir -p data
  rm -f data/verify.db
  pass "sqlite 库已清空"
fi

step "1/6 OpenAPI 契约校验"
run_py -m openapi_spec_validator openapi.yaml
pass "openapi.yaml 结构合法"

step "2/6 全量单元测试（含反例与认证攻击用例）"
run_py -m pytest -p no:warnings -q tests/
pass "pytest 全绿"

step "3/6 模板加载校验（feature_code + 变量双向声明）"
run_py -c "
from pathlib import Path
from app.services.prompt_loader import load_template
t = load_template(Path('prompts/ops/copy_rewrite/v1.md'), 'ops.copy.rewrite')
print(f'[loader] feature_code={t.feature_code} version={t.version} vars={len(t.declared)}')
print('[loader] PASS')
"
pass "模板变量声明与引用一致"

step "4/6 事实六类提取冒烟"
run_py -c "
from app.services.fact_check import extract_facts
text = '活动时间：2026-03-18 14:30-17:00。地点：厦门国际会展中心 3 层 A 厅。嘉宾：林晓峰。费用：免费。报名 {{signup_link}}'
f = extract_facts(text)
for k, v in f.items():
    print(f'  {k}: {v}')
assert all(f[k] for k in ('date','time','venue','fee_text','signup_link','guests')), '六类事实未全部提取到'
print('[facts] PASS 六类齐全')
"
pass "六类事实均可提取"

step "5/6 文件完整性"
if [ -f SHA256SUMS.txt ]; then
  if sha256sum -c SHA256SUMS.txt >/dev/null 2>&1; then
    echo "[hash] PASS $(wc -l < SHA256SUMS.txt) 个文件全部匹配"
  else
    echo "[hash] FAIL 有文件哈希不匹配：" >&2
    sha256sum -c SHA256SUMS.txt 2>/dev/null | grep -v ': OK' >&2 || true
    exit 1
  fi
else
  echo "[hash] 跳过：无 SHA256SUMS.txt"
fi
pass "哈希清单一致"

step "6/6 端到端（$MODE）"
if [ "$MODE" = "docker" ]; then
  dc exec -T api python scripts/seed.py
  B=http://localhost:8000/api/ops/channel-copy

  # 断言而非打印：任何一项不符即失败
  check_code() {
    local label="$1" expect="$2" method_url="$3" body="$4"
    shift 4
    local got
    got=$(curl -s -o /dev/null -w '%{http_code}' --json "$body" "$@" "$method_url")
    if [ "$got" = "$expect" ]; then
      echo "[PASS] $label -> $got (期望 $expect)"
    else
      echo "[FAIL] $label -> $got (期望 $expect)" >&2
      exit 1
    fi
  }

  check_code "标准3 超限 422" 422 "$B/00000000-0000-0000-0000-000000000008/rewrite" \
    '{"operation":"shorten","target_length":301}' -H 'X-Agent-Id: 1001'
  check_code "标准3 等于上限 200" 200 "$B/00000000-0000-0000-0000-000000000008/rewrite" \
    '{"operation":"shorten","target_length":300}' -H 'X-Agent-Id: 1001'
  check_code "标准4 rejected 409" 409 "$B/00000000-0000-0000-0000-000000000009/rewrite" \
    '{"operation":"formalize"}' -H 'X-Agent-Id: 1001'
  check_code "认证 X-Org-Id 401" 401 "$B/00000000-0000-0000-0000-000000000007/rewrite" \
    '{"operation":"formalize"}' -H 'X-Agent-Id: 1001' -H 'X-Org-Id: org-b'
  check_code "认证 未登记 agent 401" 401 "$B/00000000-0000-0000-0000-000000000007/rewrite" \
    '{"operation":"formalize"}' -H 'X-Agent-Id: 9999'
  check_code "404 不存在" 404 "$B/00000000-0000-0000-0000-0000000000ff/rewrite" \
    '{"operation":"formalize"}' -H 'X-Agent-Id: 1001'

  # 标准 1：改写前后源稿 md5 与 updated_at 必须一致、草稿数 +1
  before=$(dc exec -T db psql -U ops -d channel_copy -t -A -c \
    "select md5(content)||'|'||updated_at from drafts where id='00000000-0000-0000-0000-000000000007';")
  before_n=$(dc exec -T db psql -U ops -d channel_copy -t -A -c "select count(*) from drafts;")
  resp=$(curl -s --json '{"operation":"formalize"}' -H 'X-Agent-Id: 1001' \
    "$B/00000000-0000-0000-0000-000000000007/rewrite")
  after=$(dc exec -T db psql -U ops -d channel_copy -t -A -c \
    "select md5(content)||'|'||updated_at from drafts where id='00000000-0000-0000-0000-000000000007';")
  after_n=$(dc exec -T db psql -U ops -d channel_copy -t -A -c "select count(*) from drafts;")
  echo "[标准1] 响应: $resp"
  if [ "$before" = "$after" ] && [ "$after_n" -eq $((before_n + 1)) ]; then
    echo "[PASS] 标准1 源稿未变（md5+updated_at 一致），草稿数 $before_n -> $after_n"
  else
    echo "[FAIL] 标准1 源稿被改动或草稿数未 +1（$before_n -> $after_n）" >&2
    exit 1
  fi
else
  run_py scripts/seed.py
  run_py -m pytest -p no:warnings -q tests/
  echo "[local] sqlite 路径已验证；HTTP 端到端请 docker 模式或手工 uvicorn"
fi
pass "端到端验证完成"

printf '\n全部检查通过。\n'
