# syntax=docker/dockerfile:1
# 基镜像按 digest 钉版（tag 供人读，digest 承诺内容不可变）；升版 = 换 digest，走正常评审
FROM python:3.13.13-slim-bookworm@sha256:355bfa66770995d7e9a0da4b3473b44d0cb451f6b56f5615ad9c39e3c4eca03f AS builder

COPY server/requirements.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir --prefix=/install -r /tmp/requirements.txt


# 网页端是构建产物：Vue3+Vite 的 dist 由镜像构建期生成（npm run build 含 vue-tsc
# 类型门禁）。源码随 server/ 进入构建上下文与运行镜像；node_modules 与本地 dist
# 由 .dockerignore 排除，构建只在容器内 npm ci。node 基镜像同样按 digest 钉版。
FROM node:24-slim@sha256:e0e989b967dacc279681ed81774b2ce9eeebbb0efb8e0c427573235bebf1eda1 AS web-builder

WORKDIR /build
COPY server/webapp/package.json server/webapp/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci
COPY server/webapp/ ./
RUN npm run build


FROM python:3.13.13-slim-bookworm@sha256:355bfa66770995d7e9a0da4b3473b44d0cb451f6b56f5615ad9c39e3c4eca03f AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1

COPY --from=builder /install /usr/local

WORKDIR /app/server

COPY --chown=997:997 server/ ./
COPY --from=web-builder --chown=997:997 /build/dist ./webapp/dist

RUN mkdir -p /var/lib/ntu-shower && chown 997:997 /var/lib/ntu-shower

USER 997:997

EXPOSE 8110

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8110/healthz', timeout=2)"]

# 单进程 uvicorn：进程内存态（网关连接表、core.device_clock 的偏差缓存）以单进程为
# 前提；横向扩容前必须先把这类状态外置，而不是加 --workers。
# 部署入口是 app/serve.py：Server 子类在 uvicorn 收尾前先向设备发 1001——uvicorn
# CLI 的 shutdown 先发 1012（基础设施保留码，OkHttp 拒收），lifespan 补救永远晚于它
CMD ["python", "-m", "app.serve"]
