# -*- coding: utf-8 -*-
"""字数护栏 · 把一章按在目标字数里

模型（尤其中小参数）天然爱提前收尾：任务书写 2000 字，它写 1500 就"讲完了"。
一次扩写往往还是不够，所以这里做的是**循环**：

1. 超了 → 精简（只删不加）
2. 不够 → 整章扩写（最多两轮，保住剧情骨架；不再从章尾续写，避免重演剧情）
3. 每轮只认"真的变长了/变短了"的结果，最多两轮

结构性约束（第X轮修复）：
- 每个改稿调用都必须显式指定 role（扩写走 writer，精简走 reviser），
  不许再落到"默认槽位 1"那种没做过质量验证的通道；
- 扩写必须带上本书设定与任务单（context），否则模型只看半章就会另起一本；
- 每个改稿结果都要过 validate（调用方传入的一致性校验：主角/人物/世界观），
  不合格直接丢弃、保留原稿，绝不把改飞的稿子换进正文。

字数一律按**非空白字符**算，跟中文读者的"字数"口径一致。
"""
import re
import json

_MIN_GAIN = 60          # 一次改动少于这么多字，算没干活
_CTX_CHARS = 1800       # 改稿时给模型的"本书设定与任务单"长度
_MAX_TRIM_RATIO = 0.15  # 精简单次最多删全文的 15%（防止模型把精简做成"摘要"把一章砍半）
_MIN_TRIM = 40          # 精简单次最少要删这么多字（少于此算没删动）
_TRIM_CTX_CHARS = 600    # 精简时只带精简版任务单（不再每轮发 1800 字设定）
_TRIM_POOL_CHARS = 1200  # 精简只把候选段落发给模型，最多约 1200 字，不再每次重发整章
_EXPAND_CTX_CHARS = 600  # 局部扩写同样只带精简版任务单
# 超长时最多做 4 轮局部选句精简（每轮最多删当前正文的 15%，只删句不改写）。
# 不整章重写：即使护栏没能压进目标带，也保留改后稿并记警告。
_TRIM_TRIES = 4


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
#   修改带（容差带之外、必重写线之内）：先让字数护栏"改"（精简/整章扩写），改不动才重写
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


def _ctx(context: str, max_chars: int = _CTX_CHARS) -> str:
    c = (context or "").strip()
    if not c:
        return ""
    return ("【本书设定与任务单·改稿时必须严格遵守，一个字都不许换世界/换主角】\n"
            + c[:max_chars] + "\n\n")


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


def _pick_trim_candidates(paras, cut_max: int) -> list:
    """只挑最值得精简的候选段落（长、少对话、非短段），避免把整章句子清单发给模型。
    返回段落下标列表（保持原顺序）；删句仍只删模型点名的句子，其余段落原样保留。"""
    n = len(paras)
    if n <= 1:
        return list(range(n))
    ranked = []
    for i, p in enumerate(paras):
        p_txt = "".join(p) if isinstance(p, (list, tuple)) else str(p or "")
        ln = count(p_txt)
        if ln <= 0:
            continue
        quotes = sum(p_txt.count(ch) for ch in ('“', '”', '「', '」', '"'))
        # 长段落优先；口语对话多的段落少动（信息密度高、容易删出剧情断点）
        score = ln + (50 if quotes == 0 else -quotes * 6) + (30 if ln >= 90 else 0)
        ranked.append((score, i, ln))
    ranked.sort(reverse=True)
    pool_target = min(_TRIM_POOL_CHARS, max(int(cut_max * 2.2), 260))
    chosen, total = [], 0
    for _, i, ln in ranked:
        if chosen and total >= pool_target:
            break
        if chosen and total + ln > _TRIM_POOL_CHARS + 300 and total >= cut_max + 80:
            continue
        chosen.append(i)
        total += ln
    if not chosen:
        return list(range(n))
    return sorted(set(chosen))


def _pick_expand_para(paras, attempt: int = 1) -> int:
    """选一处最适合写厚的段落：按章节长度比例的若干落点轮换，只改这一段，不重发整章。"""
    if len(paras) <= 1:
        return 0
    order = (0.45, 0.25, 0.70, 0.12, 0.85, 0.60, 0.35, 0.55)
    ratio = order[(max(1, int(attempt)) - 1) % len(order)]
    total = sum(count(p) for p in paras)
    target = total * ratio
    cum, best, best_d = 0, 0, float("inf")
    for i, p in enumerate(paras):
        ln = count(p)
        mid = cum + ln / 2.0
        d = abs(mid - target)
        if ln >= 20 and d < best_d:
            best, best_d = i, d
        cum += ln
    return best


