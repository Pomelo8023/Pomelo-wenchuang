# -*- coding: utf-8 -*-
import json

from engine import continuity_guard as cg


def test_time_consistency_requires_real_quote(monkeypatch):
    text = "老周说卡车后天到。\n李响站在供销社门口，看着卡车。"
    raw = {
        "claims": [{"para": 1, "event": "卡车到厂", "when": "后天"}],
        "problems": [
            {"para": 2, "quote": "看着卡车", "issue": "前文说后天到，这里写成已在场"},
            {"para": 1, "quote": "原文根本没有这一句", "issue": "编造"},
        ],
    }
    monkeypatch.setattr(cg, "chat", lambda **kw: json.dumps(raw, ensure_ascii=False))
    out = cg.check_time_consistency(text, {"protagonist_name": "李响"}, {})
    assert out["ok"] is False and len(out["problems"]) == 1
    assert "时间线矛盾" in out["problems"][0] and "第2段" in out["problems"][0]


def test_scene_two_pass_catches_hard_jump(monkeypatch):
    text = "李响蹲在土屋里修收音机，满手油污。\n供销社门口的台阶上，老周叼着烟，眯眼看着远处的土路。"

    def fake(**kw):
        prompt = kw["messages"][0]["content"]
        if "逐段记录" in prompt:
            return json.dumps({"places": [{"para": 1, "place": "后院土屋"},
                                          {"para": 2, "place": "供销社门口"}]}, ensure_ascii=False)
        if "硬跳场" in prompt:
            return json.dumps({"jump": True, "quote": "供销社门口的台阶上", "issue": "缺从土屋到门口的移动"}, ensure_ascii=False)
        return "{}"
    monkeypatch.setattr(cg, "chat", fake)
    out = cg.check_scene_jumps(text, {"protagonist_name": "李响"}, {})
    assert out["ok"] is False and len(out["jumps"]) == 1
    assert "硬跳场" in out["problems"][0] and "后院土屋" in out["problems"][0]


def test_scene_two_pass_ignores_same_room_furniture_moves(monkeypatch):
    text = "林川被逼到墙角。\n他低头看向工具台，伸手拿起螺丝刀。"
    calls = {"n": 0}

    def fake(**kw):
        calls["n"] += 1
        return json.dumps({"places": [{"para": 1, "place": "墙角"},
                                      {"para": 2, "place": "工具台"}]}, ensure_ascii=False)

    monkeypatch.setattr(cg, "chat", fake)
    out = cg.check_scene_jumps(text, {"protagonist_name": "林川"}, {})
    assert out["ok"] is True and calls["n"] == 1


def test_scene_two_pass_rejects_fabricated_quote(monkeypatch):
    text = "李响蹲在土屋里修收音机，满手油污。\n供销社门口的台阶上，老周叼着烟，眯眼看着远处的土路。"

    def fake(**kw):
        prompt = kw["messages"][0]["content"]
        if "逐段记录" in prompt:
            return json.dumps({"places": [{"para": 1, "place": "后院土屋"},
                                          {"para": 2, "place": "供销社门口"}]}, ensure_ascii=False)
        return json.dumps({"jump": True, "quote": "一句原文没有的话", "issue": "编造"}, ensure_ascii=False)
    monkeypatch.setattr(cg, "chat", fake)
    out = cg.check_scene_jumps(text, {"protagonist_name": "李响"}, {})
    assert out["ok"] is True and out["problems"] == []


def test_scene_two_pass_skips_when_movement_present(monkeypatch):
    text = "李响蹲在土屋里修收音机。\n他推开门走到供销社门口，老周正蹲在台阶上抽烟。"
    calls = {"n": 0}

    def fake(**kw):
        calls["n"] += 1
        return json.dumps({"places": [{"para": 1, "place": "后院土屋"},
                                      {"para": 2, "place": "供销社门口"}]}, ensure_ascii=False)
    monkeypatch.setattr(cg, "chat", fake)
    out = cg.check_scene_jumps(text, {"protagonist_name": "李响"}, {})
    assert out["ok"] is True and calls["n"] == 1  # 词表命中过渡，不再问第二遍


def test_cross_chapter_requires_opening_quote(monkeypatch):
    text = "清晨的供销社里，李响攥着几张工业券。\n他走了进去。"
    prev = "李响握紧口袋里那枚温热的电子管。"
    raw = {"problems": [
        {"para": 1, "quote": "攥着几张工业券", "issue": "上一章结尾手里是电子管，这里凭空多出工业券"},
        {"para": 1, "quote": "这里并没有写的话", "issue": "编造"},
    ]}
    monkeypatch.setattr(cg, "chat", lambda **kw: json.dumps(raw, ensure_ascii=False))
    out = cg.check_cross_chapter(text, prev, {"protagonist_name": "李响"}, {})
    assert out["ok"] is False and len(out["items"]) == 1
    assert "跨章衔接矛盾" in out["problems"][0]


def test_same_prefix_subplace_is_not_a_jump():
    # 实测04 第1章误判：铺子柜台 → 铺子工作台 被当成硬跳场，整章被拒收重写
    assert cg._same_scene("铺子柜台", "铺子工作台") is True
    assert cg._same_scene("供销社柜台", "供销社后院") is True
    assert cg._same_scene("铺子柜台", "街上") is False
    assert cg._same_scene("家里", "医院") is False


def test_check_all_error_passes(monkeypatch):
    assert cg.check_cross_chapter("正文", "", {}, {})["ok"] is True

    def boom(**kw):
        raise RuntimeError("network")
    monkeypatch.setattr(cg, "chat", boom)
    out = cg.check_all("正文一段。\n正文二段。", {}, {}, prev_text="上一章结尾。")
    assert out["ok"] is True and out["problems"] == []