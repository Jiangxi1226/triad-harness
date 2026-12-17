#!/bin/bash
# single 档一键启动：构建镜像 → 准备工作区目录 → docker compose up
#
#   ./deploy/compose-up.sh                  使用 deploy/.env 中的模型配置启动
#
#   ./deploy/compose-up.sh --down           停止并移除容器（数据卷保留）
#   ./deploy/compose-up.sh --logs [服务]    跟踪日志
#   ./deploy/compose-up.sh --test           在容器里跑端到端测试
set -euo pipefail
cd "$(dirname "$0")"

ACTION=up
TAIL=()
while [ $# -gt 0 ]; do
  case "$1" in
    --down) ACTION=down ;;
    --logs) ACTION=logs; shift; TAIL=("$@"); break ;;
    --test) ACTION=test ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "未知参数：$1（用 --help 查看用法）"; exit 2 ;;
  esac
  shift
done

if [ ! -f .env ]; then
  cp .env.example .env
  echo "已生成 deploy/.env。请修改其中的口令与密钥后重新执行。"
  exit 1
fi
command -v docker >/dev/null || { echo "未找到 docker，请先安装 Docker Engine 24 以上版本"; exit 1; }
docker info >/dev/null 2>&1 || { echo "Docker 守护进程未运行或当前用户无权访问"; exit 1; }

COMPOSE=(docker compose -f compose-single.yml)

env_value() { grep -E "^$1=" .env | tail -1 | cut -d= -f2-; }

case "$ACTION" in
  down)
    "${COMPOSE[@]}" --profile tools down --remove-orphans
    ;;
  logs)
    "${COMPOSE[@]}" logs -f --tail=200 "${TAIL[@]}"
    ;;
  test)
    "${COMPOSE[@]}" --profile tools run --rm --build tests
    ;;
  up)
    # 工作区目录：执行器与沙箱容器都以 uid 1000 运行，目录属主必须一致
    WS_DIR="$(env_value PLATFORM_WORKSPACE_DIR)"
    [ -n "$WS_DIR" ] || { echo ".env 缺少 PLATFORM_WORKSPACE_DIR"; exit 1; }
    SUDO=""
    [ "$(id -u)" -ne 0 ] && SUDO=sudo
    $SUDO mkdir -p "$WS_DIR"
    $SUDO chown 1000:1000 "$WS_DIR"
    # 执行器容器以 uid 1000 运行，需要加入 Docker 套接字所属的组才能启动沙箱容器；GID 随宿主机而异
    if [ -z "$(env_value DOCKER_GID)" ]; then
      DOCKER_GID="$(stat -Lc %g /var/run/docker.sock 2>/dev/null)"
      [ -n "$DOCKER_GID" ] || { echo "无法读取 /var/run/docker.sock 的属组，请在 .env 设置 DOCKER_GID"; exit 1; }
      echo "DOCKER_GID=$DOCKER_GID" >> .env
      echo "已写入 DOCKER_GID=$DOCKER_GID（Docker 套接字所属组）"
    fi
    # 平台镜像（由 migrate 的构建段生成）与前端由 compose build 构建；
    # 沙箱镜像没有对应的服务，单独构建
    "${COMPOSE[@]}" build
    SANDBOX_IMAGE="$(env_value PLATFORM_SANDBOX_IMAGE)"
    PIP_INDEX="$(env_value PIP_INDEX_URL)"
    # 沙箱镜像没有对应的服务，单独构建。优先用 buildx（与 compose 的构建行为一致），没装 buildx 插件时用内置构建器
    BUILD=(docker build)
    docker buildx version >/dev/null 2>&1 && BUILD=(docker buildx build --load)
    "${BUILD[@]}" --build-arg APT_MIRROR="$(env_value APT_MIRROR)" --build-arg PIP_INDEX_URL="${PIP_INDEX:-https://pypi.org/simple}" \
      -f docker/Dockerfile.sandbox -t "${SANDBOX_IMAGE:-agent-platform-sandbox:local}" ..
    "${COMPOSE[@]}" up -d --remove-orphans --wait --wait-timeout 300
    WEB_PORT="$(env_value WEB_PORT)"
    echo
    echo "已启动。前端：http://localhost:${WEB_PORT:-8080}    演示账号：admin@example.com / 88888888"
    echo "日志：$0 --logs    端到端测试：$0 --test    停止：$0 --down"
    ;;
esac
