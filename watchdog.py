"""
Pomelo 文创后端看门狗
每 30 秒检测一次后端，如果挂了就自动重启
"""
import subprocess
import time
import urllib.request
import urllib.error
import os

BACKEND_DIR = r"C:\Users\Pomelo\Downloads\项目\项目\Pomelo文创\backend"
HEALTH_URL = "http://127.0.0.1:8000/api/health"
CHECK_INTERVAL = 30  # 秒

def is_backend_alive():
    try:
        urllib.request.urlopen(HEALTH_URL, timeout=5)
        return True
    except Exception:
        return False

def restart_backend():
    print(f"[{time.strftime('%H:%M:%S')}] 后端挂了，正在重启...")
    subprocess.Popen(
        ["python", "main.py"],
        cwd=BACKEND_DIR,
        creationflags=subprocess.CREATE_NEW_CONSOLE
    )
    time.sleep(5)
    if is_backend_alive():
        print(f"[{time.strftime('%H:%M:%S')}] 后端重启成功！")
    else:
        print(f"[{time.strftime('%H:%M:%S')}] 后端重启失败！")

if __name__ == "__main__":
    print(f"[{time.strftime('%H:%M:%S')}] 看门狗启动，每 {CHECK_INTERVAL} 秒检测一次后端...")
    while True:
        if not is_backend_alive():
            restart_backend()
        time.sleep(CHECK_INTERVAL)
