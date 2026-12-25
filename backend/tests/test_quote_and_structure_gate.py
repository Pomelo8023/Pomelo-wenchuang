# -*- coding: utf-8 -*-
"""成品结构拦截：引号自动修补 + 落库前引号配对 + 结构项低分拦截。"""
from engine import text_sanitize as ts
from engine import final_gate as fg


def test_quote_typo_autofix_missing_open():
    r = ts.sanitize("修好了，往后供销社的机器，都归你。”")
    assert r["text"].startswith("“")
    assert r["fixed_quotes"] >= 1
    assert r["text"].count("“") == r["text"].count("”")


def test_quote_typo_autofix_extra_mid_close():
    src = "“响子，你这是在跟供销社对着干。”就凭你这一间漏风的破屋子，活不过三天。”"
    r = ts.sanitize(src)
    assert r["text"].count("“") == r["text"].count("”")
    assert "对着干。”就凭" not in r["text"]


def test_quote_typo_autofix_missing_close():
    src = "“往后要是想进货，找供销社登记。"
    r = ts.sanitize(src)
    assert r["text"].endswith("。”")


def test_quote_mismatch_paragraph_blocked_by_gate():
    text = "李响把电容放在桌上。\n\n“修好了，都归你。”\n\n李响没说话，转身走了。"
    assert fg.check(text)["ok"] is True
    text2 = "李响把电容放在桌上。\n\n“响子，你这是在跟供销社对着干。”就凭你这一间破屋子，活不过三天。”"
    r = fg.check(text2)
    assert not r["ok"] and any("引号不配对" in p for p in r["problems"])


def test_structure_problems_flags_low_scene_scores():
    acc = {"dims": [
        {"key": "scene_flow", "label": "场与场衔接", "ok": False, "value": 3.0},
        {"key": "conflict_resolution", "label": "冲突收场", "ok": False, "value": 5.0},
        {"key": "opening", "label": "开场", "ok": True, "value": 8.0},
    ]}
    sp = fg.structure_problems(acc)
    assert len(sp) == 1 and "3.0" in sp[0]
    # 单个 4.0 属于可改的小毛病：放行但会记入下一章预算；低于 3.5 或累计缺口≥3 才拒收
    mild = {"dims": [{"key": "scene_flow", "label": "场与场衔接", "ok": False, "value": 4.0}]}
    assert fg.structure_problems(mild) == []
    ok_acc = {"dims": [{"key": "scene_flow", "label": "场与场衔接", "ok": False, "value": 5.5}]}
    assert fg.structure_problems(ok_acc) == []
