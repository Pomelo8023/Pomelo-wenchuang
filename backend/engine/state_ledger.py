# -*- coding: utf-8 -*-
"""关键物件归属 / 人物在场状态账本（写后硬校验，防"东西凭空换手、走了又回来"）。

实测验证本13 第1章：赵大柱把肉票扔给李响、李响接住收好，后文又写
"赵大柱手里捏着那张被揉皱的肉票"——读者/批评者都点出来了，但总分过线就落库。
这里用一次轻量模型调用把正文里的"硬状态事件"抽成结构化账本，再由确定性代码核对：
- 同一物件同一时刻只能有一个人持有；已转给别人后，又写回原人手里且中间没有转回 → 矛盾；
- 人物明确离场（走出/离开/消失）后，直接又在场动作/说话，中间没有重新进场 → 矛盾。
模型调用失败时默认放行，不让校验本身卡死生成。
"""
from __future__ import annotations

import json
import re

from engine.llm import chat
from engine.text_utils import extract_json as _extract_json


_EMPTY_NAMES = {"无", "没有", "无人", "none", "null", "未知", "不明", "不明确", "暂无", "空", "-", "—", "--", "?", "？"}
_PAREN_NOTE = re.compile(r"[（(][^（）()]*[）)]")


def _person(name) -> str:
    s = str(name or "").strip()
    if s.lower() in _EMPTY_NAMES:
        return ""
    # 模型常把持有位置附在人物后面，如“周大勇（围裙口袋）”“周大勇(手里)”；
    # 这是同一个人，不能当成另一持有人判成物件归属矛盾（实测第4章因此被误拒重写）。
    s = _PAREN_NOTE.sub("", s).strip()
    if not s or s.lower() in _EMPTY_NAMES:
        return ""
    return s


_PLACE_HINTS = ("讲台", "课桌", "黑板", "讲桌", "办公桌", "椅子", "走廊", "楼梯", "床上", "沙发",
                "柜台", "桌上", "桌面", "桌子", "台面", "桌角", "案板", "货架", "里屋", "门口",
                "地上", "地面", "抽屉", "仓库", "角落", "窗台", "墙上", "包里", "柜子", "工作台",
                "口袋", "衣兜", "书包", "抽屉里")


def _is_place(name: str) -> bool:
    """模型有时把“柜台/桌上”当成持有人；这不是人，不能拿它和下一个持有人判矛盾。"""
    return any(w in (name or "") for w in _PLACE_HINTS)


_REGAIN_RE = re.compile(r"夺回|抢回|拿回|取回|夺过|抢过|接过|接住|收走|攥回|抢到手|抓到手里|递回|还回|交还|归还|送回|塞回|推回|放回|接回|从.{0,4}(?:手里|手中)")
_HANDOVER_RE = re.compile(r"递给|交给|塞给|还给|丢给|甩给|推给|转给|递到|塞到|交到|递回|还回|交还|归还|送回")

_GENERIC_PROPS = {"东西", "物件", "工具", "零件", "玩意儿", "物品", "盒子", "纸张", "纸片", "小东西", "公文包", "布包",
                  "铜片", "铁片", "钢片", "垫片", "弹簧", "齿轮", "螺丝", "后盖", "表壳", "机芯", "表盘", "碎片"}


def _bigram_known(p: str, known: str, ratio: float = 0.5) -> bool:
    """带修饰语的同物异称（“金属放大镜” vs 已知“放大镜”）：至少一半二字切片在已知文本里出现过。"""
    if len(p) < 3:
        return False
    grams = [p[i:i + 2] for i in range(len(p) - 1)]
    if not grams:
        return False
    hit = sum(1 for g in grams if g in known)
    return hit >= len(grams) * ratio


def find_new_props(props: list | None, known_text: str = "", min_len: int = 2) -> list:
    """本章账本里的关键物件，若在“前文+设定+本章任务单”中都从没出现过，判为凭空新增。
    known_text 应包含：canon 全文、本章任务单/节拍、此前所有章节正文与事实。
    只做字面包含 + 二字切片判断（宁可漏报不误杀）；过于空泛的词不判。"""
    known = str(known_text or "")
    if not known:
        return []
    out = []
    for raw in (props or []):
        p = str(raw or "").strip()
        if not p or len(p) < min_len or p in _GENERIC_PROPS:
            continue
        if p in known or _bigram_known(p, known):
            continue
        if p not in out:
            out.append(p)
    return out[:6]


