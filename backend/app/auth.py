"""轻量令牌鉴权（本地演练应用，不接真实身份系统）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

from fastapi import Header, HTTPException

from . import db

SECRET = os.environ.get("AFTERSALES_SECRET", "aftersales-local-drill-secret-2026")
TOKEN_TTL_SECONDS = 12 * 3600


@dataclass
class Actor:
    id: str
    username: str
    name: str
    role: str

    def require(self, *roles: str) -> None:
        if self.role not in roles and self.role != "admin":
            raise HTTPException(status_code=403, detail=f"角色 {self.role} 无权执行该操作（需要 {', '.join(roles)}）")


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_token(user: dict) -> str:
    payload = {"uid": user["id"], "username": user["username"], "name": user["name"],
               "role": user["role"], "exp": int(time.time()) + TOKEN_TTL_SECONDS}
    body = _b64encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def decode_token(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise ValueError("bad signature")
        payload = json.loads(_b64decode(body))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("expired")
        return payload
    except Exception as exc:
        raise HTTPException(status_code=401, detail="登录态无效或已过期，请重新登录") from exc


def login(username: str, password: str) -> dict:
    with db.txn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        if row is None or row["password_hash"] != db.hash_password(password):
            raise HTTPException(status_code=401, detail="账号或密码错误（演示账号见 README / 登录页）")
        user = dict(row)
    token = create_token(user)
    return {"token": token, "user": {"id": user["id"], "username": user["username"], "name": user["name"], "role": user["role"], "note": user["note"]}}


def current_actor(authorization: str | None = Header(default=None)) -> Actor:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer 令牌")
    payload = decode_token(authorization[7:])
    return Actor(id=payload["uid"], username=payload["username"], name=payload["name"], role=payload["role"])


def actor_optional(authorization: str | None = Header(default=None)) -> Actor | None:
    if not authorization:
        return None
    try:
        return current_actor(authorization)
    except HTTPException:
        return None
