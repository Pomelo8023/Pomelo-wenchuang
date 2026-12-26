# -*- coding: utf-8 -*-
"""成品验收：不看"有没有硬伤"，看"读者会不会往下读"。

跟 auditor 的分工：
- auditor 判对错（设定违和、时间线、人物一致性）
- acceptance 判好看（开场有没有钩子、节奏断没断、章末想不想点下一章）

原则：能算的一律用代码算，不花 token；只有"定点返修"才调用模型，而且只改挂掉的那几条。
"""
import re

# 成品验收通过线：总项数的 80% 达标（向上取整），且没有任何硬项挂掉
PASS_RATIO = 0.80
# 读者 3 项（hook/payoff/desire）的及格线：6 分是"合格"，留 0.5 分余量避免四舍五入误杀
READER_PASS = 5.5
# 硬项：挂了不能靠别的项"多拿分"抵消（meta 作者腔 / AI 套话 / 复读 / 具体物证 / 章末钩子 / 病句）
HARD_KEYS = ("meta", "soft", "repeat", "concrete", "ending", "grammar")


def PASS_NEED(total: int) -> int:
    return max(1, int(int(total) * PASS_RATIO + 0.999))


# 元叙述 / 作者腔：出现即硬挂（读者最出戏的一类）
META_PATTERNS = [
    r"本章", r"下一章", r"上一章", r"读者", r"作者", r"故事到这里", r"综上所述",
    r"总而言之", r"值得一提的是", r"不难看出", r"换句话说",
]

# AI 套话（按每千字密度算；长短语优先匹配，避免"眼中闪过一丝"和"眼中闪过"重复计数）
SOFT_PATTERNS = [
    "眼中闪过一丝", "眼中闪过一抹", "眼中闪过", "闪过一丝", "嘴角勾起一抹", "嘴角勾起",
    "嘴角微微上扬", "嘴角微动", "嘴角露出一丝", "深吸一口气", "微微一笑", "微笑着",
    "点了点头", "心中涌起", "心中暗暗", "五味杂陈", "眉头紧锁", "眉头微皱", "目光落在",
    "不易察觉", "瞳孔微缩", "瞳孔骤缩", "心中一凛", "意味深长", "若有所思",
    "空气仿佛凝固", "空气凝固", "时间仿佛静止", "不禁", "不由得", "难以置信",
    "缓缓", "微微", "淡淡", "轻轻", "深深地", "仿佛", "似乎", "宛如",
]

# 句式复读/套话短语：单章里出现 ≥3 次就整段定向改（比"像"更具体、误伤低）
REPEAT_PHRASES = [
    "眼中闪过一丝", "眼中闪过一抹", "眼中闪过", "闪过一丝", "深吸一口气", "微微一笑",
    "微笑着", "嘴角勾起", "嘴角微微上扬", "嘴角微动", "嘴角露出一丝", "点了点头",
    "心中涌起", "心中暗暗", "五味杂陈", "眉头紧锁", "眉头微皱", "目光落在",
    "不易察觉", "难以置信", "空气凝固", "眼中闪过一丝坚定", "眼中闪过一丝羞涩",
    "嘴角勾起一抹冷笑", "嘴角微动", "脸上露出", "缓缓吐出", "微微上扬",
]
_PHRASE_PAT = re.compile("|".join(sorted((re.escape(w) for w in set(REPEAT_PHRASES)), key=len, reverse=True)))
_SOFT_PAT = re.compile("|".join(sorted((re.escape(w) for w in set(SOFT_PATTERNS)), key=len, reverse=True)))
_GRAMMAR_DUP = re.compile(r"的的|地地|得得")

# 动作/冲突信号（开场钩子用）
ACTION_HINTS = [
    "踢", "推", "拽", "砸", "摔", "抓", "掐", "吼", "骂", "冲", "跑", "躲", "挡",
    "打", "砍", "开枪", "流血", "死", "尸", "追", "逃", "抢", "夺", "掀", "拍",
]

TRANSITIONS = ["但", "却", "然而", "忽然", "突然", "没想到", "结果", "于是", "不料", "偏偏"]

