# -*- coding: utf-8 -*-
"""全书深扫（Whole-Manuscript Deep Scan）

单章审计看不到的东西都在这里：跨章矛盾、被丢下的角色、未回收伏笔、
时间线倒挂、名字变体、已毁物品复用。

两层：
1. 代码层（不花模型、秒出）：伏笔悬置 / 角色长期消失 / 名字变体 / 物品复用 / 字数异常
2. 模型层（一次调用 + 逐条核对）：把全书逐章提要给模型找跨章冲突，
   每条必须给出两章的原文引句，引句在正文里找不到就地丢弃，不写入结果。

结果落盘：projects/<项目>/story/state/booksweep.json
"""
import json
import re
import time
from pathlib import Path

import config
from config import get_project_db
from database import crud
from engine import canon_db
from engine.llm import chat

MAX_ISSUES = 8


def _state_dir(project: str) -> Path:
    return Path(config.PROJECTS_DIR) / project / "story" / "state"


def saved(project: str) -> dict:
    p = _state_dir(project) / "booksweep.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(project: str, data: dict):
    p = _state_dir(project)
    p.mkdir(parents=True, exist_ok=True)
    (p / "booksweep.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _load_chapters(project: str) -> list:
    conn = crud.get_conn(get_project_db(project))
    rows = crud.list_chapters_full(conn)
    conn.close()
    return [r for r in rows if (r.get("content") or "").strip()]


# ==================== 代码层 ====================
def code_checks(rows: list, bible: dict) -> list:
    issues = []
    nums = [r.get("chapter") or 0 for r in rows]
    if not nums:
        return issues
    last_ch = max(nums)

    # 1. 伏笔悬置
    for h in bible.get("hooks") or []:
        if h.get("paid"):
            continue
        planted = h.get("planted") or 0
        if planted and last_ch - planted >= 10:
            issues.append({"kind": "伏笔", "level": "warn",
                           "where": f"第{planted}章",
                           "text": f"伏笔「{(h.get('desc') or '')[:30]}」埋了 {last_ch - planted} 章仍未回收",
                           "hint": "要么在后面回收，要么明确它是长线伏笔"})

    # 2. 角色长期消失
    chapters = [(r.get("chapter") or 0, r.get("content") or "") for r in rows]
    mts = canon_db.mentions(chapters, bible)
    for m in mts:
        if m["count"] == 0:
            issues.append({"kind": "人物", "level": "warn", "where": "全书",
                           "text": f"{m['name']}：全书记录里有、正文里一次都没出现",
                           "hint": "设定库里是幽灵条目，删掉或补齐出场"})
        elif m["last"] and last_ch - m["last"] >= 15 and m["first"] <= last_ch - 15:
            issues.append({"kind": "人物", "level": "warn", "where": f"最后一次在第{m['last']}章",
                           "text": f"{m['name']} 已连续 {last_ch - m['last']} 章没露面",
                           "hint": "有戏份就补，没戏份就交代去向，别让读者忘了他存在"})

    # 3. 名字变体 / 4. 已毁物品复用（逐章）
    for r in rows:
        text = r.get("content") or ""
        for hit in canon_db.check_names(bible, text):
            issues.append({"kind": "名字", "level": "warn",
                           "where": f"第{r.get('chapter')}章",
                           "text": f"疑似把「{hit['name']}」写成了「{hit['found']}」",
                           "hint": f"原文：…{hit.get('context', '')[:40]}…"})
        for hit in canon_db.check_items(bible, text):
            issues.append({"kind": "物品", "level": "warn",
                           "where": f"第{r.get('chapter')}章",
                           "text": f"「{hit['name']}」状态是{str(hit.get('status') or '').lstrip('已')}，这里又被正常使用",
                           "hint": f"原文：…{hit.get('context', '')[:40]}…"})

    # 5. 字数异常
    lens = [len(r.get("content") or "") for r in rows]
    if lens:
        avg = sum(lens) / len(lens)
        for r, n in zip(rows, lens):
            if n < max(1200, avg * 0.45):
                issues.append({"kind": "篇幅", "level": "warn",
                               "where": f"第{r.get('chapter')}章",
                               "text": f"只有 {n} 字，明显短于全书均值 {int(avg)}",
                               "hint": "读者会以为这章是凑数的"})
            elif n > avg * 2.2 and n > 6000:
                issues.append({"kind": "篇幅", "level": "warn",
                               "where": f"第{r.get('chapter')}章",
                               "text": f"{n} 字，是全书均值 {int(avg)} 的 {n / avg:.1f} 倍",
                               "hint": "考虑拆章，长章在手机上滑不完"})
    return issues


# ==================== 模型层 ====================
PROMPT = """你是长篇连载的连续性质检编辑。下面是一本共{n}章小说的设定库和逐章提要。

任务：只找【跨章】层面的硬矛盾，包括：
- 设定被推翻（人物身份/能力/关系/生死前后不一致）
- 时间线倒挂或重复（同一段时间被写成两件事，事件顺序与章号冲突）
- 伏笔断线（埋了不收、或回收了却没埋过）
- 世界规则被违反（规则写死了，后面又轻轻绕过）
- 关键物品状态不符（毁了又完好、送人了又在自己手里）

不要报告文笔、节奏、错别字、单章内部小问题——那些已经有单章审计。

【设定库】
{bible}

【逐章提要】
{digest}

输出 JSON 数组，最多 {maxn} 条，按严重程度排序；没有就输出 []：
[{{"type":"设定|时间线|人物|伏笔|规则|物品",
   "a_ch":12,"a_quote":"第12章原文连续片段，20-40字，必须原文照抄",
   "b_ch":61,"b_quote":"第61章原文连续片段，20-40字，必须原文照抄",
   "why":"两者为什么冲突，一句话",
   "fix":"建议怎么改，一句话"}}]
引句必须能在对应章节正文里逐字找到，找不到会被系统直接丢弃。直接输出 JSON。"""


def _norm(s: str) -> str:
    return re.sub(r"[\s，。！？、；：“”‘’（）《》…—\-\.,!?;:\"'()]+", "", s or "")


def _verify(rows_map: dict, iss: dict) -> bool:
    """引句必须真的在两章正文里；两章不能是同一章"""
    a, b = iss.get("a_ch"), iss.get("b_ch")
    qa, qb = iss.get("a_quote") or "", iss.get("b_quote") or ""
    if not a or not b or a == b or len(qa) < 8 or len(qb) < 8:
        return False
    ta, tb = rows_map.get(a) or "", rows_map.get(b) or ""
    return _contains(ta, qa) and _contains(tb, qb)


def _contains(text: str, quote: str) -> bool:
    """整句命中最好；容忍首尾小差异，只要引句里有连续 10 字能在正文找到"""
    nt, nq = _norm(text), _norm(quote)
    if not nq:
        return False
    if nq in nt:
        return True
    n = min(10, len(nq))
    for i in range(0, len(nq) - n + 1):
        if nq[i:i + n] in nt:
            return True
    return False


def _parse_list(raw: str) -> list:
    if not raw:
        return []
    t = raw.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = t.rsplit("```", 1)[0].strip()
    i, j = t.find("["), t.rfind("]")
    if i < 0 or j <= i:
        return []
    try:
        data = json.loads(t[i:j + 1])
        return data if isinstance(data, list) else []
    except Exception:
        return []


def llm_scan(rows: list, bible: dict) -> dict:
    digest = []
    for r in rows:
        ch = r.get("chapter") or 0
        body = (r.get("summary") or "").strip()
        if not body:
            text = (r.get("content") or "").replace("\n", "")
            body = text[:110] + ("…" + text[-60:] if len(text) > 170 else "")
        digest.append(f"第{ch}章 {(r.get('title') or '').strip()}：{body[:150]}")
    prompt = PROMPT.format(n=len(rows), bible=canon_db.prompt_block(bible, 0),
                           digest="\n".join(digest), maxn=MAX_ISSUES)
    items, raw = [], ""
    for _ in range(2):
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.15, max_tokens=2200, role="judge")
        items = _parse_list(raw)
        if items:
            break
    rows_map = {r.get("chapter") or 0: r.get("content") or "" for r in rows}
    kept, dropped = [], 0
    for it in items:
        if not isinstance(it, dict):
            continue
        if _verify(rows_map, it):
            kept.append({"kind": it.get("type") or "矛盾", "level": "fail",
                         "where": f"第{it.get('a_ch')}章 ↔ 第{it.get('b_ch')}章",
                         "text": (it.get("why") or "")[:120],
                         "hint": f"原文：「{it.get('a_quote')}」／「{it.get('b_quote')}」；改法：{it.get('fix') or '—'}",
                         "a_ch": it.get("a_ch"), "b_ch": it.get("b_ch")})
        else:
            dropped += 1
        if len(kept) >= MAX_ISSUES:
            break
    return {"issues": kept, "dropped": dropped, "raw_count": len(items)}


