# -*- coding: utf-8 -*-
"""连贯性硬伤校验：时间线 / 场景转场 / 跨章关键物件衔接。

实测验证本14 第3章成品：
- 老周说卡车"后天"到，结尾又写"昨晚停在那里的卡车"——时间线打架；
- 人物刚从后院土屋出来，下一段直接站在供销社门口——无过渡硬跳场；
- 上一章结尾主角手里是电子管，本章开头攥着几张工业券，没交代来源——跨章物件凭空出现。
读者/编辑模型都漏掉了这些，说明只靠"打分"兜不住，需要专门的场记校验：
每次让轻量模型只报"有原文证据的硬伤"，代码侧再核对证据句确实出现在正文里，
证据对不上或模型调用失败一律放行（宁可漏报，不误杀）。
"""
from __future__ import annotations

import json
import os
import re

from engine.llm import chat
from engine.text_utils import extract_json as _extract_json, split_paras as _paras


def _norm(s) -> str:
    return re.sub(r"[\s，。！？、；：“”‘’\"'…—\-（）()《》【】\[\]·,.!?;:]+", "", str(s or ""))


def _int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _locate(paras: list, para, quote: str) -> int:
    """证据句必须真的出现在正文里；优先落在所指段落，段号偏一位时全章定位。
    返回证据句实际所在段号（1 起），找不到/太短返回 0。"""
    q = _norm(quote)
    if len(q) < 4:
        return 0
    i = _int(para, 0)
    if 1 <= i <= len(paras) and q in _norm(paras[i - 1]):
        return i
    for k, p in enumerate(paras, 1):
        if q in _norm(p):
            return k
    return 0


def _person_list(canon: dict, plan: dict) -> list:
    chars = []
    canon = canon or {}
    plan = plan or {}
    for c in [canon.get("protagonist_name") or canon.get("protagonist")] + list(plan.get("characters") or []):
        n = str((c.get("name") if isinstance(c, dict) else c) or "").strip()
        if n and n not in chars:
            chars.append(n)
    return chars


def check_time_consistency(text: str, canon: dict | None = None, plan: dict | None = None) -> dict:
    """时间线词：同一件事/同一个时间点前后说法打架（例："卡车后天到" vs "昨晚停在那里的卡车"）。"""
    text = (text or "").strip()
    if not text:
        return {"ok": True, "problems": [], "claims": []}
    paras = _paras(text)
    numbered = "\n".join(f"[{i}] {p[:260]}" for i, p in enumerate(paras, 1))
    prompt = f"""你是校对编辑。只查正文里的“时间线矛盾”：同一件事/同一个时间点前后说法对不上
（例如前文说某车后天到，后文又说那车昨晚停在那里；前文说明天一早去卸货，但又说后天车才来）。
自然的时间推移（清晨→中午→傍晚）不算矛盾。

【正文（段落编号）】
{numbered[:7500]}

先在心里把带时间词（昨天/昨晚/今天/明天/后天/次晨/当晚等）的句子排成一条时间线，再找矛盾。
只输出 JSON：
{{"claims":[{{"para":28,"event":"卡车/返厂车到厂","when":"后天"}}],
"problems":[{{"para":35,"quote":"必须原样出现在正文里的8-25字原文","issue":"一句话说明和哪段哪句矛盾"}}]}}
没有矛盾就输出 {{"claims":[],"problems":[]}}。必须原样引用，不要编造。只输出 JSON。"""
    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.1, max_tokens=900, fast=True, role="planner")
        data = _extract_json(raw)
    except Exception:
        return {"ok": True, "problems": [], "claims": []}

    problems, claims = [], []
    for item in (data.get("claims") or [])[:12]:
        if isinstance(item, dict):
            claims.append({"para": _int(item.get("para"), 0),
                           "event": str(item.get("event") or "")[:40],
                           "when": str(item.get("when") or "")[:20]})
    raw_probs = data.get("problems") if isinstance(data.get("problems"), list) else data.get("time_problems")
    for item in (raw_probs or [])[:4]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()
        actual = _locate(paras, item.get("para"), quote)
        if not actual:
            continue
        issue = str(item.get("issue") or "").strip()[:90] or "同一件事的时间说法前后对不上"
        txt = f"时间线矛盾：第{actual}段『{quote[:24]}』——{issue}"
        if txt not in problems:
            problems.append(txt)
    return {"ok": not problems, "problems": problems[:5], "claims": claims}


