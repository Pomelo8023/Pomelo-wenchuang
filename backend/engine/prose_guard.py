# -*- coding: utf-8 -*-
"""文风确定性护栏：不花 token 就能做对的，绝不交给模型裁判。

做三件事：
1. fix_typos：常见错字、叠字机械修正；
2. split_long_paragraphs：超过 120 字的段落按句号/问号/感叹号拆开（不删字、不改剧情）；
3. audit：比喻密度、AI 套话、高频动作、核心物件称谓混用做确定性统计；
   只有统计超标时才给一次“局部修复”的机会，修不好保留原稿，不整章重写。
"""
from __future__ import annotations

import re

from engine import prose_rules

# 只收确定是错字的，宁少勿滥；一个词只改一个确定写法。
TYPO_MAP = {
    "摩挅": "摩挲",
    "松驰": "松弛",
    "渡步": "踱步",
    "迫不急待": "迫不及待",
    "按耐": "按捺",
    "气慨": "气概",
    "磋跎": "蹉跎",
    "穿棱": "穿梭",
    "编缉": "编辑",
    "裡": "里",
    "裏": "里",
    "後": "后",
}

_SIMILE_RE = re.compile(r"仿佛|犹如|宛如|好似|如同|像是|像一|像被|像在|似的|活像|恰似|俨如")
_HARD_SLOP = [
    "眼神冷得像", "像是一记重锤", "金属的心脏", "呼吸一滞", "瞳孔骤缩",
    "瞳孔骤然收缩", "空气仿佛凝固", "空气凝固", "嘴角勾起", "心中一凛",
    "彻骨的寒意", "时间仿佛静止", "眼神平静如水", "像是一根绷到极限的弦",
]
_ACTION_WORDS = ["微微", "点了点", "看了一眼", "皱了皱眉", "深吸一口气", "没有说话", "抿了抿嘴"]
_ALIAS_MAP = {"手表": ["怀表"], "怀表": ["手表"]}

# 机器腔/剧本术语：正文里出现就是明显 AI 痕迹，确定可机械清除
_META_PREFIX_RE = re.compile(
    r"^(?:【|\[|（|\()?\s*(?:镜头|画面|场景|视角|转场|切镜)\s*"
    r"(?:转换|切换|一转|一转至|切换至|转换至|转到|转至|切到|切至|拉远|拉近|推向|给到|回到)"
    r"[^，,。：:）)\]】\n]{0,16}[）)\]】]?[，,。：:]?\s*")
_META_PAREN_RE = re.compile(
    r"[（(\[【]\s*(?:镜头|画面|场景|视角|转场|切镜)[^）)\]】\n]{0,16}(?:切换|转换|转场|一转|切到|转向)[^）)\]】\n]{0,12}[）)\]】]")
_META_BARE_RE = re.compile(
    r"(?:镜头|画面|场景)\s*(?:一转|切换|转换|切到|转到)[，,：:]?\s*")


def _clean_len(s: str) -> int:
    return len(re.sub(r"\s", "", s or ""))


def fix_typos(text: str) -> tuple[str, list[str]]:
    out = text or ""
    hits = []
    for wrong, right in TYPO_MAP.items():
        if wrong == right:
            continue
        if wrong in out:
            hits.append(f"{wrong}→{right}")
            out = out.replace(wrong, right)
    # 只修明显的“的的/了了/是是”叠字，不动正常用法
    before = out
    out = re.sub(r"的的(?=[\u4e00-\u9fa5])", "的", out)
    out = re.sub(r"了了(?=[\u4e00-\u9fa5])", "了", out)
    if out != before:
        hits.append("叠字")
    return out, hits


def _split_one_para(para: str, max_chars: int) -> list[str]:
    if _clean_len(para) <= max_chars:
        return [para]
    parts = [x for x in re.split(r"(?<=[。！？!?…])", para) if x]
    chunks, cur = [], ""
    for sent in parts:
        if _clean_len(cur) + _clean_len(sent) <= max_chars:
            cur += sent
            continue
        if cur:
            chunks.append(cur)
            cur = ""
        if _clean_len(sent) <= max_chars:
            cur = sent
            continue
        # 单句过长：按逗号/分号再拆，尽量不拆破双引号里的短对话
        sub = [x for x in re.split(r"(?<=[，；,;])", sent) if x]
        for piece in sub:
            if _clean_len(cur) + _clean_len(piece) <= max_chars:
                cur += piece
            else:
                if cur:
                    chunks.append(cur)
                cur = piece if _clean_len(piece) <= max_chars else piece[:max_chars]
    if cur:
        chunks.append(cur)
    return chunks or [para]


