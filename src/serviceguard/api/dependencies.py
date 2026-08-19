"""FastAPI 依赖注入：为每个 HTTP 请求提供一个数据库事务。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Header, HTTPException, Request
from sqlalchemy.orm import Session

from serviceguard.application.session_service import (
    CustomerPrincipal,
    DemoSessionService,
    InvalidSessionError,
    ReviewerPrincipal,
)


def get_session(request: Request) -> Iterator[Session]:
    """请求成功时提交，异常时回滚，响应结束后关闭 Session。"""

    with request.app.state.database.session() as session:
        yield session


def get_customer_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> CustomerPrincipal:
    """从 Bearer 令牌恢复可信顾客身份，拒绝由请求正文伪造身份。"""

    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="需要先验证演示身份")
    token = authorization.removeprefix("Bearer ").strip()
    settings = request.app.state.settings
    sessions = DemoSessionService(
        secret=settings.session_secret,
        access_code=settings.demo_access_code,
        reviewer_access_code=settings.reviewer_access_code,
        max_age_seconds=settings.session_max_age_seconds,
    )
    try:
        return sessions.verify(token)
    except InvalidSessionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def get_reviewer_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> ReviewerPrincipal:
    """只从 reviewer 角色令牌恢复人工审核身份。"""

    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="需要先验证人工审核身份")
    token = authorization.removeprefix("Bearer ").strip()
    settings = request.app.state.settings
    sessions = DemoSessionService(
        secret=settings.session_secret,
        access_code=settings.demo_access_code,
        reviewer_access_code=settings.reviewer_access_code,
        max_age_seconds=settings.session_max_age_seconds,
    )
    try:
        return sessions.verify_reviewer(token)
    except InvalidSessionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
