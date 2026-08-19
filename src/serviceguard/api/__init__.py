"""API 层：定义 FastAPI 应用、依赖注入、HTTP 契约和 JSON 路由。"""

from serviceguard.api.app import app, create_app

__all__ = ["app", "create_app"]
