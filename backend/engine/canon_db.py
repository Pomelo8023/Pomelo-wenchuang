# -*- coding: utf-8 -*-
"""灵云文创 · 结构化设定库（Story Bible 2.0）

旧版的 story_bible 只是 canon.json 里 100 条散装字符串，审计拿它做不了校验。
这里把设定拆成可查询的结构：人物 / 物品状态 / 地点 / 世界规则 / 时间线 / 伏笔，
并且提供两个"代码级"校验：角色名错字、已毁物品再次出现。

文件位置：projects/<项目>/story/state/bible.json
"""
import copy
import json
import re
from pathlib import Path

import config
from engine.llm import chat
from engine import character_guard as _cg
import diagnostics as _diag

EMPTY = {"chars": [], "items": [], "places": [], "rules": [],
         "timeline": [], "hooks": [], "facts": [], "updated": 0}


def _dir(project: str) -> Path:
    # 走 config.PROJECTS_DIR 而不是导入时的常量，测试/换盘符都能改到
    return config.PROJECTS_DIR / project / "story" / "state"


def _path(project: str) -> Path:
    return _dir(project) / "bible.json"


def load(project: str) -> dict:
    """读设定库；不存在则从 canon.json / 旧 story_bible 迁移一份"""
    p = _path(project)
    data = None
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = None
    if not isinstance(data, dict):
        data = _migrate_from_canon(project)
    b = copy.deepcopy(EMPTY)
    b.update({k: v for k, v in data.items() if k in EMPTY})
    for k in ("chars", "items", "places", "rules", "timeline", "hooks", "facts"):
        if not isinstance(b.get(k), list):
            b[k] = []
    # 同名人物合并（早期迁移与模型抽取可能各建了一条），保留有详情的那条
    merged = {}
    for c in b["chars"]:
        name = (c.get("name") or "").strip()
        if not name:
            continue
        cur = merged.get(name)
        if not cur:
            merged[name] = c
            continue
        for k2 in ("aliases", "progressions"):
            if isinstance(c.get(k2), list):
                cur[k2] = (cur.get(k2) or []) + c[k2]
        for k2 in ("realm", "state"):
            if isinstance(c.get(k2), list):
                cur[k2] = list(dict.fromkeys((cur.get(k2) or []) + c[k2]))
            elif c.get(k2) and not cur.get(k2):
                cur[k2] = c[k2]
        cur["first"] = min(cur.get("first") or 9999, c.get("first") or 9999)
        cur["last"] = max(cur.get("last") or 0, c.get("last") or 0)
    b["chars"] = list(merged.values())
    # 再按"职务称呼 ↔ 全名"合一次：赵总 与 赵天霸 是同一人，不能算两个
    b["chars"], _merge_log = _cg.collapse(b["chars"])
    return b


def _migrate_from_canon(project: str) -> dict:
    b = copy.deepcopy(EMPTY)
    canon_path = _dir(project) / "canon.json"
    if not canon_path.exists():
        return b
    try:
        canon = json.loads(canon_path.read_text(encoding="utf-8"))
    except Exception:
        return b
    sb = canon.get("story_bible") or {}
    b["facts"] = [f for f in (sb.get("facts") or []) if isinstance(f, str)][-100:]
    for key in ("world_setting", "power_system", "gold_finger"):
        v = (canon.get(key) or "").strip()
        if v:
            b["rules"].append(f"{key}：{v[:300]}")
    for key, name in (("protagonist_name", "主角"), ("protagonist_full", "主角")):
        v = (canon.get(key) or "").strip()
        if v:
            b["chars"].append({"name": v, "aliases": [], "realm": "", "state": "主角",
                               "first": 1, "last": 0})
            break
    return b


