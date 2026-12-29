# -*- coding: utf-8 -*-
"""灵云文创 · Reflector 层：模型只提议，代码来裁决

问题：后处理和故事圣经都是"模型一次输出一大坨 JSON，代码直接往库里灌"。
模型多给一个字段、少给一个字段、strength 给个 300、人物名给个空串，
都会原样落库，久了 canon 和正文就对不上。

做法（抄 InkOS 的 Reflector 思路）：
1. 模型只输出 delta —— 本章"新增了什么"，不输出全量状态；
2. 代码层做 schema 校验 + 白名单 + 范围钳制 + 去重，非法项直接丢弃；
3. 只有校验过的 delta 才允许写库，原始输出永不直接落盘。

所有函数都是纯函数，不碰数据库，方便单测。
"""
from __future__ import annotations

import re

# ===== 白名单与上限 =====
ARCHETYPES = {"family", "warrior", "sage", "noble", "creature", "divine",
              "demon", "female", "mysterious", "faction", "npc"}
EVENT_TYPES = {"fight", "dialogue", "discovery", "transition"}
FS_TYPES = {"悬念", "情感", "爽点", "世界观"}
FS_STRENGTH = {"strong", "medium", "weak"}
FS_LIFECYCLE = {"immediate", "near-term", "mid-arc", "slow-burn", "endgame"}
# 关系类型白名单：只收明确的语义标签，防止模型自由发挥（书里实际用到 enemy/friend/neutral/family/mentor）
REL_TYPES = {"enemy", "friend", "neutral", "family", "lover", "mentor",
             "ally", "rival", "superior", "subordinate", "partner",
             "stranger", "student", "crush"}
WORLD_KEYS = ("locations", "factions", "races", "items")

SCORE_KEYS = (
    "satisfaction", "pacing", "hook_strength", "characterization",
    "conflict_escalation", "ai_tone", "consistency", "show_dont_tell",
    "genre_consistency", "dialogue_quality", "scene_vividness",
    "information_density", "foreshadow_recovery", "world_building",
    "originality", "sensory_richness", "character_balance",
    "dialogue_distinctiveness", "tone_consistency", "emotional_investment",
    "structure_completeness", "outline_alignment",
)

MAX_CHARACTERS = 12
MAX_EVENTS = 8
MAX_NEW_FS = 6
MAX_RESOLVED_FS = 8
MAX_ROMANCE = 6
MAX_WORLD_ITEMS = 8
MAX_FACTS = 8
MAX_RELATIONS = 8


def _text(v, limit=200):
    """把任意值安全转成干净字符串（模型爱把字符串包成 dict）"""
    if v is None:
        return ""
    if isinstance(v, str):
        s = v.strip()
    elif isinstance(v, (int, float)):
        s = str(v)
    elif isinstance(v, dict):
        s = ""
        for k in ("内容", "content", "summary", "text", "name", "value"):
            if k in v and isinstance(v[k], (str, int, float)):
                s = str(v[k]).strip()
                break
        if not s:
            s = str(v)
    elif isinstance(v, (list, tuple)):
        s = "、".join(_text(x, 40) for x in v[:5])
    else:
        s = str(v)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _num(v, default=None, lo=None, hi=None):
    try:
        if isinstance(v, str):
            v = re.sub(r"[^\d.\-]", "", v) or default
        n = float(v)
    except (TypeError, ValueError):
        return default
    if n != n:  # NaN
        return default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return int(round(n)) if n == int(n) else round(n, 1)


def _list(v, limit):
    if isinstance(v, (list, tuple)):
        return list(v)[:limit]
    if v in (None, "", {}):
        return []
    return [v]


def _dedupe(items, key):
    seen, out = set(), []
    for it in items:
        k = key(it)
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


def _overlap(a: str, b: str, n: int = 8) -> bool:
    """前缀/片段重合判重：做两三字判重的粗版，够用且零成本"""
    a, b = (a or "").strip(), (b or "").strip()
    if not a or not b:
        return False
    if len(a) < n or len(b) < n:
        return a[:4] == b[:4] or a in b or b in a
    grams = {a[i:i + n] for i in range(len(a) - n + 1)}
    return any(g in b for g in grams)