def validate_ledger(ledger: dict, text: str = "") -> list:
    """确定性校验模型抽出的状态事件，返回矛盾描述列表（空列表=没发现硬矛盾）。
    text 可选：带上正文时，若冲突段原文明确写了“夺回/抢回/接过/从…手里”，
    视为账本漏记了一次转手，不误判成矛盾。"""
    if not isinstance(ledger, dict):
        return []
    paras = [p.strip() for p in re.split(r"\n+", text or "") if p.strip()] if text else []

    def _para(no: int) -> str:
        return paras[no - 1] if 1 <= no <= len(paras) else ""

    problems = []
    holders: dict[str, str] = {}
    given_away: dict[str, set] = {}
    prop_events = ledger.get("prop_events") or []
    for i, ev in enumerate(prop_events):
        if not isinstance(ev, dict):
            continue
        prop = _person(ev.get("prop"))
        action = _person(ev.get("action")).lower()
        if not prop:
            continue
        try:
            para = int(ev.get("para") or 0)
        except (TypeError, ValueError):
            para = 0
        if action in ("transfer", "give", "hand", "handover"):
            frm = _person(ev.get("from"))
            to = _person(ev.get("to"))
            cur = holders.get(prop)
            # 只有“已经给出去的人又转出同一物件”才算高置信转手矛盾；
            # 抽取模型漏记首次持有（frm 从未出现过）时不报，宁可漏报。
            if (cur and frm and to and frm != cur and cur not in (frm, to) and not _is_place(cur)
                    and frm in given_away.get(prop, set())):
                _pt = _para(para)
                if not (_pt and cur in _pt and _HANDOVER_RE.search(_pt)):
                    problems.append(
                        f"物件转手矛盾：第{para}段从「{frm}」转出「{prop}」，但前文已转到「{cur}」手里且中间没有转回")
            if to:
                holders[prop] = to
                if frm:
                    given_away.setdefault(prop, set()).add(frm)
                given_away.setdefault(prop, set()).discard(to)
        elif action in ("hold", "has", "keep", "keeps"):
            person = _person(ev.get("person") or ev.get("holder") or ev.get("to"))
            if not person:
                continue
            cur = holders.get(prop)
            if cur and person != cur and not _is_place(cur):
                _pt = _para(para)
                # 原文这紧邻段落里有“夺回/抢回/接过/递回/放回…”说明物件刚回到她手里，不算矛盾
                if _pt and person in _pt and _REGAIN_RE.search(_pt):
                    holders[prop] = person
                    given_away.setdefault(prop, set()).discard(person)
                    continue
                # 高置信硬矛盾：这个人明明已经把物件给了 cur，段内又没有任何接回动作
                if person in given_away.get(prop, set()):
                    problems.append(
                        f"物件归属矛盾：第{para}段写「{person}」持有「{prop}」，但前文已转到「{cur}」手里且中间没有转回")
                # 其余情况（两人一起看/递过去还没松手）属于同场共持，不报矛盾
            elif not cur or _is_place(cur):
                holders[prop] = person

    present: dict[str, bool] = {}
    last_exit: dict[str, int] = {}
    presence_events = ledger.get("presence_events") or []
    for ev in presence_events:
        if not isinstance(ev, dict):
            continue
        person = _person(ev.get("person"))
        action = _person(ev.get("action")).lower()
        if not person:
            continue
        try:
            para = int(ev.get("para") or 0)
        except (TypeError, ValueError):
            para = 0
        if action in ("exit", "leave", "leaves"):
            present[person] = False
            last_exit[person] = para
        elif action in ("enter", "return", "returns", "appear"):
            present[person] = True
        elif action in ("act", "speak", "action"):
            if present.get(person) is False:
                problems.append(
                    f"人物在场矛盾：第{para}段「{person}」已经离场（第{last_exit.get(person, '?')}段），"
                    f"又直接在场动作/说话，中间没有重新进场")

    # 去重并限条数，避免刷屏
    out = []
    for p in problems:
        if p not in out:
            out.append(p)
    return out[:5]


