# -*- coding: utf-8 -*-
"""线程安全的 JSON 原子读写：写临时文件后 os.replace，避免写一半损坏配置/密钥文件。"""
import json
import os
import threading
from pathlib import Path

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_last_good: dict[str, object] = {}


def _lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _locks_guard:
        lk = _locks.get(key)
        if lk is None:
            lk = threading.Lock()
            _locks[key] = lk
        return lk


def read_json(path, default=None):
    """读取 JSON 文件；文件不存在或内容损坏时回退到本次进程最近一次成功读到的值，再回退 default。"""
    p = Path(path)
    key = str(p.resolve())
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            _last_good[key] = data
            return data
    except Exception:
        pass
    if key in _last_good:
        return _last_good[key]
    return {} if default is None else default


def atomic_write_json(path, data, indent: int = 2) -> None:
    """原子覆盖写 JSON（同目录临时文件 + os.replace），多线程并发写同一文件自动串行。"""
    p = Path(path)
    lk = _lock_for(p)
    with lk:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(data, indent=indent, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
        _last_good[str(p.resolve())] = data