# ===== 后处理结果整形 =====
def normalize_pp(pp: dict, chapter: int = 0) -> tuple[dict, dict]:
    """校验并整形 postprocess 的返回。返回 (clean_pp, report)。

    非法项不报错、不阻断，只丢弃并计数——写作流程不能因为一个坏字段停摆。
    """
    report = {"dropped": 0, "clamped": 0, "fields": []}
    if not isinstance(pp, dict):
        return {}, {"dropped": 1, "clamped": 0, "fields": ["pp_not_dict"]}

    out = dict(pp)

    # 标题：短、无 JSON 残留、不是"第X章"；不合格就留空交给上层兜底
    title = _text(pp.get("title"), 20)
    if (not title or len(title) > 20 or "{" in title or '"' in title
            or re.match(r"^第\d+章$", title)):
        title = ""
    out["title"] = title
    out["summary"] = _text(pp.get("summary"), 200)
    out["next_chapter_hint"] = _text(pp.get("next_chapter_hint"), 120)

    # 人物
    chars = []
    for c in _list(pp.get("characters"), MAX_CHARACTERS * 2):
        if isinstance(c, str):
            # 小模型常把 characters 返回成人名字符串数组，转为人物字典而不是整条丢弃
            c = {"name": c}
        elif not isinstance(c, dict):
            report["dropped"] += 1
            continue
        name = _text(c.get("name"), 20)
        if not name:
            report["dropped"] += 1
            continue
        arche = _text(c.get("archetype"), 20).lower()
        if arche not in ARCHETYPES:
            if arche:
                report["clamped"] += 1
            arche = "npc"
        chars.append({
            "name": name,
            "state_change": _text(c.get("state_change"), 120),
            "is_new": bool(c.get("is_new")),
            "emotion": _text(c.get("emotion"), 20),
            "archetype": arche,
        })
    out["characters"] = _dedupe(chars, lambda x: x["name"])[:MAX_CHARACTERS]

    # 事件
    events = []
    for ev in _list(pp.get("events"), MAX_EVENTS * 2):
        if not isinstance(ev, dict):
            report["dropped"] += 1
            continue
        summary = _text(ev.get("summary"), 80)
        if not summary:
            report["dropped"] += 1
            continue
        etype = _text(ev.get("type"), 20).lower()
        if etype not in EVENT_TYPES:
            etype = "transition"
        events.append({
            "type": etype,
            "summary": summary,
            "location": _text(ev.get("location"), 30),
            "elapsed": _text(ev.get("elapsed"), 20),
            "characters": [_text(n, 20) for n in _list(ev.get("characters"), 8) if _text(n, 20)],
        })
    out["events"] = _dedupe(events, lambda x: x["summary"])[:MAX_EVENTS]

    # 新埋伏笔
    news = []
    for fs in _list(pp.get("new_foreshadows"), MAX_NEW_FS * 2):
        summary = _text(fs, 100) if not isinstance(fs, dict) else _text(fs.get("summary"), 100)
        if not summary:
            report["dropped"] += 1
            continue
        fstype = _text(fs.get("type"), 10) if isinstance(fs, dict) else ""
        strength = _text(fs.get("strength"), 10) if isinstance(fs, dict) else ""
        life = _text(fs.get("lifecycle"), 12) if isinstance(fs, dict) else ""
        if fstype and fstype not in FS_TYPES:
            fstype, report["clamped"] = "悬念", report["clamped"] + 1
        if strength and strength not in FS_STRENGTH:
            strength, report["clamped"] = "medium", report["clamped"] + 1
        if life and life not in FS_LIFECYCLE:
            life = ""
        item = {"summary": summary, "type": fstype or "悬念", "strength": strength or "medium"}
        if life:
            item["lifecycle"] = life
        news.append(item)
    out["new_foreshadows"] = _dedupe(news, lambda x: x["summary"][:12])[:MAX_NEW_FS]

    # 回收伏笔
    resolved = []
    for r in _list(pp.get("resolved_foreshadows"), MAX_RESOLVED_FS * 2):
        s = _text(r, 100)
        if s:
            resolved.append(s)
        else:
            report["dropped"] += 1
    out["resolved_foreshadows"] = _dedupe(resolved, lambda x: x[:12])[:MAX_RESOLVED_FS]

    # 感情线
    romance = []
    for rc in _list(pp.get("romance_changes"), MAX_ROMANCE * 2):
        if not isinstance(rc, dict):
            report["dropped"] += 1
            continue
        e1, e2 = _text(rc.get("entity1"), 20), _text(rc.get("entity2"), 20)
        if not e1 or not e2 or e1 == e2:
            report["dropped"] += 1
            continue
        delta = _num(rc.get("strength_delta"), 0, -50, 50)
        romance.append({"entity1": e1, "entity2": e2,
                        "change": _text(rc.get("change"), 80),
                        "strength_delta": int(delta or 0)})
    out["romance_changes"] = _dedupe(romance, lambda x: f"{x['entity1']}-{x['entity2']}")[:MAX_ROMANCE]

    # 世界观扩展
    we = pp.get("world_extension") if isinstance(pp.get("world_extension"), dict) else {}
    clean_we = {}
    for key in WORLD_KEYS:
        vals = [_text(x, 20) for x in _list(we.get(key), MAX_WORLD_ITEMS * 2)]
        vals = _dedupe([v for v in vals if v], lambda x: x)[:MAX_WORLD_ITEMS]
        clean_we[key] = vals
    out["world_extension"] = clean_we

    # 主角视角
    pv = pp.get("protagonist_view") if isinstance(pp.get("protagonist_view"), dict) else {}
    out["protagonist_view"] = {k: _text(pv.get(k), 300) for k in
                               ("saw", "heard", "thoughts", "feelings", "new_knowledge")}
    if not any(out["protagonist_view"].values()):
        report["dropped"] += 1

    # 分数
    scores = pp.get("scores") if isinstance(pp.get("scores"), dict) else {}
    clean_scores = {}
    for k in SCORE_KEYS:
        if k not in scores:
            continue
        v = _num(scores.get(k), None, 1, 10)
        if v is None:
            report["dropped"] += 1
            continue
        clean_scores[k] = v
    out["scores"] = clean_scores

    for k in ("overall_score", "review_score"):
        v = _num(pp.get(k), None, 1, 10)
        if v is None:
            report["dropped"] += 1
            out.pop(k, None)
        else:
            out[k] = v

    ei = _num(pp.get("emotion_intensity"), 5, 1, 10)
    out["emotion_intensity"] = int(ei or 5)

    # 问题清单：去空、去重、限长
    crit = [_text(i, 120) for i in _list(pp.get("critical"), 30)]
    out["critical"] = _dedupe([c for c in crit if c], lambda x: x[:20])[:15]

    # 覆盖/禁写检查
    for key, sub in (("must_cover_check", ("covered", "missing")),
                     ("forbidden_check", ("found",))):
        block = pp.get(key) if isinstance(pp.get(key), dict) else {}
        out[key] = {s: [_text(x, 60) for x in _list(block.get(s), 10) if _text(x, 60)]
                    for s in sub}

    if chapter:
        out.setdefault("chapter", chapter)
    return out, report


