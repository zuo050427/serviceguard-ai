"""渲染本地客服工作台首页，并把当前模型配置注入 HTML 模板。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

WEB_ROOT = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=WEB_ROOT / "templates")
router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def workbench(request: Request) -> HTMLResponse:
    """返回首页；实际业务数据由浏览器随后调用 /api 接口获取。"""

    settings = request.app.state.settings
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "llm_enabled": settings.llm_enabled,
            "model": settings.deepseek_model if settings.llm_enabled else "离线模式",
            "default_mode": settings.agent_mode.value,
        },
    )
