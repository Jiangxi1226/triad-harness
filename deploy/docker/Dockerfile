# 平台镜像：控制面、执行器、MCP 网关、Mock 模型、端到端测试共用同一份代码，入口由启动命令决定。
#   docker build -f deploy/docker/Dockerfile -t agent-platform:local .
#   python -m apps.api --host 0.0.0.0 --port 8000                    控制面
#   python -m apps.worker --concurrency 2                             执行器（docker 沙箱档需挂载 /var/run/docker.sock）
#   python services/mcp-gateway/app.py --host 0.0.0.0 --port 8810    MCP 网关
FROM python:3.13-slim-bookworm

# 软件源与依赖源可在构建时替换（内网私仓或镜像站），例如：
#   --build-arg APT_MIRROR=http://mirrors.aliyun.com --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple
ARG APT_MIRROR=
ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8

RUN if [ -n "$APT_MIRROR" ]; then sed -i "s#http://deb.debian.org#$APT_MIRROR#g" /etc/apt/sources.list.d/debian.sources; fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends bash git ca-certificates curl procps tini \
    && rm -rf /var/lib/apt/lists/*

# docker 沙箱档：执行器通过 docker CLI 为每个会话启动容器（single 档使用）
COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker

WORKDIR /app
COPY requirements.lock requirements-product.txt ./
# requirements.lock 是完整的冻结闭包：--no-deps 安装，避免 pip 在 Linux 侧重新解析出冲突版本
RUN pip install --no-deps -r requirements.lock --index-url "$PIP_INDEX_URL" \
    && pip install -r requirements-product.txt --index-url "$PIP_INDEX_URL"

COPY packages/core packages/core
RUN pip install --no-deps -e packages/core --index-url "$PIP_INDEX_URL"

COPY apps apps
COPY services services
COPY tools tools
COPY tests tests
COPY agent-arena/*.py agent-arena/

# 与沙箱容器使用同一 uid：绑定挂载的工作区需要双方都能读写
RUN useradd -m -u 1000 app \
    && mkdir -p /data/workspaces \
    && chown -R app:app /app /data
USER app

ENV PLATFORM_WORKSPACE_ROOT=/data/workspaces \
    PLATFORM_ARENA_PATH=/app/agent-arena

WORKDIR /app
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "apps.api", "--host", "0.0.0.0", "--port", "8000"]