# ==================== 入口 ====================
def run(project: str, start: int = 0, end: int = 0) -> dict:
    rows = _load_chapters(project)
    if start:
        rows = [r for r in rows if (r.get("chapter") or 0) >= start]
    if end:
        rows = [r for r in rows if (r.get("chapter") or 0) <= end]
    if not rows:
        return {"ok": False, "error": "没有可扫描的章节"}

    bible = canon_db.load(project)
    t0 = time.time()
    code = code_checks(rows, bible)
    try:
        deep = llm_scan(rows, bible)
        err = ""
    except Exception as e:
        deep, err = {"issues": [], "dropped": 0, "raw_count": 0}, str(e)

    issues = deep["issues"] + code
    order = {"fail": 0, "warn": 1}
    issues.sort(key=lambda x: order.get(x.get("level"), 2))
    data = {
        "ok": True,
        "error": err,
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "cost_seconds": int(time.time() - t0),
        "chapters": len(rows),
        "range": [rows[0].get("chapter"), rows[-1].get("chapter")],
        "issues": issues[:40],
        "stats": {"fail": len([i for i in issues if i.get("level") == "fail"]),
                  "warn": len([i for i in issues if i.get("level") == "warn"]),
                  "raw": deep.get("raw_count", 0),
                  "dropped": deep.get("dropped", 0)},
    }
    _save(project, data)
    return data

