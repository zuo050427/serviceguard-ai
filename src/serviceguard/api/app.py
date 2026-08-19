"""FastAPI 应用工厂：组装配置、数据库、检索器、路由和异常处理。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from serviceguard.api.routes import router
from serviceguard.application.support_service import AuthorizationError, NotFoundError
from serviceguard.infrastructure.database import Database
from serviceguard.infrastructure.seed import seed_demo_data
from serviceguard.retrieval.loader import load_markdown_documents, split_markdown_documents
from serviceguard.retrieval.service import KnowledgeRetriever
from serviceguard.settings import Settings
from serviceguard.web.routes import WEB_ROOT
from serviceguard.web.routes import router as web_router

# 从当前文件位置反推项目根目录，避免依赖启动命令所在目录。
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def create_app(
    *,
    settings: Settings | None = None,
    database: Database | None = None,
    project_root: Path = PROJECT_ROOT,
    seed_demo: bool = True,
) -> FastAPI:
    """创建可运行或可测试的应用；参数注入让测试不依赖真实数据库和环境。"""

    # 先加载项目 .env，但不会覆盖进程中已经显式设置的环境变量。
    load_dotenv(project_root / ".env")
    selected_settings = settings or Settings.from_env()
    selected_database = database or Database(selected_settings.database_url)
    # 应用启动时建立检索索引，后续请求直接复用，不必每次重新切块。
    documents = load_markdown_documents(project_root / "knowledge_base")
    retriever = KnowledgeRetriever(split_markdown_documents(documents, max_chars=600, overlap=120))

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """应用启动时建表/初始化数据，关闭时释放由工厂自己创建的数据库。"""

        selected_database.create_schema()
        if seed_demo:
            with selected_database.session() as session:
                seed_demo_data(session)
        yield
        # 外部注入的数据库由注入方管理，工厂只释放自己创建的资源。
        if database is None:
            selected_database.dispose()

    app = FastAPI(
        title="ServiceGuard AI",
        version="0.1.0",
        description="Policy-gated customer support agent workbench",
        lifespan=lifespan,
    )
    # state 保存全应用单例资源，各请求通过 Request 读取。
    app.state.settings = selected_settings
    app.state.database = selected_database
    app.state.retriever = retriever
    app.include_router(router)
    app.include_router(web_router)
    app.mount("/static", StaticFiles(directory=WEB_ROOT / "static"), name="static")

    @app.exception_handler(NotFoundError)
    async def not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        """业务未找到异常统一映射为 HTTP 404。"""

        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(AuthorizationError)
    async def forbidden(_request: Request, exc: AuthorizationError) -> JSONResponse:
        """业务越权异常统一映射为 HTTP 403。"""

        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(ValueError)
    async def invalid_request(_request: Request, exc: ValueError) -> JSONResponse:
        """业务参数错误统一映射为 HTTP 400。"""

        return JSONResponse(status_code=400, content={"detail": str(exc)})

    return app


# 供 ``uvicorn serviceguard.api.app:app`` 直接导入的默认应用实例。
app = create_app()
