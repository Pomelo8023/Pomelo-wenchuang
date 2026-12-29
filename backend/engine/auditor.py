# -*- coding: utf-8 -*-
"""灵云文创 · 39 维审计

设计要点（相对旧版的关键变化）：
1. 能量化的维度一律用代码算，不再让模型"统计"（旧版对话占比甚至算错了）；
2. 模型只负责需要理解的维度，且只回报"哪几维挂了"，输出量小、不易截断；
3. 输出解析失败会重试，仍失败则明确返回 ok=False，绝不静默给个 5 分；
4. 支持新旧两版对比，回答"这次改写到底有没有变好"。
"""
import json
import re

from engine.llm import chat
import diagnostics as _diag

# ===== 39 维定义表（id, 分组, 名称, 判定方式）=====
DIMENSIONS = [
    (1, "设定一致性", "角色名一致", "llm"),
    (2, "设定一致性", "境界/能力未越界", "llm"),
    (3, "设定一致性", "未违反世界观规则", "llm"),
    (4, "设定一致性", "物品状态正确", "llm"),
    (5, "设定一致性", "地理未错乱", "llm"),
    (6, "时间线", "时间推进合理", "llm"),
    (7, "时间线", "无时间回跳", "llm"),
    (8, "时间线", "闪回框架正确", "llm"),
    (9, "时间线", "季节/天气一致", "llm"),
    (10, "时间线", "节日/事件时间对", "llm"),
    (11, "叙事连贯", "剧情无突兀跳转", "llm"),
    (12, "叙事连贯", "因果成立", "llm"),
    (13, "叙事连贯", "信息密度均匀", "code"),
    (14, "叙事连贯", "转场自然", "llm"),
    (15, "叙事连贯", "逻辑无断层", "llm"),
    (16, "角色一致性", "主角行为符合人设", "llm"),
    (17, "角色一致性", "配角行为符合人设", "llm"),
    (18, "角色一致性", "对话风格一致", "llm"),
    (19, "角色一致性", "情绪变化合理", "llm"),
    (20, "角色一致性", "关系演变自然", "llm"),
    (21, "角色一致性", "无突然黑化/洗白", "llm"),
    (22, "爽点与节奏", "本章有爽点/钩子", "llm"),
    (23, "爽点与节奏", "章末钩子有效", "code"),
    (24, "爽点与节奏", "节奏快慢合适", "llm"),
    (25, "爽点与节奏", "铺垫/释放比例", "llm"),
    (26, "爽点与节奏", "情绪曲线合理", "llm"),
    (27, "爽点与节奏", "无注水段落", "code"),
    (28, "爽点与节奏", "无重复描写", "code"),
    (29, "AI味", "无缓缓淡淡微微类副词", "code"),
    (30, "AI味", "无他感到XX情绪标签", "code"),
    (31, "AI味", "段末无总结句", "code"),
    (32, "AI味", "对话非辩论赛", "llm"),
    (33, "AI味", "无终于明白/从那以后", "code"),
    (34, "读者契约", "开头承诺本章兑现", "llm"),
    (35, "读者契约", "推进两条以上轴", "llm"),
    (36, "读者契约", "后果来自选择非巧合", "llm"),
    (37, "平台硬指标", "对话占比30%以上", "code"),
    (38, "平台硬指标", "本章有冲突/爽点", "llm"),
    (39, "平台硬指标", "章末钩子不低于上一章", "code"),
]

CATEGORIES = {
    "consistency": "设定一致性",
    "timeline": "时间线",
    "coherence": "叙事连贯",
    "ooc": "角色一致性",
    "pacing": "爽点与节奏",
    "ai_tone": "AI味",
    "reader_contract": "读者契约",
}

ADVERBS = ["缓缓", "淡淡", "微微", "轻轻", "仿佛", "似乎", "不由得", "不禁",
           "悄然", "默默", "渐渐", "徐徐"]
EMOTION_TAGS = ["他感到", "她感到", "心中感到", "感到一阵", "心里一阵",
                "他意识到", "她意识到", "他明白", "她明白", "心中一震"]
TAIL_SUMMARY = ["终于明白", "从那以后", "从此", "这一刻", "他终于知道", "她终于知道",
                "这一切都", "原来如此"]
