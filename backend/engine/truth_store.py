# -*- coding: utf-8 -*-
"""单一事实源：story/state/truth.json

同行（InkOS / StartDrafts / ainovel-cli）的共同底线：
- 每章之后只产生一份结构化状态记录；
- 每条状态都必须带“正文原句”作为证据，代码确认原句真的在正文里，才准写入；
- 章节正文和状态一起提交：先写 pending，SQLite 事务提交成功后再原子替换 truth.json；
  事务回滚/失败就丢弃 pending，绝不出现“正文没落库、状态先落库”。

现有 bible/characters/timeline/hooks 等旧文件保留作展示/兼容读取，但章节前情以本文件为准。
"""
from __future__ import annotations

import difflib
import json
import os
import re
from datetime import datetime
from pathlib import Path

TRUTH_NAME = "truth.json"
PENDING_NAME = "truth.pending.json"

_NORM_RE = re.compile(r"[\s，。！？、；：“”‘’\"'（）()…—\-·.,!?;:]+")
_SENT_SPLIT = re.compile(r"(?<=[。！？!?…])|\n+")


def _norm(s) -> str:
    return _NORM_RE.sub("", str(s or ""))


def _sentences(text: str) -> list[str]:
    out = []
    for raw in _SENT_SPLIT.split(text or ""):
        s = raw.strip()
        if 5 <= len(_norm(s)) <= 90:
            out.append(s)
    return out


def verify_quote(text: str, quote) -> str:
    """代码确认 quote 真的是正文里的一句（允许标点/空白差异）。"""
    q = str(quote or "").strip()
    if len(_norm(q)) < 4:
        return ""
    if _norm(q) in _norm(text):
        return q[:120]
    return ""


def best_quote(text: str, hint: str, prefer_words: list[str] | None = None) -> str:
    """从正文里挑出与 hint 最像的原文句，作为证据；找不到返回空串。

    摘要/事件是模型改写过的，不会和原句逐字相同，所以按“命中多少个摘要关键词（2 字切片）”
    来挑句子：命中 2 个以上即认为找到了支撑句；只命中 1 个短词则要求恰好是短摘要/带人物名。
    """
    h = _norm(hint)
    if len(h) < 3:
        return ""
    sents = _sentences(text)
    if not sents:
        return ""
    prefer = [p for p in (prefer_words or []) if p]
    grams = {h[i:i + 2] for i in range(max(0, len(h) - 1))}
    if not grams:
        return ""
    # 常见虚词切片不携带信息，避免“了一/这个”之类凑数命中
    stop = {"了一", "一个", "这个", "那个", "他的", "她的", "自己", "什么", "没有", "不是", "已经", "还是", "就是", "可以", "这样"}
    grams = {g for g in grams if g not in stop} or grams
    best, best_key = "", (0, 0.0)
    for s in sents:
        sn = _norm(s)
        matched = sum(1 for g in grams if g in sn)
        ratio = difflib.SequenceMatcher(None, h, sn).ratio()
        bonus = 1 if (prefer and any(p in s for p in prefer)) else 0
        key = (matched + bonus, ratio)
        if key > best_key:
            best, best_key = s, key
    matched, ratio = best_key
    need = 2 if len(grams) >= 4 else 1
    if prefer:
        need = max(1, need - 1)
    if matched < need and ratio < 0.45:
        return ""
    return best[:120]


def _state_dir(proj_dir) -> Path:
    d = Path(proj_dir) / "story" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _empty() -> dict:
    return {
        "version": 1,
        "updated_at": "",
        "chapters": [],
        "characters": {},
        "character_history": [],
        "facts": [],
        "timeline": [],
        "hooks": [],
    }


def load(proj_dir) -> dict:
    f = _state_dir(proj_dir) / TRUTH_NAME
    if not f.exists():
        return _empty()
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return _empty()
    base = _empty()
    if isinstance(data, dict):
        base.update(data)
    return base


