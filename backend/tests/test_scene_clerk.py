# -*- coding: utf-8 -*-
"""合并场记：一次模型调用同时产出状态账本 + 连贯性硬伤，并各自过确定性校验。"""
import json
from engine import scene_clerk


def test_scene_clerk_returns_state_and_continuity_from_single_call(monkeypatch):
    calls = []

    def fake_chat(**kw):
        calls.append(kw)
        return json.dumps({
            "props": ["肉票"],
            "prop_events": [
                {"para": 1, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "李响"},
                {"para": 2, "prop": "肉票", "action": "hold", "person": "赵大柱"},
            ],
            "presence_events": [],
            "problems": [
                {"type": "timeline", "para": 1, "quote": "后天到厂", "issue": "前文说昨天已经到了"},
                {"type": "scene", "para": 2, "quote": "不在正文的假证据", "issue": "必须被丢弃"},
            ],
        }, ensure_ascii=False)

    monkeypatch.setattr(scene_clerk, "chat", fake_chat)
    text = "赵大柱把肉票递给李响，说卡车后天到厂。\n赵大柱手里还捏着那张肉票。"
    res = scene_clerk.check_chapter(text, {"protagonist_name": "李响"}, {"characters": ["李响", "赵大柱"]})
    assert len(calls) == 1
    assert res["ledger"]["props"] == ["肉票"]
    assert any("归属矛盾" in p for p in res["state_problems"])
    assert len(res["continuity_problems"]) == 1
    assert "时间线矛盾" in res["continuity_problems"][0]
    assert "假证据" not in "；".join(res["continuity_problems"])


def test_scene_clerk_fail_open_on_bad_output(monkeypatch):
    monkeypatch.setattr(scene_clerk, "chat", lambda **kw: "not json")
    res = scene_clerk.check_chapter("第一段。\n第二段。", {}, {})
    assert res["state_problems"] == [] and res["continuity_problems"] == []
    assert res["ledger"]["props"] == [] and res["ledger"]["prop_events"] == []


def test_scene_clerk_short_text_skips_model(monkeypatch):
    called = []
    monkeypatch.setattr(scene_clerk, "chat", lambda **kw: called.append(1) or "{}")
    res = scene_clerk.check_chapter("只有一段。", {}, {})
    assert res["state_problems"] == [] and not called