HOOK_WORDS = ["突然", "竟然", "却见", "猛地", "就在这时", "骤然", "低声道",
              "冷笑", "一道", "杀意", "不对劲"]
CONFLICT_WORDS = ["杀", "死", "打", "骂", "逼", "威胁", "危机", "危险", "秘密",
                  "竟然", "居然", "突然", "猛地", "一把", "狠狠", "冷笑", "怒吼", "惨叫"]

QUOTE_RE = re.compile(r'[“"「『]([^”"」』]{1,600})[”"」』]')
PARA_SPLIT = re.compile(r'\n\s*\n|\n')


def dialogue_ratio(text: str) -> float:
    total = len(re.sub(r'\s', '', text))
    if total == 0:
        return 0.0
    dialogue = sum(len(re.sub(r'\s', '', m)) for m in QUOTE_RE.findall(text))
    return round(dialogue / total * 100, 1)


def _paragraphs(text: str) -> list:
    return [p.strip() for p in PARA_SPLIT.split(text) if p.strip()]


def _hook_score(text: str) -> int:
    tail = text[-320:]
    if not tail:
        return 0
    score = 0
    if tail.rstrip().endswith(("？", "?")):
        score += 3
    if "……" in tail or "——" in tail:
        score += 2
    hits = sum(1 for w in HOOK_WORDS if w in tail)
    score += min(5, hits)
    return min(10, score)


def _repeat_ratio(text: str) -> float:
    clean = re.sub(r'\s', '', text)
    if len(clean) < 40:
        return 0.0
    grams = [clean[i:i + 6] for i in range(0, len(clean) - 6)]
    seen, repeat = set(), 0
    for g in grams:
        if g in seen:
            repeat += 1
        else:
            seen.add(g)
    return round(repeat / max(len(grams), 1) * 100, 1)


def _info_density(text: str) -> tuple:
    paras = _paragraphs(text)
    if len(paras) < 3:
        return 0.0, 0.0
    lens = [len(p) for p in paras]
    avg = sum(lens) / len(lens)
    short_ratio = sum(1 for x in lens if x < 12) / len(lens) * 100
    return round(avg, 1), round(short_ratio, 1)


def code_metrics(text: str) -> dict:
    paras = _paragraphs(text)
    tail_hits = 0
    for p in paras:
        if any(w in p[-30:] for w in TAIL_SUMMARY):
            tail_hits += 1

    adverb_hits = {w: text.count(w) for w in ADVERBS if w in text}
    emotion_hits = {w: text.count(w) for w in EMOTION_TAGS if w in text}
    conflict_count = sum(text.count(w) for w in CONFLICT_WORDS)
    avg_para, short_ratio = _info_density(text)

    return {
        "chars": len(re.sub(r'\s', '', text)),
        "paragraphs": len(paras),
        "dialogue_ratio": dialogue_ratio(text),
        "adverb_count": sum(adverb_hits.values()),
        "adverb_detail": adverb_hits,
        "emotion_tag_count": sum(emotion_hits.values()),
        "emotion_tag_detail": emotion_hits,
        "tail_summary_count": tail_hits,
        "repeat_ratio": _repeat_ratio(text),
        "avg_para_len": avg_para,
        "short_para_ratio": short_ratio,
        "hook_score": _hook_score(text),
        "opening_conflict": any(w in text[:120] for w in CONFLICT_WORDS),
        "conflict_hits": conflict_count,
        "finally_phrase_count": text.count("终于明白") + text.count("从那以后"),
    }


