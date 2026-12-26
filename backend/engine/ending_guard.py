# -*- coding: utf-8 -*-
"""代码层收尾裁切：写手在任务单落点之后继续加戏时，把尾巴裁回落到点。

只让快模型判断“哪一段是本章真正的最后一个画面”，裁切动作由确定性代码执行；
判断失败/裁切后字数不够/段数过半异常时一律不动原稿，避免误伤。
"""
from __future__ import annotations

import re

import diagnostics as _diag
from engine.llm import chat
from engine.text_utils import (
    extract_json as _extract_json,
    split_paras as _paras,
    norm_text as _norm,
)


def _bigrams(s: str) -> set:
    n = _norm(s)
    return {n[i:i + 2] for i in range(max(0, len(n) - 1))}


def _overlap(a: str, b: str) -> float:
    x = _bigrams(a)
    if not x:
        return 0.0
    y = _bigrams(b)
    return len(x & y) / len(x)


def clamp_overrun(text: str, plan: dict | None, min_chars: int = 0) -> dict:
    """返回 {"text","trimmed","cut_after","reason","skipped"}。"""
    text = text or ""
    plan = plan or {}
    paras = _paras(text)
    out = {"text": text, "trimmed": 0, "cut_after": len(paras), "reason": "", "skipped": False}
    if len(paras) < 6 or not isinstance(plan, dict):
        out["skipped"] = True
        return out
    ends_at = str(plan.get("ends_at") or "").strip()
    must = [str(x).strip() for x in (plan.get("must_happen") or []) if str(x).strip()]
    if not ends_at and not must:
        out["skipped"] = True
        return out

    # 快筛：已经短于最低字数线的稿子，裁尾巴只会更短、必然被后面的 min_chars 拒掉，不调模型。
    if min_chars and len(re.sub(r"\s", "", text)) <= min_chars:
        out["skipped"] = True
        return out
    # 结尾两段本来就贴着任务单落点，不额外调模型（0.55 对自然改写太严，实测一条正常落点也常被送审）
    tail2 = " ".join(paras[-2:])
    if ends_at and _overlap(ends_at, tail2) >= 0.30:
        out["skipped"] = True
        return out

    numbered = "\n".join(
        f"[{i}] " + (p[:110] + ("…" if len(p) > 110 else ""))
        for i, p in enumerate(paras, 1)
    )
    prompt = f"""你是网文责编，只判断“这一章正文应该在第几段收尾”。不要改文，不要评价文采。

【本章任务单】
目标：{plan.get("goal") or ""}
必发生（按顺序）：
{chr(10).join(f"{i+1}. {m}" for i, m in enumerate(must)) or "无"}
章末落点：{ends_at or "无"}
绝不能写：{"；".join(str(x) for x in (plan.get("must_not") or [])) or "无"}

【正文段落（每段只显示开头，编号从1开始）】
{numbered}

规则：
- 本章全部必发生完成、到达【章末落点】的那一段，就是本章终点。
- 终点之后如果又开始写新场景、新人物、新交易、新目标（比如主冲突已解决，又走出门遇见别人、又谈一笔新买卖），就是加戏，要裁掉。
- 特别注意：如果正文提前写出了【绝不能写】的情节，或写出了任务单没要求的后续结果（如任务单只要求停在“指向挂钟”，正文却继续拆表、出示凭证、对方认错/退钱），从这些情节开始就是越界加戏，cut_after 必须停在这些情节之前、落点画面完成的那一段，不能因为“整章读起来完整”就保留。
- 如果最后一段本身就是合适结尾，cut_after 返回 {len(paras)}。
- cut_after 必须是已经完成全部必发生、停稳在落点画面上的段落编号，不是越界加戏的结尾段。

只输出 JSON：{{"cut_after": 数字, "reason": "一句话说明为什么停在这里"}}"""
    try:
        raw = chat(messages=[{"role": "user", "content": prompt}], temperature=0.1,
                   max_tokens=220, fast=True, role="judge", stage="ending_guard")
        d = _extract_json(raw)
        cut = int(d.get("cut_after") or 0)
        reason = str(d.get("reason") or "").strip()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        out["skipped"] = True
        return out
    if cut <= 0 or cut >= len(paras):
        out["skipped"] = True
        return out
    # 只允许裁尾巴：不能把半章以上砍掉；裁完不能掉出最低字数
    if cut < max(3, int(len(paras) * 0.5)):
        out["skipped"] = True
        out["reason"] = reason
        return out
    kept = paras[:cut]
    new_text = "\n".join(kept).strip()
    if not new_text or new_text[-1] not in "。！？!?…」』”\"”.":
        out["skipped"] = True
        return out
    if min_chars and len(re.sub(r"\s", "", new_text)) < min_chars:
        out["skipped"] = True
        out["reason"] = reason
        return out
    out.update({"text": new_text, "trimmed": len(paras) - cut, "cut_after": cut, "reason": reason})
    return out