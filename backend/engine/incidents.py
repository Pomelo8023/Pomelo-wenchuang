# -*- coding: utf-8 -*-
"""事故台账：每条规则在真实运行里被触发、被修好、被判废，都记一笔。

用途：
1. 让规则库有出处（这条规则是因为哪次事故加的）
2. 统计误拦：blocked 多、fixed 为 0 的规则可降级
3. 给人看的复盘材料
"""
from __future__ import annotations

import json
import pathlib
import time


def _file(proj_dir) -> pathlib.Path:
    return pathlib.Path(proj_dir) / "story" / "state" / "incidents.jsonl"


def log(proj_dir, code: str, message: str, action: str, chapter=None, rule: str = ""):
    """action: blocked（拦下问人）/ fixed（自动修复）/ redo（判废重做）/ warn（只提醒）"""
    p = _file(proj_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        # 台账轮转：单文件超过 2MB 就归档，避免长期跑成几十兆
        try:
            if p.exists() and p.stat().st_size > 2 * 1024 * 1024:
                bak = p.with_suffix(".jsonl.1")
                if bak.exists():
                    bak.unlink()
                p.rename(bak)
        except Exception:
            pass
        rec = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "code": code,
            "message": str(message)[:300],
            "action": action,
            "chapter": chapter,
            "rule": rule,
        }
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def read(proj_dir, limit: int = 200) -> list:
    p = _file(proj_dir)
    if not p.exists():
        return []
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except Exception:
        return []
    return out


def stats(proj_dir) -> dict:
    """按规则汇总：{code: {blocked, fixed, redo, warn}}"""
    agg = {}
    for r in read(proj_dir, limit=100000):
        code = r.get("code") or "UNKNOWN"
        act = r.get("action") or "warn"
        slot = agg.setdefault(code, {"blocked": 0, "fixed": 0, "redo": 0, "warn": 0})
        if act in slot:
            slot[act] += 1
    return agg


def top(proj_dir, n: int = 3) -> list:
    """最常犯的 n 类问题（复盘用）"""
    rows = []
    for code, s in stats(proj_dir).items():
        total = sum(s.values())
        if total > 0:
            rows.append({"code": code, "total": total, **s})
    rows.sort(key=lambda r: (-r["total"], r["code"]))
    return rows[:n]
