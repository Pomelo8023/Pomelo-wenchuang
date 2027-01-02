# -*- coding: utf-8 -*-
"""章节分支 What-if：给某一章写一个“如果……会怎样”的平行版本。

设计底线：
- 分支只落盘到 story/branches/chNNNN/<branch_id>.json，绝不改主线 chapters 表、正文 md、truth.json；
- 分支生成成功后才原子写文件（tmp + os.replace），并把创建/删除记录写进现有 edit_history 表；
- 写 edit_history 失败时回滚已写的分支文件，保持“要么都记上、要么都没有”；
- 默认主线写作、导出、备份完全不读取分支，不影响现有链路。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

import diagnostics as _diag
from database import crud

_ID_RE = re.compile(r"^br_\d{1,6}_[A-Za-z0-9_]{4,40}$")
_BRANCH_DIR = ("story", "branches")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _state_dir(proj_dir, chapter: int) -> Path:
    d = Path(proj_dir) / _BRANCH_DIR[0] / _BRANCH_DIR[1] / f"ch{int(chapter):04d}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read_json(path: Path, default=None):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return default


def _atomic_write(path: Path, data: dict):
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _sha(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _mainline(proj_dir, chapter: int) -> dict:
    pdir = Path(proj_dir)
    db = pdir / "story.db"
    if not db.exists():
        return {}
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT chapter,title,content,summary,word_count FROM chapters WHERE chapter=?",
                           (int(chapter),)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def _log_edit(proj_dir, branch_id: str, action: str, payload: dict):
    """把分支版本变更写入现有 edit_history（table_name=chapter_branch）。"""
    pdir = Path(proj_dir)
    db = pdir / "story.db"
    if not db.exists():
        return
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS edit_history ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, table_name TEXT NOT NULL, record_id TEXT NOT NULL, "
            "field_name TEXT NOT NULL, old_value TEXT, new_value TEXT, "
            "edited_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "INSERT INTO edit_history (table_name, record_id, field_name, old_value, new_value) "
            "VALUES (?, ?, ?, ?, ?)",
            ("chapter_branch", str(branch_id), str(action), "",
             json.dumps(payload, ensure_ascii=False)[:4000]),
        )
        conn.commit()
    finally:
        conn.close()


def _public(meta: dict, current_hash: str = "") -> dict:
    out = {k: meta.get(k) for k in (
        "id", "chapter", "title", "instruction", "words", "created_at",
        "model", "source", "base_title", "base_words", "base_hash",
        "acceptance", "summary",
    )}
    content = str(meta.get("content") or "")
    out["preview"] = content[:220]
    out["outdated"] = bool(current_hash and meta.get("base_hash") and meta.get("base_hash") != current_hash)
    return out


def _find_branch_file(proj_dir, branch_id: str) -> Path | None:
    bid = str(branch_id or "").strip()
    if not _ID_RE.match(bid):
        return None
    root = Path(proj_dir) / _BRANCH_DIR[0] / _BRANCH_DIR[1]
    if not root.exists():
        return None
    for f in root.glob(f"ch*/{bid}.json"):
        if f.is_file():
            return f
    return None


def create_branch_file(proj_dir, chapter: int, instruction: str, content: str,
                       title: str = "", *, model: str = "", summary: str = "",
                       acceptance: dict | None = None, source: str = "what_if") -> dict:
    """原子保存一个分支版本并记账；不改主线。返回包含正文的完整分支对象。"""
    pdir = Path(proj_dir)
    ch = int(chapter)
    if ch <= 0:
        raise ValueError("章号必须大于 0")
    text = str(content or "").strip()
    if not text:
        raise ValueError("分支正文不能为空")
    ins = str(instruction or "").strip()[:500]
    main = _mainline(pdir, ch)
    if not main or not str(main.get("content") or "").strip():
        raise ValueError(f"第{ch}章主线还没有正文，不能基于它创建分支")
    now = time.time()
    bid = f"br_{ch}_{int(now)}_{uuid.uuid4().hex[:6]}"
    clean_title = str(title or "").strip()[:60] or f"What-if：{ins[:18] or '另一种走向'}"
    meta = {
        "id": bid,
        "chapter": ch,
        "title": clean_title,
        "instruction": ins,
        "content": text,
        "words": len(re.sub(r"\s", "", text)),
        "created_at": _now(),
        "model": str(model or ""),
        "source": source,
        "base_title": str(main.get("title") or ""),
        "base_words": int(main.get("word_count") or len(re.sub(r"\s", "", str(main.get("content") or "")))),
        "base_hash": _sha(str(main.get("content") or "")),
        "summary": str(summary or "")[:300],
        "acceptance": acceptance if isinstance(acceptance, dict) else None,
    }
    path = _state_dir(pdir, ch) / f"{bid}.json"
    _atomic_write(path, meta)
    try:
        _log_edit(pdir, bid, "created", {
            "id": bid, "chapter": ch, "title": clean_title,
            "words": meta["words"], "instruction": ins, "base_hash": meta["base_hash"],
        })
    except Exception:
        # edit_history 写失败则回滚分支文件，保持“要么都记上、要么都没有”
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    return meta


def list_branches(proj_dir, chapter: int = 0) -> list[dict]:
    """列出某章（chapter=0 为全书）分支版本，按创建时间倒序；含主线是否已变更标记。"""
    pdir = Path(proj_dir)
    root = pdir / _BRANCH_DIR[0] / _BRANCH_DIR[1]
    if not root.exists():
        return []
    files = []
    if chapter and int(chapter) > 0:
        files = list((root / f"ch{int(chapter):04d}").glob("br_*.json")) if (root / f"ch{int(chapter):04d}").exists() else []
    else:
        files = list(root.glob("ch*/br_*.json"))
    out, hash_cache = [], {}
    for f in files:
        data = _read_json(f)
        if not isinstance(data, dict) or not data.get("id"):
            continue
        ch = int(data.get("chapter") or 0)
        if ch not in hash_cache:
            m = _mainline(pdir, ch)
            hash_cache[ch] = _sha(str(m.get("content") or "")) if m else ""
        out.append(_public(data, hash_cache[ch]))
    out.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return out


def get_branch(proj_dir, branch_id: str) -> dict | None:
    f = _find_branch_file(proj_dir, branch_id)
    if not f:
        return None
    data = _read_json(f)
    return data if isinstance(data, dict) and data.get("id") else None


def get_branch_with_mainline(proj_dir, branch_id: str) -> dict | None:
    """分支详情 + 当前主线对照；用于前端“查看/对比”，只读。"""
    branch = get_branch(proj_dir, branch_id)
    if not branch:
        return None
    main = _mainline(proj_dir, int(branch.get("chapter") or 0))
    return {
        "ok": True,
        "branch": branch,
        "mainline": {
            "chapter": int(main.get("chapter") or branch.get("chapter") or 0),
            "title": str(main.get("title") or branch.get("base_title") or ""),
            "content": str(main.get("content") or ""),
            "words": int(main.get("word_count") or len(re.sub(r"\s", "", str(main.get("content") or "")))),
            "outdated": bool(main and _sha(str(main.get("content") or "")) != str(branch.get("base_hash") or "")),
        },
    }


def delete_branch(proj_dir, branch_id: str) -> bool:
    f = _find_branch_file(proj_dir, branch_id)
    if not f:
        return False
    data = _read_json(f) or {}
    tmp = f.with_suffix(".deleting")
    os.replace(f, tmp)
    try:
        _log_edit(proj_dir, str(data.get("id") or branch_id), "deleted", {
            "id": data.get("id") or branch_id, "chapter": int(data.get("chapter") or 0),
            "title": data.get("title") or "",
        })
    except Exception:
        try:
            os.replace(tmp, f)
        except Exception:
            pass
        raise
    try:
        tmp.unlink(missing_ok=True)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return True


def generate_branch(proj_dir, chapter: int, instruction: str, title: str = "") -> dict:
    """调用写手模型生成一个分支版本；只读主线/设定，成功后才落盘分支文件。"""
    pdir = Path(proj_dir)
    ch = int(chapter)
    ins = str(instruction or "").strip()
    if ch <= 0:
        raise ValueError("章号不合法")
    if not ins:
        raise ValueError("先写清楚 What-if 假设，例如：如果林砚没有拿到账本")
    if len(ins) > 500:
        ins = ins[:500]
    main = _mainline(pdir, ch)
    if not main or not str(main.get("content") or "").strip():
        raise ValueError(f"第{ch}章主线还没有正文，不能基于它生成分支")

    from engine import acceptance as _acceptance
    from engine import context, plan_store, writer
    from engine import length_guard, text_sanitize
    from engine.truth import TruthFile

    canon = {}
    try:
        canon = TruthFile(pdir).get_canon() or {}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    db = pdir / "story.db"
    conn = crud.get_conn(db)
    try:
        try:
            pr = crud.get_progress(conn) or {}
        except Exception:
            pr = {}
        total = int(pr.get("total_chapters") or canon.get("total_chapters") or 100)
        try:
            plan = plan_store.get_plan(pdir, ch) or None
        except Exception:
            plan = None
        try:
            base_brief = context.build_task_brief(conn, ch, total, beat=plan or {}, proj_dir=pdir, plan=plan)
        except Exception:
            base_brief = ""
    finally:
        conn.close()

    tlo, thi = length_guard.target_of(canon)
    lo, hi = length_guard.range_of(canon)
    per = length_guard.per_of(canon)
    main_excerpt = str(main.get("content") or "")[:1200]
    branch_brief = (base_brief or f"【书名】《{canon.get('title') or pdir.name}》\n当前写第{ch}章") + f"""

