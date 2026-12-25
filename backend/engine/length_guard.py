# -*- coding: utf-8 -*-
"""字数护栏 · 把一章按在目标字数里

模型（尤其中小参数）天然爱提前收尾：任务书写 2000 字，它写 1500 就"讲完了"。
一次扩写往往还是不够，所以这里做的是**循环**：

1. 超了 → 精简（只删不加）
2. 不够 → 先整章扩写（保住剧情骨架），还差得多就改成"接着往下写"
3. 每轮只认"真的变长了/变短了"的结果，没效果就换手法，最多两轮

结构性约束（第X轮修复）：
- 每个改稿调用都必须显式指定 role（扩写/续写走 writer，精简走 reviser），
  不许再落到"默认槽位 1"那种没做过质量验证的通道；
- 扩写/续写必须带上本书设定与任务单（context），否则模型只看 700 字尾巴就会另起一本；
- 每个改稿结果都要过 validate（调用方传入的一致性校验：主角/人物/世界观），
  不合格直接丢弃、保留原稿，绝不把改飞的稿子换进正文。

字数一律按**非空白字符**算，跟中文读者的"字数"口径一致。
"""
import re
import json

_MIN_GAIN = 60          # 一次改动少于这么多字，算没干活
_TAIL_CHARS = 900       # 续写时给模型的"上文"长度（给足上下文，避免它退回更早的剧情）
_CTX_CHARS = 1800       # 改稿时给模型的"本书设定与任务单"长度
_MAX_TRIM_RATIO = 0.15  # 精简单次最多删全文的 15%（防止模型把精简做成"摘要"把一章砍半）
_MIN_TRIM = 40          # 精简单次最少要删这么多字（少于此算没删动）
_TRIM_TRIES = 5         # 一轮超长最多试 5 次小幅精简（实测模型单次常只肯删 100–300 字），仍不行再判废重写


def count(text: str) -> int:
    """非空白字符数（中文语境下的"字数"）"""
    return len(re.sub(r"\s", "", text or ""))


