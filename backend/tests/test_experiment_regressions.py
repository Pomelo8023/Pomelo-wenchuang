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

def test_balance_dialogue_quotes_fixes_missing_open_and_close():
    from engine.postprocess import balance_dialogue_quotes
    bad = ("检测到未登记情绪波动。”那声音像是磁带卡带后的刺耳噪音，带着一种机械的冷漠，“编号09，身份校验失败。\n"
           "共鸣测试。”那只手举起了校徽，金属尖端指向林野，“将手覆盖在徽章表面。若频率吻合，校验通过。")
    fixed, n = balance_dialogue_quotes(bad)
    assert n == 2
    lines = fixed.split("\n")
    assert lines[0].startswith("“检测到未登记情绪波动。”") and lines[0].endswith("身份校验失败。”")
    assert lines[1].startswith("“共鸣测试。”")
    assert lines[1].endswith("校验通过。”")


def test_balance_dialogue_quotes_keeps_normal_text_unchanged():
    from engine.postprocess import balance_dialogue_quotes
    ok = "林野站在门口。\n\n“别动。”他说，“把校徽放下。”"
    assert balance_dialogue_quotes(ok) == (ok, 0)


def test_title_clean_and_valid():
    from engine.postprocess import _clean_title_candidate, _valid_title
    assert _clean_title_candidate("第1章") == ""
    assert not _valid_title(_clean_title_candidate("第12章"))
    assert _clean_title_candidate("《瞳孔震颤》") == "瞳孔震颤"
    assert _valid_title("瞳孔震颤")


def test_final_gate_single_short_english_fragment_is_warning_not_block():
    from engine import final_gate
    draft = "林野贴着墙根往前走。" * 120 + "\n\n墙角传来一声 akh 的响动。" + "走廊里的灯忽明忽暗。" * 80
    g = final_gate.check(draft, words_min=1500, words_max=2500)
    assert not any("英文" in p for p in (g.get("problems") or []))
    assert any("英文" in w for w in (g.get("warnings") or []))


def test_final_gate_single_prompt_leak_is_warning_not_block():
    from engine import final_gate
    draft = "林野贴着墙根往前走。" * 120 + "\n\n任务单里写着今晚必须离开。" + "走廊里的灯忽明忽暗。" * 80
    g = final_gate.check(draft, words_min=1500, words_max=2500)
    assert not any("提示词" in p for p in (g.get("problems") or []))
    assert any("提示词" in w for w in (g.get("warnings") or []))

def test_add_dialogue_scene_only_inserts_and_keeps_original(monkeypatch):
    from engine import rewrite
    orig = ("林野把外套翻面，抖掉袖口沾着的灰。走廊尽头的灯管闪了两下，熄灭。\n\n"
            "黑暗里传来湿漉漉的咀嚼声。他屏住呼吸，脚底蹭过瓷砖。\n\n"
            "他转身看向墙边的公告栏，那里只剩下一张撕去一角的白纸。\n\n"
            "纸面印着红色编号，像被指甲抠出来过。他伸手去拿，指尖发凉。")
    new_lines = [
        "“你听见了吗？”林野压低声音，指尖停在纸边。",
        "“别碰。”身后的同学攥住他的袖口，声音发抖，“上一个碰这张纸的人，现在还躺在医务室。”",
        "林野收回手，盯着那行红字：“那更要弄清楚，纸背面改了什么。”",
    ]
    import json
    monkeypatch.setattr(rewrite.llm, "chat", lambda **kw: json.dumps({"after_para": 1, "paras": new_lines}, ensure_ascii=False))
    out = rewrite.add_dialogue_scene("_no_project_", orig, canon={"protagonist_name": "林野"})
    assert out["changed"] is True
    assert out["ratio_after"] > out["ratio_before"]
    for line in orig.split("\n\n"):
        assert line in out["draft"]
    for line in new_lines:
        assert line in out["draft"]
    assert out["draft"].index(new_lines[0]) > out["draft"].index("黑暗里传来")


def test_add_dialogue_scene_rejects_out_of_range_anchor(monkeypatch):
    from engine import rewrite
    orig = "林野站在走廊里。\n\n灯管闪了两下。"
    import json
    monkeypatch.setattr(rewrite.llm, "chat", lambda **kw: json.dumps({"after_para": 99, "paras": ["“走。”他说。", "“好。”她答。"]}, ensure_ascii=False))
    out = rewrite.add_dialogue_scene("_no_project_", orig)
    assert out["changed"] is False
    assert out["draft"] == orig


def test_startgen_loads_settings_before_save_for_unloaded_project():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    i = src.index("async function startGen()")
    block = src[i:i + 1600]
    assert "if (window._settingsLoadedFor !== currentProject)" in block
    assert block.index("await loadSettings()") < block.index("saveSettings(")
