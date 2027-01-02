# -*- coding: utf-8 -*-
"""章节草稿留档与工作稿断点。

- 落库闸门拒收的草稿：写进 story/drafts/，既可人工查看，也能通过 API 取回最新一份；
- 写手完成后的工作稿：写进 story/drafts/working_N.json，暂停/进程退出后下次可复用，
  但必须与当前任务单匹配（计划被重建时自动作废旧工作稿）。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

REJECT_KEEP = 20
WORKING_DIR = "drafts"


def _dir(proj_dir) -> Path:
    d = Path(proj_dir) / "story" / WORKING_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def plan_hash(plan: dict | None) -> str:
    if not isinstance(plan, dict):
        return ""
    try:
        raw = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except Exception:
        return ""
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def save_rejected(proj_dir, chapter: int, draft: str, reasons, *, title: str = "") -> dict:
    """保存被落库闸门拒收的草稿（.txt 供人看，.json 供接口/程序读取）。"""
    d = _dir(proj_dir)
    ts = _stamp()
    reasons = [str(x) for x in (reasons or []) if str(x).strip()]
    base = f"第{int(chapter)}章_拒收_{ts}"
    txt_path = d / f"{base}.txt"
    json_path = d / f"{base}.json"
    meta = {
        "chapter": int(chapter or 0),
        "title": title or "",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        # 同一秒内连续保存两份拒收草稿时，按高精度时间判断“最新”，避免只靠 mtime 撞时间
        "created_ts": time.time(),
        "chars": len(draft or ""),
        "reasons": reasons,
        "path": str(txt_path),
    }
    try:
        head = [
            f"第{meta['chapter']}章 落库闸门拒收草稿",
            f"时间：{meta['created_at']}",
            f"字数：{meta['chars']}",
            "拒收原因：" + ("；".join(reasons) if reasons else "（未记录）"),
            "=" * 40,
            "",
        ]
        txt_path.write_text("\n".join(head) + (draft or ""), encoding="utf-8")
        json_path.write_text(
            json.dumps({**meta, "content": draft or ""}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _prune_rejected(d)
    except Exception:
        return {}
    return {"path": str(txt_path), "json_path": str(json_path), "meta": meta}


def _prune_rejected(d: Path) -> None:
    try:
        jsons = sorted(d.glob("*_拒收_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in jsons[REJECT_KEEP:]:
            old.unlink(missing_ok=True)
            old.with_suffix(".txt").unlink(missing_ok=True)
    except Exception:
        pass


def latest_rejected(proj_dir) -> dict | None:
    d = Path(proj_dir) / "story" / WORKING_DIR
    if not d.exists():
        return None
    try:
        jsons = list(d.glob("*_拒收_*.json"))
    except Exception:
        return None
    candidates = []
    for p in jsons:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            try:
                key = float(data.get("created_ts") or p.stat().st_mtime)
            except Exception:
                key = p.stat().st_mtime
            candidates.append((key, data))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def _working_path(proj_dir, chapter: int) -> Path:
    return _dir(proj_dir) / f"working_{int(chapter)}.json"


def save_working(proj_dir, chapter: int, draft: str, plan: dict | None = None, *, source: str = "writer") -> bool:
    """保存当前章未提交工作稿。返回是否写成功。"""
    if not (draft or "").strip():
        return False
    try:
        p = _working_path(proj_dir, chapter)
        data = {
            "chapter": int(chapter or 0),
            "source": source,
            "plan_hash": plan_hash(plan),
            "chars": len(draft or ""),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "content": draft,
        }
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:
        return False


def load_working(proj_dir, chapter: int, plan: dict | None = None) -> str | None:
    """读取工作稿；有 plan 时要求 plan_hash 一致，避免拿旧任务单的稿子套新任务单。"""
    try:
        p = _working_path(proj_dir, chapter)
        if not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        content = str(data.get("content") or "").strip()
        if len(content) < 100:
            return None
        if plan is not None:
            want = plan_hash(plan)
            got = str(data.get("plan_hash") or "")
            if want and got and got != want:
                return None
        return content
    except Exception:
        return None


def clear_working(proj_dir, chapter: int) -> None:
    try:
        _working_path(proj_dir, chapter).unlink(missing_ok=True)
    except Exception:
        pass


def add_rewrite_mark(proj_dir, chapter: int, downstream_count: int = 0) -> dict:
    """记录某章被重写；后续用于提示下游章节可能基于旧版本。"""
    p = Path(proj_dir) / "story" / "state" / "rewrite_marks.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        data = []
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                data = []
        if not isinstance(data, list):
            data = []
        mark = {
            "chapter": int(chapter or 0),
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "downstream_chapters": int(downstream_count or 0),
        }
        data = [m for m in data if int((m or {}).get("chapter") or 0) != int(chapter or 0)]
        data.append(mark)
        data.sort(key=lambda m: int((m or {}).get("chapter") or 0))
        p.write_text(json.dumps(data[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
        return mark
    except Exception:
        return {}
