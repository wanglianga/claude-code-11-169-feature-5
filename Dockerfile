# syntax=docker/dockerfile:1

# ============ 阶段 1：构建 React + TypeScript 前端 ============
FROM node:22-alpine AS frontend
WORKDIR /fe
# 优先使用题目环境指定的 npmmirror；失败时回退官方源
COPY frontend/package.json ./
RUN npm install --registry=https://registry.npmmirror.com --no-audit --no-fund \
    || npm install --registry=https://registry.npmjs.org --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ============ 阶段 2：FastAPI + SQLite 运行时 ============
FROM python:3.12-slim AS backend
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AFTERSALES_DB=/app/data/aftersales.db \
    FRONTEND_DIST=/app/static \
    AFTERSALES_SECRET=aftersales-docker-local-secret
WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    || pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY --from=frontend /fe/dist /app/static

RUN mkdir -p /app/data
VOLUME ["/app/data"]
EXPOSE 8000

# 健康检查：调用 API 健康端点
HEALTHCHECK --interval=15s --timeout=5s --start-period=8s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