# TWO_PASS_SCENE：两遍处理。第一遍只让模型逐段标主角所在地点；代码找地点变化点，
# 第二遍先用过渡词/时间词表核实，表里没有的才让模型判定一次。宁可漏报，不误杀。
_MOVE_RE = re.compile(r"(?:走|跑|来到|走到|走进|走出|穿过|穿进|回到|转回|出门|出了门|进门|进了|进屋|跨过|跨进|推开门|推开|转身|沿路|赶往|赶到|到了|抵达|坐车|骑车|回家|回去|返回|跟上|跟着|往.{0,5}(?:去|走)|第二天|次日|翌日|当晚|傍晚|深夜|清晨|天亮|与此同时|另一边|镜头)")
# 场景级锚点：带这些词的才是“换了场所/房间”；没有锚点的（墙角/工具台/柜台/桌边）
# 多半只是同一间屋子里的家具级位移，模型标成两个词也不该判硬跳场。
_SCENE_ANCHORS = ("铺", "店", "屋", "房", "院", "街", "巷", "路", "厂", "社", "室", "馆", "楼", "场",
                  "站", "村", "镇", "城", "山", "河", "家", "学校", "医院", "门口", "门外")
_SUBPLACE = ("墙角", "角落", "工具台", "工作台", "柜台", "柜台上", "柜台前", "柜台后", "柜台边", "桌边",
             "桌前", "桌旁", "桌上", "窗边", "窗台", "门边", "门口内侧", "内侧", "旁边", "前面", "后面",
             "里面", "外间", "里间", "里屋门口", "工具台前", "工作台前", "台前", "台边")


def _same_scene(a: str, b: str) -> bool:
    """两个地点名是否只是同一间屋子里的位置细差（不是真跳场）。"""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return True
    if na == nb:
        return True
    a_scene = any(w in na for w in _SCENE_ANCHORS)
    b_scene = any(w in nb for w in _SCENE_ANCHORS)
    if not a_scene and not b_scene:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if short and long.startswith(short):
        rest = long[len(short):]
        if rest in _SUBPLACE or rest in ("内", "里", "中"):
            return True
    # 同前缀同场所：“铺子柜台/铺子工作台”“供销社柜台/供销社后院”只是同一处场所里的位置细差
    lcp = os.path.commonprefix([na, nb])
    if len(lcp) >= 2 and any(w in lcp for w in ("铺", "店", "屋", "房", "院", "社", "室", "馆", "楼", "厂", "家", "学校", "医院")):
        return True
    return False


