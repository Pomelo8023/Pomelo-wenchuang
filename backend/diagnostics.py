# -*- coding: utf-8 -*-
"""统一诊断：把"被吞掉的异常"记下来，不改变业务行为。

背景：全项目原有 79 处 `except Exception: pass`，出错时既不打日志也不计数，
线上只能靠猜。这里给它们一个统一的落点：logs/app.log + 内存计数。
"""
from __future__ import annotations

import json
import pathlib
import sys
import threading
import time
import traceback

# 打包成 exe 后 __file__ 在只读/临时的解包目录里，日志要写到 exe 同目录才留得住
if getattr(sys, "frozen", False):
    _LOG = pathlib.Path(sys.executable).resolve().parent / "logs" / "app.log"
else:
    _LOG = pathlib.Path(__file__).resolve().parent / "logs" / "app.log"
_MAX_BYTES = 5 * 1024 * 1024
_lock = threading.Lock()
_counts: dict[str, int] = {}
_swallow_total = 0


def _rotate_if_needed(p: pathlib.Path):
    try:
        if p.exists() and p.stat().st_size > _MAX_BYTES:
            bak = p.with_suffix(".log.1")
            if bak.exists():
                bak.unlink()
            p.rename(bak)
    except Exception:
        pass


def _write(level: str, where: str, msg: str):
    global _swallow_total
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{level}] {where} | {msg}"
    with _lock:
        _counts[where] = _counts.get(where, 0) + 1
        if level == "swallow":
            _swallow_total += 1
        try:
            _LOG.parent.mkdir(parents=True, exist_ok=True)
            _rotate_if_needed(_LOG)
            with _LOG.open("a", encoding="utf-8") as f:
                f.write(line[:600] + "\n")
        except Exception:
            pass


def swallow(where: str, exc: BaseException | None = None, note: str = ""):
    """记录一个被吞掉的异常；不影响主流程"""
    detail = ""
    if exc is not None:
        detail = f"{type(exc).__name__}: {exc}"
    if note:
        detail = f"{detail} {note}".strip()
    _write("swallow", where, detail[:400])


def error(where: str, msg: str, exc: BaseException | None = None):
    detail = msg
    if exc is not None:
        detail += f" | {type(exc).__name__}: {exc}"
    _write("error", where, detail[:400])


def trace(where: str, exc: BaseException):
    _write("traceback", where, traceback.format_exc()[-800:])


def stats() -> dict:
    with _lock:
        top = sorted(_counts.items(), key=lambda kv: -kv[1])[:20]
    return {"total": _swallow_total, "top": [{"where": k, "n": v} for k, v in top]}


def recent(n: int = 50) -> list:
    try:
        lines = _LOG.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]
    except Exception:
        return []
    return lines


def clear():
    global _swallow_total
    with _lock:
        _counts.clear()
        _swallow_total = 0
