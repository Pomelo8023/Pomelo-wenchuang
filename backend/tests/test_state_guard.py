# -*- coding: utf-8 -*-
"""状态核对前置：凭空新增关键物件 + 高置信归属矛盾。"""
import json
from engine import state_ledger


def test_find_new_props_flags_only_unknown_key_props():
    known = "1982年县城钟表铺。林川手里有一把铜钥匙和那只上海牌手表，发条已经断了。"
    assert state_ledger.find_new_props(["上海牌手表", "钥匙", "发条"], known) == []
    got = state_ledger.find_new_props(["上海牌手表", "粮票", "备用钥匙", "东西"], known)
    assert got == ["粮票", "备用钥匙"]
    # 带修饰语的同物异称（金属放大镜 vs 已知放大镜）不能误判成新物件
    assert state_ledger.find_new_props(["金属放大镜"], "林川拿着放大镜凑近表盘。") == []
    assert state_ledger.find_new_props(["消磁器"], "林川拿着放大镜凑近表盘。") == ["消磁器"]
    # 表壳/铜片这类通用零件不该当成“凭空新增的关键物件”
    assert state_ledger.find_new_props(["铜片", "后盖"], "林川拿着放大镜凑近表盘。") == []


def test_find_new_props_without_known_text_never_flags():
    assert state_ledger.find_new_props(["粮票"], "") == []


def test_transfer_by_giver_who_already_gave_away_is_flagged():
    # 赵大柱已把肉票转给李响，后文又由赵大柱转给王五 → 高置信转手矛盾
    ledger = {"props": ["肉票"],
              "prop_events": [
                  {"para": 2, "prop": "肉票", "action": "hold", "person": "赵大柱"},
                  {"para": 5, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "李响"},
                  {"para": 9, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "王五"}],
              "presence_events": []}
    probs = state_ledger.validate_ledger(ledger)
    assert any("转手矛盾" in p and "赵大柱" in p and "李响" in p for p in probs)


def test_giver_holding_again_without_regain_is_flagged():
    ledger = {"props": ["肉票"],
              "prop_events": [
                  {"para": 5, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "李响"},
                  {"para": 9, "prop": "肉票", "action": "hold", "person": "赵大柱"}],
              "presence_events": []}
    probs = state_ledger.validate_ledger(ledger)
    assert any("归属矛盾" in p and "赵大柱" in p and "李响" in p for p in probs)


def test_holder_with_location_note_is_same_person():
    # 模型把持有位置写进人物名：“周大勇（围裙口袋）”与后文“周大勇”是同一人，不能误报矛盾
    ledger = {"props": ["火候笔记"],
              "prop_events": [
                  {"para": 12, "prop": "火候笔记", "action": "transfer", "from": "陈伯", "to": "周大勇（围裙口袋）"},
                  {"para": 23, "prop": "火候笔记", "action": "hold", "person": "周大勇"}],
              "presence_events": []}
    assert state_ledger.validate_ledger(ledger) == []


def test_given_away_with_handback_word_is_not_flagged():
    ledger = {"props": ["上海牌手表"],
              "prop_events": [
                  {"para": 1, "prop": "上海牌手表", "action": "transfer", "from": "林川", "to": "沈月"},
                  {"para": 4, "prop": "上海牌手表", "action": "hold", "person": "林川"}],
              "presence_events": []}
    text = "前文。\n第二段。\n第三段。\n林川修完，把表递回她手里。"
    assert state_ledger.validate_ledger(ledger, text) == []


def test_transfer_from_unknown_first_holder_not_flagged():
    # 抽取漏了首次持有，不能凭“从未出现过的转出人”报转手矛盾
    ledger = {"props": ["布票"],
              "prop_events": [
                  {"para": 2, "prop": "布票", "action": "transfer", "from": "苏晴", "to": "周砚"},
                  {"para": 6, "prop": "布票", "action": "transfer", "from": "苏晴", "to": "周砚"}],
              "presence_events": []}
    assert state_ledger.validate_ledger(ledger) == []


def test_cross_chapter_return_is_not_flagged(monkeypatch):
    from engine import continuity_guard as cg
    monkeypatch.setattr(cg, "chat", lambda **kw: json.dumps({
        "problems": [{"para": 1, "quote": "沈月折返。她站在柜台前", "issue": "上一章便条已明确沈月离场，本章开头无交代返回"}]
    }, ensure_ascii=False))
    cur = "沈月折返。她站在柜台前，指尖还在发抖。"
    res = cg.check_cross_chapter(cur, "", {}, {}, prev_note="沈月离场，铺子只剩林川。")
    assert res["ok"] is True and res["problems"] == []


def test_cross_chapter_push_door_in_is_not_flagged(monkeypatch):
    from engine import continuity_guard as cg
    monkeypatch.setattr(cg, "chat", lambda **kw: json.dumps({
        "problems": [{"para": 1, "quote": "沈月推门而入。她走到柜台前", "issue": "上一章便条已明确沈月离场，本章开头无交代返回"}]
    }, ensure_ascii=False))
    cur = "沈月推门而入。她走到柜台前，目光落在那只手表上。"
    res = cg.check_cross_chapter(cur, "", {}, {}, prev_note="沈月离场，铺子只剩林川。")
    assert res["ok"] is True and res["problems"] == []