def check_scene_jumps(text: str, canon: dict | None = None, plan: dict | None = None) -> dict:
    """两遍处理的转场检查：逐段标地点 → 地点变化点 → 过渡词表核实 → 存疑处再让模型判定。"""
    text = (text or "").strip()
    if not text:
        return {"ok": True, "problems": [], "jumps": [], "places": []}
    paras = _paras(text)
    if len(paras) < 2:
        return {"ok": True, "problems": [], "jumps": [], "places": []}
    canon = canon or {}
    plan = plan or {}
    pn = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
    numbered = "\n".join(f"[{i}] {p[:180]}" for i, p in enumerate(paras, 1))
    prompt = f"""你是场记。读下面正文，逐段记录“这一段结尾时，主角{pn or '主角'}所在的场景”，地点要按“场景”粒度命名（例：供销社柜台、供销社后院、后院土屋、村口、集市摊位）。同一地点不要换着叫法；没有换地点就沿用上一段的写法；实在判断不出就沿用上一段。
特别注意：同一间屋子/铺子内部的移动（墙角→工具台、柜台→桌前、门口内侧→柜台）不算换场景，必须沿用同一个场景名；只有跨房间、跨门到室外、换建筑或换场地才算新场景。

【正文（段落编号）】
{numbered[:7000]}

只输出 JSON：{{"places":[{{"para":1,"place":"..."}},{{"para":15,"place":"..."}}]}}
每段都输出一条，不要解释。只输出 JSON。"""
    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.0, max_tokens=1200, fast=True, role="planner")
        data = _extract_json(raw)
    except Exception:
        return {"ok": True, "problems": [], "jumps": [], "places": []}

    raw_places = data.get("places") if isinstance(data.get("places"), list) else []
    by_para = {}
    for item in raw_places:
        if not isinstance(item, dict):
            continue
        i = _int(item.get("para"), 0)
        place = str(item.get("place") or "").strip()
        if 1 <= i <= len(paras) and place:
            by_para[i] = place
    if not by_para:
        return {"ok": True, "problems": [], "jumps": [], "places": []}
    # 缺失段落沿用上一段地点
    places = {}
    last = ""
    for i in range(1, len(paras) + 1):
        if by_para.get(i):
            last = by_para[i]
        places[i] = last
    if not places.get(1):
        return {"ok": True, "problems": [], "jumps": [], "places": []}

    problems, jumps = [], []
    prev_place = places[1]
    prev_para = 1
    for i in range(2, len(paras) + 1):
        cur_place = places.get(i) or prev_place
        if _same_scene(cur_place, prev_place):
            prev_place = cur_place
            continue
        # 地点发生变化：看后段（及再后一段）有没有过渡动作/时间词
        window = paras[i - 1]
        if i < len(paras):
            window += "\n" + paras[i]
        # 前一段结尾的"走出/离开"也算过渡
        window += "\n" + paras[prev_para - 1]
        if _MOVE_RE.search(window):
            prev_place, prev_para = cur_place, i
            continue
        # 词表没找到过渡 → 只让模型对这个存疑点判断一次
        quote = paras[i - 1][:24]
        ctx = f"[{prev_para}] {paras[prev_para - 1]}\n[{i}] {paras[i - 1]}"
        if i < len(paras):
            ctx += f"\n[{i + 1}] {paras[i]}"
        p2 = f"""下面两段之间，地点从「{prev_place}」变成了「{cur_place}」，请判断是不是“没有过渡动作的硬跳场”。
移动过渡包括：走到/来到/穿过/回到/出门/进了/推开门/跨过门槛/转身走向/沿路走/时间跳到第二天等。
【上下文（段落编号）】
{ctx}
只输出 JSON：{{"jump":true,"quote":"后一段里原样出现的8-24字","issue":"缺什么过渡"}}
若不是硬跳场输出 {{"jump":false}}。只输出 JSON。"""
        try:
            raw2 = chat(messages=[{"role": "user", "content": p2}],
                        temperature=0.0, max_tokens=300, fast=True, role="planner")
            d2 = _extract_json(raw2)
        except Exception:
            d2 = {}
        if d2.get("jump") is True:
            q2 = str(d2.get("quote") or quote).strip()
            actual = _locate(paras, i, q2)
            if actual:
                issue = str(d2.get("issue") or "").strip()[:90] or "地点瞬移，缺移动过渡"
                txt = f"硬跳场：第{prev_para}段「{prev_place[:16]}」→第{actual}段「{cur_place[:16]}」没有过渡：『{q2[:24]}』（{issue}）"
                if txt not in problems:
                    problems.append(txt)
                    jumps.append({"from_para": prev_para, "to_para": actual, "quote": q2,
                                  "from_place": prev_place[:16], "to_place": cur_place[:16], "issue": issue})
        prev_place, prev_para = cur_place, i
    return {"ok": not problems, "problems": problems[:5], "jumps": jumps, "places": places}


def check_timeline_scenes(text: str, canon: dict | None = None, plan: dict | None = None) -> dict:
    """兼容旧调用：时间线 + 转场分别用聚焦提示词各查一次（独立小任务比合并大任务抓得准）。"""
    a = check_time_consistency(text, canon, plan)
    b = check_scene_jumps(text, canon, plan)
    problems = []
    for p in (a.get("problems") or []) + (b.get("problems") or []):
        if p not in problems:
            problems.append(p)
    return {"ok": not problems, "problems": problems[:6],
            "time": a.get("claims") or [], "scenes": b.get("jumps") or []}


_RETURN_RE = re.compile(r"折返|返回|回来|回到|重新回来|重新回到|折回|赶回|推门进来|推门而入|推门进了|走进|走了进来|进了门|跨进|迈进|闯进来")


