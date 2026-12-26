# -*- coding: utf-8 -*-
"""设定自洽性检查（模型无关）

目的：不管用户今天填什么题材，字段之间互相打架时必须先被拦下来——
小模型读到大纲里的"都市"就会真的搬到都市去写，靠改一次正文治不了本。

只做确定性规则判断，不花 token。
- check(canon) -> {ok, errors, warnings}
- repair(canon) -> {canon, changes}
- scan_text(text, canon) -> 正文里的时代穿帮词
"""
from __future__ import annotations

import re

MODERN = [
    "现代", "都市", "校园", "职场", "写字楼", "公司", "老板", "总裁", "白领",
    "程序员", "手机", "电脑", "汽车", "高铁", "地铁", "公交", "外卖", "快递",
    "直播", "网红", "明星", "网络", "网上", "微信", "支付宝", "二维码",
    "电话", "电视", "冰箱", "空调", "超市", "商场", "医院", "警察", "律师",
    "法院", "银行", "股票", "股市", "上市", "融资", "创业", "视频通话",
]
ANCIENT = [
    "上古", "远古", "原始", "先秦", "石器", "青铜", "部落", "氏族", "祭司",
    "长老", "火塘", "兽皮", "骨器", "燧石", "萨满", "巫祝", "王朝", "诸侯",
    "皇帝", "江湖", "武侠", "宗门", "修仙", "神話", "神话",
]

# 强现代词：出现在古代项目的大纲/正文里，基本可以判定穿帮
HARD_MODERN = ["公司", "上市", "手机", "电脑", "汽车", "股市", "融资", "创业",
               "总裁", "白领", "外卖", "快递", "直播", "微信", "支付宝", "地铁", "高铁"]

ERA_RULES = [
    (("上古", "远古", "原始", "石器", "部落"), "上古部落时代"),
    (("古代", "王朝", "诸侯", "江湖", "武侠", "修仙"), "古代王朝"),
    (("现代", "都市", "当代"), "现代都市"),
]


def _s(v) -> str:
    return v if isinstance(v, str) else ("" if v is None else str(v))


def _int(v, default=0):
    try:
        return int(float(_s(v).strip()))
    except Exception:
        return default


def _as_list(v) -> list:
    """canon 里这些字段有时是列表，有时是「、」分隔的一串字。"""
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[、,，+＋/]", v) if x.strip()]
    if isinstance(v, (list, tuple)):
        return [_s(x).strip() for x in v if _s(x).strip()]
    return []


def _has_any(text: str, words) -> list:
    t = text or ""
    return [w for w in words if w in t]


def era_kind(canon: dict) -> str:
    """粗判时代：ancient / modern / unknown"""
    era_txt = _s(canon.get("era")) + " " + _s(canon.get("world_setting"))[:300]
    hits_a = _has_any(era_txt, ANCIENT)
    hits_m = _has_any(era_txt, ["现代", "都市", "当代"])
    if hits_a and not hits_m:
        return "ancient"
    if hits_m and not hits_a:
        return "modern"
    return "unknown"


def check(canon: dict) -> dict:
    canon = canon or {}
    errors, warnings = [], []

    era = _s(canon.get("era"))
    era_label = _s(canon.get("era_label"))
    genre = _s(canon.get("genre"))
    world = _s(canon.get("world_setting"))
    intro = _s(canon.get("intro"))
    outline = _s(canon.get("outline")) + "\n" + _s(canon.get("chapter_outline"))

    kind = era_kind(canon)
    # 1) 时代自相矛盾：世界观是上古，标签/题材却是现代
    if kind == "ancient":
        bad = _has_any(era_label + " " + genre, MODERN)
        if bad:
            errors.append({
                "code": "ERA_CONFLICT", "field": "genre/era_label",
                "msg": f"世界观是上古/古代，但题材或时代标签写着「{'、'.join(bad[:3])}」——模型会照着标签搬到现代去写",
            })
        # 2) 大纲里混进现代事物
        bad2 = _has_any(outline, HARD_MODERN)
        if bad2:
            errors.append({
                "code": "OUTLINE_ANACHRONISM", "field": "outline",
                "msg": f"大纲里出现现代事物「{'、'.join(bad2[:3])}」，与上古世界观冲突",
            })
    elif kind == "modern":
        bad = _has_any(era_label + " " + genre + " " + world[:200], ["部落", "燧石", "骨器", "祭司"])
        if bad:
            errors.append({
                "code": "ERA_CONFLICT", "field": "era/world_setting",
                "msg": f"世界观是现当代，却出现「{'、'.join(bad[:3])}」这类远古设定",
            })

    # 3) 必写项与禁用词互撞
    must = _as_list(canon.get("must_include"))
    forbid = _as_list(canon.get("forbidden_words"))
    for m in must:
        if m and any(m == f for f in forbid):
            errors.append({"code": "MUST_FORBIDDEN_CLASH", "field": "must_include",
                           "msg": f"「{m}」同时在必写项和禁用词里"})

    # 4) 字数区间
    wmin, wmax = _int(canon.get("words_min")), _int(canon.get("words_max"))
    if wmin and wmax and wmin >= wmax:
        errors.append({"code": "WORDS_RANGE", "field": "words_min/words_max",
                       "msg": f"字数下限 {wmin} 不小于上限 {wmax}"})

    # 5) 主角
    p, pn = _s(canon.get("protagonist")).strip(), _s(canon.get("protagonist_name")).strip()
    if not p and not pn:
        errors.append({"code": "NO_PROTAGONIST", "field": "protagonist",
                       "msg": "没有填主角名——模型会自己发明一个主角，整本书就散了"})
    elif p and pn and p != pn:
        warnings.append({"code": "PROTAGONIST_MISMATCH", "field": "protagonist_name",
                         "msg": f"主角字段不一致：「{p}」vs「{pn}」，正文会两个名字混用"})

    # 6) 设定空壳
    if len(world.strip()) < 15:
        warnings.append({"code": "THIN_WORLD", "field": "world_setting",
                         "msg": "世界观描述过短，小模型只能靠题材默认值即兴发挥"})
    if not era_label.strip():
        warnings.append({"code": "NO_ERA_LABEL", "field": "era_label",
                         "msg": "没有时代标签，开写前建议补一个"})

    return {"ok": not errors, "errors": errors, "warnings": warnings, "era_kind": kind}


