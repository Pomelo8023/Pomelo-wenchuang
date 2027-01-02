# -*- coding: utf-8 -*-
"""设定变更回执：对比一次 truth 提交前后，告诉作者这一章到底改了什么。

只读对比 + 写一份回执文件（story/state/truth_diff.json），不改动 truth 本身，
因此不会干扰现有「SQLite 提交成功后再原子替换 truth.json」的单一事实源链路。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from engine import truth_store as ts

DIFF_NAME = "truth_diff.json"


def _empty() -> dict:
    return ts._empty()


def _brief_state(st) -> str:
    if isinstance(st, dict):
        return str(st.get("state") or "")
    return str(st or "")


def _chapters_map(truth):
    out = {}
    for c in (truth or {}).get("chapters") or []:
        if isinstance(c, dict):
            out[int(c.get("chapter") or 0)] = c
    return out


def diff_truth(before, after) -> dict:
    """返回结构化 diff：items 给 UI 逐条展示，counts 给摘要显示。"""
    before = before or _empty()
    after = after or _empty()
    items = []

    def add(kind, action, title, before_text="", after_text="", chapter=0):
        items.append({
            "type": kind, "action": action, "title": str(title or "")[:120],
            "before": str(before_text or "")[:240],
            "after": str(after_text or "")[:240],
            "chapter": int(chapter or 0),
        })

    # 1) 章节摘要 / 交接便条
    bc, ac = _chapters_map(before), _chapters_map(after)
    for ch in sorted(set(bc) | set(ac)):
        old, new = bc.get(ch), ac.get(ch)
        if old is None:
            add("chapter", "added", f"第{ch}章 {new.get('title') or ''}".strip(),
                after_text=(new.get("summary") or "")[:120], chapter=ch)
        elif new is None:
            add("chapter", "removed", f"第{ch}章 {old.get('title') or ''}".strip(),
                before_text=(old.get("summary") or "")[:120], chapter=ch)
        else:
            if (old.get("summary") or "") != (new.get("summary") or ""):
                add("chapter", "changed", f"第{ch}章摘要", old.get("summary"), new.get("summary"), ch)
            if (old.get("handoff") or {}) != (new.get("handoff") or {}):
                add("chapter", "changed", f"第{ch}章交接便条", "", "已更新章末交接便条", ch)

    # 2) 人物当前状态
    bchars = before.get("characters") or {}
    achars = after.get("characters") or {}
    for name in sorted(set(bchars) | set(achars)):
        old, new = bchars.get(name), achars.get(name)
        if old is None:
            add("character", "added", f"人物·{name}",
                after_text=f"{_brief_state(new)}（第{new.get('chapter') or '?'}章）",
                chapter=new.get("chapter") or 0)
        elif new is None:
            add("character", "removed", f"人物·{name}", before_text=_brief_state(old), chapter=0)
        elif _brief_state(old) != _brief_state(new) or int(old.get("chapter") or 0) != int(new.get("chapter") or 0):
            add("character", "changed", f"人物·{name}",
                before_text=_brief_state(old), after_text=_brief_state(new),
                chapter=new.get("chapter") or 0)
        # quote 变化也算变化（证据不同）
        elif (old.get("quote") or "") != (new.get("quote") or ""):
            add("character", "changed", f"人物·{name}·原文证据",
                before_text=old.get("quote"), after_text=new.get("quote"),
                chapter=new.get("chapter") or 0)

    # 2.5) 人物状态历史（重写旧章时当前人物状态可能没变，但该章的历史状态变了，也要显示）
    def _hist_map(truth):
        out = {}
        for h in (truth or {}).get("character_history") or []:
            if isinstance(h, dict) and h.get("name"):
                out[(int(h.get("chapter") or 0), str(h.get("name")))] = h
        return out
    bhist, ahist = _hist_map(before), _hist_map(after)
    for key in sorted(set(bhist) | set(ahist)):
        ch, name = key
        old, new = bhist.get(key), ahist.get(key)
        # 当前人物状态变化已在第 2 段展示过；这里只补当前状态块覆盖不到的历史记录
        if old is None:
            add("character", "added", f"人物历史·{name}·第{ch}章",
                after_text=_brief_state(new), chapter=ch)
        elif new is None:
            add("character", "removed", f"人物历史·{name}·第{ch}章",
                before_text=_brief_state(old), chapter=ch)
        elif _brief_state(old) != _brief_state(new):
            add("character", "changed", f"人物历史·{name}·第{ch}章",
                before_text=_brief_state(old), after_text=_brief_state(new), chapter=ch)

    # 2.8) 角色认知账本（按 章+角色+认知内容 判断增删）
    def _kn_key(k):
        return (int(k.get("chapter") or 0), str(k.get("character") or ""), str(k.get("fact") or ""))

    bkn = {_kn_key(k): k for k in (before.get("knowledge") or []) if isinstance(k, dict)}
    akn = {_kn_key(k): k for k in (after.get("knowledge") or []) if isinstance(k, dict)}
    for k in sorted(akn.keys() - bkn.keys()):
        add("knowledge", "added", f"认知·{k[1]}：{k[2][:50]}",
            after_text=(akn[k].get("quote") or "")[:100], chapter=k[0])
    for k in sorted(bkn.keys() - akn.keys()):
        add("knowledge", "removed", f"认知·{k[1]}：{k[2][:50]}",
            before_text=(bkn[k].get("quote") or "")[:100], chapter=k[0])

    # 3) 已核验事实（按 章+文本 判断增删）
    def _fact_key(f):
        return (int(f.get("chapter") or 0), str(f.get("text") or ""))

    bfacts = {_fact_key(f): f for f in (before.get("facts") or []) if isinstance(f, dict)}
    afacts = {_fact_key(f): f for f in (after.get("facts") or []) if isinstance(f, dict)}
    for k in sorted(afacts.keys() - bfacts.keys()):
        add("fact", "added", f"事实·{k[1][:60]}", after_text=(afacts[k].get("quote") or "")[:100], chapter=k[0])
    for k in sorted(bfacts.keys() - afacts.keys()):
        add("fact", "removed", f"事实·{k[1][:60]}", before_text=(bfacts[k].get("quote") or "")[:100], chapter=k[0])

    # 4) 时间线事件（按 章+摘要）
    def _ev_key(e):
        return (int(e.get("chapter") or 0), str(e.get("summary") or ""))

    bev = {_ev_key(e): e for e in (before.get("timeline") or []) if isinstance(e, dict)}
    aev = {_ev_key(e): e for e in (after.get("timeline") or []) if isinstance(e, dict)}
    for k in sorted(aev.keys() - bev.keys()):
        add("event", "added", f"事件·{k[1][:60]}", after_text=(aev[k].get("location") or "")[:60], chapter=k[0])
    for k in sorted(bev.keys() - aev.keys()):
        add("event", "removed", f"事件·{k[1][:60]}", before_text=(bev[k].get("location") or "")[:60], chapter=k[0])

    # 5) 伏笔：新增 / 回收 / 状态变化
    bhooks = {str(h.get("id") or f"i{i}"): h for i, h in enumerate(before.get("hooks") or []) if isinstance(h, dict)}
    ahooks = {str(h.get("id") or f"i{i}"): h for i, h in enumerate(after.get("hooks") or []) if isinstance(h, dict)}
    for hid, h in ahooks.items():
        old = bhooks.get(hid)
        if old is None:
            add("hook", "added", f"伏笔·{str(h.get('summary') or '')[:60]}",
                after_text=f"第{h.get('plant_chapter') or '?'}章埋下", chapter=h.get("plant_chapter") or 0)
            continue
        if old.get("status") != h.get("status"):
            if h.get("status") == "resolved":
                add("hook", "resolved", f"伏笔·{str(h.get('summary') or '')[:60]}",
                    before_text="待回收", after_text=f"第{h.get('resolved_chapter') or '?'}章回收",
                    chapter=h.get("resolved_chapter") or 0)
            else:
                add("hook", "changed", f"伏笔·{str(h.get('summary') or '')[:60]}",
                    before_text=old.get("status"), after_text=h.get("status"),
                    chapter=h.get("resolved_chapter") or h.get("plant_chapter") or 0)
        elif str(old.get("summary") or "") != str(h.get("summary") or ""):
            add("hook", "changed", f"伏笔·{str(h.get('summary') or '')[:60]}",
                before_text=old.get("summary"), after_text=h.get("summary"),
                chapter=h.get("plant_chapter") or 0)
        elif old.get("resolved_chapter") != h.get("resolved_chapter"):
            add("hook", "changed", f"伏笔·{str(h.get('summary') or '')[:60]}",
                before_text=old.get("resolved_chapter"), after_text=h.get("resolved_chapter"),
                chapter=h.get("resolved_chapter") or 0)
    for hid, h in bhooks.items():
        if hid not in ahooks:
            add("hook", "removed", f"伏笔·{str(h.get('summary') or '')[:60]}",
                before_text=str(h.get("status") or ""), chapter=h.get("plant_chapter") or 0)

    counts = {
        "chapters": sum(1 for i in items if i["type"] == "chapter"),
        "characters": sum(1 for i in items if i["type"] == "character"),
        "knowledge": sum(1 for i in items if i["type"] == "knowledge"),
        "facts": sum(1 for i in items if i["type"] == "fact"),
        "events": sum(1 for i in items if i["type"] == "event"),
        "hooks": sum(1 for i in items if i["type"] == "hook"),
        "total": len(items),
    }
    return {"counts": counts, "items": items[:80], "truncated": len(items) > 80}


def record_commit(proj_dir, before, after, chapter=None):
    """在 truth 提交成功后写入回执文件；任何异常都不应阻断提交。"""
    try:
        proj_dir = Path(proj_dir)
        d = proj_dir / "story" / "state"
        d.mkdir(parents=True, exist_ok=True)
        diff = diff_truth(before, after)
        ch = int(chapter or 0)
        if not ch:
            bc, ac = _chapters_map(before), _chapters_map(after)
            changed = [c for c in ac if c not in bc or (ac[c].get("summary") != bc.get(c, {}).get("summary"))
                       or (ac[c].get("title") != bc.get(c, {}).get("title"))]
            ch = max(changed) if changed else (max(ac) if ac else 0)
        record = {
            "chapter": ch,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "counts": diff["counts"],
            "items": diff["items"],
            "truncated": diff["truncated"],
            "confirmed": False,
            "confirmed_at": "",
            "note": "",
            "before_updated_at": (before or {}).get("updated_at") or "",
            "after_updated_at": (after or {}).get("updated_at") or "",
        }
        ts._write_json(d / DIFF_NAME, record)
        return record
    except Exception:
        return None


def load_latest(proj_dir) -> dict | None:
    f = Path(proj_dir) / "story" / "state" / DIFF_NAME
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def confirm(proj_dir, chapter: int = 0, note: str = "") -> dict | None:
    f = Path(proj_dir) / "story" / "state" / DIFF_NAME
    rec = load_latest(proj_dir)
    if not rec:
        return None
    if chapter and int(rec.get("chapter") or 0) != int(chapter):
        # 回执已被更新的一章替换：不把旧确认误标到新回执上
        return rec
    rec["confirmed"] = True
    rec["confirmed_at"] = datetime.now().isoformat(timespec="seconds")
    rec["note"] = str(note or "")[:200]
    ts._write_json(f, rec)
    return rec
