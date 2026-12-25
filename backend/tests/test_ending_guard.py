# -*- coding: utf-8 -*-
import json
from engine import ending_guard, handoff_guard


def test_handoff_guard_catches_stale_counter_scene():
    note = ("第1章交接便条：关键物件：收音机→周砚、粮票→周砚。"
            "最后画面（以正文为准）：老陈站在门口，看着周砚拿着收音机和粮票走向门口。"
            "下一章开头必须接住这些状态。")
    plan = {"goal": "周砚完成收音机交付并获取订单",
            "must_happen": ["周砚站在供销社侧巷阴影里，将收音机递给苏晴，把粮票推过柜台边缘，完成实物交割"],
            "ends_at": "苏晴收下东西"}
    issues = handoff_guard.check_plan(plan, note)
    assert any("开篇场景退回上一章更早画面" in x for x in issues)


def test_handoff_guard_allows_explicit_return_and_flags_prop_return():
    note = ("第1章交接便条：关键物件：粮票→周砚。"
            "最后画面（以正文为准）：周砚拿着粮票走向门口。下一章开头必须接住这些状态。")
    plan = {"goal": "周砚折返柜台", "must_happen": ["周砚走回柜台前，把粮票递给苏晴看"]}
    assert handoff_guard.check_plan(plan, note) == []
    plan2 = {"goal": "周砚退还粮票", "must_happen": ["周砚把粮票退还苏晴，求她帮忙"]}
    assert any("关键物件冲突" in x for x in handoff_guard.check_plan(plan2, note))


def test_audit_beat_consistency_rejects_handoff_conflict_even_if_llm_says_ok(monkeypatch):
    from engine import director
    monkeypatch.setattr(director, "chat", lambda **kw: json.dumps({"ok": True, "issues": []}))
    note = ("第1章交接便条：关键物件：粮票→周砚。"
            "最后画面（以正文为准）：周砚拿着粮票走向门口。下一章开头必须接住这些状态。")
    plan = {"goal": "交割", "characters": ["周砚", "苏晴"],
            "must_happen": ["周砚站在柜台前把粮票推给苏晴"],
            "must_not": ["不要重复上一章"], "ends_at": "苏晴收下粮票"}
    r = director.audit_beat_consistency(plan, prev_handoff=note)
    assert r["ok"] is False and any("开篇场景退回" in x for x in r["issues"])


def test_ending_guard_trims_overrun_tail(monkeypatch):
    paras = [
        "周砚把粮票放在柜台上，苏晴低头核对。",
        "老陈走过来，伸手就要没收收音机。",
        "周砚拆开机壳，指出出厂序列号和库存记录不符。",
        "苏晴核对完账本，承认自己看错了。",
        "苏晴从抽屉里拿出五斤粮票，递给周砚。",
        "周砚收好粮票和收音机，转身离开供销社。",
        "他刚走出门口，迎面撞见王记五金的王师傅。",
        "王师傅神神秘秘拉他去街角，说有一批新货要谈。",
    ]
    text = "\n".join(paras)
    monkeypatch.setattr(ending_guard, "chat",
                        lambda **kw: json.dumps({"cut_after": 6, "reason": "主冲突已解决，后面是加戏"}))
    r = ending_guard.clamp_overrun(text, {"goal": "换粮票", "must_happen": ["苏晴给粮票"],
                                          "ends_at": "周砚拿着粮票离开"}, min_chars=0)
    assert r["trimmed"] == 2 and r["cut_after"] == 6
    assert "王师傅" not in r["text"] and "周砚收好粮票" in r["text"]


def test_ending_guard_does_not_trim_when_cut_too_early_or_too_short(monkeypatch):
    paras = [f"第{i}段内容，周砚在供销社里处理事情。" for i in range(1, 9)]
    text = "\n".join(paras)
    monkeypatch.setattr(ending_guard, "chat",
                        lambda **kw: json.dumps({"cut_after": 2, "reason": "太早"}))
    r = ending_guard.clamp_overrun(text, {"ends_at": "门口", "must_happen": ["离开"]})
    assert r["trimmed"] == 0 and r["text"] == text
    monkeypatch.setattr(ending_guard, "chat",
                        lambda **kw: json.dumps({"cut_after": 6, "reason": "裁"}))
    r2 = ending_guard.clamp_overrun(text, {"ends_at": "门口", "must_happen": ["离开"]}, min_chars=9999)
    assert r2["trimmed"] == 0 and r2["text"] == text


def test_ending_guard_skips_llm_when_tail_matches_ends(monkeypatch):
    ends = "周砚拿着五斤粮票和收音机走出供销社大门"
    paras = ["前情略。"] * 4 + ["苏晴把粮票递给周砚。", ends + "。"]
    text = "\n".join(paras)

    def boom(**kw):
        raise AssertionError("结尾本来就贴着落点，不应再调模型")

    monkeypatch.setattr(ending_guard, "chat", boom)
    r = ending_guard.clamp_overrun(text, {"ends_at": ends, "must_happen": ["拿到粮票"]})
    assert r["trimmed"] == 0 and r["skipped"] is True