# -*- coding: utf-8 -*-
"""Pomelo 文创后端看门狗：每 30 秒检测一次后端，挂了就用已验证的解释器自动重启。

和「启动服务.bat」共用 run_server.py 与解释器选择规则，避免看门狗用错 Python
（之前直接调 PATH 里的 python，既缺依赖也不会避开被防火墙拦截的解释器）。
"""
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND_DIR = ROOT / "backend"
RUNNER = ROOT / "run_server.py"
HEALTH_URL = "http://127.0.0.1:8000/api/health"
CHECK_INTERVAL = 30  # 秒
LOG_OUT = BACKEND_DIR / "_live_out.log"
LOG_ERR = BACKEND_DIR / "_live_err.log"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CREATE_NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def _python_ok(exe):
    if not exe:
        return False
    try:
        r = subprocess.run(
            [str(exe), "-c", "import fastapi,uvicorn,python_multipart"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=12, creationflags=_CREATE_NO_WINDOW,
        )
        return r.returncode == 0
    except Exception:
        return False


def _python_candidates():
    out = []
    env_py = (os.environ.get("POMELO_PYTHON") or "").strip().strip('"')
    if env_py:
        out.append(env_py)
    venv = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    out.append(str(venv))
    cfg = ROOT / "runtime_python.txt"
    if cfg.exists():
        try:
            for line in cfg.read_text(encoding="utf-8").splitlines():
                line = line.strip().strip('"')
                if line:
                    out.append(line)
                    break
        except Exception:
            pass
    for name in ("python", "python3"):
        p = shutil.which(name)
        if p:
            out.append(p)
    base = os.environ.get("LOCALAPPDATA")
    if base:
        root = Path(base) / "Doubao" / "User Data" / "sandbox_runtime" / "bases"
        if root.exists():
            out.extend(str(p) for p in sorted(root.glob("*/python/python.exe")))
    out.append(sys.executable)
    seen, uniq = set(), []
    for p in out:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def find_python():
    """返回第一个依赖完整且可启动后端的 Python；找不到返回 None。"""
    for p in _python_candidates():
        if _python_ok(p):
            return p
    return None


def is_backend_alive():
    try:
        urllib.request.urlopen(HEALTH_URL, timeout=5)
        return True
    except Exception:
        return False


def restart_backend():
    print(f"[{time.strftime('%H:%M:%S')}] 后端挂了，正在重启...")
    py = find_python()
    if not py:
        print(f"[{time.strftime('%H:%M:%S')}] 重启失败：找不到带 fastapi/uvicorn 依赖的 Python")
        return False
    env = dict(os.environ)
    env.setdefault("POMELO_HOST", "127.0.0.1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        with open(LOG_OUT, "ab") as out, open(LOG_ERR, "ab") as err:
            subprocess.Popen(
                [py, "-X", "utf8", "-u", str(RUNNER)],
                cwd=str(ROOT),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_GROUP,
            )
    except Exception as e:
        print(f"[{time.strftime('%H:%M:%S')}] 重启失败：{e}")
        return False
    time.sleep(5)
    if is_backend_alive():
        print(f"[{time.strftime('%H:%M:%S')}] 后端重启成功（{py}）")
        return True
    print(f"[{time.strftime('%H:%M:%S')}] 后端重启失败！查看 {LOG_ERR}")
    return False


if __name__ == "__main__":
    print(f"[{time.strftime('%H:%M:%S')}] 看门狗启动，每 {CHECK_INTERVAL} 秒检测一次后端...")
    print(f"[{time.strftime('%H:%M:%S')}] 使用 Python：{find_python() or '未找到可用 Python'}")
    while True:
        try:
            if not is_backend_alive():
                restart_backend()
        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"[{time.strftime('%H:%M:%S')}] 检测异常：{e}")
        time.sleep(CHECK_INTERVAL)