def _select_prompt(flat, cur: int, hi: int, lo: int, cut_min: int, cut_max: int,
                   chapter: int, context: str = "", attempt: int = 1) -> str:
    lines = []
    for i, s in enumerate(flat, 1):
        lines.append(f"{i}.（{count(s)}字）{s.strip()}")
    retry = ""
    if attempt > 1:
        retry = f"【第{attempt}次提醒】上一次挑的句数不够或删过头，这次请换一批句子、删够 {cut_min}–{cut_max} 字。\n"
    return (f"{_ctx(context, _TRIM_CTX_CHARS)}以下是小说第{chapter}章，现在 {cur} 字，超过上限 {hi} 字。\n"
            "下面只列出本章最值得精简的候选句子（来自几个长段落；其余段落保持原样，不会改动）。\n"
            "请从下面带编号的句子里挑出要删的句子，只输出编号的 JSON 数组（例如 [3, 12, 27]）。\n"
            f"要求：被挑中句子的字数总和在 {cut_min}–{cut_max} 字之间（最终全文落在 {lo}–{hi} 字）。\n"
            "优先删：重复的动作描写、解释性心理、同义反复的形容词、可有可无的过渡句；\n"
            "必须保留：剧情节点、对话里的关键信息、伏笔、人物名、地名、数字物证。\n"
            f"{retry}只输出 JSON 数组，不要解释、不要输出正文。\n\n"
            "【候选句子清单】\n" + "\n".join(lines))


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
    flat_all = [s for para in paras for s in para]
    if len(flat_all) < 4:
        return text, False, "句子太少，无法选句精简"
    # 只把候选段落里的句子发给模型（最多约 1200 字），不再每轮把整章 2000+ 字重发一遍。
    cand_para_idx = set(_pick_trim_candidates(paras, cut_max))
    entries = []  # (全章句子全局编号, 句子)
    gk = 0
    for pi, para in enumerate(paras):
        for sent in para:
            gk += 1
            if pi in cand_para_idx:
                entries.append((gk, sent))
    if len(entries) < 2:
        entries = [(i, s) for i, s in enumerate(flat_all, 1)]
    prompt_flat = [s for _, s in entries]
    out = chat(messages=[
        {"role": "system", "content": "你是网文编辑，只挑选要删的句子编号，只输出 JSON 数组。"},
        {"role": "user", "content": _select_prompt(prompt_flat, cur, hi, lo, cut_min, cut_max, chapter, context, attempt)},
    ], temperature=0.2, max_tokens=500, role=role, stage="length_trim")
    local_ids = []
    try:
        raw = (out or "").strip()
        lb = raw.find("[")
        rb = raw.rfind("]")
        if lb >= 0 and rb > lb:
            arr = json.loads(raw[lb:rb + 1])
            local_ids = [int(x) for x in arr if isinstance(x, (int, float, str)) and str(x).strip().lstrip("-").isdigit()]
        else:
            local_ids = [int(x) for x in re.findall(r"\d+", raw)]
    except Exception:
        local_ids = []
    local_ids = sorted({i for i in local_ids if 1 <= i <= len(entries)})
    ids = sorted({entries[i - 1][0] for i in local_ids})
    if not ids:
        return text, False, "精简没选出句子（模型没给有效编号）"
    # 模型经常一次挑多（真机实测：上限 360 字却挑了 804/850 字）。
    # 不再因此判失败重试，而是从它已经选中的句子里按顺序确定性地取一个不超过 cut_max 的子集，
    # 尽量凑到 cut_min；只删模型认可的句子，不改写原文，也不多烧一次模型调用。
    cut = sum(count(flat_all[i - 1]) for i in ids)
    if cut > cut_max:
        kept_ids = []
        picked_total = 0
        for i in ids:
            c = count(flat_all[i - 1])
            if picked_total + c <= cut_max:
                kept_ids.append(i)
                picked_total += c
                if picked_total >= cut_min:
                    break
        ids = kept_ids
        cut = picked_total
        if not ids:
            return text, False, f"精简选中的句子都太长，无法在 {cut_max} 字内删句"
    if cut < max(20, int(cut_min * 0.6)):
        return text, False, f"精简选句太少（要求删 {cut_min}–{cut_max} 字，只挑了 {cut} 字）"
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