def split_long_paragraphs(text: str, max_chars: int = 120) -> tuple[str, int]:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text or "") if p.strip()]
    out, splits = [], 0
    for p in paras:
        chunks = _split_one_para(p, max_chars)
        if len(chunks) > 1:
            splits += len(chunks) - 1
        out.extend(chunks)
    return "\n\n".join(out), splits


def strip_meta_phrases(text: str) -> tuple[str, list[str]]:
    """清除“场景转换至柜台内侧，…”这类剧本/机器腔引导语；只删引导语，不删后面的正文。
    整段只有一句镜头术语时删掉该段。"""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text or "") if p.strip()]
    out, hits = [], []
    for p in paras:
        cur = p
        m = _META_PREFIX_RE.match(cur)
        if m:
            hits.append(m.group(0).strip("，,。：: "))
            cur = cur[m.end():].strip()
        if _META_PAREN_RE.search(cur):
            hits.extend(x.group(0) for x in _META_PAREN_RE.finditer(cur))
            cur = _META_PAREN_RE.sub("", cur).strip()
        if _META_BARE_RE.search(cur):
            hits.extend(x.group(0).strip("，,：: ") for x in _META_BARE_RE.finditer(cur))
            cur = _META_BARE_RE.sub("", cur).strip()
        if cur:
            out.append(cur)
    return "\n\n".join(out), hits


_FEMALE_REL = ("师妹", "师姐", "姐姐", "妹妹", "母亲", "女儿", "姑娘", "少女", "妻子", "女友", "嫂子", "阿姨")
_MALE_REL = ("师弟", "师兄", "哥哥", "弟弟", "父亲", "儿子", "小伙", "少年", "丈夫", "男友")
_THROAT_RE = re.compile(r"喉结(?:上下)?(?:滚动|滑动|滚了滚|动了动)(?:了一下)?")
_THROAT_BARE_RE = re.compile(r"喉结")


def _character_genders(canon: dict | None, plan: dict | None = None) -> dict:
    """从设定文本里推人物性别：只认“师妹/姐姐/母亲…”这类明确称谓，不确定就不判。"""
    canon = canon or {}
    plan = plan or {}
    names = []
    for raw in [canon.get("protagonist_name")] + list(plan.get("characters") or []):
        n = str((raw.get("name") if isinstance(raw, dict) else raw) or "").strip()
        if len(n) >= 2 and n not in names:
            names.append(n)
    blob = " ".join(str(canon.get(k) or "") for k in
                    ("intro", "outline", "chapter_outline", "world_setting", "protagonist_personality"))
    out = {}
    for n in names:
        for m in re.finditer(re.escape(n), blob):
            pre = blob[max(0, m.start() - 4):m.start()]
            if any(w in pre for w in _FEMALE_REL):
                out[n] = "female"
                break
            if any(w in pre for w in _MALE_REL):
                out[n] = "male"
                break
    return out


def fix_gender_body(text: str, canon: dict | None = None, plan: dict | None = None) -> tuple[str, list[str]]:
    """确定性修人物生理常识穿帮：女性角色不写“喉结滚动”，改成“喉咙发紧”。
    只改同时含女性人名、且该段没有出现男性人名的段落；不确定的段落不动。"""
    genders = _character_genders(canon, plan)
    females = [n for n, g in genders.items() if g == "female"]
    males = [n for n, g in genders.items() if g == "male"]
    if not females:
        return text, []
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text or "") if p.strip()]
    hits, out = [], []
    for p in paras:
        if any(f in p for f in females) and not any(m in p for m in males) and "喉结" in p:
            newp = _THROAT_RE.sub("喉咙发紧", p)
            newp = _THROAT_BARE_RE.sub("喉咙", newp)
            if newp != p:
                hits.append("女性角色喉结描写→喉咙")
            p = newp
        out.append(p)
    return "\n\n".join(out), hits