CONCRETE = [
    r"\d", r"元", r"块", r"毛", r"分", r"斤", r"两", r"尺", r"寸", r"票", r"张", r"个",
]


def _plain(text: str) -> str:
    t = re.sub(r"^#.*$", "", text or "", flags=re.M)
    t = re.sub(r"[*_>`]", "", t)
    return t.strip()


def _paragraphs(text: str):
    return [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]


def _dialogue_chars(text: str) -> int:
    n = 0
    for m in re.finditer(r"[“「『\"]([^”」』\"]{1,400})[”」』\"]", text):
        n += len(m.group(1))
    return n


def _ratio_hits(text: str, words) -> float:
    """按最长匹配统计每千字命中次数；words 是字符串列表时走预编译联合正则避免重复计数。"""
    if not text:
        return 0.0
    if words is SOFT_PATTERNS:
        n = len(_SOFT_PAT.findall(text))
    else:
        pat = re.compile("|".join(sorted((re.escape(w) for w in set(words)), key=len, reverse=True)))
        n = len(pat.findall(text))
    return n / max(len(text), 1) * 1000


def phrase_counts(text: str) -> list:
    """返回 [(短语, 次数)]：AI 套话短语 ≥3 次，或纯中文 4 字串 ≥6 次（动态抓"眼中闪过一丝"类句式复读）。"""
    from collections import Counter
    body = _plain(text)
    found = []
    cnt = Counter(m.group(0) for m in _PHRASE_PAT.finditer(body))
    for w, c in cnt.most_common():
        if c >= 3:
            found.append((w, c))
    cn = re.sub(r"[^\u4e00-\u9fff]", "", body)
    if len(cn) >= 4:
        grams = Counter(cn[i:i + 4] for i in range(len(cn) - 3))
        for g, c in grams.most_common(30):
            if c < 6:
                break
            if any(g in w or w in g for w, _ in found):
                continue
            found.append((g, c))
    found.sort(key=lambda kv: -kv[1])
    return found


def repeated_phrases(text: str, limit: int = 5) -> list:
    """命中重复阈值的短语列表（供定向改写选词）。"""
    return [w for w, _ in phrase_counts(text)][:max(1, int(limit))]


def _grammar_issues(body: str) -> list:
    """确定性病句/粘连句检查（保守规则，避免误杀）：
    1. 叠字虚词「的的/地地/得得」；
    2. 一个不加标点的长分句里连用 ≥3 个「的」且以「的」收尾（定语链粘连/残句，
       例："被那身单薄的单衣和身下硬邦邦的席梦思床垫激战的"）。"""
    issues = []
    m = _GRAMMAR_DUP.search(body)
    if m:
        issues.append("虚词重复「" + m.group(0) + "」")
    for clause in re.split(r"[，。！？；：\n“”\"「」『』]", body):
        c = clause.strip()
        if len(c) >= 12 and c.endswith("的") and c.count("的") >= 3:
            issues.append("粘连长句「" + c[-18:] + "」")
            break
    return issues[:3]


def _repetition(text: str, n: int = 4) -> float:
    s = re.sub(r"[\s，。！？、；：“”「」『』…—\-\d]", "", text or "")
    if len(s) < n * 3:
        return 0.0
    grams = [s[i:i + n] for i in range(len(s) - n + 1)]
    return (len(grams) - len(set(grams))) / len(grams) * 100