# ===== 故事圣经 delta 校验 =====
def validate_delta(delta: dict, chapter: int = 0) -> tuple[dict, dict]:
    """校验模型提出的状态 delta。返回 (clean_delta, report)。

    delta 结构：
        {"new_facts": [...], "relations": [...], "world_note": "..."}
    """
    report = {"dropped": 0, "clamped": 0}
    if not isinstance(delta, dict):
        return {"new_facts": [], "relations": [], "world_note": ""}, {"dropped": 1, "clamped": 0}

    facts = []
    for f in _list(delta.get("new_facts"), MAX_FACTS * 2):
        s = _text(f, 120)
        if not s:
            report["dropped"] += 1
            continue
        facts.append(s)
    facts = _dedupe(facts, lambda x: x[:12])[:MAX_FACTS]

    rels = []
    for r in _list(delta.get("relations"), MAX_RELATIONS * 2):
        if not isinstance(r, dict):
            report["dropped"] += 1
            continue
        e1, e2 = _text(r.get("e1"), 20), _text(r.get("e2"), 20)
        rtype = _text(r.get("type"), 12).lower()
        if not e1 or not e2 or e1 == e2:
            report["dropped"] += 1
            continue
        if rtype not in REL_TYPES:
            if rtype:
                report["clamped"] += 1
            continue
        strength = _num(r.get("strength"), 0, -50, 50)
        rels.append({"e1": e1, "e2": e2, "type": rtype, "strength": int(strength or 0)})
    rels = _dedupe(rels, lambda x: f"{x['e1']}-{x['e2']}")[:MAX_RELATIONS]

    return {
        "new_facts": facts,
        "relations": rels,
        "world_note": _text(delta.get("world_note"), 100),
    }, report