def save(project: str, bible: dict):
    p = _path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    bible["updated"] = int(bible.get("updated") or 0)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(bible, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def summarize(bible: dict) -> dict:
    return {
        "chars": len(bible.get("chars") or []),
        "items": len(bible.get("items") or []),
        "places": len(bible.get("places") or []),
        "rules": len(bible.get("rules") or []),
        "timeline": len(bible.get("timeline") or []),
        "hooks_open": len([h for h in (bible.get("hooks") or []) if not h.get("paid")]),
        "hooks_total": len(bible.get("hooks") or []),
        "facts": len(bible.get("facts") or []),
        "updated": bible.get("updated") or 0,
    }


def hydrate_from_db(project: str, bible: dict) -> dict:
    """把 SQLite 里真实生成出来的实体/世界扩展/伏笔补给 bible.json。

    bible.json 只在"设定库抽取"时写，靠引擎正常跑书时是空的；
    而 entities / world_extensions / foreshadow_contracts 每章都在写。
    这里做只读补全（不落盘），让"设定集"面板显示的是真实存量。
    """
    import sqlite3
    from config import get_project_db

    db = Path(get_project_db(project))
    if not db.exists():
        return bible
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except Exception:
        return bible

    def rows(sql, args=()):
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        except Exception:
            return []

    try:
        # 人物：DB 里的实体补进来，已有的同名条目保留详情
        have = {(c.get("name") or "").strip() for c in bible["chars"]}
        ents = rows("SELECT name,aliases,role_type,realm,state,first_chapter,last_chapter,archetype "
                    "FROM entities ORDER BY (role_type='protagonist') DESC, first_chapter ASC")
        for e in ents:
            nm = (e.get("name") or "").strip()
            if not nm:
                continue
            try:
                al = json.loads(e.get("aliases") or "[]")
            except Exception:
                al = []
            al = [a for a in al if isinstance(a, str)][:4]
            # DB 里也按"职务称呼 ↔ 全名"归一：否则赵总会被当作新角色补回来
            cur, _why = _cg.find_match(nm, bible["chars"])
            if cur is None and al:
                for a in al:
                    cur, _why = _cg.find_match(a, bible["chars"])
                    if cur:
                        break
            if cur is not None:
                if nm != (cur.get("name") or ""):
                    _cg.absorb(cur, nm, e.get("last_chapter") or 0, e.get("state") or "", e.get("archetype") or "")
                continue
            bible["chars"].append({
                "name": nm,
                "aliases": al,
                "realm": e.get("realm") or "",
                "state": e.get("state") or "",
                "first": e.get("first_chapter") or 0,
                "last": e.get("last_chapter") or 0,
                "progressions": [],
                "source": "db",
            })
            have.add(nm)

        # 地点 / 物品 / 势力 / 种族
        have_p = {(p.get("name") or "").strip() for p in bible["places"]}
        have_i = {(i.get("name") or "").strip() for i in bible["items"]}
        for w in rows("SELECT ext_type,name,description,first_chapter FROM world_extensions ORDER BY first_chapter ASC"):
            nm = (w.get("name") or "").strip()
            if not nm:
                continue
            if w.get("ext_type") == "items":
                if nm not in have_i:
                    bible["items"].append({"name": nm, "status": "存在",
                                           "first": w.get("first_chapter") or 0,
                                           "note": (w.get("description") or "")[:120]})
                    have_i.add(nm)
            elif w.get("ext_type") in ("locations", "factions", "races"):
                if nm not in have_p:
                    bible["places"].append({"name": nm, "kind": w.get("ext_type"),
                                            "first": w.get("first_chapter") or 0,
                                            "note": (w.get("description") or "")[:120]})
                    have_p.add(nm)

        # 伏笔：契约表就是真实账本（按摘要去重；同一条以库里的回收状态为准）
        by_desc = {(h.get("desc") or "").strip(): h for h in bible["hooks"]}
        for h in rows("SELECT id,plant_chapter,plant_summary,type,strength,status,"
                      "resolve_chapter,resolve_summary FROM foreshadow_contracts ORDER BY plant_chapter ASC"):
            desc = (h.get("plant_summary") or "").strip()[:120]
            if not desc:
                continue
            paid = (h.get("status") == "resolved") or bool(h.get("resolve_chapter"))
            cur = by_desc.get(desc)
            if cur is not None:
                # 关键：文件里可能是"待收"，库里已回收 —— 以库为准
                cur["paid"] = cur.get("paid") or paid
                cur["resolved"] = h.get("resolve_chapter") or cur.get("resolved") or 0
                if h.get("id"):
                    cur["id"] = h.get("id")
                continue
            item = {
                "id": h.get("id"),
                "planted": h.get("plant_chapter") or 0,
                "desc": desc,
                "type": h.get("type") or "悬念",
                "paid": paid,
                "resolved": h.get("resolve_chapter") or 0,
            }
            bible["hooks"].append(item)
            by_desc[desc] = item

        # 时间线：从事件表取重要事件（已有的按文本去重）
        have_t = {(t.get("text") or "").strip() for t in bible["timeline"]}
        for ev in rows("SELECT chapter,summary FROM events WHERE summary IS NOT NULL AND summary<>'' "
                       "ORDER BY chapter ASC"):
            txt = (ev.get("summary") or "").strip()[:80]
            if not txt or txt in have_t:
                continue
            bible["timeline"].append({"ch": ev.get("chapter") or 0, "text": txt})
            have_t.add(txt)
        bible["timeline"] = bible["timeline"][-400:]
    finally:
        try:
            conn.close()
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return bible


def absorb_pp(project: str, chapter: int, pp: dict) -> dict:
    """把本章后处理结果"零成本"归档进 bible.json（纯代码，不调 LLM）。

    以前设定库只有手动抽取才会长，跑完 50 章设定集还是空的。
    这里直接把 pp 里已有的人物状态变化 / 地点 / 物品 / 事件 / 新伏笔并进去，
    保证"写完就看得见"，需要更细的设定再用 /bible/extract 让模型补。
    """
    b = load(project)
    stats = {"chars": 0, "places": 0, "items": 0, "timeline": 0, "hooks": 0}

    known = {(c.get("name") or "").strip(): c for c in b["chars"] if (c.get("name") or "").strip()}
    for c in pp.get("characters") or []:
        if not isinstance(c, dict):
            continue
        nm = (c.get("name") or "").strip()
        if not nm:
            continue
        sc = (c.get("state_change") or "").strip()
        # 先按"同名/别名/职务称呼"找同一个人：赵总 和 赵天霸 必须合成一条
        cur, why = _cg.find_match(nm, b["chars"])
        if cur:
            _cg.absorb(cur, nm, chapter, sc, c.get("archetype") or "")
            known[(cur.get("name") or "").strip()] = cur
            if why and why != "同名":
                stats.setdefault("merged", 0)
                stats["merged"] += 1
            continue
        cur = {"name": nm, "aliases": [], "realm": "", "state": "",
               "first": chapter, "last": chapter, "progressions": []}
        b["chars"].append(cur)
        known[nm] = cur
        stats["chars"] += 1
        if sc:
            cur["progressions"] = [{"ch": chapter, "note": sc[:80]}]
            cur["state"] = sc[:40]
        if c.get("archetype"):
            cur["archetype"] = c["archetype"]

    we = pp.get("world_extension") or {}
    if isinstance(we, dict):
        for key, bucket in (("locations", "places"), ("factions", "places"), ("races", "places"),
                            ("items", "items")):
            have = {(x.get("name") or "").strip() for x in b[bucket]}
            for nm in we.get(key) or []:
                if not isinstance(nm, str):
                    continue
                nm = nm.strip()[:40]
                if not nm or nm in have:
                    continue
                b[bucket].append({"name": nm, "first": chapter, "note": ""})
                have.add(nm)
                stats[bucket] += 1

    have_t = {(t.get("text") or "").strip() for t in b["timeline"]}
    for ev in pp.get("events") or []:
        if not isinstance(ev, dict):
            continue
        txt = (ev.get("summary") or "").strip()[:80]
        if not txt or txt in have_t:
            continue
        b["timeline"].append({"ch": chapter, "text": txt})
        have_t.add(txt)
        stats["timeline"] += 1
    b["timeline"] = b["timeline"][-400:]

    have_h = {(h.get("desc") or "").strip() for h in b["hooks"]}
    for h in pp.get("new_foreshadows") or []:
        if not isinstance(h, dict):
            continue
        desc = (h.get("summary") or "").strip()[:120]
        if not desc or desc in have_h:
            continue
        b["hooks"].append({"planted": chapter, "desc": desc,
                           "type": h.get("type") or "悬念", "paid": False})
        have_h.add(desc)
        stats["hooks"] += 1

    # 本章回收的伏笔：把对应条目标记为已收（否则"未回收"会只增不减）
    for r in pp.get("resolved_foreshadows") or []:
        txt = (r.get("summary") if isinstance(r, dict) else r) or ""
        txt = str(txt).strip()
        if len(txt) < 4:
            continue
        for h in b["hooks"]:
            if h.get("paid"):
                continue
            d = (h.get("desc") or "").strip()
            if not d:
                continue
            if txt[:8] in d or d[:8] in txt:
                h["paid"] = True
                h["resolved"] = chapter
                break

    b["updated"] = chapter
    save(project, b)
    return stats


def prompt_block(bible: dict, chapter: int = 0) -> str:
    """给审计/写作用的紧凑设定摘要（控制在 1500 字内）"""
    chars = bible.get("chars") or []
    items = bible.get("items") or []
    rules = bible.get("rules") or []
    hooks = [h for h in (bible.get("hooks") or []) if not h.get("paid")]
    tl = (bible.get("timeline") or [])[-6:]

    def fmt_chars():
        rows = []
        for c in chars[:18]:
            bits = [c.get("name", "")]
            if c.get("aliases"):
                bits.append("别名" + "/".join(c["aliases"][:2]))
            if c.get("realm"):
                bits.append("境界" + str(c["realm"])[:20])
            if c.get("state") and c.get("state") != "主角":
                bits.append(str(c["state"])[:30])
            rows.append("｜".join(bits))
        return "；".join(rows) or "（未录入）"

    def fmt_items():
        rows = [f"{i.get('name')}({i.get('status', '存在')})" for i in items[:15]]
        return "；".join(rows) or "（未录入）"

    lines = [
        "【设定库·人物】" + fmt_chars(),
        "【设定库·物品状态】" + fmt_items(),
        "【设定库·世界规则】" + ("；".join(r[:60] for r in rules[:5]) or "（未录入）"),
        f"【设定库·未回收伏笔 {len(hooks)} 条】" + ("；".join((h.get("desc") or "")[:40] for h in hooks[:8]) or "无"),
    ]
    if tl:
        lines.append("【设定库·时间线】" + "；".join(
            f"第{t.get('ch')}章 " + (t.get("text") or (t.get("time") or "") + (t.get("event") or ""))[:40]
            for t in tl).rstrip())
    return "\n".join(lines)


# ===== 代码级校验 =====
def check_names(bible: dict, text: str) -> list:
    """角色名错字：正文里出现与已知人物名只差一个字的变体，且原名字没出现"""
    hits = []
    known = []
    for c in bible.get("chars") or []:
        for n in [c.get("name")] + list(c.get("aliases") or []):
            if n and 2 <= len(n) <= 4:
                known.append(n)
    if not known:
        return hits
    alias_hit = set()
    for c in bible.get("chars") or []:
        for a in (c.get("aliases") or []):
            if a and a in text:
                alias_hit.add(c.get("name"))
    for name in set(known):
        if name in text or name in alias_hit:
            continue
        for i in range(len(name)):
            pat = name[:i] + "." + name[i + 1:]
            for m in re.finditer(pat, text):
                cand = m.group(0)
                if cand and cand != name and 2 <= len(cand) <= 4 and _cn_name(cand) \
                        and not _has_stop(cand) and _name_context_ok(text, m.start(), m.end()):
                    ctx = text[max(0, m.start() - 12):m.end() + 8].replace("\n", " ")
                    hits.append({"name": name, "found": cand, "context": ctx})
                    break
            if len(hits) >= 3:
                return hits
    return hits


_STOP_CHARS = set("的如了是在就都也很和与把被让从向对将又还却并且而地得着过这那他她它我你上下中里外之其")


_NAME_MARKS = ("说", "道", "笑", "问", "答", "看", "望", "叹", "喝", "骂", "点头", "摇头",
               "皱眉", "伸手", "转身", "心里", "眼中", "低声", "沉声", "开口", "吩咐", "禀")


def _name_context_ok(text: str, s: int, e: int) -> bool:
    """人名的变体附近通常会跟说话/动作词；跟着"霉味""米"这种名词的多半是误报"""
    win = text[max(0, s - 6):min(len(text), e + 6)]
    return any(m in win for m in _NAME_MARKS)


def _has_stop(s: str) -> bool:
    """名字变体里混进虚词，多半是句子片段误报"""
    return any(ch in _STOP_CHARS for ch in s)


def _cn_name(s: str) -> bool:
    return bool(re.fullmatch(r'[\u4e00-\u9fa5]{2,4}', s))


def check_items(bible: dict, text: str) -> list:
    """已毁/已失去的物品再次被当作可用物品出现（附近没有"遗物/残骸/曾经"等说明）"""
    hits = []
    gone = [i for i in (bible.get("items") or []) if i.get("status") in ("已毁", "损毁", "丢失", "失去", "destroyed")]
    for it in gone:
        name = (it.get("name") or "").strip()
        if not name or name not in text:
            continue
        idx = text.find(name)
        ctx = text[max(0, idx - 25):idx + 25]
        if not any(w in ctx for w in ("遗物", "残骸", "曾经", "已毁", "碎片", "回忆", "梦见", "不再")):
            hits.append({"name": name, "status": it.get("status"), "context": ctx.replace("\n", " ")})
    return hits[:3]


# ===== 从章节提取增量 =====
PROMPT = """你是小说设定管理员。读完第{ch}章，把本章产生的【新设定/状态变化】抽成结构化数据。

【已有设定（不要重复录入，只记录变化）】
{existing}

【本章正文】
{text}

只输出 JSON：
{{
  "chars": [{{"name":"人物名","aliases":[],"realm":"境界或身份变化","state":"本章末状态一句话"}}],
  "items": [{{"name":"物品名","status":"存在|已毁|丢失","owner":"持有者"}}],
  "places": [{{"name":"地点名","note":"一句话"}}],
  "rules": ["本章确立的新世界规则，一句话"],
  "timeline": [{{"time":"故事内时间，如 建安十二年冬","event":"本章关键事件，20字内"}}],
  "hooks": [{{"desc":"本章埋下的新伏笔，20字内","paid":"若回收了旧伏笔，写旧伏笔描述，否则空"}}]
}}
只写确有变化的项，没有就返回空数组。直接输出 JSON，不要解释。"""


def extract_delta(project: str, chapter: int, text: str, bible: dict = None) -> dict:
    bible = bible or load(project)
    prompt = PROMPT.format(ch=chapter, existing=prompt_block(bible, chapter), text=text[:4000])
    raw = chat(messages=[{"role": "user", "content": prompt}], temperature=0.2,
               max_tokens=1200, fast=True, role="planner")
    return _parse(raw)


def _parse(raw: str) -> dict:
    if not raw:
        return {}
    t = raw.strip()
    if t.startswith("```"):
        t = re.sub(r'^```[a-zA-Z]*\n?', '', t)
        t = t.rsplit("```", 1)[0].strip()
    try:
        return json.loads(t)
    except Exception:
        i, j = t.find("{"), t.rfind("}")
        if i >= 0 and j > i:
            try:
                return json.loads(t[i:j + 1])
            except Exception:
                return {}
    return {}


def merge(bible: dict, chapter: int, delta: dict) -> dict:
    """把增量并进设定库（按名字去重、状态覆盖、计数）"""
    stats = {"chars": 0, "items": 0, "places": 0, "rules": 0, "timeline": 0, "hooks": 0}
    cmap = {c.get("name"): c for c in bible["chars"] if c.get("name")}
    for c in delta.get("chars") or []:
        name = (c.get("name") or "").strip()
        if not name:
            continue
        cur = cmap.get(name)
        if cur:
            for k in ("realm", "state"):
                if c.get(k):
                    if cur.get(k) != c[k]:
                        cur[k] = c[k]
                        cur.setdefault("progressions", []).append(
                            {"ch": chapter, "note": f"{k}→{c[k]}"[:40]})
                        stats["chars"] += 1
            cur["last"] = chapter
            if c.get("aliases"):
                cur["aliases"] = list(dict.fromkeys((cur.get("aliases") or []) + c["aliases"]))[:4]
        else:
            bible["chars"].append({"name": name, "aliases": c.get("aliases") or [],
                                   "realm": c.get("realm") or "", "state": c.get("state") or "",
                                   "first": chapter, "last": chapter,
                                   "progressions": [{"ch": chapter,
                                                     "note": (c.get("state") or "首次登场")[:40]}]})
            cmap[name] = bible["chars"][-1]
            stats["chars"] += 1

    imap = {i.get("name"): i for i in bible["items"] if i.get("name")}
    for it in delta.get("items") or []:
        name = (it.get("name") or "").strip()
        if not name:
            continue
        cur = imap.get(name)
        if cur:
            if it.get("status") and cur.get("status") != it["status"]:
                cur["status"] = it["status"]
                cur["chapter"] = chapter
                stats["items"] += 1
            if it.get("owner"):
                cur["owner"] = it["owner"]
        else:
            bible["items"].append({"name": name, "status": it.get("status") or "存在",
                                   "owner": it.get("owner") or "", "chapter": chapter})
            imap[name] = bible["items"][-1]
            stats["items"] += 1

    pmap = {p.get("name") for p in bible["places"] if p.get("name")}
    for pl in delta.get("places") or []:
        name = (pl.get("name") or "").strip()
        if name and name not in pmap:
            bible["places"].append({"name": name, "note": (pl.get("note") or "")[:40], "first": chapter})
            pmap.add(name)
            stats["places"] += 1

    for r in delta.get("rules") or []:
        r = (r or "").strip()
        if r and r not in bible["rules"]:
            bible["rules"].append(r[:120])
            stats["rules"] += 1

    for t in delta.get("timeline") or []:
        ev = (t.get("event") or "").strip()
        if ev:
            bible["timeline"].append({"ch": chapter, "time": (t.get("time") or "")[:24], "event": ev[:40]})
            stats["timeline"] += 1

    for h in delta.get("hooks") or []:
        desc = (h.get("desc") or "").strip()
        if desc:
            bible["hooks"].append({"desc": desc[:60], "planted": chapter, "paid": None})
            stats["hooks"] += 1
        paid = (h.get("paid") or "").strip()
        if paid:
            for old in bible["hooks"]:
                if not old.get("paid") and (paid[:8] in (old.get("desc") or "") or (old.get("desc") or "")[:8] in paid):
                    old["paid"] = chapter
                    stats["hooks"] += 1
                    break

    bible["timeline"] = bible["timeline"][-200:]
    bible["chars"] = bible["chars"][:120]
    bible["items"] = bible["items"][:120]
    bible["places"] = bible["places"][:120]
    bible["rules"] = bible["rules"][:80]
    bible["hooks"] = bible["hooks"][:120]
    bible["updated"] = chapter
    return stats
# ===== 提及索引 =====
def mentions(chapters, bible: dict) -> list:
    """统计每个角色（含别名）在全书的出场：次数 / 首末章 / 每章次数

    chapters: [(章号, 正文), ...]
    """
    out = []
    for c in bible.get("chars") or []:
        names = [n for n in [c.get("name")] + list(c.get("aliases") or []) if n]
        if not names:
            continue
        total, per = 0, []
        for ch, text in chapters:
            n = 0
            for nm in names:
                n += (text or "").count(nm)
            if n:
                per.append({"ch": ch, "n": n})
                total += n
        out.append({"name": c.get("name"), "aliases": c.get("aliases") or [],
                    "count": total, "first": per[0]["ch"] if per else 0,
                    "last": per[-1]["ch"] if per else 0, "per": per[-30:]})
    out.sort(key=lambda x: -x["count"])
    return out


# ===== 抽取结果待确认 =====
_GROUPS = ("chars", "items", "places", "rules", "timeline", "hooks")


def pending_items(delta: dict) -> list:
    """把模型抽出的增量摊平成可勾选的条目，id = 组:序号"""
    items = []
    for g in _GROUPS:
        for i, v in enumerate(delta.get(g) or []):
            if g == "rules":
                label = str(v)[:60]
                sub = "世界规则"
            elif g == "chars":
                label = (v.get("name") or "") + ("（" + (v.get("state") or "")[:16] + "）" if v.get("state") else "")
                sub = "人物"
            elif g == "items":
                label = (v.get("name") or "") + "（" + (v.get("status") or "存在") + "）"
                sub = "物品"
            elif g == "places":
                label = (v.get("name") or "")
                sub = "地点"
            elif g == "timeline":
                label = f"{v.get('time', '')} {v.get('event', '')}".strip()
                sub = "时间线"
            else:
                label = (v.get("desc") or "") + (f"（回收：{v.get('paid')}）" if v.get("paid") else "")
                sub = "伏笔"
            items.append({"id": f"{g}:{i}", "group": g, "kind": sub, "label": label[:80]})
    return items


def filter_delta(delta: dict, accept) -> dict:
    """只保留用户勾选的条目"""
    accept = set(accept or [])
    out = {}
    for g in _GROUPS:
        vals = delta.get(g) or []
        out[g] = [v for i, v in enumerate(vals) if f"{g}:{i}" in accept]
    return out


def extract_pending(project: str, chapter: int, text: str, bible: dict = None) -> dict:
    """只抽取不落库，返回 {delta, pending}"""
    delta = extract_delta(project, chapter, text, bible)
    return {"delta": delta, "pending": pending_items(delta)}