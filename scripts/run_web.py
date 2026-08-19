"""适合初学者的本地工作台启动脚本。"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))


def main() -> None:
    """加载 .env 后在 127.0.0.1:8000 启动 Uvicorn。"""

    import uvicorn

    load_dotenv(PROJECT_ROOT / ".env")
    print("ServiceGuard AI 正在启动：http://127.0.0.1:8000")
    print("按 Ctrl+C 可以停止服务。")
    # 只监听本机回环地址，不会自动暴露到局域网或公网。
    uvicorn.run(
        "serviceguard.api.app:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
        app_dir=str(PROJECT_ROOT / "src"),
    )


if __name__ == "__main__":
    main()