def check_cross_chapter(text: str, prev_text: str, canon: dict | None = None,
                        plan: dict | None = None, prev_note: str = "") -> dict:
    """跨章衔接：优先按上一章交接便条核对，本章开头防“凭空多出/凭空消失”。
    没有便条（旧章节/人工改过）时，才回退到原来的上一章结尾最后几段原文。"""
    text = (text or "").strip()
    prev_text = (prev_text or "").strip()
    prev_note = (prev_note or "").strip()
    if not text or (not prev_text and not prev_note):
        return {"ok": True, "problems": [], "items": []}
    canon = canon or {}
    plan = plan or {}
    cur_paras = _paras(text)
    numbered = "\n".join(f"[{i}] {p[:260]}" for i, p in enumerate(cur_paras[:10], 1))
    if prev_note:
        prev_block = f"【上一章交接便条（唯一核对依据，便条没写的事不要脑补）】\n{prev_note[:900]}"
        prev_label = "上一章交接便条"
    else:
        prev_paras = _paras(prev_text)
        prev_numbered = "\n".join(f"[{max(1, len(prev_paras) - 5) + i}] {p[:260]}"
                                  for i, p in enumerate(prev_paras[-5:]))
        prev_block = f"【上一章结尾（段落编号｜正文）】\n{prev_numbered[:1500]}"
        prev_label = "上一章结尾"
    prompt = f"""你是场记，只核对"{prev_label} → 本章开头"的关键状态衔接，不评价文采。

【人物名单】{json.dumps(_person_list(canon, plan), ensure_ascii=False)}
{prev_block}

【本章开头（段落编号｜正文）】
{numbered[:1800]}

只抓这几类一眼能看出的硬伤：
1. 上一章结束时的关键物件（票/券/单据/机器/工具/信物）在某人手里，本章开头变成在别人手里或不见了，且没有任何交代；
2. 上一章结束时明确被人拿走/没收/丢掉的物件，本章开头又回到主角手里，没有任何交代；
3. 本章开头主角拿出来当成关键筹码的物件（券/单据/钱/工具），上一章结束时他和身边人手里都没有、前文也没交代来源——像是凭空冒出来的；
4. 便条明确写着已离场/离开的人，本章开头无交代又在场动作/说话；但如果本章开头明确写了“折返/返回/回来/重新回来/推门进来/走进”等回场动作，不算矛盾。
普通环境物件（烟、水、桌椅、衣服）不算；"钱/票"如果是泛称（几张票、一点钱）且不推动剧情，不算。

只输出 JSON：
{{"problems":[{{"para":1,"quote":"本章开头原样出现的短句（8–30字）","issue":"一句话说明和上一章哪里对不上"}}]}}

规则：每条必须带 quote 且原样出现在所指段落里；没有硬伤输出 {{"problems":[]}}；宁可漏报，不要猜。
直接输出 JSON，不要解释。"""
    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.1, max_tokens=800, fast=True, role="planner")
        data = _extract_json(raw)
    except Exception:
        return {"ok": True, "problems": [], "items": []}

    problems, items = [], []
    for item in (data.get("problems") or [])[:3]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()
        actual = _locate(cur_paras, item.get("para"), quote)
        if not actual:
            continue
        issue = str(item.get("issue") or "").strip()[:90] or "关键物件出处对不上"
        # “离场的人又出现”类误报：原文自己写了折返/返回/走进，就不算无交代回场
        if any(w in issue for w in ("离场", "离开", "不在场", "已走")) and _RETURN_RE.search(quote):
            continue
        txt = f"跨章衔接矛盾（第{actual}段）『{quote[:24]}』——{issue}（和{prev_label}接不上）"
        if txt not in problems:
            problems.append(txt)
            items.append({"para": actual, "quote": quote, "issue": issue})

    return {"ok": not problems, "problems": problems, "items": items}