# ==================== 伏笔台账 ====================
def ledger(project: str) -> dict:
    """把设定库里的伏笔摊成一张账：埋在哪、收没收、隔了多久"""
    bible = canon_db.load(project)
    rows = _load_chapters(project)
    last_ch = max([r.get("chapter") or 0 for r in rows], default=0)
    items = []
    for h in bible.get("hooks") or []:
        desc = (h.get("desc") or "").strip()
        if not desc:
            continue
        planted = h.get("planted") or 0
        paid = h.get("paid")
        if paid:
            span = paid - planted
            if span <= 1:
                level, note = "warn", "埋下就收，读者还没开始在意"
            elif span >= 40:
                level, note = "info", f"隔了 {span} 章才回收，回收前最好补一次提醒"
            else:
                level, note = "ok", f"第{planted}章埋，第{paid}章收，间隔 {span} 章"
            status = "已回收"
        else:
            span = last_ch - planted if planted else 0
            if span >= 25:
                level, note = "fail", f"埋了 {span} 章还没收，读者早忘了"
            elif span >= 10:
                level, note = "warn", f"已悬置 {span} 章"
            else:
                level, note = "ok", f"埋下 {span} 章，正常发酵中"
            status = "未回收"
        if planted and paid and paid < planted:
            level, note = "fail", "回收章节早于埋设章节，数据反了"
        items.append({"desc": desc, "planted": planted, "paid": paid or 0,
                      "status": status, "span": span, "level": level, "note": note})
    open_n = len([i for i in items if i["status"] == "未回收"])
    stale = len([i for i in items if i["level"] == "fail"])
    items.sort(key=lambda x: (x["level"] != "fail", x["level"] != "warn", -x["span"]))
    return {"ok": True, "chapters": last_ch, "items": items,
            "stats": {"total": len(items), "open": open_n,
                      "closed": len(items) - open_n, "stale": stale}}