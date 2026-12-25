# -*- coding: utf-8 -*-
"""精简写作链路回归：写手只拿一份不打架的整章提示词；读者审稿是观察，不是硬闸门。"""
from engine import writer, acceptance


def test_clean_writer_prompt_single_pass_and_no_conflicting_platform_rules(monkeypatch):
    captured = {}

    def fake_chat(messages=None, **kw):
        captured["sys"] = messages[0]["content"]
        captured["user"] = messages[1]["content"]
        return "正文"

    monkeypatch.setattr(writer, "chat", fake_chat)
    writer.write_chapter("【本章任务单】目标：修表", words_per=1800, words_min=1600,
                         words_max=2000, chapter=1,
                         scenes=[{"goal": "检查游丝"}, {"goal": "装回表针"}])

    s = captured["sys"]
    assert "【产物规格" in s and "12–30" in s
    assert "章末必须停在" in s and "同一件事整章只写一次" in s
    assert "番茄平台规则" not in s
    assert "每章至少有1个配角" not in s
    assert "对话必须占25" not in s
    assert "【场景走向" in captured["user"]


def test_reader_conflict_dimension_allows_cliffhanger(monkeypatch):
    captured = {}

    def fake_chat(messages=None, **kw):
        captured["user"] = messages[1]["content"]
        return '{"hook":7,"payoff":7,"desire":7,"scene_flow":7,"conflict_resolution":7,"coherence":7,"prose":7,"continuity":7,"contradiction":false,"note":"","worst_quote":""}'

    monkeypatch.setattr("engine.llm.chat", fake_chat)
    out = acceptance.llm_check("正文" * 100, "梗概", 1)
    assert out and out["dims"]
    assert "允许章末故意留悬念" in captured["user"]