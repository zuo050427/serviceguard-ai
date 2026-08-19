"""初始化本地演示数据库；该脚本只操作 SQLite，不读取或暴露 API Key。"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

if __name__ == "__main__":
    # 复用 seed.py 的命令行入口，避免维护两套初始化逻辑。
    from serviceguard.infrastructure.seed import main

    main()