def _write_json(path: Path, data: dict):
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def build_chapter_record(chapter: int, title: str, draft: str, pp: dict, *,
                         summary: str = "", handoff: dict | None = None,
                         story_delta: dict | None = None) -> dict:
    """从本章正文 + 后处理结果构造一条可核验的章节记录（不写盘）。"""
    dropped = []
    events = []
    for ev in (pp or {}).get("events") or []:
        if not isinstance(ev, dict):
            continue
        sm = str(ev.get("summary") or "").strip()
        if not sm:
            continue
        q = verify_quote(draft, ev.get("quote") or ev.get("evidence")) or best_quote(draft, sm)
        if not q:
            dropped.append(f"event:{sm[:20]}")
            continue
        events.append({
            "type": str(ev.get("type") or ""),
            "summary": sm[:120],
            "location": str(ev.get("location") or "")[:40],
            "elapsed": str(ev.get("elapsed") or "")[:40],
            "characters": [str(x) for x in (ev.get("characters") or []) if isinstance(x, str)][:5],
            "quote": q,
        })

    chars = []
    for c in (pp or {}).get("characters") or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        state = str(c.get("state_change") or "").strip()
        if not name or not state:
            continue
        q = (verify_quote(draft, c.get("quote") or c.get("evidence"))
             or best_quote(draft, state, prefer_words=[name]))
        if not q:
            dropped.append(f"char:{name}")
            continue
        chars.append({"name": name, "state": state[:120], "quote": q})

    facts = []
    for fact in (story_delta or {}).get("new_facts") or []:
        ft = str(fact or "").strip()
        if not ft:
            continue
        q = best_quote(draft, ft)
        if not q:
            dropped.append(f"fact:{ft[:20]}")
            continue
        facts.append({"text": ft[:120], "quote": q})

    hooks_new = []
    for h in (pp or {}).get("new_foreshadows") or []:
        if not isinstance(h, dict):
            continue
        sm = str(h.get("summary") or "").strip()
        if not sm:
            continue
        q = verify_quote(draft, h.get("quote") or h.get("evidence")) or best_quote(draft, sm)
        if not q:
            dropped.append(f"hook:{sm[:20]}")
            continue
        hooks_new.append({
            "summary": sm[:100],
            "type": str(h.get("type") or "悬念")[:12],
            "strength": str(h.get("strength") or "medium")[:10],
            "quote": q,
        })

    hooks_resolved = []
    for h in (pp or {}).get("resolved_foreshadows") or []:
        sm = str(h or "").strip()
        if not sm:
            continue
        q = best_quote(draft, sm)
        if not q:
            dropped.append(f"resolved:{sm[:20]}")
            continue
        hooks_resolved.append({"summary": sm[:100], "quote": q})

    return {
        "chapter": int(chapter),
        "title": str(title or "")[:60],
        "summary": str(summary or (pp or {}).get("summary") or "")[:300],
        "characters": chars,
        "events": events,
        "facts": facts,
        "hooks_new": hooks_new,
        "hooks_resolved": hooks_resolved,
        "handoff": handoff if isinstance(handoff, dict) else {},
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "dropped": dropped,
    }


