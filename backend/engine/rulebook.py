# -*- coding: utf-8 -*-
"""规则台账 + 决策分级（自动化闭环的"大脑"）

目的：判断层只负责"发现了什么"，这里负责"该怎么处理"。
- auto_fix  可由事实推导，直接改
- auto_redo 能用规则判废，让引擎重做一次
- ask_human 涉及创作意图，拦下问人
- warn      只提醒

自动降级：同一规则被拦下 >=5 次且从未修好过，视为误拦，降级成提醒。
"""
LEVELS = ("auto_fix", "auto_redo", "ask_human", "warn")

RULES = {
    "ERA_CONFLICT": ("auto_fix", "时代标签与世界观冲突，按世界观推导", "all"),
    "NO_ERA_LABEL": ("auto_fix", "缺时代标签，按世界观推导", "all"),
    "MUST_FORBIDDEN_CLASH": ("auto_fix", "必写项撞禁用词，移除该必写项", "all"),
    "WORDS_RANGE": ("auto_fix", "字数上下限颠倒，对调", "all"),
    "PROTAGONIST_MISMATCH": ("auto_fix", "两处主角名不一致，以 protagonist 为准", "all"),
    "OUTLINE_ANACHRONISM": ("ask_human", "大纲混进现代事物，需要人改剧情", "ancient"),
    "NO_PROTAGONIST": ("ask_human", "没有主角，模型会自己发明一个", "all"),
    "THIN_WORLD": ("warn", "世界观太空，小模型会照题材默认值瞎编", "all"),
    "OFFTOPIC": ("auto_redo", "正文没出现主角，判废重做", "all"),
    "ANACHRONISM_TEXT": ("auto_redo", "正文出现时代穿帮词", "ancient"),
    "FORMAT_LEAK": ("auto_fix", "正文漏出批注/场景标头，自动清除", "all"),
    "AUTO_FIX": ("auto_fix", "自动修复记录", "all"),
}
DEFAULT_LEVEL = "ask_human"
DOWNGRADE_MIN_BLOCK = 5


def desc_of(code: str) -> str:
    return RULES.get(code, ("", "未登记规则", "all"))[1]


def scope_of(code: str) -> str:
    return RULES.get(code, (DEFAULT_LEVEL, "", "all"))[2]


def applicable(code: str, era_kind) -> bool:
    """规则是否适用于这个世界的类型（ancient / modern / None 表示不筛选）"""
    sc = scope_of(code)
    if sc == "all" or not era_kind or era_kind == "unknown":
        return True
    return sc == era_kind


def level_of(code: str, stats: dict | None = None) -> str:
    lv = RULES.get(code, (DEFAULT_LEVEL, ""))[0]
    if stats:
        s = stats.get(code) or {}
        if lv in ("auto_fix", "auto_redo") and s.get("blocked", 0) >= DOWNGRADE_MIN_BLOCK and s.get("fixed", 0) == 0:
            return "warn"
    return lv


def annotate(res: dict, stats: dict | None = None, era_kind=None) -> dict:
    """打级别；不适用的规则直接丢掉，不参与决策，避免换本书就误报"""
    kind = era_kind if era_kind is not None else res.get("era_kind")
    for key in ("errors", "warnings"):
        kept = []
        for f in res.get(key, []):
            code = f.get("code", "")
            if not applicable(code, kind):
                continue
            f["level"] = level_of(code, stats)
            kept.append(f)
        res[key] = kept
    return res


def decide(findings: list, stats: dict | None = None) -> dict:
    buckets = {"auto_fix": [], "auto_redo": [], "ask_human": [], "warn": []}
    for f in findings or []:
        lv = f.get("level") or level_of(f.get("code", ""), stats)
        buckets.setdefault(lv, buckets["warn"]).append(f)
    return {
        "auto_fix": buckets["auto_fix"],
        "auto_redo": buckets["auto_redo"],
        "must_ask": buckets["ask_human"],
        "warnings": buckets["warn"],
        "can_start": not buckets["ask_human"],
    }
