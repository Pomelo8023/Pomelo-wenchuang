# -*- coding: utf-8 -*-
"""灵云文创 · Collective Critics（CRITICS）：多视角评审 + Leader 裁决
一次 LLM 调用让模型同时扮演五个批评者（读者/编辑/逻辑侦探/市场/竞品），输出各自挑刺，再裁决是否重写。
"""
import json
from engine.llm import chat


def collective_review(draft: str, beat: dict, brief: str) -> dict:
    """多批评者评审。返回:
    {
      "reader_issues": [...],   # 读者视角：爽点/节奏/代入感
      "editor_issues": [...],   # 编辑视角：结构/冲突/钩子
      "logic_issues": [...],    # 逻辑侦探：人物一致性/时间线/设定矛盾
      "market_issues": [...],    # 市场视角：这本书在番茄/起点能不能火？
      "competitor_issues": [...], # 竞品视角：和同类书比，有没有优势？
      "verdict": "pass|revise",
      "top_issues": [...],      # Leader 汇总的最关键的 1-3 条
    }
    """
    goal = (beat.get("goal") or "")[:100]
    must = [str(x).strip() for x in (beat.get("must_happen") or []) if str(x).strip()]
    must_not = [str(x).strip() for x in (beat.get("must_not") or []) if str(x).strip()]
    chars = [str(x).strip() for x in (beat.get("characters") or []) if str(x).strip()]
    _must_txt = "\n".join(f"{i + 1}. {m}" for i, m in enumerate(must)) or "无"
    _not_txt = "\n".join(f"- {m}" for m in must_not) or "无"
    _chars_txt = "、".join(chars) or "未指定"
    prompt = f"""你是五位资深网文评审 + 一位主编。请从五个视角评审下面这章，然后主编裁决。你是替读者挑毛病的人，不是来夸人的。

【本章目标】{goal}
【必须写到的节点（逐条核对整章正文：缺任何一条、或只塞进一句回忆/概括里没真正写成场景，都算硬伤）】
{_must_txt}
【只许出场的人物（出现名单之外有名有姓的角色就算硬伤；没有名字的"有人/人影/路人"不算）】{_chars_txt}
【本章绝不能写】
{_not_txt}
【章末必须落到】{(beat.get("ends_at") or "无")[:120]}

【章节正文】
{draft[:3500]}

【逐项检查下面的硬毛病（只要命中一条，主编 verdict 必须写 revise，并写进 logic_issues 或 editor_issues）】
1. 同一件事/同一场戏/同一句宣布被写了两遍，哪怕换了说法（例：主任宣布了两次技术比武；同一笔交易谈了两遍）。
2. 同一个人前后称呼/名字不一致（例：一会儿"刘胖子"一会儿"主任"），或把甲写成乙；有人凭空出现/消失。
3. 物件、钱数、时间、地点前后矛盾（例：东西前面在布包里，后面凭空在手里；夜里接着突然变清晨）。
4. 场景之间没有过渡硬跳；对手威胁一半突然走人，冲突没收场。
5. 主角没看到证据就凭空知道答案（开天眼）；人物态度转变没有铺垫。
6. 结尾复述/总结前文，或车轱辘话反复说。
7. 对话不像活人说话、每句都是金句、全是解释说明；一句对话前后归属矛盾（前面写甲开口，紧接着又写甲没答、变成乙说）。
8. 上面【必须写到的节点】有缺失，或只在回忆/概括/旁白里带过一笔没真正演出来。
9. 出现【只许出场的人物】名单外有名有姓的角色，或违反【本章绝不能写】。
10. 正文开头没有直接从第1个必发生节点（或本章开场冲突/动作）写起，而是跳去别的场面。

输出 JSON：
{{
  "reader_issues": ["读者视角挑刺，最多2条"],
  "editor_issues": ["编辑视角挑刺，最多2条"],
  "logic_issues": ["逻辑/连续性挑刺，必须写清第几段+原句+怎么改，最多3条"],
  "market_issues": ["市场视角挑刺，最多1条"],
  "competitor_issues": ["竞品视角挑刺，最多1条"],
  "verdict": "pass 或 revise",
  "top_issues": ["主编汇总必须修正的问题，每条都要说清『哪一段+原文哪句+怎么改』，最多2条，没有则空数组"]
}}

要求：
- 上面10条硬毛病命中任意一条，verdict 必须是 revise，top_issues 至少1条（缺哪个必发生节点要写出来）
- 只写真正影响读者阅读的问题，但不许因为"整体还行"就放过硬毛病
- 直接输出 JSON，不要解释。"""
    try:
        text = chat(messages=[{"role": "user", "content": prompt}], temperature=0.25, max_tokens=900, fast=True, role="judge")
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        result = json.loads(text)
        result.setdefault("reader_issues", [])
        result.setdefault("editor_issues", [])
        result.setdefault("logic_issues", [])
        result.setdefault("market_issues", [])
        result.setdefault("competitor_issues", [])
        result.setdefault("top_issues", [])
        result.setdefault("verdict", "pass")
        return result
    except Exception:
        return {"reader_issues": [], "editor_issues": [], "logic_issues": [],
                "market_issues": [], "competitor_issues": [],
                "verdict": "pass", "top_issues": []}