【What-if 分支写作任务·最高优先级】
分支假设：{ins}
这是第{ch}章的另一种走向，只写分支版本：不修改主线正文，不修改设定事实源。
写作要求：
1. 沿用同一人物、世界观与截至本章前的已核验前情；角色只能运用自己已经知道的信息。
2. 从“{ins}”出发写出与主线不同的因果走向，不要照抄下面主线原文，也不要提及“主线/分支/What-if”这些词。
3. 只输出本章正文，不要解释，不要写章节标题行。

【主线第{ch}章原文·只用于了解起点，避免照抄，不是必须遵守的剧情】
{main_excerpt}
"""
    text = writer.write_chapter(
        branch_brief,
        words_per=per, words_min=str(tlo), words_max=str(thi),
        chapter=ch, style=canon.get("style", "自动"),
        forbidden_words=canon.get("forbidden_words", "") or "",
        must_include=canon.get("must_include", "") or "",
        role="writer",
    )
    try:
        san = text_sanitize.sanitize(text or "")
        if san.get("text"):
            text = san["text"]
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    text = str(text or "").strip()
    if not text:
        raise RuntimeError("模型没有返回分支正文，请稍后再试")
    acc = None
    try:
        raw_acc = _acceptance.check(text, lo, hi)
        acc = {
            "pass": bool(raw_acc.get("pass")),
            "score": int(raw_acc.get("score") or 0),
            "total": int(raw_acc.get("total") or 0),
            "fails": [str(d.get("label") or d.get("key")) for d in (raw_acc.get("dims") or []) if not d.get("ok")][:6],
        }
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    model = ""
    try:
        keys = crud.load_keys() or {}
        model = str(keys.get("MODEL1") or "")
    except Exception:
        model = ""
    return create_branch_file(
        pdir, ch, ins, text, title=title, model=model,
        summary=str(text.replace("\n", " ")[:160]), acceptance=acc,
    )
