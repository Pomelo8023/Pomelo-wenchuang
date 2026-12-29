# -*- coding: utf-8 -*-
"""APK 启动壳：只负责启动原项目 run_server.py，不改原项目任何代码。"""
import os
import runpy
import sys
import threading
import traceback

_thread = None


def _run_server(base_dir):
    try:
        runpy.run_path(os.path.join(base_dir, "run_server.py"), run_name="__main__")
    except BaseException:
        tb = traceback.format_exc()
        print(tb, flush=True)
        try:
            with open(os.path.join(base_dir, "server_error.log"), "a", encoding="utf-8") as f:
                f.write(tb + "\n")
        except Exception:
            pass


def start(base_dir, port=8000):
    """由 Android MainActivity 调用：base_dir = filesDir/pomelo，port = 本机空闲端口。"""
    global _thread
    if _thread is not None and _thread.is_alive():
        return True

    base_dir = str(base_dir)
    backend_dir = os.path.join(base_dir, "backend")

    # 只通过环境变量控制原启动入口监听本机回环地址，禁止手机之外访问。
    os.environ["POMELO_HOST"] = "127.0.0.1"
    os.environ["POMELO_ANDROID"] = "1"
    os.environ["POMELO_PORT"] = str(int(port or 8000))
    os.environ["POMELO_NO_BROWSER"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    # 单章预算沿用原项目默认（24 次调用 / 160000 token），避免异常重试无限烧 token。

    os.chdir(backend_dir)
    for p in (base_dir, backend_dir):
        if p not in sys.path:
            sys.path.insert(0, p)

    _thread = threading.Thread(target=_run_server, args=(base_dir,), name="pomelo-uvicorn", daemon=True)
    _thread.start()
    return True