def _code_dims(m: dict, prev_hook: int = None) -> list:
    table = {d[0]: d for d in DIMENSIONS}

    def dim(i, note, status):
        d = table.get(i)
        return {"id": i, "group": d[1] if d else "", "name": d[2] if d else "",
                "kind": "code", "status": status, "note": note}

    out = []
    r = m["dialogue_ratio"]
    out.append(dim(37, f"对话占比 {r}%", "pass" if r >= 30 else ("warn" if r >= 20 else "fail")))

    a = m["adverb_count"]
    dens = a / max(m["chars"] / 1000, 1)
    out.append(dim(29, f"副词 {a} 次，每千字 {dens:.1f}",
                   "pass" if dens <= 2 else ("warn" if dens <= 4 else "fail")))

    e = m["emotion_tag_count"]
    out.append(dim(30, f"情绪标签 {e} 处", "pass" if e == 0 else ("warn" if e <= 3 else "fail")))

    t = m["tail_summary_count"]
    out.append(dim(31, f"段末总结句 {t} 处", "pass" if t <= 1 else ("warn" if t <= 3 else "fail")))

    rr = m["repeat_ratio"]
    out.append(dim(28, f"6字重复片段 {rr}%", "pass" if rr <= 4 else ("warn" if rr <= 8 else "fail")))

    sr = m["short_para_ratio"]
    out.append(dim(27, f"超短段落 {sr}%，均长 {m['avg_para_len']} 字",
                   "pass" if sr <= 25 else ("warn" if sr <= 40 else "fail")))

    h = m["hook_score"]
    out.append(dim(23, f"章末钩子强度 {h}/10", "pass" if h >= 6 else ("warn" if h >= 4 else "fail")))

    if prev_hook is None:
        out.append(dim(39, f"本条钩子 {h}/10，无上一章数据", "warn"))
    else:
        out.append(dim(39, f"本条 {h} / 上一章 {prev_hook}", "pass" if h >= prev_hook else "warn"))

    fp = m["finally_phrase_count"]
    out.append(dim(33, f"终于明白/从那以后 {fp} 处", "pass" if fp == 0 else ("warn" if fp <= 1 else "fail")))

    ap = m["avg_para_len"]
    out.append(dim(13, f"段落均长 {ap} 字", "pass" if 25 <= ap <= 140 else "warn"))
    return out


# ===== 设定库硬校验 =====
def _canon_dims(bible: dict, draft: str) -> list:
    """对着设定库做两条可验证的检查：角色名错字、已毁物品重新出现"""
    from engine import canon_db
    out = []
    table = {d[0]: d for d in DIMENSIONS}

    def dim(i, note, status):
        d = table.get(i, (0, "", "", ""))
        return {"id": i, "group": d[1], "name": d[2], "kind": "code",
                "status": status, "note": note}

    names = canon_db.check_names(bible, draft)
    if names:
        f = names[0]
        note = "疑似把「%s」写成「%s」：%s" % (f['name'], f['found'], f['context'])
        out.append(dim(1, note[:110], "fail"))
    else:
        out.append(dim(1, "对照 %d 个人物，未发现名字变体" % len(bible.get('chars') or []), "pass"))

    items = canon_db.check_items(bible, draft)
    if items:
        f = items[0]
        out.append(dim(4, ("「%s」设定为%s，本章仍在使用：%s" % (f['name'], f['status'], f['context']))[:110], "fail"))
    else:
        out.append(dim(4, "已毁/丢失物品未被误用", "pass"))
    return out

def _extract_json(text: str):
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r'^```[a-zA-Z]*\n?', '', t)
        t = t.rsplit("```", 1)[0].strip()
    try:
        return json.loads(t)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(t[start:end + 1])
        except Exception:
            return None
    return None


# ===== 三判官：每个判官只管一组维度，只做三级判定 =====
CAT_GROUP = {
    "设定一致性": "consistency", "时间线": "timeline", "叙事连贯": "coherence",
    "角色一致性": "ooc", "爽点与节奏": "pacing", "AI味": "ai_tone",
    "读者契约": "reader_contract", "平台硬指标": "pacing",
}
SCORE_MAP = {"pass": 9, "warn": 6, "fail": 3, "unsure": 5}

JUDGES = [
    {
        "name": "设定与时间线",
        "dims": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 34],
        "guide": """判定锚点：
- pass：与设定库、本章前后文完全一致
- warn：有可疑之处但证据不足，或需要读者脑补才成立
- fail：明确冲突，能同时指出两处互相矛盾的原话
正例：设定库「诸葛亮病危」，正文「诸葛亮倚榻咳血，抬手示意」→ pass
反例：设定库「黄皓已软禁」，正文「黄皓入宫传旨」→ fail""",
    },
    {
        "name": "人物与连贯",
        "dims": [11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 35, 36],
        "guide": """判定锚点：
- pass：行为动机可追溯到人设或前文，事件有因果
- warn：略突兀但能自圆其说
- fail：人设断裂，或关键转折靠巧合/敌人降智
正例：谨慎的谋士动手前先支开旁人 → pass
反例：一向懦弱的人毫无铺垫当众拔刀 → fail""",
    },
    {
        "name": "节奏与AI味",
        "dims": [22, 24, 25, 26, 32, 38],
        "guide": """判定锚点：
- pass：本章有明确爽点或冲突，节奏有起伏，对话像真人
- warn：爽点偏弱、节奏偏平，但无硬伤
- fail：整章无冲突纯铺垫，或对话像辩论赛、人人出口成章
正例：冲突在章中升级，章末留悬念 → pass
反例：三千字全是心理独白与设定说明 → fail""",
    },
]


