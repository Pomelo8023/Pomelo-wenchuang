# -*- coding: utf-8 -*-
"""实验回归：地点误判、硬闸门误停、逐场写作重复调用、机械碎句化。"""
from engine import state_ledger, writer, rewrite


def test_place_words_not_treated_as_prop_holder():
    assert state_ledger._is_place("讲台")
    assert state_ledger._is_place("课桌")
    assert state_ledger._is_place("黑板")
    ledger = {"prop_events": [
        {"prop": "金属块", "action": "transfer", "from": "林野", "to": "讲台", "para": 2},
        {"prop": "金属块", "action": "hold", "person": "林野", "para": 6},
    ]}
    text = "第1段。\n\n林野把金属块放到讲台上。\n\n……\n\n……\n\n……\n\n林野重新拿起金属块。"
    assert state_ledger.validate_ledger(ledger, text) == []


def test_real_person_ownership_conflict_still_detected():
    ledger = {"prop_events": [
        {"prop": "金属块", "action": "transfer", "from": "林野", "to": "编号404", "para": 2},
        {"prop": "金属块", "action": "hold", "person": "林野", "para": 5},
    ]}
    text = "第1段。\n\n林野把金属块递给编号404。\n\n……\n\n……\n\n林野攥着金属块。"
    probs = state_ledger.validate_ledger(ledger, text)
    assert probs and "归属矛盾" in probs[0]


def test_write_chapter_uses_single_call_even_with_scene_plan(monkeypatch):
    calls = []

    def fake_chat(**kw):
        calls.append(kw)
        return "林野贴着墙根往前走，脚步声压得很低。" * 40

    def _boom(*a, **kw):
        raise AssertionError("默认不应再走逐场景 3 次调用")

    monkeypatch.setattr(writer, "chat", fake_chat)
    monkeypatch.setattr(writer, "_write_by_scenes", _boom)
    out = writer.write_chapter("任务单", scenes=[{"goal": "进教室"}, {"goal": "躲点名"}],
                               words_min=1800, words_max=2200)
    assert out and len(calls) == 1
    assert calls[0]["stage"] == "writing"
    # 场景走向仍作为节奏参考写进提示词
    assert "场景走向" in calls[0]["messages"][1]["content"]


def test_normalize_only_fixes_extreme_paragraph_and_sentence():
    normal = "林野贴着墙根往前走，脚步声压得很低。" * 2 + "\n\n" + "教室里的灯亮着。" * 3
    r = rewrite.normalize("_no_project_", normal)
    assert r["draft"] == normal and r["log"] == []
    long_para = "他抬头看了一眼走廊尽头那盏忽明忽暗的灯，" * 25
    r2 = rewrite.normalize("_no_project_", long_para)
    assert r2["log"] and max(len(p) for p in r2["draft"].split("\n\n")) < len(long_para)