def check(text: str, words_min: int = 0, words_max: int = 99999) -> dict:
    """返回逐条判定，pass = 总分达标且没有硬挂项。"""
    body = _plain(text)
    paras = _paragraphs(body)
    total = len(body)
    dims = []

    def add(key, label, ok, value, fix):
        dims.append({"key": key, "label": label, "ok": bool(ok), "value": value, "fix": fix})

    # 1 开场钩子：前 150 字内要有对话或动作或冲突
    head = body[:150]
    head_dialog = bool(re.search(r"[“「『\"]", head))
    head_action = any(w in head for w in ACTION_HINTS)
    add("opening", "开场钩子（前150字有对话/动作/冲突）", head_dialog or head_action,
        ("有对话" if head_dialog else "") + ("有动作" if head_action else "") or "只有叙述",
        "把第一段改成「人物正在做事」或「一句话甩在脸上」，不要先交代背景")

    # 2 章末钩子：最后 120 字要有未完成感
    tail = body[-120:]
    tail_hook = bool(re.search(r"[？?！!…]", tail)) or any(
        w in tail for w in ["却", "但", "忽然", "突然", "门", "电话", "脚步", "声", "血", "刀", "枪", "名单", "信"])
    add("ending", "章末钩子（最后120字有悬念/动作未完成）", tail_hook, tail[-40:],
        "结尾停在「有人推门/一句话没说完/数字对不上」上，不要写「这一夜，他睡得很沉」这类收束")

    # 3 对话占比 15%–45%（不足 600 字的片段不判，比例没意义）
    dr = _dialogue_chars(body) / max(total, 1) * 100
    add("dialogue", "对话占比（12%–55%）", (12 <= dr <= 55) or total < 600,
        f"{dr:.1f}%" + ("（短样本跳过）" if total < 600 else ""),
        "对话太少就加交锋，太多就补动作和感官细节，别让人物干聊")

    # 4 段落节奏：平均段长≤110，最长段≤380
    if paras:
        avg = sum(len(p) for p in paras) / len(paras)
        longest = max(len(p) for p in paras)
    else:
        avg, longest = total, total
    add("paragraph", "段落节奏（均段≤110字，最长≤380字）", avg <= 110 and longest <= 380,
        f"均{avg:.0f}/最长{longest}", "把超过 300 字的大段拆开，一个动作一段")

    # 5 转折密度：每 800 字至少 1 次
    trans = sum(body.count(w) for w in TRANSITIONS) / max(total, 1) * 800
    add("turns", "转折密度（每800字≥1次）", trans >= 1 or total < 600,
        f"{trans:.1f}次/800字" + ("（短样本跳过）" if total < 600 else ""),
        "在平推的段落里加「结果/没想到/偏偏」，让信息每 800 字翻一次")

    # 6 具体物证：每千字至少 6 个数字/单位/票据
    concrete = sum(len(re.findall(p, body)) for p in CONCRETE) / max(total, 1) * 1000
    add("concrete", "具体物证（数字/价钱/票据，每千字≥6）", concrete >= 6, f"{concrete:.1f}个/千字",
        "把「很多钱」改成「三十七块六」，把「一些人」改成「三个穿蓝布褂的」")

    # 7 元叙述：硬挂
    meta = [p for p in META_PATTERNS if re.search(p, body)]
    add("meta", "无作者腔/元叙述", not meta, "、".join(meta) or "干净",
        "删掉「本章/读者/换句话说」这类跳出故事的话，全部改成人物视角")

    # 8 AI 套话密度：每千字 ≤4
    soft = _ratio_hits(body, SOFT_PATTERNS)
    add("soft", "AI 套话密度（每千字≤4）", soft <= 4, f"{soft:.1f}个/千字",
        "「缓缓/微微/仿佛/似乎」这类词删掉一半，动作直接写")

    # 9 复读：4 字重复率 ≤ 3%，且不允许固定短语/句式反复出现（如"眼中闪过"×6）
    rep = _repetition(body)
    _pcs = phrase_counts(body)
    _rep_ok = rep <= 3 and not _pcs
    _rep_val = f"{rep:.2f}%" + ("；高频短语 " + "、".join(f"{w}×{c}" for w, c in _pcs[:4]) if _pcs else "")
    add("repeat", "复读率（4字重复≤3%，固定短语不超次）", _rep_ok, _rep_val,
        "重复的句式换一种说法，尤其「他看着他」这类；反复出现的套话短语（如"
        + ("、".join(w for w, _ in _pcs[:3]) or "眼中闪过/微微一笑") + "）改成具体动作或换句式")

    # 9.5 病句/粘连句：叠词、长定语链、被字句落空
    _gr = _grammar_issues(body)
    add("grammar", "病句/粘连句检查", not _gr, "；".join(_gr) or "干净",
        "把一句里连用多个「的」的粘连长句拆成主谓宾清楚的短句；被/把句要有落点，别停在「…的」")

    # 10 字数（非空白字数；words_min/words_max 由调用方按三档口径传进来，这里只照线判）
    vis = len(re.sub(r"\s", "", text or ""))
    if words_min and vis < words_min:
        add("length", "字数达标", False, f"{vis}/{words_min}", "补一个具体场景，不要注水")
    elif vis > words_max:
        add("length", "字数达标", False, f"{vis}/{words_max}", "删掉重复的心理描写")
    else:
        add("length", "字数达标", True, f"{vis}字", "")

    score = sum(1 for d in dims if d["ok"])
    hard = [d for d in dims if d["key"] in HARD_KEYS]
    hard_fail = [d for d in hard if not d["ok"]]
    passed = score >= PASS_NEED(len(dims)) and not hard_fail
    fixes = [d["fix"] for d in dims if not d["ok"] and d["fix"]]
    return {
        "pass": passed,
        "score": score,
        "total": len(dims),
        "dims": dims,
        "hard_fail": [d["key"] for d in hard_fail],
        "fixes": fixes,
        "words": total,
    }