def _run_judge(judge: dict, draft: str, brief: str, metrics: dict, bible: dict, retries: int = 1):
    """单个判官：只判自己那组维度，返回 {id: {v,note,evidence,confidence}}"""
    table = {d[0]: d for d in DIMENSIONS}
    dim_lines = []
    for i in judge["dims"]:
        d = table.get(i)
        if d:
            dim_lines.append(f"{i}. {d[2]}")
    if bible:
        from engine import canon_db
        setting_block = canon_db.prompt_block(bible)
    else:
        setting_block = "【设定库】未建立，涉及设定的维度判 warn，不要臆造"
    prompt = f"""你是网文审计员，这次只负责【{judge['name']}】这一组维度，其它维度不要评。

{judge['guide']}

【任务书】
{brief[:800] or "（无）"}

【程序实测指标（直接采信，不要重算）】
字数 {metrics['chars']}｜对话占比 {metrics['dialogue_ratio']}%｜AI副词 {metrics['adverb_count']} 次
章末钩子强度 {metrics['hook_score']}/10｜开篇冲突 {"有" if metrics['opening_conflict'] else "无"}

{setting_block}

【本组维度】
{chr(10).join(dim_lines)}

【正文】
{draft[:9000]}

只输出 JSON：
{{
  "verdicts": [{{"id": 16, "v": "pass|warn|fail", "note": "20字内理由", "evidence": "正文原句，15字内", "confidence": "high|medium|low"}}],
  "summary": "80字内本章摘要",
  "critical": ["最严重的一条，可空"]
}}
每个维度都要给一条 verdict；没把握就 v=warn 且 confidence=low，不要硬编。"""
    for _ in range(retries + 1):
        try:
            r = _extract_json(chat(messages=[{"role": "user", "content": prompt}],
                                   temperature=0.2, max_tokens=1200, fast=True, role="judge", stage="audit39"))
        except Exception:
            r = None
        if r is not None:
            break
    if not r:
        return None
    out = {}
    for x in (r.get("verdicts") or []):
        if not isinstance(x, dict):
            continue
        sid = str(x.get("id", "")).strip()
        if not sid.isdigit():
            continue
        v = str(x.get("v", "")).strip().lower()
        if v not in ("pass", "warn", "fail"):
            v = "warn"
        out[int(sid)] = {"v": v, "note": (x.get("note") or "")[:40],
                         "evidence": (x.get("evidence") or "")[:40],
                         "confidence": str(x.get("confidence") or "").strip().lower()}
    return {"verdicts": out, "summary": r.get("summary", ""),
            "critical": r.get("critical", []) or []}