def scene_plan(target: int) -> tuple[int, int]:
    """把目标字数摊到场景上：每个场景 400–550 字，最多 8 个场景"""
    target = max(800, int(target or 2000))
    n = max(3, min(8, round(target / 480)))
    return n, max(300, target // n)


# ===== 字数四档（全书唯一口径，按"非空白字数"算：换行/空格不算字）=====
# 以 2000 字为例：
#   目标带（写给写手的要求） ±5%  → 1900–2100
#   合格带（验收/审计认可）    ±10% → 1800–2200
#   容差带（放行不返工的上界）   ±15% → 1700–2300
#   修改带（容差带之外、必重写线之内）：先让字数护栏"改"（精简/扩写/续写），改不动才重写
#   必重写线（硬阈值）         ±75% → 500–3500（按实测校准：Agnes 3.0 flash 2000 字目标常写 3000–3400，
#                                      砍 1/3 还能保住剧情，所以放进"先改"区；出线才直接判废重写）
WORD_TOL_TARGET = 0.05
WORD_TOL_PASS = 0.10
WORD_TOL_REJECT = 0.15
WORD_TOL_REWRITE = 0.75


def _int(v, default):
    try:
        return int(v) if v not in ("", None) else default
    except (TypeError, ValueError):
        return default


def per_of(canon: dict) -> int:
    """目标字数（words_per）；没设就拿区间中点，再没设按 2000"""
    canon = canon or {}
    per = _int(canon.get("words_per"), 0)
    if per > 0:
        return per
    lo = _int(canon.get("words_min"), 0)
    hi = _int(canon.get("words_max"), 0)
    if lo > 0 and hi > 0 and hi > lo:
        return (lo + hi) // 2
    return 2000


def range_of(canon: dict) -> tuple[int, int]:
    """合格带：设定里给了 words_min/words_max 就用它，没给就用 words_per ±10%"""
    canon = canon or {}
    per = per_of(canon)
    lo = _int(canon.get("words_min"), int(per * (1 - WORD_TOL_PASS)))
    hi = _int(canon.get("words_max"), int(per * (1 + WORD_TOL_PASS)))
    if hi <= lo:
        hi = int(lo * 1.2)
    return lo, hi


def target_of(canon: dict) -> tuple[int, int]:
    """目标带（写给写手的要求）：words_per ±5%，且不越过合格带"""
    per = per_of(canon)
    lo, hi = range_of(canon)
    tlo = max(lo, int(round(per * (1 - WORD_TOL_TARGET))))
    thi = min(hi, int(round(per * (1 + WORD_TOL_TARGET))))
    if thi <= tlo:
        return lo, hi
    return tlo, thi


def reject_of(canon: dict) -> tuple[int, int]:
    """容差带（放行不返工的上界）：words_per ±15%；出线才进"改"，而不是重写"""
    per = per_of(canon)
    return int(round(per * (1 - WORD_TOL_REJECT))), int(round(per * (1 + WORD_TOL_REJECT)))


def rewrite_of(canon: dict) -> tuple[int, int]:
    """必重写线（硬阈值）：words_per ±75%；出这条线直接判废重写（在修改带里先让护栏改）"""
    per = per_of(canon)
    return int(round(per * (1 - WORD_TOL_REWRITE))), int(round(per * (1 + WORD_TOL_REWRITE)))


def _ctx(context: str) -> str:
    c = (context or "").strip()
    if not c:
        return ""
    return ("【本书设定与任务单·改稿时必须严格遵守，一个字都不许换世界/换主角】\n"
            + c[:_CTX_CHARS] + "\n\n")


def _check(validate, text: str) -> tuple[bool, str]:
    """跑调用方给的一致性校验；校验器自己异常时不拦（不因为校验器 bug 卡死）。"""
    if not validate:
        return True, ""
    try:
        r = validate(text)
    except Exception:
        return True, ""
    if isinstance(r, dict):
        ok = bool(r.get("ok"))
        probs = r.get("problems") or []
    elif isinstance(r, (tuple, list)):
        ok = bool(r[0]) if r else True
        probs = r[1] if len(r) > 1 and r[1] else []
    else:
        ok, probs = bool(r), []
    if isinstance(probs, str):
        probs = [probs]
    return ok, "；".join(str(x) for x in list(probs)[:3])


# ===== 三种改法 =====

def _trim_prompt(text: str, lo: int, hi: int, chapter: int, context: str = "",
                 cut_min: int = 0, cut_max: int = 0, attempt: int = 1) -> str:
    cur = count(text)
    if not cut_min or not cut_max:
        must_cut = max(_MIN_TRIM, cur - hi + 30)
        max_cut = min(cur - lo, max(must_cut + 40, int(cur * _MAX_TRIM_RATIO)))
        cut_min, cut_max = must_cut, max(must_cut, max_cut)
    land_hi = cur - cut_min
    land_lo = cur - cut_max
    retry_hint = ""
    if attempt > 1:
        retry_hint = (f"【第{attempt}次提醒】上一次删得不够（只删了一点）或删过头/写成了摘要。"
                      "这次换描写最啰嗦的几段下手，务必删够本轮要求的字数，但每一段都要保留原来的句式和剧情信息，不能浓缩成概要。\n")
    return f"""{_ctx(context)}以下是小说第{chapter}章，现在 {cur} 字，超过上限 {hi} 字。

【本次只做小幅删减，不是缩写、不是概括、不是重写】
只删 {cut_min}–{cut_max} 字（最多不能超过全文的 15%），删完总字数落在 {land_lo}–{land_hi} 字之间。
字数硬线：删少于 {cut_min} 字算没干活；删超过 {cut_max} 字或总字数低于 {lo} 整稿作废。
只删不加：逐段保留原段落和原句，只在原句上删词、删句；不许合并段落、不许写概要、不许改写剧情、不许补新内容。
优先删：重复的动作描写、解释性的心理描写、同义反复的形容词、可有可无的过渡句；
必须留：剧情节点、对话里的信息、伏笔、人物名、地名、数字物证。
{retry_hint}直接输出精简后的完整章节，不要解释。

【第{chapter}章原文开始】
{text}
【第{chapter}章原文结束】"""


def _expand_prompt(text: str, lo: int, hi: int, chapter: int, context: str = "") -> str:
    target = lo + 80
    n, per = scene_plan(target)
    return f"""{_ctx(context)}以下是小说第{chapter}章，现在只有 {count(text)} 字，低于下限 {lo} 字。

请把它扩写到 {target} 字左右（不能少于 {lo}，不能多于 {hi}）。
写法：把这一章拆成 {n} 个场景，每个场景写足 {per} 字左右——
每个场景要有具体的动作、对话来回、环境里的一两个实物细节；换场景时用一句动作/时间/地点交代过去，不要凭空跳到别处，也别用"与此同时/另一边"凑过渡。

【不许做的事】
1. 不许改剧情走向、不许加新人物、不许改结局；
2. 不许换主角、不许换世界、不许写原著/设定里没有的元素（异界、魔法、修仙、异能、系统等一律不许）；
3. 不许写"本章完""（未完待续）"这类收尾，不许输出章节标题行；
4. 不许把提示词、字数要求写进正文；
5. 不许用大段心理独白和形容词堆字数，要靠动作和对话把字数写出来；
6. 原文已经发生的剧情一个都不能删、不能复述、不能换顺序；扩写只加细节/动作/对话，不另起炉灶；
7. 结尾停在具体动作或对话上，不许加总结段/感悟段/预告段，不许写"他知道了什么"式收尾。

直接输出扩写后的完整章节，不要解释。

【第{chapter}章原文开始】
{text}
【第{chapter}章原文结束】"""


def _append_prompt(tail: str, need: int, hi: int, chapter: int, context: str = "") -> str:
    budget = max(120, hi - need + 120)
    lo_add = max(60, need)
    hi_add = max(lo_add + 60, min(lo_add + 200, budget))
    return f"""{_ctx(context)}这是小说第{chapter}章的结尾部分：

【上文结尾】
{tail}

【任务】顺着上文往下接着写，只输出**新增的正文**，不要重复上文，不要重写前面，不要写"完"。
要求：新增 {lo_add}–{hi_add} 字之间，**绝对不许超过 {hi_add} 字**（超过就作废）；
1. 接住上文最后一个动作/对话继续推进，可以再展开一个场景或一段对话，但要和上文同一个时空、同一批人，主角还是上文那个人，世界还是本书那个世界；
2. 【严禁倒退】上文已经发生完的情节（已经完成的交易、已经拿到的票/物件、已经离开的人、已经结束的对话）绝不能再演一遍；人物的钱、票、物件状态必须和上文最后一刻一致；
3. 【严禁重复】不要复述前文，不要让同一个角色再"第一次进门/再次递钱/再次拿出同一件东西"；
4. 【严禁总结】不许写总结句/感悟句/决心句/命运句（如"他知道，一切都不一样了""翻盘的机会就在眼前"）；结尾停在具体动作、对话或未完成事件上；
5. 不要突然跳场景，不要另起一章，不要输出章节标题。
直接输出新增正文。"""


def _cut_to(text: str, limit: int) -> str:
    """超过 limit 就按句号/换行截断，别把半句话留下"""
    if count(text) <= limit:
        return text
    s = text[:limit]
    k = max(s.rfind("。"), s.rfind("！"), s.rfind("？"), s.rfind("\n"))
    return (s[:k + 1] if k > limit * 0.6 else s).strip()


def _preclean(clean, text: str) -> str:
    """改稿校验前的确定性净化（如时代违和词机械替换）。净化函数自己异常时不拦。"""
    if not clean:
        return text
    try:
        out = clean(text)
        return out if isinstance(out, str) and out.strip() else text
    except Exception:
        return text


_SENT_SPLIT = re.compile(r'[^。！？!?…]+(?:[。！？!?…]+[”’"」』]?)?|[。！？!?…]+')


def _split_para_sentences(text: str):
    """按段落/句子切开，保留原句（只用于"选句删除"，不改写任何一句）。"""
    paras = []
    for raw in (text or "").split("\n"):
        p = raw.strip()
        if not p:
            continue
        sents = [s for s in _SENT_SPLIT.findall(p) if s and s.strip()]
        if sents:
            paras.append(sents)
    return paras


def _select_prompt(flat, cur: int, hi: int, lo: int, cut_min: int, cut_max: int,
                   chapter: int, context: str = "", attempt: int = 1) -> str:
    lines = []
    for i, s in enumerate(flat, 1):
        lines.append(f"{i}.（{count(s)}字）{s.strip()}")
    retry = ""
    if attempt > 1:
        retry = f"【第{attempt}次提醒】上一次挑的句数不够或删过头，这次请换一批句子、删够 {cut_min}–{cut_max} 字。\n"
    return (f"{_ctx(context)}以下是小说第{chapter}章，现在 {cur} 字，超过上限 {hi} 字。\n"
            "请从下面带编号的句子里挑出要删的句子，只输出编号的 JSON 数组（例如 [3, 12, 27]）。\n"
            f"要求：被挑中句子的字数总和在 {cut_min}–{cut_max} 字之间（最终全文落在 {lo}–{hi} 字）。\n"
            "优先删：重复的动作描写、解释性心理、同义反复的形容词、可有可无的过渡句；\n"
            "必须保留：剧情节点、对话里的关键信息、伏笔、人物名、地名、数字物证。\n"
            f"{retry}只输出 JSON 数组，不要解释、不要输出正文。\n\n"
            "【本章句子清单】\n" + "\n".join(lines))


def _trim_by_ids(chat, text, lo, hi, chapter, context="", validate=None, role="reviser", clean=None,
                 cut_min: int = 0, cut_max: int = 0, attempt: int = 1):
    """精简的结构性做法：让模型只挑"删哪几句"（输出 JSON 编号），由程序确定性地删句。
    实测（Agnes 3.0 Flash）让它重写整章删 400 字，它只肯删 40–100 字，5 轮都缩不到线；
    改成挑编号后，模型不用重写全章、也不会把精简写成摘要，删多少由程序按原文字数精确控制。"""
    cur = count(text)
    if not cut_min or not cut_max:
        cut_min = min(max(_MIN_TRIM, cur - hi + 30), max(1, cur - lo))
        cut_max = min(max(cut_min + 40, int(cur * _MAX_TRIM_RATIO)), max(cut_min, cur - lo))
    paras = _split_para_sentences(text)
    flat = [s for para in paras for s in para]
    if len(flat) < 4:
        return text, False, "句子太少，无法选句精简"
    out = chat(messages=[
        {"role": "system", "content": "你是网文编辑，只挑选要删的句子编号，只输出 JSON 数组。"},
        {"role": "user", "content": _select_prompt(flat, cur, hi, lo, cut_min, cut_max, chapter, context, attempt)},
    ], temperature=0.2, max_tokens=800, role=role)
    ids = []
    try:
        raw = (out or "").strip()
        lb = raw.find("[")
        rb = raw.rfind("]")
        if lb >= 0 and rb > lb:
            arr = json.loads(raw[lb:rb + 1])
            ids = [int(x) for x in arr if isinstance(x, (int, float, str)) and str(x).strip().lstrip("-").isdigit()]
        else:
            ids = [int(x) for x in re.findall(r"\d+", raw)]
    except Exception:
        ids = []
    ids = sorted({i for i in ids if 1 <= i <= len(flat)})
    if not ids:
        return text, False, "精简没选出句子（模型没给有效编号）"
    picked = {flat[i - 1] for i in ids}
    cut = sum(count(flat[i - 1]) for i in ids)
    if cut < max(20, int(cut_min * 0.6)):
        return text, False, f"精简选句太少（要求删 {cut_min}–{cut_max} 字，只挑了 {cut} 字）"
    if cut > int(cut_max * 1.3) + 20:
        return text, False, f"精简选句过多（挑了 {cut} 字，上限 {cut_max} 字）"
    keep_ids = set(ids)
    new_paras = []
    k = 0
    for sents in paras:
        kept = []
        for s in sents:
            k += 1
            if k not in keep_ids:
                kept.append(s.strip())
        if kept:
            new_paras.append("".join(kept).strip())
    new = "\n\n".join(new_paras)
    n_out = count(new)
    if n_out < lo:
        return text, False, f"精简砍过头（{n_out} 字 < 下限 {lo}，删了 {cur - n_out} 字）"
    v_ok, v_reason = _check(validate, new)
    if not v_ok:
        return text, False, v_reason
    return new, True, ""


def _trim(chat, text, lo, hi, chapter, context="", validate=None, role="reviser", clean=None,
          cut_min: int = 0, cut_max: int = 0, attempt: int = 1):
    """小幅精简：单次最多删全文 15%，必须真的删到 cut_min 且不能低于下限/删过头。
    以前把"砍过头但可回收"的压缩稿也收下，结果 2750 字被砍到 1449 字再续写，剧情回退、结尾变总结段——
    现在砍过头直接丢弃、换段重试，绝不接收摘要稿。"""
    cur = count(text)
    if not cut_min or not cut_max:
        cut_min = min(max(_MIN_TRIM, cur - hi + 30), max(1, cur - lo))
        cut_max = min(max(cut_min + 40, int(cur * _MAX_TRIM_RATIO)), max(cut_min, cur - lo))
    out = chat(messages=[
        {"role": "system", "content": "你是网文编辑，只做小幅删减，不缩写、不概括、不写新内容。"},
        {"role": "user", "content": _trim_prompt(text, lo, hi, chapter, context, cut_min, cut_max, attempt)},
    ], temperature=0.3 if attempt == 1 else 0.2, max_tokens=6000, role=role)
    out = _preclean(clean, out)
    n_out = count(out)
    cut = cur - n_out
    if cut < _MIN_TRIM or n_out >= cur - 20:          # 没删动
        return text, False, f"精简没删动（要求删 {cut_min}–{cut_max} 字，实际只少 {max(0, cut)} 字）"
    if n_out < lo:
        return text, False, f"精简砍过头（{n_out} 字 < 下限 {lo}，删了 {cut} 字）"
    if n_out > hi and cut > int(cut_max * 1.15) + 15:
        return text, False, f"精简删多了（删 {cut} 字，本次上限 {cut_max} 字，疑似写成摘要）"
    v_ok, v_reason = _check(validate, out)
    if not v_ok:
        return text, False, v_reason
    return out, True, ""


def _expand(chat, text, lo, hi, chapter, context="", validate=None, role="writer", clean=None):
    out = chat(messages=[
        {"role": "system", "content": "你是网文作者，在不改剧情的前提下把章节写厚。"},
        {"role": "user", "content": _expand_prompt(text, lo, hi, chapter, context)},
    ], temperature=0.65, max_tokens=max(3000, int((hi or 2000) * 2.2)), role=role)
    out = _preclean(clean, out)
    good = count(out) - count(text) >= _MIN_GAIN and count(out) <= hi * 1.25
    if not good:
        return text, False, ""
    v_ok, v_reason = _check(validate, out)
    if not v_ok:
        return text, False, v_reason
    return out, True, ""


def _append(chat, text, need, lo, hi, chapter, context="", validate=None, role="writer", clean=None):
    body = text.rstrip()
    for _mk in ("（完）", "(完)", "本章完", "——本章完——", "未完待续"):
        if body.endswith(_mk):
            body = body[:-len(_mk)].rstrip()
            break
    tail = body[-_TAIL_CHARS:]
    out = chat(messages=[
        {"role": "system", "content": "你是网文作者，接着上文往下写，只写新增内容。"},
        {"role": "user", "content": _append_prompt(tail, need, hi, chapter, context)},
    ], temperature=0.7, max_tokens=max(1500, int(need * 2.4)), role=role)
    add = count(out)
    # 模型有时会把上文重新抄一遍，抄的部分不算
    if add > _TAIL_CHARS and out[:40] in text:
        out = out[len(out) // 2:]
        add = count(out)
    # 续写超了预算就按句号截回去，别让一章干到 2200
    room = max(80, hi - count(body))
    if add > room + 40:
        out = _cut_to(out.strip(), room)
    good = count(out) >= _MIN_GAIN
    if not good:
        return text, False, ""
    out = _preclean(clean, out)
    merged = body + "\n\n" + out.strip()
    v_ok, v_reason = _check(validate, merged)
    if not v_ok:
        return text, False, v_reason
    return merged, True, ""


def fix(text: str, lo: int, hi: int, chat, chapter: int = 1,
        emit=None, stop=None, passes: int = 2,
        context: str = "", validate=None, role: str = "writer", clean=None) -> dict:
    """把一章按进 [lo, hi]；返回 {text, before, after, fixed, log, rejected}

    context: 本书设定+任务单（必传，改稿模型必须知道自己在改哪本书）
    validate: 一致性校验可调用对象（如 final_gate.check 包装），不合格的改稿直接丢弃
    role: 扩写/续写用的模型角色（writer），绝不再走未指定的默认槽位
    clean: 改稿输出进校验前的确定性净化（如 era_guard.autofix 把违和词机械换掉）；
           模型改稿顺手塞个违和词时，净化后再校验，不整份丢弃
    """
    text = text or ""
    before = count(text)
    log = []
    rejected = []

    def say(msg):
        log.append(msg)
        if emit:
            emit({"type": "processing", "chapter": chapter, "msg": msg})

    def stopped():
        return bool(stop and stop())

    if hi <= lo:
        lo, hi = int(lo * 0.9) or 1800, int(lo * 1.1) or 2200

    def trim_loop(label=""):
        """超长：每次最多删 15%，最多试 3 次；删不动/删过头就换段重试，不接摘要稿。"""
        nonlocal text
        for attempt in range(_TRIM_TRIES):
            if stopped():
                break
            cur = count(text)
            if cur <= hi:
                break
            over = cur - hi
            room = max(1, cur - lo)
            cap = min(max(_MIN_TRIM, int(cur * _MAX_TRIM_RATIO)), room)
            cut_min = min(max(_MIN_TRIM, over + 30), cap)
            cut_max = min(max(cut_min + 40, int(cur * _MAX_TRIM_RATIO)), room)
            cut_max = max(cut_min, cut_max)
            new, ok, why = _trim_by_ids(chat, text, lo, hi, chapter, context, validate,
                                        clean=clean, cut_min=cut_min, cut_max=cut_max, attempt=attempt + 1)
            if ok:
                text = new
                say(f"精简后 {count(text)} 字（删 {cur - count(text)} 字）")
                continue
            if why:
                rejected.append(why)
                say(f"精简第{attempt + 1}次不合格，换段重试：{why[:70]}")
            else:
                say(f"精简第{attempt + 1}次没效果，换段重试")
        
    # 超长：小幅多轮精简（单轮 ≤15%），不整章砍半
    if count(text) > hi:
        say(f"字数超标（{count(text)} 字 > {hi}），开始小幅精简（单轮最多删 15%）")
        trim_loop()

    # 偏短：最多两轮，一轮整章扩写、一轮接着往下写
    grew = False
    for i in range(passes):
        if stopped():
            break
        cur = count(text)
        if cur >= lo:
            break
        need = lo - cur + 100
        if i == 0 and cur >= lo * 0.82:
            # 差得不多，直接续写更自然，避免整章重写跑偏
            say(f"字数不足（{cur} 字 < {lo}），接着往下补 {need} 字")
            text, ok, why = _append(chat, text, need, lo, hi, chapter, context, validate, role, clean)
            method = "续写"
        elif i == 0:
            say(f"字数不足（{cur} 字 < {lo}），整章扩写到 {lo} 字")
            text, ok, why = _expand(chat, text, lo, hi, chapter, context, validate, role, clean)
            method = "扩写"
        else:
            say(f"还差（{cur} 字 < {lo}），再续一段")
            text, ok, why = _append(chat, text, need, lo, hi, chapter, context, validate, role, clean)
            method = "续写"
        now = count(text)
        if ok and now > cur:
            grew = True
            say(f"{method}完成，{now} 字")
        else:
            if why:
                rejected.append(why)
                say(f"{method}稿不合格，已丢弃保留原稿：{why[:80]}")
            else:
                say(f"{method}没效果，换别的试")
            if i == 0:
                continue
            break

    # 续写/扩写写嗨了超出上界：再收一轮（小幅多轮）。
    # 只有真的扩写/续写过才需要收——原本就超长的稿子前面已经精简过了，同一份稿子再跑纯属白跑。
    if grew and count(text) > hi and not stopped():
        say(f"续写超出上界（{count(text)} 字 > {hi}），收一收")
        trim_loop()

    after = count(text)
    fixed = lo <= after <= hi
    if not fixed and after < lo:
        say(f"仍然偏短：{after} 字（目标 {lo}–{hi}），建议手动补一段")
    elif not fixed and after > hi:
        say(f"仍然偏长：{after} 字（目标 {lo}–{hi}）")
    return {"text": text, "before": before, "after": after, "fixed": fixed,
            "log": log, "rejected": rejected}
