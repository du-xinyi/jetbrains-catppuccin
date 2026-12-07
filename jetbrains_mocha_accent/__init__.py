"""为 JetBrains IDE 选择 Catppuccin Mocha 强调色。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__version__ = "0.1.0"

PACKAGE = Path(__file__).resolve().parent
DATA = PACKAGE / "data"
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "jetbrains-mocha-accent"
# 打包成可执行文件后 sys.executable 是程序本身，用内部参数 --cli 进入命令行模式。
FROZEN = getattr(sys, "frozen", False)
CLI_COMMAND = (sys.executable, "--cli") if FROZEN else (sys.executable, "-m", f"{__name__}.apply")


def child_env() -> dict[str, str]:
    """子进程的环境变量。"""
    if FROZEN:
        # 后台等待进程比本进程活得久，必须自行解压，不能沿用本进程退出时删除的临时目录。
        return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    # 从源码目录直接运行时也能导入本包。
    paths = [str(PACKAGE.parent), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
    return {**os.environ, "PYTHONPATH": os.pathsep.join(dict.fromkeys(paths))}