def audit_39dim(draft: str, brief: str = "", truth_state: dict = None,
                prev_hook: int = None, bible: dict = None) -> dict:
    truth_state = truth_state or {}
    metrics = code_metrics(draft)
    dims = _code_dims(metrics, prev_hook)
    if bible:
        dims.extend(_canon_dims(bible, draft))

    verds, summary, critical, ok_judges = {}, "", [], 0
    for j in JUDGES:
        try:
            r = _run_judge(j, draft, brief, metrics, bible)
        except Exception:
            r = None
        if not r:
            continue
        ok_judges += 1
        verds.update(r["verdicts"])
        summary = summary or r.get("summary", "")
        critical.extend(r.get("critical") or [])

    if ok_judges == 0:
        return {"ok": False, "error": "三个判官都没返回可用结果", "metrics": metrics,
                "dims": dims, "categories": {}, "overall": None,
                "verdict": "unknown", "fails": []}

    table = {d[0]: d for d in DIMENSIONS}
    for i, group, name, kind in DIMENSIONS:
        if kind != "llm":
            continue
        if bible and i in (1, 4):
            continue
        info = verds.get(i)
        if not info:
            dims.append({"id": i, "group": group, "name": name, "kind": "llm",
                         "status": "unsure", "note": "判官未覆盖，建议人工看一眼"})
            continue
        note = info["note"]
        if info.get("evidence"):
            note += f"　原文：「{info['evidence']}」"
        status = info["v"]
        # 判定 fail 必须带原文证据且不是低置信，否则降级为待复核，避免误杀
        if status == "fail" and (not info.get("evidence") or info.get("confidence") == "low"):
            status = "warn"
            note = "疑似：" + note + "（证据不足，已降级）"
        elif info.get("confidence") == "low":
            note += "（低置信）"
        dims.append({"id": i, "group": group, "name": name, "kind": "llm",
                     "status": status, "note": note})

    dims = sorted(dims, key=lambda d: d["id"])

    cats = {}
    for g, key in CAT_GROUP.items():
        vals = [SCORE_MAP.get(d["status"], 5) for d in dims if d["group"] == g]
        cats[key] = round(sum(vals) / len(vals), 1) if vals else None

    llm_vals = [SCORE_MAP.get(d["status"], 5) for d in dims if d["kind"] == "llm"]
    llm_avg = round(sum(llm_vals) / len(llm_vals), 2) if llm_vals else None

    code_all = [d for d in dims if d["kind"] == "code" and d["id"] != 39]
    code_pass = sum(1 for d in code_all if d["status"] == "pass")
    code_score = round(code_pass / max(len(code_all), 1) * 10, 2)

    overall = round((llm_avg or code_score) * 0.55 + code_score * 0.45)
    overall = max(1, min(10, int(overall)))

    fails = [{"id": d["id"], "name": d["name"], "note": d["note"]}
             for d in dims if d["status"] == "fail"]
    warns = [d for d in dims if d["status"] in ("warn", "unsure")]
    verdict = "fix" if fails else ("review" if warns else "pass")

    return {
        "ok": True,
        "error": "",
        "metrics": metrics,
        "dims": dims,
        "categories": cats,
        "llm_avg": llm_avg,
        "code_score": code_score,
        "overall": overall,
        "verdict": verdict,
        "fails": fails,
        "warn_count": len(warns),
        "summary": summary,
        "critical": critical[:3],
        "warnings": [],
        "axes_changed": [],
    }

def _compare(old_content: str, new_metrics: dict) -> dict:
    if not old_content:
        return {}
    old = code_metrics(old_content)
    pairs = [
        ("dialogue_ratio", "对话占比", True, "%"),
        ("adverb_count", "AI 副词", False, "次"),
        ("emotion_tag_count", "情绪标签", False, "处"),
        ("tail_summary_count", "段末总结句", False, "处"),
        ("repeat_ratio", "重复片段", False, "%"),
        ("hook_score", "章末钩子", True, "/10"),
    ]
    deltas = []
    for key, label, higher_better, unit in pairs:
        o, n = old[key], new_metrics[key]
        better = (n > o) if higher_better else (n < o)
        deltas.append({"key": key, "label": label, "old": o, "new": n, "unit": unit,
                       "better": (better if o != n else None)})
    improved = sum(1 for d in deltas if d["better"] is True)
    worsened = sum(1 for d in deltas if d["better"] is False)
    return {"old_metrics": old, "deltas": deltas, "improved": improved, "worsened": worsened,
            "verdict": "更好" if improved > worsened else ("更差" if worsened > improved else "基本持平")}


def run_audit(new_content: str, old_content: str = "", brief: str = "",
              truth_state: dict = None, prev_hook: int = None,
              project: str = None, bible: dict = None) -> dict:
    if bible is None and project:
        try:
            from engine import canon_db
            bible = canon_db.load(project)
        except Exception:
            bible = None
    detail = audit_39dim(new_content,
                         brief or "保持原章节剧情与人物不变，只做语言、结构与节奏上的优化",
                         truth_state, prev_hook, bible=bible)
    detail["compare"] = _compare(old_content, detail["metrics"]) if old_content else {}
    return {"score": detail.get("overall"), "ok": detail.get("ok", False),
            "error": detail.get("error", ""), "detail": detail}