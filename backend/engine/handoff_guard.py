# -*- coding: utf-8 -*-
"""上一章交接便条 vs 本章任务单：确定性冲突检查（不依赖模型自由发挥）。

实测新书第2章：上一章最后画面已经是“周砚拿着收音机和粮票走向门口”，
任务单却写“站在供销社侧巷阴影里……把粮票推过柜台边缘”，写手照着任务单
就把已经完成的交割重写了一遍。这里把能机械判断的几类冲突先拦下来，
交给导演重规划，避免等到写完再被闸门连环拒收。
"""
from __future__ import annotations

import re


def _clip(s, n: int = 120) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:max(1, n - 1)].rstrip() + "…"


def parse_handoff(note: str) -> dict:
    """从交接便条里抽关键物件归属、最后画面、已离场人物。"""
    note = str(note or "")
    out = {"props": {}, "last_picture": "", "exited": []}
    m = re.search(r"关键物件：([^。]+)。", note)
    if m:
        for item in m.group(1).split("、"):
            if "→" in item:
                prop, holder = item.split("→", 1)
                prop, holder = prop.strip(), holder.strip()
                if prop and holder:
                    out["props"][prop] = holder
    m = re.search(r"已离场：([^。]+)。", note)
    if m:
        out["exited"] = [x.strip() for x in m.group(1).split("、") if x.strip()]
    m = re.search(r"最后画面[^：]*：(.+?)(?:。下一章|。$)", note)
    if m:
        out["last_picture"] = m.group(1).strip()
    elif "最后画面" in note:
        out["last_picture"] = note.split("最后画面", 1)[1][:200]
    return out


_EXIT_WORDS = ("门口", "门外", "走出", "离开", "巷口", "街口", "背影", "上了车", "消失在")
_BACK_WORDS = ("回到", "走回", "折返", "返身", "转身回", "重新走进", "又回")
_STALE_PLACES = ("柜台", "柜台内侧", "柜台前", "柜台里", "柜台边缘", "柜台边")


def check_plan(plan: dict, prev_handoff: str) -> list:
    """返回任务单与上一章交接便条的确定性冲突（空列表=没发现）。"""
    if not isinstance(plan, dict) or not prev_handoff:
        return []
    info = parse_handoff(prev_handoff)
    issues = []
    must = [str(x).strip() for x in (plan.get("must_happen") or []) if str(x).strip()]
    first = " ".join([str(plan.get("goal") or "").strip(), must[0] if must else ""])
    end = str(plan.get("ends_at") or "").strip()
    whole = " ".join([str(plan.get("goal") or ""), str(plan.get("conflict") or ""), " ".join(must), end])

    # 1) 上一章已经走到门口/离开，本章第一条却又原地回到柜台前（没写折返）
    last = info.get("last_picture") or prev_handoff
    if any(w in last for w in _EXIT_WORDS):
        if any(p in first for p in _STALE_PLACES) and not any(b in first for b in _BACK_WORDS):
            issues.append(
                "开篇场景退回上一章更早画面：上一章最后已经走到门口/离开，"
                "本章第一条必发生却又在柜台边且没写折返或重新走进，写手会重演上一章")

    # 2) 已经到手的物件被写成“退还/交回/推回”给上一章的人（重做已完成的交割）
    for prop, holder in (info.get("props") or {}).items():
        pats = (
            f"把{prop}还", f"将{prop}还", f"把{prop}退", f"将{prop}退",
            f"退还{prop}", f"归还{prop}", f"交回{prop}", f"退回{prop}",
            f"把{prop}递回", f"将{prop}递回",
        )
        if any(p in whole for p in pats):
            issues.append(
                f"关键物件冲突：交接便条里「{prop}」已经在「{holder}」手里，"
                f"任务单却要求把「{prop}」退还/交回；除非明确写“先还再换新条件”，否则必须从它已在{holder}手里往下接")

    # 3) 已离场人物直接作为第一条必发生的主角之一（无重新进场）
    for person in info.get("exited") or []:
        if person and person in first and not any(b in first for b in _BACK_WORDS + ("进来", "出现", "赶来", "追来")):
            issues.append(f"人物在场冲突：交接便条里「{person}」已经离场，任务单第一条却直接让{person}原地继续动作")
    return issues