def _guess_era_label(canon: dict) -> str:
    era_txt = _s(canon.get("era")) + " " + _s(canon.get("world_setting"))[:200]
    for keys, label in ERA_RULES:
        if any(k in era_txt for k in keys):
            return label
    return ""


def repair(canon: dict) -> dict:
    """只做确定性修复，不猜设定；改不动的留给人工。"""
    import copy
    new = copy.deepcopy(canon or {})
    changes = []
    kind = era_kind(new)

    def _set(field, value, reason):
        before = new.get(field)
        if before != value:
            new[field] = value
            changes.append({"field": field, "before": before, "after": value, "reason": reason})

    # 时代标签
    if kind == "ancient":
        bad = _has_any(_s(new.get("era_label")), MODERN)
        if bad or not _s(new.get("era_label")).strip():
            _set("era_label", _guess_era_label(new) or "古代", "按世界观推导时代标签")

        # 题材：剔掉现代标签，从 tags 里重建
        if _has_any(_s(new.get("genre")), MODERN):
            tags = _as_list(new.get("tags"))
            keep = [_s(t).strip() for t in tags
                    if _s(t).strip() and not _has_any(_s(t), MODERN)]
            if keep:
                _set("genre", "·".join(keep[:3]), "剔除与现代设定冲突的题材标签")

        # 必写项里的禁用词
        must = _as_list(new.get("must_include"))
        forbid = _as_list(new.get("forbidden_words"))
        if must and forbid:
            kept = [m for m in must if m not in forbid]
            if len(kept) != len(must):
                _set("must_include", kept, "移除同时出现在禁用词里的必写项")

    # 字数区间：check 判的是 wmin >= wmax，所以这里也必须覆盖"相等"的情况，
    # 否则（历史上 save_settings 把三个字段写成同一个数）会出现一条永远修不掉的错误。
    wmin, wmax = _int(new.get("words_min")), _int(new.get("words_max"))
    if wmin and wmax and wmin > wmax:
        _set("words_min", wmax, "下限大于上限，已对调")
        _set("words_max", wmin, "下限大于上限，已对调")
    elif wmin and wmax and wmin == wmax:
        _lo, _hi = max(300, int(wmin * 0.9)), int(wmin * 1.1)
        _set("words_min", _lo, "上下限相同，按 ±10% 展开成区间")
        _set("words_max", _hi, "上下限相同，按 ±10% 展开成区间")

    # 主角名：两个历史字段必须互相对齐，否则页面填了 name、开写却读到旧的空字段
    p, pn = _s(new.get("protagonist")).strip(), _s(new.get("protagonist_name")).strip()
    if p and not pn:
        _set("protagonist_name", p, "用 protagonist 补齐 protagonist_name")
    elif pn and not p:
        _set("protagonist", pn, "用 protagonist_name 补齐 protagonist")

    return {"canon": new, "changes": changes}


def scan_text(text: str, canon: dict) -> dict:
    """正文里的时代穿帮词：古代项目出现现代名词就报。"""
    if era_kind(canon) != "ancient":
        return {"count": 0, "hits": []}
    hits = []
    for w in MODERN:
        n = (text or "").count(w)
        if n:
            hits.append({"word": w, "n": n})
    hits.sort(key=lambda x: -x["n"])
    return {"count": sum(h["n"] for h in hits), "hits": hits[:8]}


def brief(res: dict) -> str:
    if res.get("errors"):
        return "设定冲突：" + "；".join(e["msg"] for e in res["errors"][:3])
    if res.get("warnings"):
        return "设定提醒：" + "；".join(w["msg"] for w in res["warnings"][:3])
    return "设定自洽"