def clean_ledger(ledger: dict, paras: list | None = None) -> dict:
    """残片/碎片不算原物件持有（防误报：告示被撕碎后主角捡起一片）。"""
    if not isinstance(ledger, dict):
        return {}
    paras = paras or []
    out = dict(ledger)
    try:
        _frag = ("残片", "碎片", "半截", "一截", "撕碎")
        _evs = []
        for ev in (ledger.get("prop_events") or []):
            if isinstance(ev, dict):
                try:
                    _pt = paras[int(ev.get("para") or 0) - 1]
                except (TypeError, ValueError, IndexError):
                    _pt = ""
                if str(ev.get("action") or "").lower() in ("hold", "has", "keep", "keeps", "transfer") and any(w in _pt for w in _frag):
                    continue
            _evs.append(ev)
        out["prop_events"] = _evs
    except Exception:
        pass
    return out


def check_chapter(text: str, canon: dict | None = None, plan: dict | None = None) -> dict:
    """抽取并校验一章正文的状态账本。返回 {"ok","problems","ledger"}；异常默认放行。"""
    text = (text or "").strip()
    if not text:
        return {"ok": True, "problems": [], "ledger": {}}
    canon = canon or {}
    plan = plan or {}
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    numbered = "\n".join(f"[{i}] {p[:260]}" for i, p in enumerate(paras, 1))
    chars = []
    pn = _person(canon.get("protagonist_name") or canon.get("protagonist"))
    if pn:
        chars.append(pn)
    for c in (plan.get("characters") or []):
        n = _person(c.get("name") if isinstance(c, dict) else c)
        if n and n not in chars:
            chars.append(n)
    prompt = f"""你是场记。读下面这章正文，只记录"硬状态"：谁拿着关键物件、谁离场又进场，不评价文采。

【人物名单】{json.dumps(chars, ensure_ascii=False)}
【本章目标】{plan.get("goal") or ""}
【章末落点】{plan.get("ends_at") or ""}
【正文（段落编号｜正文）】
{numbered[:7000]}

只输出 JSON：
{{"props":["关键物件"],
"prop_events":[{{"para":12,"prop":"肉票","action":"transfer","from":"赵大柱","to":"李响"}},{{"para":14,"prop":"肉票","action":"hold","person":"赵大柱"}}],
"presence_events":[{{"para":5,"person":"赵大柱","action":"exit"}},{{"para":8,"person":"赵大柱","action":"enter"}}]}}

规则：
1. props 只挑本章真正推动剧情的 1–3 件唯一关键物件（票/券/钱/机器/图纸/信物/单据），不要把环境物件算进来；同一物件有多张/多份、说不清是哪一份的，不要列入。
2. prop_events 按正文出现顺序列出：每次物件"递出/扔出/交给/塞给/收回"记为 action="transfer"，写清 from 和 to；每次明确写某人"手里拿着/攥着/捏着/收好"记为 action="hold"，写 person。只是眼睛看到、指着、提到不算持有。
3. 同一物件同一时刻只能一个人持有。如果文中出现"已经交给别人，后文又写回原人手里且没有转回动作"，要如实把那一句记成 hold（这就是要抓的矛盾）。
4. presence_events 只记录明确的离场 action="exit"（走出/离开/退到门外/消失在巷口）和重新进场 action="enter"（走进/跨进/回到/出现在门口）。
5. 被撕碎/拆散/分掉一部分的物件：残片、碎片、半截不算原物件还在谁手里，不要记录这种 hold/transfer（例：赵大柱撕了告示，结尾李响捡起一片碎纸，不算李响持有告示）。
6. 没有把握的不要编造；宁可少记，不要猜。
直接输出 JSON，不要解释。"""
    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.1, max_tokens=900, fast=True, role="planner")
        ledger = _extract_json(raw)
    except Exception:
        return {"ok": True, "problems": [], "ledger": {}}
    # 残片/碎片不算原物件持有（防误报：告示被撕碎后主角捡起一片）
    ledger = clean_ledger(ledger, paras)
    problems = validate_ledger(ledger, text)
    return {"ok": not problems, "problems": problems, "ledger": ledger}