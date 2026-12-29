# -*- coding: utf-8 -*-
"""时代护栏：模型可以换，规则不能换

线上事故：1977 年的章节写出"怀表内嵌微型芯片""数据模型""U 盘""防火墙"，
审计只告警不拦截，最后照样提交。这里的规则是硬约束的第一道。
"""
import json

from engine import era_guard


def test_detect_era_from_world_setting():
    canon = {"title": "重生1977", "genre": "自动",
             "world_setting": "1977年的中国，正值改革开放前夕"}
    key, label, year = era_guard.era_of(canon)
    assert key == "era_7090" and year == 1977


def test_scan_flags_modern_tech():
    canon = {"genre": "年代", "world_setting": "1977年"}
    hits = era_guard.scan("怀表里嵌着一枚微型芯片，他用数据模型推演，把U盘藏好。", canon)
    words = {h["word"] for h in hits}
    assert {"微型芯片", "数据模型", "U盘"} <= words


def test_autofix_replaces_longest_first():
    canon = {"genre": "年代", "world_setting": "1977年"}
    text = "怀表里嵌着一枚微型芯片。"
    new, fixed = era_guard.autofix(text, canon)
    assert "微型芯片" not in new and "金属簧片" in new
    assert fixed[0]["word"] == "微型芯片"


def test_constraints_block_injects_bans():
    canon = {"genre": "年代", "world_setting": "1977年"}
    block = era_guard.constraints_block(canon)
    assert "时代硬约束" in block and "芯片" in block and "算盘" in block


def test_modern_does_not_ban_phones():
    canon = {"genre": "都市重生智斗", "world_setting": "2020年的上海"}
    words = set(era_guard.banned_words(canon))
    assert "手机" not in words and "芯片" not in words


def test_director_forces_oldest_hook(monkeypatch):
    """模型不给 hook_to_resolve 时，最老的伏笔要被强制派下去"""
    from engine import director

    def fake_chat(**kw):
        return json.dumps({"goal": "谈判", "characters": ["陈默"], "conflict": "对峙",
                           "emotion": "紧张", "intensity": 6, "is_climax": False,
                           "hook_to_resolve": None, "hook_resolve_summary": None,
                           "ending_hook": "门被推开"})

    monkeypatch.setattr(director, "chat", fake_chat)
    hooks = {
        "h_old": {"summary": "怀表后盖的坐标", "plant_chapter": 10},
        "h_new": {"summary": "一张旧报纸", "plant_chapter": 54},
    }
    beat = director.generate_chapter_beat(55, 100, {"genre": "年代", "world_setting": "1977年"},
                                          hooks, [], scenes_enabled=False)
    assert beat["hook_to_resolve"] == "h_old"
    assert "怀表后盖的坐标" in beat["hook_resolve_summary"]


def test_apply_defaults_fills_era_and_real_banlist():
    """一键设定兜底：年代文必须给出可执行的禁用词，而不是"魔法,修仙"这种套话"""
    canon = {"title": "重返一九七七", "genre": "年代",
             "world_setting": "1977年深秋，南方某县红星公社",
             "forbidden_words": "魔法,修仙,玄幻"}
    out = era_guard.apply_defaults(canon, topic="重生1977：我在公社当会计")
    words = out["forbidden_words"].split(",")
    assert "芯片" in words and "U盘" in words and "防火墙" in words
    assert "魔法" in words          # 用户/模型填的保留，不丢
    assert out["era_year"] == 1977
    assert out["era_label"].startswith("年代")
    assert out["style"] and out["style"] != "自动"


def test_apply_defaults_flattens_lists():
    """模型把一句话字段写成数组时不能崩，要拍平成文本"""
    canon = {"genre": "年代", "world_setting": "1978年",
             "style_anchors": ["用物证代替抒情", "对话不超三句"],
             "taboos": ["不写系统面板"],
             "must_include": ["粮票", "算盘"]}
    out = era_guard.apply_defaults(canon)
    assert out["style_anchors"].count("\n") == 1
    assert out["must_include"] == "粮票,算盘"
    assert isinstance(out["taboos"], str)


def test_auto_genre_guessed_from_topic():
    out = era_guard.apply_defaults({"genre": "自动", "forbidden_words": ""},
                                   topic="重生1977：我在公社当会计")
    assert out["genre"] == "年代"
    assert "芯片" in out["forbidden_words"]


def test_scan_catches_era_slip_words():
    """成品抽检漏网：席梦思床垫 / 流行乐 / 3D 模型 / 电脑 / 超市"""
    canon = {"genre": "年代", "world_setting": "1977年"}
    hits = era_guard.scan("他躺在席梦思床垫上听流行乐，脑子里想着3D模型和电脑，还想去超市。", canon)
    words = {h["word"] for h in hits}
    assert {"席梦思床垫", "流行乐", "3D模型", "电脑", "超市"} <= words
    new, _ = era_guard.autofix("身下硬邦邦的席梦思床垫", canon)
    assert "席梦思" not in new and "床垫" not in new
