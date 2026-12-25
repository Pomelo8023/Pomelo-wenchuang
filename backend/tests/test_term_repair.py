# -*- coding: utf-8 -*-
"""任务单命中局部修复 + 后处理提取全空重试。"""
import json
from engine import rewrite, postprocess


def test_repair_hits_only_rewrites_banned_paragraph(monkeypatch):
    calls = []

    def fake_chat(messages, **kw):
        calls.append(messages[0]["content"])
        return "林川手里攥着那块已经拆了一半的上海牌手表，拇指抵在桌沿。"

    monkeypatch.setattr(rewrite.llm, "chat", fake_chat)
    draft = "第一段正常。\n\n林川手里攥着那块已经拆了一半的机械键盘。\n\n第三段正常。"
    r = rewrite.repair_hits("p", draft, banned_terms=["机械键盘"], core_terms=["上海牌手表"])
    assert r["changed"] == 1
    assert "机械键盘" not in r["draft"] and "上海牌手表" in r["draft"]
    assert "第一段正常" in r["draft"] and "第三段正常" in r["draft"]
    assert len(calls) == 1 and "机械键盘" in calls[0]


def test_repair_hits_rejects_rewrite_still_containing_banned(monkeypatch):
    monkeypatch.setattr(rewrite.llm, "chat", lambda messages, **kw: "林川手里攥着那块机械键盘，抬眼看着他。")
    draft = "第一段正常。\n\n林川手里攥着那块机械键盘，抬眼看着他。"
    r = rewrite.repair_hits("p", draft, banned_terms=["机械键盘"], core_terms=["上海牌手表"])
    assert r["changed"] == 0 and r["draft"] == draft


def test_repair_hits_adds_missing_core_term_without_new_plot(monkeypatch):
    def fake_chat(messages, **kw):
        return json.dumps({"paras": [{"index": 0, "new": "林川拿起上海牌手表，凑近放大镜细看。"}]},
                          ensure_ascii=False)

    monkeypatch.setattr(rewrite.llm, "chat", fake_chat)
    draft = "林川拿起手表，凑近放大镜细看。\n\n沈月站在柜台前没有说话。"
    r = rewrite.repair_hits("p", draft, banned_terms=[], missing_terms=["上海牌手表"], core_terms=["上海牌手表"])
    assert r["changed"] >= 1 and "上海牌手表" in r["draft"]
    assert "沈月站在柜台前没有说话" in r["draft"]


def test_repair_new_props_rewrites_only_hit_paragraphs(monkeypatch):
    def fake_chat(messages, **kw):
        return "林川把那张旧零件盒里翻出的铜钥匙放回抽屉。"

    monkeypatch.setattr(rewrite.llm, "chat", fake_chat)
    draft = "林川拆开表壳。\n\n沈月把一张皱巴巴的粮票塞进他手里。\n\n挂钟滴答作响。"
    r = rewrite.repair_new_props("p", draft, ["粮票", "备用钥匙"])
    assert r["changed"] == 1
    assert "粮票" not in r["draft"] and "铜钥匙" in r["draft"]
    assert "林川拆开表壳" in r["draft"] and "挂钟滴答作响" in r["draft"]


def test_repair_new_props_rejects_rewrite_still_containing_prop(monkeypatch):
    monkeypatch.setattr(rewrite.llm, "chat", lambda messages, **kw: "沈月还是把那张粮票塞进他手里。")
    draft = "第一段。\n\n沈月把一张皱巴巴的粮票塞进他手里。"
    r = rewrite.repair_new_props("p", draft, ["粮票"])
    assert r["changed"] == 0 and r["draft"] == draft


def test_retry_empty_extraction_recovers_people_and_events(monkeypatch):
    def fake_chat(messages, **kw):
        return json.dumps({
            "characters": [{"name": "林川", "state_change": "修好手表", "is_new": False,
                            "emotion": "冷静", "archetype": "sage"}],
            "events": [{"type": "discovery", "summary": "林川拆表发现游丝缠结", "location": "钟表铺",
                        "elapsed": "半小时", "characters": ["林川", "沈月"]}],
            "new_foreshadows": [], "resolved_foreshadows": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(postprocess, "chat", fake_chat)
    r = postprocess._retry_empty_extraction("林川坐在柜台前，拿起镊子拨开缠死的游丝。" * 20)
    assert r["characters"][0]["name"] == "林川"
    assert r["events"][0]["summary"].startswith("林川拆表")