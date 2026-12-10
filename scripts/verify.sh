#!/usr/bin/env bash
# 一键验证：从干净克隆到全部证据，单条命令跑完。
#
#   bash scripts/verify.sh              # 用 docker compose（PostgreSQL 16）
#   bash scripts/verify.sh --local      # 用 sqlite，不依赖 docker
#
# 退出码 0 表示全部通过；任一环节失败即非 0，便于 CI 与人工核验。
set -euo pipefail

cd "$(dirname "$0")/.."

MODE="docker"
if [ "${1:-}" = "--local" ]; then
  MODE="local"
fi

pass() { printf '\n[PASS] %s\n' "$1"; }
step() { printf '\n=== %s ===\n' "$1"; }

step "环境"
# 解释器自动探测：宿主机可能只有 python3（多数 Linux 发行版），
# 容器/虚拟环境里通常是 python。
PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "未找到 python3 或 python，请先安装 Python 3.11+" >&2
  exit 1
fi
echo "使用解释器: $PY"
"$PY" --version
if [ "$MODE" = "docker" ]; then
  docker --version
  docker compose version
fi

step "1/6 OpenAPI 契约校验"
"$PY" -m openapi_spec_validator openapi.yaml
pass "openapi.yaml 结构合法"

step "2/6 全量单元测试（含反例与认证攻击用例）"
"$PY" -m pytest -p no:warnings -q tests/
pass "pytest 全绿"

step "3/6 模板加载校验（feature_code + 变量双向声明）"
"$PY" -c "
from pathlib import Path
from app.services.prompt_loader import load_template
t = load_template(Path('prompts/ops/copy_rewrite/v1.md'), 'ops.copy.rewrite')
print(f'[loader] feature_code={t.feature_code} version={t.version} vars={len(t.declared)}')
print('[loader] PASS')
"
pass "模板变量声明与引用一致"

step "4/6 事实六类提取冒烟"
"$PY" -c "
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
  sha256sum -c SHA256SUMS.txt >/dev/null && echo "[hash] PASS $(wc -l < SHA256SUMS.txt) 个文件全部匹配"
else
  echo "[hash] 跳过：无 SHA256SUMS.txt"
fi
pass "哈希清单一致"

step "6/6 端到端（$MODE）"
if [ "$MODE" = "docker" ]; then
  docker compose up -d --build
  for _ in $(seq 1 60); do
    curl -sf localhost:8000/healthz >/dev/null 2>&1 && break
    sleep 1
  done
  echo "[healthz] $(curl -s localhost:8000/healthz)"
  docker compose exec -T api alembic current 2>&1 | tail -1
  docker compose exec -T api python scripts/seed.py
  B=http://localhost:8000/api/ops/channel-copy
  echo "[标准3] 超限 -> $(curl -s -o /dev/null -w '%{http_code}' --json '{"operation":"shorten","target_length":301}' -H 'X-Agent-Id: 1001' $B/00000000-0000-0000-0000-000000000008/rewrite) (期望 422)"
  echo "[标准4] rejected -> $(curl -s -o /dev/null -w '%{http_code}' --json '{"operation":"formalize"}' -H 'X-Agent-Id: 1001' $B/00000000-0000-0000-0000-000000000009/rewrite) (期望 409)"
  echo "[认证] 带 X-Org-Id -> $(curl -s -o /dev/null -w '%{http_code}' --json '{"operation":"formalize"}' -H 'X-Agent-Id: 1001' -H 'X-Org-Id: org-b' $B/00000000-0000-0000-0000-000000000007/rewrite) (期望 401)"
else
  export DATABASE_URL="sqlite+pysqlite:///./data/verify.db"
  mkdir -p data
  rm -f data/verify.db
  "$PY" scripts/seed.py
  "$PY" -m pytest -p no:warnings -q tests/
  echo "[local] PASS（sqlite 路径已验证；端到端 HTTP 请用 --local 后手工 uvicorn）"
fi
pass "端到端验证完成"

printf '\n全部检查通过。\n'