def repair_prompt(result: dict, limit: int = 5) -> str:
    """只针对挂掉的项给指令，避免"整章重写"把好地方也改坏。"""
    bad = [d for d in result.get("dims", []) if not d["ok"]][:limit]
    lines = [f"{d['label']}：当前 {d['value']}。{d['fix']}" for d in bad]
    return (
        "这一章有几项读者体验不达标，请**只改这些地方**，其余原文一个字都不要动：\n"
        + "\n".join(f"{i + 1}. {x}" for i, x in enumerate(lines))
        + "\n\n改完直接输出完整章节，不要解释。"
    )


MODEL_DIMS = [
    ("hook", "开场是否让人想继续看"),
    ("payoff", "本章是否有一个明确的进展或反转"),
    ("desire", "读完是否想点下一章"),
    ("scene_flow", "场与场衔接是否自然（没有无过渡硬跳场）"),
    ("conflict_resolution", "冲突有没有推进或合理收束（允许章末有意留悬念，但不能无交代消失）"),
    ("coherence", "事件因果是否讲得通（有没有逻辑跳跃、人物行为没动机）"),
    ("prose", "语言是否干净顺口（有没有重复啰嗦、同一件事说两遍、病句）"),
    ("continuity", "人物称谓/时间/地点/物件是否前后一致（有没有叫错名字、东西凭空出现）"),
]


def reader_from_dict(raw):
    """把读者评分 JSON（dict 或字符串）转成 llm_check 同款结果；供后处理合并调用复用。"""
    import json
    data = raw
    if isinstance(raw, str):
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            return {}
        try:
            data = json.loads(m.group(0))
        except Exception:
            return {}
    if not isinstance(data, dict):
        return {}
    dims = []
    for key, label in MODEL_DIMS:
        try:
            v = float(data.get(key))
        except Exception:
            continue
        dims.append({"key": key, "label": label, "ok": v >= READER_PASS, "value": v, "fix": ""})
    if not dims:
        return {}
    note = str(data.get("note") or "").strip()
    worst_quote = str(data.get("worst_quote") or "").strip()
    if note:
        dims.append({"key": "note", "label": "读者挑刺", "ok": True, "value": note, "fix": ""})
    raw_c = data.get("contradiction")
    if isinstance(raw_c, bool):
        contradiction = raw_c
    elif isinstance(raw_c, (int, float)):
        contradiction = bool(raw_c)
    else:
        contradiction = str(raw_c or "").strip().lower() in ("true", "1", "yes", "是", "有")
    return {"dims": dims, "score": sum(1 for d in dims if d["ok"] and d["key"] != "note"),
            "worst_quote": worst_quote, "contradiction": contradiction}