def _expand(chat, text, lo, hi, chapter, context="", validate=None, role="writer", clean=None,
            attempt: int = 1):
    """局部扩写：只挑一段发给模型写厚并替换该段，不再重发整章、也不再让模型输出整章。"""
    paras = [p.strip() for p in (text or "").split("\n") if p.strip()]
    if not paras:
        return text, False, ""
    cur = count(text)
    idx = _pick_expand_para(paras, attempt)
    block = paras[idx]
    block_n = count(block)
    need = max(80, lo - cur + 60)
    target = block_n + need
    prev_tail = paras[idx - 1][-100:] if idx > 0 else ""
    next_head = paras[idx + 1][:100] if idx + 1 < len(paras) else ""
    around = ""
    if prev_tail:
        around += f"【上一段结尾·只用来承接，不要改写】\n{prev_tail}\n"
    if next_head:
        around += f"【下一段开头·只用来衔接，不要改写】\n{next_head}\n"
    prompt = f"""{_ctx(context, _EXPAND_CTX_CHARS)}以下是小说第{chapter}章中需要写厚的一段，全文现在 {cur} 字，低于 {lo} 字。
请只把下面这一段写厚：从 {block_n} 字扩到约 {target} 字（多写 {need} 字左右，不要超过 {hi} 字）。
{around}
【要求】
1. 只改这一段，把这一段写厚：加动作、神态、环境里的实物细节和对话来回；不许改剧情走向、不许加新人物、不许改结局；
2. 这一段里已经发生的事、对话信息、人物名、地点、数字物证都要保留，不许删掉、不许换顺序；
3. 不要复述上一段或下一段的内容，不要写“与此同时/另一边”，不要写章节标题、场景编号、“本章完”或总结；
4. 直接输出扩写后的这一段正文，不要解释，不要输出其他段落。

【原文段落开始】
{block}
【原文段落结束】"""
    out = chat(messages=[
        {"role": "system", "content": "你是网文作者，只把指定的一段写厚，不改剧情，不输出其他段落。"},
        {"role": "user", "content": prompt},
    ], temperature=0.65, max_tokens=max(600, min(int(target * 1.9) + 200, int((hi or 2000) * 1.5))),
        role=role, stage="length_expand")
    out = _preclean(clean, out)
    out = re.sub(r"^```[a-zA-Z]*\s*", "", (out or "").strip())
    out = out.replace("```", "").strip()
    if not out or count(out) < block_n + 20:
        return text, False, ""
    # 防止模型不听话把整章或其他段也吐出来：替换段明显超过目标需求就丢弃
    if count(out) > target + max(400, int(need * 0.8)):
        return text, False, ""
    new_paras = list(paras)
    new_paras[idx] = out
    new = "\n\n".join(new_paras)
    n_new = count(new)
    if n_new - cur < _MIN_GAIN or n_new > hi * 1.25:
        return text, False, ""
    v_ok, v_reason = _check(validate, new)
    if not v_ok:
        return text, False, v_reason
    return new, True, ""

def fix(text: str, lo: int, hi: int, chat, chapter: int = 1,
        emit=None, stop=None, passes: int = 1,
        context: str = "", validate=None, role: str = "writer", clean=None) -> dict:
    """把一章按进 [lo, hi]；返回 {text, before, after, fixed, log, rejected}

    context: 本书设定+任务单（必传，改稿模型必须知道自己在改哪本书）
    validate: 一致性校验可调用对象（如 final_gate.check 包装），不合格的改稿直接丢弃
    role: 扩写用的模型角色（writer），绝不再走未指定的默认槽位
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
        """超长：每次最多删 15%，最多试 _TRIM_TRIES 次；删不动/删过头就换段重试，不接摘要稿。"""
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

    # 偏短：只做局部扩写（不是另起炉灶重写整章）。明显偏短（低于下限 72%）时最多扩两轮；
    # 即使仍偏短也保留扩写后的稿子并记警告，绝不交给外层把整章判废重写。
    grew = False
    if passes <= 1 and count(text) < int(lo * 0.72):
        say(f"字数明显不足（{count(text)} 字 < 下限 {lo} 的 72%），改为最多两轮局部扩写（不整章重写）")
        passes = 2
    for i in range(passes):
        if stopped():
            break
        cur = count(text)
        if cur >= lo:
            break
        say(f"字数不足（{cur} 字 < {lo}），局部扩写一段到约 {lo} 字（只改一段，不重发整章）" +
            ("（第2轮）" if i else ""))
        text, ok, why = _expand(chat, text, lo, hi, chapter, context, validate, role, clean,
                                attempt=i + 1)
        method = "扩写"
        now = count(text)
        if ok and now > cur:
            grew = True
            say(f"{method}完成，{now} 字")
        else:
            if why:
                rejected.append(why)
                say(f"{method}稿不合格，已丢弃保留原稿：{why[:80]}")
            else:
                say(f"{method}没效果")
            if i == 0:
                continue
            break

    # 扩写写嗨了超出上界：再收一轮小幅精简。
    # 只有真的扩写过才需要收——原本就超长的稿子前面已经精简过了，同一份稿子再跑纯属白跑。
    if grew and count(text) > hi and not stopped():
        say(f"扩写超出上界（{count(text)} 字 > {hi}），收一收")
        trim_loop()

    after = count(text)
    fixed = lo <= after <= hi
    if not fixed and after < lo:
        say(f"仍然偏短：{after} 字（目标 {lo}–{hi}），建议手动补一段")
    elif not fixed and after > hi:
        say(f"仍然偏长：{after} 字（目标 {lo}–{hi}）")
    return {"text": text, "before": before, "after": after, "fixed": fixed,
            "log": log, "rejected": rejected}