def problems_from_data(data: dict, paras: list) -> list:
    """把模型返回的 problems 条目转成带原文证据校验的硬伤列表（供合并场记复用）。"""
    problems = []
    if not isinstance(data, dict):
        return problems
    for item in (data.get("problems") or [])[:6]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()
        actual = _locate(paras, item.get("para"), quote)
        if not actual:
            continue
        issue = str(item.get("issue") or "").strip()[:90] or "与前文不一致"
        kind = str(item.get("type") or "").strip().lower()
        if any(k in kind for k in ("scene", "jump", "转场", "跳场")):
            label = "硬跳场"
        elif any(k in kind for k in ("cross", "跨章", "衔接")):
            label = "跨章衔接矛盾"
        else:
            label = "时间线矛盾"
        # 防止只有时间线证据却漏给跨章/转场：按 label 输出统一前缀，便于引擎识别与人工定位
        txt = f"{label}（第{actual}段）『{quote[:24]}』——{issue}"
        if txt not in problems:
            problems.append(txt)
    return problems[:6]


def check_all(text: str, canon: dict | None = None, plan: dict | None = None,
              prev_text: str | None = None, prev_note: str = "") -> dict:
    """合并版连贯性校验：时间线 + 转场 + 跨章衔接一次模型调用完成。

    旧版 check_all 要分别调 check_time_consistency / check_scene_jumps（还可能对每个存疑换场
    再问一次）/ check_cross_chapter，一章要 3–5 次请求且重复送全文。这里合并成一次 JSON 任务，
    并保留原有的“证据句必须真的出现在正文里”校验；调用失败/无证据一律放行（宁可漏报不误杀）。
    """
    text = (text or "").strip()
    if not text:
        return {"ok": True, "problems": [], "detail": {"mode": "merged", "skipped": "empty"}}
    paras = _paras(text)
    if len(paras) < 2:
        return {"ok": True, "problems": [], "detail": {"mode": "merged", "skipped": "too_short"}}
    canon = canon or {}
    plan = plan or {}
    pn = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
    numbered = "\n".join(f"[{i}] {p[:240]}" for i, p in enumerate(paras, 1))

    prev_block = ""
    prev_note = (prev_note or "").strip()
    prev_text = (prev_text or "").strip()
    if prev_note:
        prev_block = f"""【上一章交接便条（唯一跨章核对依据，没写的事不要脑补）】
{prev_note[:900]}
"""
    elif prev_text:
        prev_paras = _paras(prev_text)
        prev_numbered = "\n".join(f"[{max(1, len(prev_paras) - 5) + i}] {p[:220]}"
                                  for i, p in enumerate(prev_paras[-5:]))
        prev_block = f"""【上一章结尾（跨章核对依据）】
{prev_numbered[:1300]}
"""

    prompt = f"""你是小说连贯性校对员（场记），只找“有原文证据的硬伤”，不评文采、不改写。

【人物名单】{json.dumps(_person_list(canon, plan), ensure_ascii=False)}
{prev_block}【本章正文（段落编号）】
{numbered[:8000]}

只检查下面三类一眼能看出的硬伤：
1. timeline（时间线矛盾）：同一件事/同一个时间点前后说法打架；例如前面说“后天到”，后面又写成“昨晚就停在那”。
2. scene（硬跳场）：主角在同一场景内部的移动（柜台→桌前、墙角→工具台）不算；只有跨房间/出门/换建筑/换场地却没有“走到/推门/离开/时间跳到第二天”等过渡，才算硬跳场。
3. cross（跨章衔接矛盾，仅当提供了上一章交接便条/结尾时才查）：上一章明确在某人手里的关键物件，本章开头无交代到了别人手里或消失；上一章被拿走/丢掉的东西又凭空回到主角手里；本章开头当筹码的物件上一章没有也无可信来源；已离场的人无“折返/返回/走进”等动作又出现在场。

严格要求：
- 每条必须带 quote（8–30 字，必须逐字出现在你指的段里）；找不到原句就不要报。
- 没有硬伤就输出空数组；宁可漏报，不要猜。
- 只输出 JSON，不要解释：
{{"problems":[{{"type":"timeline|scene|cross","para":1,"quote":"原文原句","issue":"一句话说明矛盾"}}]}}"""

    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.1, max_tokens=900, fast=True, role="planner")
        data = _extract_json(raw)
    except Exception:
        return {"ok": True, "problems": [], "detail": {"mode": "merged", "error": True}}
    if not isinstance(data, dict):
        return {"ok": True, "problems": [], "detail": {"mode": "merged", "error": True}}

    problems = problems_from_data(data, paras)
    return {"ok": not problems, "problems": problems, "detail": {"mode": "merged", "count": len(problems)}}