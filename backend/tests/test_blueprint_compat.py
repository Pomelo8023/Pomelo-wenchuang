# -*- coding: utf-8 -*-
"""图纸校验的兼容性：字段名换过、大纲形态换过，都不能把能写的书拦死。"""
from engine import blueprint


def test_text_outline_is_not_blocker():
    canon = {"title": "书", "protagonist": "苏牧", "world": "上古部落",
             "outline": "第一卷：底层求生，用信息差积累第一桶金；第二卷：建立商路，操控部落经济，拿到长老席位；第三卷：组建武装介入部落战争，对抗蚩尤先遣队。"}
    res = blueprint.check(canon)
    assert res["ok"] is True
    assert any("整段文字" in w for w in res["warnings"])


def test_world_setting_alias():
    canon = {"title": "书", "protagonist_name": "苏牧",
             "world_setting": "约公元前3000年，黄河流域。",
             "outline": "第一卷：底层求生，用信息差积累第一桶金；第二卷：建立商路，操控部落经济，拿到长老席位；第三卷：组建武装介入部落战争，对抗蚩尤先遣队。"}
    res = blueprint.check(canon)
    assert res["ok"] is True
    assert not any("世界观" in b for b in res["blockers"])


def test_chapter_outline_fallback_and_str_events():
    canon = {"title": "书", "protagonist": "苏牧", "world": "上古部落",
             "outline": "一段没有结构的文字大纲" * 3,
             "chapter_outline": [
                 {"title": "雾中陷阱", "summary": "苏牧用骨哨把猎物引进沼泽", "chapter_range": "1-2"},
                 "不是字典的脏数据",
             ]}
    res = blueprint.check(canon)
    assert res["ok"] is True
    assert res["stats"]["events"] == 1
    assert res["stats"]["real"] == 1


def test_empty_book_still_blocked():
    res = blueprint.check({"outline": "x"})
    assert res["ok"] is False
    assert {"书名没填", "主角没填", "世界观没填"} <= set(res["blockers"])

