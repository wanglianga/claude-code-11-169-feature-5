"""FastAPI 应用入口：API + 生产模式下托管 React 构建产物（含 SPA 深链接回退）。"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .routers.api import router

FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", str(db.PROJECT_ROOT / "frontend" / "dist")))

app = FastAPI(
    title="网店售后退换货演练平台 API",
    description="React + TypeScript + FastAPI + SQLite；库存承诺协议 APPROVE_RESERVE_V1（客服批准即预留）。",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.on_event("startup")
def _startup() -> None:
    db.init_db()


@app.get("/api")
def api_root():
    return {"service": "aftersales-exchange-drill", "docs": "/docs"}


# 生产/容器：托管前端构建。Vite 产物在 dist/assets；其余前端路由统一回退 index.html。
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/")
    def spa_index():
        return FileResponse(str(FRONTEND_DIST / "index.html"))

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        # API 与文档路径不应落到这里（已由前述路由匹配）；其余一律返回 SPA 入口
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
