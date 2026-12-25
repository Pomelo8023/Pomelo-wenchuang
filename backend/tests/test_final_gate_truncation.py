# -*- coding: utf-8 -*-
"""截断检测：结尾半句 / 引号未闭合必须被落库闸门拦下。"""
from engine import final_gate as fg


def test_truncated_ending_blocked():
    text = "李响把电容放在桌上。\n\n“您那张工业券，在我手里只能换两斤红糖，在您手里，却能换成您急需的"
    r = fg.check(text)
    assert not r["ok"]
    assert any("截断" in p or "半句" in p for p in r["problems"])


def test_balanced_text_passes_truncation_check():
    text = "李响把电容放在桌上。\n\n“您那张工业券，能换两斤红糖。”王队长说完就走了。"
    r = fg.check(text)
    assert r["ok"] is True
