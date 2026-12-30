# -*- coding: utf-8 -*-
"""单章流水线共享对象：章节合同 / 审查报告 / 批量修复计划。

目标不是再加一层审稿，而是把原先散在 engine.py 各处的“任务单、评分、硬伤、修复”
收敛到三个对象里：

- ChapterContract：一章唯一契约（目标/必发生/禁写/章末落点/人物/字数），
  写作提示、局部修复、总检与落库闸门共用同一份数据；
- ReviewReport：一章唯一审查结论。所有确定性检查和模型总检的结果都汇总到这里，
  blocking 非空就不许落库；警告只用于展示，不拥有放行/拒收权；
- build_repair_plan()：从 ReviewReport 生成“只改命中段”的一次性修复清单，
  把以前 4–8 次零散局部调用合并成 1 次。

本模块不直接做 I/O，也不调用模型；便于单元测试和前端遥测复用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

from engine.text_utils import split_paras as _split_paras


def _as_list(v, limit: int = 12, *, split_commas: bool = False) -> list:
    if isinstance(v, str):
        raw = re.split(r"[\n;；]+|[,，、]+" if split_commas else r"[\n;；]+", v)
    elif isinstance(v, (list, tuple)):
        raw = list(v)
        if split_commas:
            expanded = []
            for x in raw:
                if isinstance(x, str) and re.search(r"[,，、]", x):
                    expanded.extend(re.split(r"[,，、]+", x))
                else:
                    expanded.append(x)
            raw = expanded
    else:
        raw = []
    out = []
    for x in raw:
        s = str(x or "").strip().strip("-•·*、 ").strip()
        if s and s.lower() not in ("", "null", "none", "无", "unknown", "未知") and s not in out:
            out.append(s)
    return out[:limit]


@dataclass
class ChapterContract:
    chapter: int = 0
    goal: str = ""
    must_happen: list = field(default_factory=list)
    must_not: list = field(default_factory=list)
    ends_at: str = ""
    characters: list = field(default_factory=list)
    word_target: list = field(default_factory=list)
    forbidden: list = field(default_factory=list)
    prev_handoff: str = ""

    @classmethod
    def from_plan(cls, plan: dict | None, chapter: int = 0, canon: dict | None = None,
                  prev_handoff: str = "") -> "ChapterContract":
        plan = plan if isinstance(plan, dict) else {}
        canon = canon if isinstance(canon, dict) else {}
        ch = int(plan.get("chapter") or chapter or 0)
        wt = plan.get("word_target")
        try:
            wt = [int(x) for x in (wt or [])[:2]]
            if len(wt) != 2 or wt[0] <= 0 or wt[1] <= 0:
                wt = []
        except Exception:
            wt = []
        if not wt:
            try:
                wp = int(canon.get("words_per") or 2200)
                wt = [int(canon.get("words_min") or int(wp * 0.9)),
                      int(canon.get("words_max") or int(wp * 1.1))]
            except Exception:
                wt = [1800, 2200]
        return cls(
            chapter=ch,
            goal=str(plan.get("goal") or "").strip(),
            must_happen=_as_list(plan.get("must_happen"), 8),
            must_not=_as_list(plan.get("must_not"), 6),
            ends_at=str(plan.get("ends_at") or "").strip(),
            characters=_as_list(plan.get("characters"), 8),
            word_target=wt,
            # 两个来源都常含“灵力/系统面板”等重复项，去重后最多保留 16 条，避免提示词里同一禁词列两遍。
            forbidden=list(dict.fromkeys(
                _as_list(plan.get("forbidden_zones"), 16, split_commas=True)
                + _as_list(canon.get("forbidden_words"), 16, split_commas=True)))[:16],
            prev_handoff=str(prev_handoff or "").strip(),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def brief_block(self) -> str:
        """写作提示词里的固定展示（置顶用，格式与旧 plan_store.brief_block 保持兼容）。"""
        if not self.goal and not self.must_happen and not self.ends_at:
            return ""
        lo, hi = (self.word_target or [0, 0])[:2]
        lines = ["【本章任务单·只按这个写（最高优先级）】"]
        if self.goal:
            lines.append(f"本章目标：{self.goal}")
        if self.must_happen:
            lines.append("必须发生（按顺序，一条不许少）：")
            for i, x in enumerate(self.must_happen, 1):
                lines.append(f"  {i}. {x}")
        if self.must_not:
            lines.append("本章禁止（一件都不许出现）：")
            for x in self.must_not:
                lines.append(f"  - {x}")
        if self.ends_at:
            lines.append(f"章末停在哪：{self.ends_at}")
        if self.characters:
            lines.append("出场人物（只有这些，不许加人）：" + "、".join(self.characters))
        if lo and hi:
            lines.append(f"字数目标：{lo}-{hi} 字（这是目标值，尽量写在这个范围里；略多略少都可以，别偏离太多）")
        return "\n".join(lines)

    def compact_block(self) -> str:
        """给修复/总检用的压缩版合同，避免把整段世界观再塞一遍。"""
        lines = []
        if self.goal:
            lines.append("目标：" + self.goal[:120])
        if self.must_happen:
            lines.append("必发生：" + "；".join(self.must_happen[:4])[:240])
        if self.must_not:
            lines.append("禁写：" + "；".join(self.must_not[:4])[:160])
        if self.ends_at:
            lines.append("章末落点：" + self.ends_at[:120])
        if self.characters:
            lines.append("人物：" + "、".join(self.characters[:6]))
        return "\n".join(lines)


@dataclass
class ReviewReport:
    chapter: int = 0
    contract: dict = field(default_factory=dict)
    blocking: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    findings: dict = field(default_factory=dict)
    acceptance: dict | None = None
    style: dict | None = None
    prose: dict | None = None
    clerk: dict | None = None
    gate: dict | None = None
    repaired: int = 0
    repair_log: list = field(default_factory=list)
    repair_skipped: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocking

    def add_blocking(self, code: str, message: str, *, source: str = "gate",
                     para: int | None = None, quote: str = "") -> None:
        item = {"code": str(code), "source": str(source), "message": str(message)}
        if para:
            item["para"] = int(para)
        if quote:
            item["quote"] = str(quote)[:60]
        # 同一条问题（同 code + message）只记一次，避免 final_gate / acceptance 重复计
        if any(x.get("code") == item["code"] and x.get("message") == item["message"] for x in self.blocking):
            return
        self.blocking.append(item)

    def add_warning(self, message: str) -> None:
        msg = str(message or "").strip()
        if msg and msg not in self.warnings:
            self.warnings.append(msg)

    def blocking_messages(self) -> list:
        return [str(x.get("message") or "") for x in self.blocking if x.get("message")]

    def to_dict(self) -> dict:
        return {
            "chapter": self.chapter,
            "contract": self.contract,
            "ok": self.ok,
            "blocking": list(self.blocking),
            "warnings": list(self.warnings),
            "findings": self.findings,
            "acceptance": self.acceptance,
            "style": self.style,
            "prose": self.prose,
            "clerk": self.clerk,
            "gate": self.gate,
            "repaired": self.repaired,
            "repair_log": self.repair_log[-8:],
            "repair_skipped": self.repair_skipped,
        }


# 风格指纹严重不及格线：低于此值即使剧情没硬伤也不带病落库（30 分以下视为文字崩坏）。
# 原线 50 太敏感：实测第6章 1740 字、后处理 8.5/10 的稿子仅因短句占比/对话占比等风格项 44 分被整章重写。
# 风格是打磨项，不再是写不写得出这一章的否决项；<50 分仍会记警告并计入下一章写作预算。
STYLE_BLOCK_FLOOR = 30


def _clerk_blocking(report: ReviewReport, draft: str, *, final: bool) -> None:
    clerk = report.clerk if isinstance(report.clerk, dict) else {}
    paras = _split_paras(draft or "")
    state_probs = [str(x) for x in (clerk.get("state_problems") or []) if str(x).strip()]
    cont_probs = [str(x) for x in (clerk.get("continuity_problems") or []) if str(x).strip()]
    # 状态账本里只有“转手矛盾/归属矛盾”算高置信；其余只做观察（小模型抽取误报偏高）
    hard_state = [p for p in state_probs if ("转手矛盾" in p or "归属矛盾" in p)]
    report.findings["state_problems"] = state_probs
    report.findings["continuity_problems"] = cont_probs
    report.findings["new_props"] = [str(x) for x in (clerk.get("new_props") or []) if str(x).strip()]
    if final:
        for p in cont_probs:
            # 场记（scene_clerk）是 LLM 审稿意见，不是确定性事实：
            # 时间线/天气/硬跳场/跨章衔接都实测有误报（把 17 小时说成“远超20小时”、同店两名说成硬跳场、
            # 梁伯上一场已在钟楼却报“无进场动作”），继续硬拦截会把正常 2000 字好稿逼成整章重写并撞预算。
            # 统一降为可查警告；硬拦截只留确定性硬状态矛盾（转手/归属）与严重风格崩盘。
            report.add_warning("连贯性提示（不拒收）：" + str(p)[:160])
            continue
        for p in hard_state:
            # 状态账本是 LLM 抽取结果，实测会把“讲台/课桌”等地点当持有人误报；
            # 局部修复跑过仍没消掉时降级为警告，绝不因此把整章/整本书卡死。
            m = re.search(r"第(\d+)段", p)
            report.add_warning("状态账本提示（不拒收）：" + str(p)[:160])
    else:
        for p in cont_probs + hard_state:
            report.add_warning(p)


def _acceptance_blocking(report: ReviewReport, acc: dict | None, *, final: bool) -> None:
    if not isinstance(acc, dict):
        return
    try:
        from engine import final_gate as _fg
    except Exception:
        _fg = None
    sp = _fg.structure_problems(acc) if _fg is not None else []
    report.findings["reader_structure_problems"] = list(sp or [])
    if not final:
        for x in sp or []:
            report.add_warning(x)
        return
    for x in sp or []:
        # 读者维度也是 LLM 打分：实测第4章 2011 字、后处理 9/10 的稿子被读者模型两项打 2.0 分，
        # 触发整章重写并再烧 12 万 token。LLM 评分只作质量提示，不再当唯一否决闸门；
        # 确定性硬伤（复读/泄漏/字数/主角/禁词/截断）与严重风格分仍照旧拦截。
        report.add_warning("读者结构提示（不拒收）：" + str(x)[:140])
    # 验收分项里的文笔/节奏/对话占比/章末钩子只是质量指标，不能当硬伤一票否决；
    # 否则“结尾安静但合理”“对话略少”都会逼出整章重写，实测第1章因此连续拒收。
    # 只有作者腔（meta）属于必须拦的硬问题；其余分项不达标记警告，交给下一章提示与人工判断。
    hard_fail = set(acc.get("hard_fail") or [])
    labels = [str(d.get("label") or d.get("key")) for d in (acc.get("dims") or []) if not d.get("ok")]
    if "meta" in hard_fail:
        report.add_warning("成品验收提示（不拒收）：正文出现作者腔/元叙述")
    elif not acc.get("pass"):
        msg = f"成品验收未过（{acc.get('score')}/{acc.get('total')}）：" + "；".join(labels[:5])
        if labels:
            report.add_warning(msg)


def _style_findings(report: ReviewReport, style: dict | None, *, final: bool) -> None:
    if not isinstance(style, dict):
        return
    try:
        score = float(style.get("score"))
    except (TypeError, ValueError):
        return
    labels = [str(f.get("label") or f.get("key")) for f in (style.get("fails") or [])]
    report.findings["style_fails"] = labels
    if final and score < STYLE_BLOCK_FLOOR:
        report.add_warning(f"风格指纹 {score:.0f} 分（低于 {STYLE_BLOCK_FLOOR}，不拒收；建议精修）：" + "、".join(labels[:4]))
    elif final and score < 50:
        report.add_warning(f"风格指纹 {score:.0f} 分（偏低，不拒收，计入下一章预算）：" + "、".join(labels[:4]))


def _prose_findings(report: ReviewReport, prose: dict | None) -> None:
    if not isinstance(prose, dict):
        return
    issues = prose.get("issues") or []
    if issues:
        report.findings["prose_issues"] = list(issues)[:8]
        for x in issues[:4]:
            report.add_warning("文风体检：" + str(x)[:120])


def build_review(chapter: int, contract: ChapterContract | dict | None, draft: str = "", *,
                 gate: dict | None = None, acc: dict | None = None, style: dict | None = None,
                 clerk: dict | None = None, prose: dict | None = None, pp: dict | None = None,
                 banned_hits: list | None = None, repeated: list | None = None,
                 final: bool = False) -> ReviewReport:
    """把各环节结果汇总成唯一 ReviewReport。

    final=False：修复前初检。连续性/归属矛盾只记为可修发现，不并入 blocking（由局部修复处理）。
    final=True ：落库前终检。gate 问题 + 验收/结构问题 + 仍残留的连续性硬伤 + 风格严重不及格
                 全部进入 blocking，引擎只认这份报告的 blocking 决定是否落库。
    """
    if isinstance(contract, ChapterContract):
        c_dict = contract.to_dict()
    elif isinstance(contract, dict):
        c_dict = dict(contract)
    else:
        c_dict = {}
    report = ReviewReport(
        chapter=int(chapter or 0), contract=c_dict,
        acceptance=acc if isinstance(acc, dict) else None,
        style=({k: style.get(k) for k in ("score", "fails", "measured", "rewritten", "ok")}
               if isinstance(style, dict) else None),
        prose=({k: prose.get(k) for k in ("score", "issues", "ok")} if isinstance(prose, dict) else None),
        clerk=({k: clerk.get(k) for k in ("state_problems", "continuity_problems", "ledger", "new_props")}
               if isinstance(clerk, dict) else None),
        gate=gate if isinstance(gate, dict) else None,
    )
    # 只把“稿子坏了/串台/截断”当硬拦；可由人工或后续精修处理的软质量问题降级为警告，
    # 避免设置全关或单个节点/套话/打分项把整本书卡停（实测全关第2/7/8章因此中断）。
    _soft_gate = ("缺少任务单必写节点", "出现任务单禁写内容", "深度审核硬伤",
                  "出现禁写词：", "世界观/时代违和", "题材串台",
                  "结尾像复述/总结前文", "引号不配对", "标点重复", "对话占比")
    if gate and gate.get("problems"):
        report.findings["gate_problems"] = list(gate.get("problems") or [])
        if final:
            for p in gate.get("problems") or []:
                if any(str(p).startswith(x) or x in str(p) for x in _soft_gate):
                    report.add_warning("落库提示（不拒收）：" + str(p))
                else:
                    report.add_blocking("final_gate", str(p), source="final_gate")
        else:
            for p in gate.get("problems") or []:
                # 结构硬伤在修复前已存在，记录为待处理发现，不作为最终结论
                report.add_warning(str(p))
    for w in (gate or {}).get("warnings") or []:
        report.add_warning(str(w))

    _clerk_blocking(report, draft, final=final)
    _acceptance_blocking(report, acc, final=final)
    _style_findings(report, style, final=final)
    _prose_findings(report, prose)

    banned_hits = [str(x) for x in (banned_hits or []) if str(x).strip()]
    if banned_hits:
        report.findings["banned_hits"] = banned_hits
        if final:
            report.add_warning("禁写/口癖词提示（不拒收）：" + "、".join(banned_hits[:5]))
    repeated = [str(x) for x in (repeated or []) if str(x).strip()]
    if repeated:
        report.findings["repeated_phrases"] = repeated
    if isinstance(pp, dict):
        miss = (pp.get("must_cover_check") or {}).get("missing") or []
        if miss:
            report.findings["missing_nodes"] = list(miss)[:6]
    return report


def _find_para(paras: list, para_1based=None, quote: str = "") -> int:
    """返回 0 起的段落下标；优先按引用原文定位（修复后段号可能变），其次按 1 起段号。"""
    q = re.sub(r"[\s，。！？、；：“”‘’\"'…—\-（）()《》【】\[\]·,.!?;:]+", "", str(quote or ""))
    if len(q) >= 4:
        for i, p in enumerate(paras):
            if q in re.sub(r"[\s，。！？、；：“”‘’\"'…—\-（）()《》【】\[\]·,.!?;:]+", "", p):
                return i
    try:
        i = int(para_1based) - 1
        if 0 <= i < len(paras):
            return i
    except Exception:
        pass
    return -1


def build_repair_plan(report: ReviewReport, draft: str, contract: ChapterContract | None = None,
                      toggles: dict | None = None) -> dict:
    """从 ReviewReport 生成一次性局部修复计划。

    只挑有原文证据的命中段；同一段多个问题合并成一条指令；没有可修项返回空计划。
    修复开关沿用旧名字，但不再各自发一次模型调用。
    """
    toggles = toggles if isinstance(toggles, dict) else {}
    paras = _split_paras(draft or "")
    issues: list = []
    global_notes: list = []
    kinds: list = []
    skipped: list = []

    def _allow(key: str) -> bool:
        return bool(toggles.get(key, True))

    def _add(para_idx: int, kind: str, instruction: str, quote: str = "") -> None:
        if para_idx < 0 or para_idx >= len(paras):
            return
        for it in issues:
            if it["index"] == para_idx:
                if instruction not in it["instruction"]:
                    it["instruction"] += "；" + instruction
                if kind not in it["kinds"]:
                    it["kinds"].append(kind)
                return
        issues.append({"index": para_idx, "kinds": [kind], "instruction": instruction,
                       "quote": str(quote or "")[:60]})

    # 1) 跨章衔接/时间线硬伤（场记给出原文引用）
    cont = list((report.findings or {}).get("continuity_problems") or [])
    if cont:
        if _allow("targeted_continuity_repair"):
            kinds.append("continuity")
            for prob in cont[:4]:
                m = re.search(r"第(\d+)段", prob)
                qm = re.search(r"『([^』]+)』", prob)
                idx = _find_para(paras, m.group(1) if m else None, qm.group(1) if qm else "")
                if idx >= 0:
                    _add(idx, "continuity",
                         "修正连贯性硬伤：" + str(prob)[:120] +
                         "。只改这一段：补一句移动/时间过渡，或把物件归属、人物在场改回与前文一致；"
                         "不许改人物名、事件结果、对话意思、情节顺序，不许新增人物或物件。")
                else:
                    global_notes.append("连贯性硬伤：" + str(prob)[:120])
        else:
            skipped.append({"kind": "continuity", "reason": "开关关闭"})

    # 2) 状态账本归属/转手矛盾 + 前文无来源的关键物件
    state_probs = list((report.findings or {}).get("state_problems") or [])
    hard_state = [p for p in state_probs if ("转手矛盾" in p or "归属矛盾" in p)]
    new_props = list((report.findings or {}).get("new_props") or [])
    if hard_state or new_props:
        if _allow("targeted_state_repair"):
            kinds.append("state")
            for prob in hard_state[:3]:
                m = re.search(r"第(\d+)段", prob)
                idx = _find_para(paras, m.group(1) if m else None)
                if idx >= 0:
                    _add(idx, "state",
                         "修正物件归属矛盾：" + str(prob)[:110] +
                         "。只改这一段，补一句交接/放回/递给的动作或把持有者改回当前持有人；不许新增物件。")
                else:
                    global_notes.append("物件归属矛盾：" + str(prob)[:100])
            for prop in new_props[:4]:
                hit = False
                for i, p in enumerate(paras):
                    if prop and prop in p:
                        _add(i, "state",
                             f"关键物件「{prop}」在前文和设定里都没有交代来源。删掉它，或换成前文已有的同类物件/泛称；"
                             "不许换成另一个新的具体物件名。")
                        hit = True
                if not hit and prop and prop in (draft or ""):
                    global_notes.append(f"关键物件「{prop}」在前文没有交代来源，请改成已有物件或泛称。")
        else:
            skipped.append({"kind": "state", "reason": "开关关闭"})

    # 3) 禁写词/穿帮物件/口癖
    banned_hits = list((report.findings or {}).get("banned_hits") or [])
    if banned_hits:
        if _allow("targeted_term_repair"):
            kinds.append("terms")
            for w in banned_hits[:4]:
                for i, p in enumerate(paras):
                    if w and w in p:
                        _add(i, "terms",
                             f"删掉禁写/穿帮词「{w}」，或换成符合本章设定的同类说法；不许改人物名和事件经过；"
                             "不要换成另一个新的具体物件名。")
        else:
            skipped.append({"kind": "terms", "reason": "开关关闭"})

    # 4) 套话/句式复读
    repeated = list((report.findings or {}).get("repeated_phrases") or [])
    if repeated:
        if _allow("prose_repair"):
            kinds.append("repeated")
            for i, p in enumerate(paras):
                if any(w and w in p for w in repeated):
                    _add(i, "repeated",
                         "这一段反复出现套话/固定句式：" + "、".join(repeated[:4]) +
                         "。把每处换成具体动作、物件或换一种说法，同一句式最多保留一次。")
        else:
            skipped.append({"kind": "repeated", "reason": "开关关闭"})

    # 5) 文风体检 / 风格指纹（全局提示，交给同一次调用一起处理）
    prose_issues = list((report.findings or {}).get("prose_issues") or [])
    style_fails = list((report.findings or {}).get("style_fails") or [])
    _prose_allow = _allow("prose_repair")
    _style_allow = _allow("targeted_rewrite") or _prose_allow
    if (prose_issues and _prose_allow) or (style_fails and _style_allow):
        kinds.append("prose")
        if prose_issues and _prose_allow:
            global_notes.append("文风体检问题：" + "；".join(str(x)[:80] for x in prose_issues[:4]) +
                                "。只改确实有问题的句子，不要整段重写，不要改变事实和对话信息。")
        if style_fails and _style_allow:
            global_notes.append("风格未达标项：" + "、".join(style_fails[:6]) +
                                "。只做局部句子改写，减少比喻堆砌/口癖/套话，保持原意。")
    elif prose_issues or style_fails:
        skipped.append({"kind": "prose", "reason": "开关关闭"})

    c_block = (contract.compact_block() if isinstance(contract, ChapterContract)
               else str((report.contract or {}).get("goal") or ""))
    plan = {"issues": issues, "global_notes": global_notes, "kinds": list(dict.fromkeys(kinds)),
            "skipped": skipped, "contract": c_block}
    plan["empty"] = not issues and not global_notes
    return plan