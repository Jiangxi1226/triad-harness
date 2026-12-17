#!/usr/bin/env bash
# dev 档一键启动（Linux / macOS 原生进程，不需要 Docker；Windows 用 bootstrap.ps1）。
#
# 依赖安装 → PostgreSQL（用户态）→ 数据库迁移与演示账号
# → 启动 Mock 模型、MCP 网关、执行器、控制面、前端开发服务器 → 就绪检查。
# 重复执行是安全的：已完成的步骤会跳过。
#
#   ./bootstrap.sh              启动并等待全部就绪
#   ./bootstrap.sh --e2e        启动后运行端到端测试
#   ./bootstrap.sh --down       停止全部进程
#   ./bootstrap.sh --stop       停止进程，并停止 PostgreSQL
#   ./bootstrap.sh --no-web     不启动前端开发服务器
#   ./bootstrap.sh --fresh      重建虚拟环境并重装依赖
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONIOENCODING=utf-8 PYTHONUTF8=1

E2E=0; DOWN=0; STOP=0; NO_WEB=0; FRESH=0
for arg in "$@"; do
  case "$arg" in
    --e2e) E2E=1 ;;
    --down) DOWN=1 ;;
    --stop) STOP=1 ;;
    --no-web) NO_WEB=1 ;;
    --fresh) FRESH=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "未知参数：$arg（用 --help 查看用法）" >&2; exit 2 ;;
  esac
done

step() { printf '\n==> %s\n' "$1"; }
die() { echo "失败：$1" >&2; exit 1; }
VENV_PY=.venv/bin/python
STAMP=.venv/.deps.sha256
DEPENDENCY_FILES=(requirements.lock requirements-product.txt packages/core/pyproject.toml)

if [ "$DOWN" -eq 1 ] || [ "$STOP" -eq 1 ]; then
  step "停止进程"
  "$VENV_PY" tools/services.py stop || true
  if [ "$STOP" -eq 1 ]; then
    step "停止 PostgreSQL"
    "$VENV_PY" tools/provision.py down || true
  fi
  exit 0
fi

step "检查 Python（需要 3.12 以上，推荐 3.13）"
if [ "$FRESH" -eq 1 ] && [ -d .venv ]; then rm -rf .venv; fi
if [ ! -x "$VENV_PY" ]; then
  LAUNCHER=""
  for candidate in python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
      LAUNCHER="$candidate"
      break
    fi
  done
  [ -n "$LAUNCHER" ] || die "没有找到 Python 3.12 以上版本。请安装 Python 3.13（apt install python3.13-venv 或使用 uv）后重试。"
  "$LAUNCHER" -m venv .venv || die "创建虚拟环境失败（Debian/Ubuntu 可能需要 apt install "python3-venv"）"
fi

step "安装 Python 依赖"
HASH_OF="$(cat "${DEPENDENCY_FILES[@]}" | sha256sum | cut -d' ' -f1)"
if [ -f "$STAMP" ] && [ "$(cat "$STAMP")" = "$HASH_OF" ]; then
  echo "依赖已是最新，跳过"
else
  "$VENV_PY" -m pip install --upgrade pip --quiet || die "pip 升级失败"
  # requirements.lock 是完整的冻结闭包，--no-deps 安装
  "$VENV_PY" -m pip install --no-deps -r requirements.lock --quiet || die "requirements.lock 安装失败"
  "$VENV_PY" -m pip install -r requirements-product.txt --quiet || die "requirements-product.txt 安装失败"
  "$VENV_PY" -m pip install --no-deps -e packages/core --quiet || die "核心包安装失败"
  echo -n "$HASH_OF" > "$STAMP"
  echo "依赖已安装"
fi

step "启动 PostgreSQL（首次运行会下载，约 20MB）"
"$VENV_PY" tools/provision.py up || die "PostgreSQL 启动失败，见 .runtime/logs"

step "数据库迁移与演示账号"
"$VENV_PY" -m apps.api db-setup || die "数据库迁移失败"
"$VENV_PY" -m apps.api seed || die "演示账号写入失败"

# dev 档默认接入本地脚本化 Mock 模型（端到端测试依赖）；若已在环境变量或 .env 中配置真实模型出口则沿用
llm_configured=0
[ -n "${PLATFORM_LITELLM_BASE_URL:-}" ] && llm_configured=1
for envfile in .env ".env.${PLATFORM_PROFILE:-dev}"; do
  if [ -f "$envfile" ] && grep -Eq '^[[:space:]]*PLATFORM_LITELLM_BASE_URL=[^[:space:]]+' "$envfile"; then
    llm_configured=1
  fi
done
if [ "$llm_configured" -eq 0 ]; then
  export PLATFORM_LITELLM_BASE_URL="http://127.0.0.1:${PLATFORM_MOCK_LLM_PORT:-8899}/v1"
  export PLATFORM_LITELLM_API_KEY="${PLATFORM_LITELLM_API_KEY:-mock-key}"
  export PLATFORM_LLM_MODEL="mock-oh"
  export PLATFORM_PRICE_INPUT_PER_1M="${PLATFORM_PRICE_INPUT_PER_1M:-0}"
  export PLATFORM_PRICE_OUTPUT_PER_1M="${PLATFORM_PRICE_OUTPUT_PER_1M:-0}"
fi

SERVICES=(mock-llm mcp-gateway worker api)
step "启动进程（日志在 .runtime/logs）"
if [ "$NO_WEB" -eq 0 ]; then
  if command -v npm >/dev/null 2>&1; then
    SERVICES+=(web)
    if [ ! -d apps/web/node_modules ]; then
      (cd apps/web && npm install --no-audit --no-fund) || die "前端依赖安装失败"
    fi
  else
    echo "未找到 npm：跳过前端开发服务器（控制面与 API 不受影响）"
  fi
fi
"$VENV_PY" tools/services.py start "${SERVICES[@]}" || die "有进程未能就绪，查看 .runtime/logs 下对应日志"

step "就绪检查"
"$VENV_PY" -m apps.api check || die "依赖检查未通过，见上方报告"

step "完成"
echo "控制面文档：http://127.0.0.1:8000/v1/docs"
[ "$NO_WEB" -eq 0 ] && echo "前端：       http://127.0.0.1:5173    演示账号 admin@example.com / 88888888"
echo "进程状态：   .venv/bin/python tools/services.py status"
echo "停止：       ./bootstrap.sh --down"

if [ "$E2E" -eq 1 ]; then
  step "端到端测试"
  "$VENV_PY" -m pytest tests/e2e -q -p no:cacheprovider || die "端到端测试未通过"
  echo "端到端测试通过"
fi
