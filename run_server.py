# -*- coding: utf-8 -*-
"""Pomelo 文创统一启动入口。

作用：
1. 不依赖当前工作目录，也不依赖嵌入式 Python 的 sys.path 设置；
2. 默认仅监听 127.0.0.1；需要局域网访问时显式设置 POMELO_HOST=0.0.0.0（自动要求访问令牌）；
3. 启动脚本和 watchdog 都调用这一个入口，避免两套启动逻辑跑偏。
"""
import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"

os.chdir(str(BACKEND))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault("POMELO_HOST", "127.0.0.1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

if __name__ == "__main__":
    runpy.run_path(str(BACKEND / "main.py"), run_name="__main__")