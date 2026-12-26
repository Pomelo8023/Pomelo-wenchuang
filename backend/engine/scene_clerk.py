# -*- coding: utf-8 -*-
"""合并场记：一次模型调用同时完成「状态账本 + 连贯性校对」。

以前每章固定发两次规划模型请求：
1. state_ledger.check_chapter：抽取关键物件归属 / 人物在场账本；
2. continuity_guard.check_all：找时间线 / 硬跳场 / 跨章衔接硬伤。

两次请求送的是同一份正文，规则也都在说“只记有原文证据的硬状态/硬伤”。
这里合并成一次 JSON 请求，代码侧仍用原来的确定性校验：
- state_ledger.validate_ledger 校验物件归属、人物在场矛盾；
- continuity_guard.problems_from_data 逐条核对证据句确实出现在正文里。
模型失败/输出不合法一律 fail-open（返回空结果），不让校验本身卡死生成。
"""
from __future__ import annotations

import json

from engine.llm import chat
from engine.text_utils import extract_json, split_paras
from engine.state_ledger import clean_ledger, validate_ledger
from engine.continuity_guard import _person_list, problems_from_data


def _empty() -> dict:
    return {"ledger": {}, "state_problems": [], "continuity_problems": []}


def check_chapter(text: str, canon: dict | None = None, plan: dict | None = None,
                  prev_text: str = "", prev_note: str = "") -> dict:
    """返回 {"ledger","state_problems","continuity_problems"}；异常或空正文默认放行。"""
    text = (text or "").strip()
    if not text:
        return _empty()
    canon = canon or {}
    plan = plan or {}
    paras = split_paras(text)
    if len(paras) < 2:
        return _empty()
    numbered = "\n".join(f"[{i}] {p[:260]}" for i, p in enumerate(paras, 1))
    chars = _person_list(canon, plan)

    prev_block = ""
    prev_note = (prev_note or "").strip()
    prev_text = (prev_text or "").strip()
    if prev_note:
        prev_block = f"""【上一章交接便条（唯一跨章核对依据，没写的事不要脑补）】
{prev_note[:900]}
"""
    elif prev_text:
        prev_paras = split_paras(prev_text)
        prev_numbered = "\n".join(f"[{max(1, len(prev_paras) - 5) + i}] {p[:220]}"
                                  for i, p in enumerate(prev_paras[-5:]))
        prev_block = f"""【上一章结尾（跨章核对依据）】
{prev_numbered[:1300]}
"""

    prompt = f"""你是小说场记兼连贯性校对员。只记录硬状态、只找“有原文证据的硬伤”，不评文采、不改写。

【人物名单】{json.dumps(chars, ensure_ascii=False)}
【本章目标】{plan.get("goal") or ""}
【章末落点】{plan.get("ends_at") or ""}
{prev_block}【本章正文（段落编号｜正文）】
{numbered[:7600]}

只输出 JSON：
{{"props":["关键物件"],
"prop_events":[{{"para":12,"prop":"肉票","action":"transfer","from":"赵大柱","to":"李响"}},{{"para":14,"prop":"肉票","action":"hold","person":"赵大柱"}}],
"presence_events":[{{"para":5,"person":"赵大柱","action":"exit"}},{{"para":8,"person":"赵大柱","action":"enter"}}],
"problems":[{{"type":"timeline|scene|cross","para":1,"quote":"原文原句","issue":"一句话说明矛盾"}}]}}

【状态账本规则】
1. props 只挑本章真正推动剧情的 1–3 件唯一关键物件（票/券/钱/机器/图纸/信物/单据），不要把环境物件算进来；同一物件有多张/多份、说不清是哪一份的，不要列入。
2. prop_events 按正文出现顺序列出：每次物件“递出/扔出/交给/塞给/收回”记为 action="transfer"，写清 from 和 to；每次明确写某人“手里拿着/攥着/捏着/收好”记为 action="hold"，写 person。只是眼睛看到、指着、提到不算持有。
3. 同一物件同一时刻只能一个人持有。如果文中出现“已经交给别人，后文又写回原人手里且没有转回动作”，要如实把那一句记成 hold（这就是要抓的矛盾）。
4. presence_events 只记录明确的离场 action="exit"（走出/离开/退到门外/消失在巷口）和重新进场 action="enter"（走进/跨进/回到/出现在门口）。
5. 被撕碎/拆散/分掉一部分的物件：残片、碎片、半截不算原物件还在谁手里，不要记录这种 hold/transfer（例：赵大柱撕了告示，结尾李响捡起一片碎纸，不算李响持有告示）。

【连贯性硬伤规则】
6. problems 只检查三类一眼能看出的硬伤：
   - timeline（时间线矛盾）：同一件事/同一个时间点前后说法打架（自然的时间推移不算）。
   - scene（硬跳场）：跨房间/出门/换建筑/换场地却没有“走到/推门/离开/时间跳到第二天”等过渡；同一场景内部移动不算。
   - cross（跨章衔接矛盾，仅当提供了上一章交接便条/结尾时才查）：上一章明确在某人手里的关键物件，本章开头无交代到了别人手里或消失；上一章被拿走/丢掉的东西又凭空回到主角手里；本章开头当筹码的物件上一章没有也无可信来源；已离场的人无“折返/返回/走进”等动作又出现在场。
7. 每条 problems 都必须带 quote（8–30 字，必须逐字出现在你指的段落里）；找不到原句就不要报。
8. 没有把握的不要编造；没有硬伤就输出空数组；宁可漏报，不要猜。
直接输出 JSON，不要解释。"""

    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.1, max_tokens=1500, fast=True, role="planner", stage="clerk")
        data = extract_json(raw)
    except Exception:
        return _empty()
    if not isinstance(data, dict):
        return _empty()

    ledger = {
        "props": data.get("props") if isinstance(data.get("props"), list) else [],
        "prop_events": data.get("prop_events") if isinstance(data.get("prop_events"), list) else [],
        "presence_events": data.get("presence_events") if isinstance(data.get("presence_events"), list) else [],
    }
    ledger = clean_ledger(ledger, paras)
    return {
        "ledger": ledger,
        "state_problems": validate_ledger(ledger, text),
        "continuity_problems": problems_from_data(data, paras),
    }