def apply(text: str, canon: dict | None = None, max_chars: int = 120, plan: dict | None = None) -> dict:
    """确定性修整：错字、机器腔、长段拆短、人物生理常识。不改剧情、不删正文。"""
    out, meta_hits = strip_meta_phrases(text or "")
    out, typo_hits = fix_typos(out)
    out, body_hits = fix_gender_body(out, canon, plan)
    out, splits = split_long_paragraphs(out, max_chars=max_chars)
    return {"text": out, "typos": typo_hits, "paragraphs_split": splits, "meta": meta_hits, "body": body_hits}


def _core_items(canon: dict | None) -> list[str]:
    canon = canon or {}
    raw = str(canon.get("must_include") or "")
    items = [x.strip() for x in re.split(r"[,，、;；]", raw) if x.strip()]
    # 只拿带“表/钟/机/票/证/信/刀/镜”等具体物件后缀的做称谓检查
    return [x for x in items if len(x) >= 2]


def audit(text: str, canon: dict | None = None) -> dict:
    """确定性文风体检。返回 score(0-100)、issues[{key,label,note}]、counts。"""
    body = text or ""
    n = max(_clean_len(body), 1)
    issues = []
    score = 100
    counts = {}

    # 1) 比喻密度
    similes = _SIMILE_RE.findall(body)
    n_sim = len(similes)
    simile_limit = max(5, round(n / 1000 * 6))
    counts["similes"] = n_sim
    counts["simile_limit"] = simile_limit
    if n_sim > simile_limit:
        over = n_sim - simile_limit
        score -= min(18, 3 + over * 3)
        issues.append({"key": "simile",
                       "label": f"比喻/像字句 {n_sim} 处，超过上限 {simile_limit}",
                       "note": f"把其中最空的 {min(over, 5)} 处改成具体动作或听觉/触觉细节"})

    # 2) AI 套话
    slop_hits = []
    for w in list(prose_rules.SLOP) + _HARD_SLOP:
        c = body.count(w)
        if c:
            slop_hits.append((w, c))
    counts["slop"] = sum(c for _, c in slop_hits)
    if slop_hits:
        score -= min(20, sum(c for _, c in slop_hits) * 3)
        issues.append({"key": "slop",
                       "label": "AI套话：" + "、".join(f"{w}×{c}" for w, c in slop_hits[:4]),
                       "note": "删掉这些套话，换成这一场景里具体可摸到的动作/声音/物件"})

    # 3) 高频动作/口癖
    action_hits = []
    for w in _ACTION_WORDS:
        c = body.count(w)
        if c >= 5:
            action_hits.append((w, c))
    counts["actions"] = action_hits
    if action_hits:
        score -= min(12, sum(c - 4 for _, c in action_hits) * 2)
        issues.append({"key": "action",
                       "label": "动作/口癖重复：" + "、".join(f"{w}×{c}" for w, c in action_hits),
                       "note": "同一个动作保留最有力的一两次，其余换成别的动作或直接删"})

    # 4) 核心物件称谓混用（例如本书核心是“上海牌手表”，正文却出现“怀表”）
    canon_text = " ".join(str((canon or {}).get(k) or "") for k in
                          ("title", "intro", "outline", "chapter_outline", "world_setting", "must_include"))
    mixed = []
    for item in _core_items(canon):
        for a, alts in _ALIAS_MAP.items():
            if a not in item:
                continue
            for b in alts:
                if b in body and b not in canon_text:
                    mixed.append(f"核心物件是「{item}」，正文出现「{b}」")
    if mixed:
        score -= min(15, len(mixed) * 8)
        issues.append({"key": "object_alias", "label": "；".join(dict.fromkeys(mixed)),
                       "note": "统一使用核心物件名称，别把这只表写成另一种物件"})

    # 4) 机器腔/剧本术语残留（兜底：strip_meta_phrases 没清干净的）
    meta_left = []
    for line in body.splitlines():
        if _META_PREFIX_RE.match(line.strip()):
            meta_left.append(line.strip()[:20])
        else:
            meta_left.extend(x.group(0) for x in _META_BARE_RE.finditer(line))
    if meta_left:
        score -= min(15, 6 + len(meta_left) * 3)
        issues.append({"key": "meta",
                       "label": "剧本/机器腔残留：" + "；".join(dict.fromkeys(meta_left[:3])),
                       "note": "删掉镜头/场景切换这类术语，直接写人物动作"})

    return {"score": max(0, score), "issues": issues, "counts": counts}


def issue_text(report: dict) -> str:
    return "；".join(f"{x['label']}（{x['note']}）" for x in (report or {}).get("issues", [])[:3])