def llm_check(text: str, brief: str = "", chapter: int = 0) -> dict:
    """模型当读者打分：8 个 1–10 的问题 + 最出戏原句。要求严格 JSON，失败返回 {} 不影响主流程。
    常规链路由 postprocess_chapter 合并输出 reader 字段，不再单独发这一次请求；
    本函数保留给后处理失败/改写后需要重新打分的场景。"""
    from engine.llm import chat

    sys = ("你是挑剔的付费网文读者，只看成品，按追读标准打分：1–4 差（会弃书）；5 勉强（出戏）；"
           "6 合格（能看下去）；7–8 好；9–10 神作。发现逻辑跳、重复说两遍、叫错名字、时间地点乱跳、"
           "东西凭空出现，必须往 4 分以下打，不许因为整体流畅就放过。只输出 JSON。")
    user = (
        f"【本章梗概】{brief[:300] or '无'}\n\n【正文】\n{text[:4000]}\n\n"
        "按读者真实感受打分（1–10，可用小数）：\n"
        '{"hook": 开场吸引力, "payoff": 本章有没有实质进展或反转, "desire": 想不想点下一章, '
        '"scene_flow": 场与场之间衔接是否自然（换场有没有过渡，还是突然跳到另一个地方）, '
        '"conflict_resolution": 本章的冲突/威胁有没有推进或合理收束（允许章末故意留悬念/沉默对峙；只有人物无交代消失、冲突凭空跳过去才算问题）, '
        '"coherence": 事件因果和人物行为是否讲得通（有没有逻辑跳跃、没铺垫就转态度）, '
        '"prose": 语言是否干净顺口（有没有同一件事换说法说两遍、车轱辘话、复述、病句）, '
        '"continuity": 人物称谓/时间/地点/物件是否前后一致（有没有同一个人两个称呼、叫错名字、东西凭空出现）, '
        '"contradiction": 正文是否明确存在前后硬矛盾（true/false；只有物件归属/人物进退场/时间地点这类一眼能指出的矛盾才填 true，文笔问题填 false）, '
        '"worst_quote": "最出戏的一处原文原句（不超过35字）", "note": "一句话指出最出戏的地方"}'
    )
    try:
        raw = chat(
            messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
            temperature=0.15,
            max_tokens=360,
            role="judge",
            stage="reader",
        )
    except Exception:
        return {}
    return reader_from_dict(raw)


def merge(code_result: dict, model_result: dict) -> dict:
    if not model_result or not model_result.get("dims"):
        return code_result
    dims = code_result["dims"] + model_result["dims"]
    score = sum(1 for d in dims if d["ok"])
    hard = [d for d in dims if d["key"] in HARD_KEYS and not d["ok"]]
    # 成品验收口径（结构性）：总项数 80% 达标且无硬挂。
    # 硬项（meta 作者腔 / AI 套话 / 复读 / 具体物证 / 章末钩子 / 病句）挂了不能靠其他项多拿分抵消：
    # 复读率和 AI 套话齐挂的"凑字模板文"以前能 11/14 过关，现在直接判不过并封顶审计分。
    return {
        **code_result,
        "dims": dims,
        "score": score,
        "total": len(dims),
        "pass": score >= PASS_NEED(len(dims)) and not hard,
        "hard_fail": [d["key"] for d in hard],
        "fixes": [d["fix"] for d in dims if not d["ok"] and d["fix"]],
        "model_note": next((d["value"] for d in dims if d["key"] == "note"), ""),
        "worst_quote": model_result.get("worst_quote") or "",
        "contradiction": bool(model_result.get("contradiction")),
    }


def summarize(results) -> dict:
    """整本视角：多少章合格、最常挂的是哪几项。"""
    results = [r for r in results if r]
    if not results:
        return {"chapters": 0, "pass_rate": 0, "top_issues": []}
    ok = sum(1 for r in results if r.get("pass"))
    counter = {}
    for r in results:
        for d in r.get("dims", []):
            if not d["ok"]:
                counter[d["label"]] = counter.get(d["label"], 0) + 1
    top = sorted(counter.items(), key=lambda kv: -kv[1])[:5]
    return {
        "chapters": len(results),
        "pass": ok,
        "pass_rate": round(ok / len(results) * 100, 1),
        "avg_score": round(sum(r.get("score", 0) for r in results) / len(results), 1),
        "top_issues": [{"label": k, "count": v} for k, v in top],
    }