def _overlap(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def apply_record(truth: dict, rec: dict) -> dict:
    """幂等合并：同一章重写时替换该章旧记录，不影响其他章。"""
    ch = int(rec.get("chapter") or 0)
    truth = truth or _empty()
    for k, v in _empty().items():
        truth.setdefault(k, v)

    truth["chapters"] = [c for c in truth.get("chapters") or [] if int(c.get("chapter") or 0) != ch]
    truth["chapters"].append({k: rec.get(k) for k in
                              ("chapter", "title", "summary", "handoff", "created_at")})
    truth["chapters"].sort(key=lambda c: int(c.get("chapter") or 0))

    truth["facts"] = [f for f in truth.get("facts") or [] if int(f.get("chapter") or 0) != ch]
    truth["facts"].extend({"chapter": ch, **f} for f in rec.get("facts") or [])

    truth["timeline"] = [e for e in truth.get("timeline") or [] if int(e.get("chapter") or 0) != ch]
    truth["timeline"].extend({"chapter": ch, **e} for e in rec.get("events") or [])

    truth["character_history"] = [h for h in truth.get("character_history") or []
                                  if int(h.get("chapter") or 0) != ch]
    truth["character_history"].extend({"chapter": ch, **c} for c in rec.get("characters") or [])
    truth["character_history"].sort(key=lambda h: (int(h.get("chapter") or 0), str(h.get("name") or "")))

    chars = dict(truth.get("characters") or {})
    for c in rec.get("characters") or []:
        name = c["name"]
        old = chars.get(name)
        # 只有“当前章 >= 旧记录章”才更新人物当前状态；回写旧章不覆盖新状态
        if not old or int(old.get("chapter") or 0) <= ch:
            chars[name] = {"state": c["state"], "quote": c["quote"], "chapter": ch}
    truth["characters"] = chars

    hooks = [h for h in truth.get("hooks") or []
             if not (int(h.get("plant_chapter") or 0) == ch or int(h.get("resolved_chapter") or 0) == ch)]
    for h in rec.get("hooks_new") or []:
        hooks.append({
            "id": f"h{ch}_{len(hooks) + 1}",
            "summary": h["summary"], "type": h.get("type", "悬念"),
            "strength": h.get("strength", "medium"),
            "plant_chapter": ch, "plant_quote": h["quote"], "status": "active",
        })
    for r in rec.get("hooks_resolved") or []:
        # 优先匹配最像的已有活跃伏笔；匹配不上就记成一条已回收记录，避免丢信息
        best_i, best_s = None, 0.0
        for i, h in enumerate(hooks):
            if h.get("status") != "active":
                continue
            s = _overlap(h.get("summary", ""), r["summary"])
            if s > best_s:
                best_i, best_s = i, s
        if best_i is not None and best_s >= 0.3:
            hooks[best_i].update({"status": "resolved", "resolved_chapter": ch,
                                  "resolve_summary": r["summary"], "resolve_quote": r["quote"]})
        else:
            hooks.append({"id": f"r{ch}_{len(hooks) + 1}", "summary": r["summary"],
                          "type": "回收", "strength": "medium", "plant_chapter": ch,
                          "resolved_chapter": ch, "resolve_quote": r["quote"], "status": "resolved"})
    truth["hooks"] = hooks
    truth["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return truth


def stage_chapter(proj_dir, chapter: int, title: str, draft: str, pp: dict, *,
                  summary: str = "", handoff: dict | None = None,
                  story_delta: dict | None = None) -> dict:
    """在 SQLite 提交前调用：校验证据 → 写 pending（不覆盖正式 truth.json）。"""
    truth = load(proj_dir)
    rec = build_chapter_record(chapter, title, draft, pp, summary=summary,
                               handoff=handoff, story_delta=story_delta)
    truth = apply_record(truth, rec)
    _write_json(_state_dir(proj_dir) / PENDING_NAME, truth)
    return {
        "ok": True,
        "staged": True,
        "counts": {
            "characters": len(rec["characters"]),
            "events": len(rec["events"]),
            "facts": len(rec["facts"]),
            "hooks_new": len(rec["hooks_new"]),
            "hooks_resolved": len(rec["hooks_resolved"]),
            "dropped": len(rec["dropped"]),
        },
        "dropped": rec["dropped"][:8],
    }


def commit_staged(proj_dir) -> bool:
    """SQLite 事务真正提交成功后调用：pending → truth.json 原子替换。"""
    d = _state_dir(proj_dir)
    pending, final = d / PENDING_NAME, d / TRUTH_NAME
    if not pending.exists():
        return False
    os.replace(pending, final)
    return True


def discard_staged(proj_dir):
    """SQLite 事务回滚/失败时调用：丢掉 pending，正式 truth 不变。"""
    p = _state_dir(proj_dir) / PENDING_NAME
    try:
        if p.exists():
            p.unlink()
    except Exception:
        pass


def context_block(proj_dir, chapter: int, max_chars: int = 720) -> str:
    """给写手看的“已核验前情”（按章记录 + 带证据），替代散落的旧状态块。"""
    truth = load(proj_dir)
    chapters = [c for c in truth.get("chapters") or [] if int(c.get("chapter") or 0) < int(chapter or 0)]
    if not chapters:
        return ""
    chars = truth.get("characters") or {}
    hooks = [h for h in truth.get("hooks") or [] if h.get("status") == "active"]
    lines = ["【已核验前情·单一事实源（只接住，不重写）】"]
    for c in chapters[-2:]:
        sm = str(c.get("summary") or "").strip()
        if sm:
            lines.append(f"第{c['chapter']}章：{sm[:130]}")
    for name, st in list(chars.items())[:6]:
        if int(st.get("chapter") or 0) < int(chapter or 0) and st.get("state"):
            lines.append(f"人物·{name}：{str(st['state'])[:60]}（原文：{str(st.get('quote') or '')[:32]}）")
    for h in hooks[:4]:
        lines.append(f"待回收·{str(h.get('summary') or '')[:50]}")
    out = "\n".join(lines)
    return out if len(out) <= max_chars else out[:max_chars].rstrip() + "…"


def _read_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def project_legacy(proj_dir) -> dict:
    """把旧展示文件 characters.json / hooks.json / timeline.json 全部从 truth.json 派生。

    这三个文件从“可写状态源”降级为只读投影：引擎不再直接往它们写，
    只在本章 truth 提交成功后调用本函数重建。bible.json（静态设定集）不在此列。
    """
    d = _state_dir(proj_dir)
    truth = load(proj_dir)
    hist = truth.get("character_history") or []
    cur = truth.get("characters") or {}

    # 1) characters.json
    old_chars = _read_json(d / "characters.json", {})
    if not isinstance(old_chars, dict):
        old_chars = {}
    names = []
    for h in hist:
        nm = str(h.get("name") or "").strip()
        if nm and nm not in names:
            names.append(nm)
    for nm in cur:
        if nm not in names:
            names.append(nm)
    new_chars = {}
    for nm in names:
        base = dict(old_chars.get(nm) or {})
        rows = [h for h in hist if h.get("name") == nm]
        if not rows:
            st = cur.get(nm) or {}
            rows = [{"chapter": st.get("chapter") or 0, "state": st.get("state") or ""}]
        rows = sorted(rows, key=lambda x: int(x.get("chapter") or 0))
        base.setdefault("first_appear", rows[0].get("chapter") or 1)
        base["state_changes"] = [{"chapter": int(r.get("chapter") or 0), "change": r.get("state") or ""}
                                 for r in rows]
        if rows and rows[-1].get("state"):
            base["state"] = rows[-1]["state"]
        base.setdefault("physical", "")
        base.setdefault("personality", "")
        base.setdefault("abilities", [])
        base.setdefault("speech_style", "")
        base.setdefault("knowledge", [])
        new_chars[nm] = base
    _write_json(d / "characters.json", new_chars)

    # 2) hooks.json
    old_hooks = _read_json(d / "hooks.json", {})
    if not isinstance(old_hooks, dict):
        old_hooks = {}
    new_hooks = {}
    for i, h in enumerate(truth.get("hooks") or []):
        hid = str(h.get("id") or f"hook_{i + 1}")
        src = old_hooks.get(hid) or {}
        item = {
            "plant_chapter": h.get("plant_chapter"),
            "summary": h.get("summary") or "",
            "type": h.get("type") or "悬念",
            "status": h.get("status") or "active",
            "created": src.get("created") or truth.get("updated_at") or "",
            "plant_quote": h.get("plant_quote") or "",
        }
        if h.get("resolved_chapter") is not None:
            item["resolve_chapter"] = h.get("resolved_chapter")
        if h.get("resolve_summary"):
            item["resolve_summary"] = h.get("resolve_summary")
        new_hooks[hid] = item
    _write_json(d / "hooks.json", new_hooks)

    # 3) timeline.json
    new_timeline = []
    for e in truth.get("timeline") or []:
        new_timeline.append({
            "chapter": e.get("chapter"),
            "type": e.get("type") or "unknown",
            "summary": e.get("summary") or "",
            "location": e.get("location") or "",
        })
    _write_json(d / "timeline.json", new_timeline)

    # 4) canon.json 里的故事圣经事实也由 truth.facts 派生（不再由 engine 直接追加）
    canon_f = d / "canon.json"
    if canon_f.exists():
        c = _read_json(canon_f, None)
        if isinstance(c, dict):
            sb = dict(c.get("story_bible") or {})
            facts_line, seen = [], set()
            for f in truth.get("facts") or []:
                line = f"[第{f.get('chapter')}章] {f.get('text') or ''}".strip()
                if line and line not in seen:
                    seen.add(line)
                    facts_line.append(line)
            sb["facts"] = facts_line[-100:]
            c["story_bible"] = sb
            _write_json(canon_f, c)
    return {"characters": len(new_chars), "hooks": len(new_hooks), "timeline": len(new_timeline)}


def backfill_truth(proj_dir, db_path=None, force: bool = False) -> dict:
    """老项目回填：从 SQLite chapters(content + commit_json) 重建 truth.json，再派生旧投影。
    默认不覆盖已有 truth.json（force=True 才重建）。"""
    import sqlite3
    proj = Path(proj_dir)
    d = _state_dir(proj)
    final = d / TRUTH_NAME
    if final.exists() and not force:
        proj_res = project_legacy(proj)
        return {"ok": True, "skipped": "truth.json 已存在，仅重建投影", **proj_res}
    db = Path(db_path) if db_path else (proj / "story.db")
    if not db.exists():
        cands = sorted(proj.glob("*.db"))
        if not cands:
            return {"ok": False, "error": "找不到 story.db"}
        db = cands[0]
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT chapter, title, content, summary, commit_json FROM chapters ORDER BY chapter"
    ).fetchall()
    truth = _empty()
    for r in rows:
        content = r["content"] or ""
        if not content.strip():
            continue
        try:
            pp = json.loads(r["commit_json"] or "{}")
        except Exception:
            pp = {}
        if not isinstance(pp, dict):
            pp = {}
        rec = build_chapter_record(
            int(r["chapter"]), r["title"] or "", content, pp,
            summary=r["summary"] or pp.get("summary") or "",
            handoff=pp.get("handoff"),
        )
        truth = apply_record(truth, rec)
    con.close()
    truth["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(final, truth)
    proj_res = project_legacy(proj)
    return {"ok": True, "chapters": len(truth.get("chapters") or []),
            "facts": len(truth.get("facts") or []), "characters": len(truth.get("characters") or {}),
            "hooks": len(truth.get("hooks") or []), **proj_res}


def verify_all(proj_dir, chapter_texts: dict[int, str] | None = None) -> dict:
    """测试/自检用：检查 truth 里每条证据是否真的存在于对应章正文。"""
    truth = load(proj_dir)
    texts = chapter_texts or {}
    bad = []
    for f in truth.get("facts") or []:
        t = texts.get(int(f.get("chapter") or 0))
        if t is not None and _norm(f.get("quote")) not in _norm(t):
            bad.append(f"fact:{f.get('text','')[:20]}")
    for c in truth.get("chapters") or []:
        for ev in truth.get("timeline") or []:
            if int(ev.get("chapter") or 0) != int(c.get("chapter") or 0):
                continue
            t = texts.get(int(c.get("chapter") or 0))
            if t is not None and _norm(ev.get("quote")) not in _norm(t):
                bad.append(f"event:{ev.get('summary','')[:20]}")
    return {"ok": not bad, "bad": bad, "chapters": len(truth.get("chapters") or [])}
if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    if len(args) >= 2 and args[0] in ("project", "backfill"):
        target = args[1]
        if args[0] == "project":
            print(json.dumps(project_legacy(target), ensure_ascii=False))
        else:
            print(json.dumps(backfill_truth(target, force="--force" in args), ensure_ascii=False))
    else:
        print("用法: python -m engine.truth_store project <项目目录> | backfill <项目目录> [--force]")
