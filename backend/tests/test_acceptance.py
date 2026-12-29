# -*- coding: utf-8 -*-
"""成品验收器：能放过好稿，能抓住"读不下去"的稿。"""
from engine import acceptance as ac

GOOD = """“账，对不上。”
老周把算盘往桌上一推，珠子哗啦散了半边。

“哪儿对不上？”我伸手去翻账本。
他不说话，只把那张红头文件按在桌上，指尖点着第三行。

三十七块六。差的是这个数。
我脑子里嗡了一下——这钱昨天才从我手里过，签收人写的是我。

“是不是记错了？”我问。
“记错？”老周笑了一声，“你再看看底下。”

纸角翘起来，露出一行铅笔小字。那字迹我认得，是我自己的。

门外有人咳嗽。脚步停在门口，没进来。
"""

BAD = """综上所述，本章讲述了主角很厉害。""" * 30

AI_TONE = """他缓缓抬起头，眼中闪过一丝复杂的神色，嘴角勾起一抹意味深长的笑容。
空气仿佛凝固了，时间仿佛静止。他不禁想起了很多往事，心中不由得一凛。
仿佛一切都回到了从前，他似乎又看见了那个夏天。微微的风吹过，淡淡的花香飘来。
他深深地吸了一口气，轻轻地闭上眼睛，宛如一尊雕塑。""" * 3


def test_good_chapter_passes():
    r = ac.check(GOOD, 100, 2000)
    assert r["pass"] is True, r["dims"]
    assert not r["hard_fail"]
    assert r["score"] >= 8


def test_meta_narration_is_hard_fail():
    r = ac.check(BAD)
    assert r["pass"] is False
    assert "meta" in r["hard_fail"]


def test_ai_tone_is_caught():
    r = ac.check(AI_TONE)
    keys = {d["key"]: d for d in r["dims"]}
    assert keys["soft"]["ok"] is False
    assert r["pass"] is False


def test_repair_prompt_only_lists_failures():
    r = ac.check(BAD)
    p = ac.repair_prompt(r)
    assert "只改这些地方" in p
    assert "开场钩子" in p
    assert "复读率" not in p or "复读率（4字重复≤3%）" in p


def test_merge_with_model_dims():
    code = ac.check(GOOD, 100, 2000)
    model = {"dims": [
        {"key": "hook", "label": "开场是否让人想继续看", "ok": True, "value": 7.0, "fix": ""},
        {"key": "payoff", "label": "本章是否有一个明确的进展或反转", "ok": False, "value": 4.5, "fix": ""},
        {"key": "desire", "label": "读完是否想点下一章", "ok": True, "value": 7.5, "fix": ""},
    ]}
    m = ac.merge(code, model)
    assert m["total"] == code["total"] + 3
    # 新口径（75% 达标线）：代码项基本全过、读者 3 项只挂 1 项 → 整章仍算过
    assert m["pass"] is True
    assert any(d["key"] == "payoff" and not d["ok"] for d in m["dims"])
    # 读者 2 项挂、且代码项也有缺 → 10/14 低于 11/14 线 → 不过
    model2 = {"dims": [
        {"key": "hook", "label": "开场", "ok": False, "value": 4.0, "fix": ""},
        {"key": "payoff", "label": "进展", "ok": False, "value": 4.5, "fix": ""},
        {"key": "desire", "label": "追读", "ok": True, "value": 7.5, "fix": ""},
    ]}
    mk = lambda ok, bad: [{"key": f"c{i}", "label": f"项{i}", "ok": i < ok, "value": 1, "fix": ""}
                          for i in range(ok + bad)]
    code_b = {"pass": False, "dims": mk(9, 2), "fixes": []}
    m2 = ac.merge(code_b, model2)
    assert m2["score"] == 10 and m2["total"] == 14
    assert m2["pass"] is False


def test_summarize_counts_top_issues():
    s = ac.summarize([ac.check(GOOD, 100, 2000), ac.check(BAD), ac.check(AI_TONE)])
    assert s["chapters"] == 3
    assert 0 <= s["pass_rate"] <= 100
    assert s["top_issues"]


def test_pass_line_is_80_percent():
    # 16 项（11 代码 + 5 读者）需 ≥13 项达标
    assert ac.PASS_NEED(16) == 13
    assert ac.PASS_RATIO == 0.80


def test_hard_fail_cannot_be_offset_by_other_dims():
    # 复读/套话是硬项：哪怕其余 15 项全过、总分 15/16 远超 80% 线，也判不过
    dims = [{"key": f"c{i}", "label": f"项{i}", "ok": True, "value": 1, "fix": ""} for i in range(10)]
    dims.append({"key": "soft", "label": "AI 套话密度", "ok": False, "value": "9.1个/千字", "fix": "改"})
    code = {"pass": False, "dims": dims, "fixes": []}
    model = {"dims": [{"key": k, "label": k, "ok": True, "value": 7.0, "fix": ""}
                      for k in ("hook", "payoff", "desire", "scene_flow", "conflict_resolution")]}
    m = ac.merge(code, model)
    assert m["score"] == 15 and m["total"] == 16
    assert m["pass"] is False
    assert "soft" in m["hard_fail"]


def test_grammar_catches_glued_clause():
    bad = "准确地说，是被那身单薄的单衣和身下硬邦邦的席梦思床垫激战的。"
    r = ac.check(bad, 1, 500)
    keys = {d["key"]: d for d in r["dims"]}
    assert keys["grammar"]["ok"] is False
    assert "grammar" in r["hard_fail"]


def test_repeated_phrase_detection():
    txt = "李响眼中闪过一丝坚定。队长眼中闪过一丝欣慰。她眼中闪过一丝犹豫。他眼中闪过一丝无奈。"
    assert "眼中闪过一丝" in ac.repeated_phrases(txt)
    counts = dict(ac.phrase_counts(txt))
    assert counts.get("眼中闪过一丝", 0) >= 3
    r = ac.check(txt, 1, 500)
    keys = {d["key"]: d for d in r["dims"]}
    assert keys["repeat"]["ok"] is False


def test_model_dims_include_scene_flow_and_conflict():
    keys = {k for k, _ in ac.MODEL_DIMS}
    assert {"scene_flow", "conflict_resolution"} <= keys


def test_merge_scene_flow_fail_lowers_pass():
    code = ac.check(GOOD, 100, 2000)
    model = {"dims": [
        {"key": "hook", "label": "开场", "ok": False, "value": 4.0, "fix": ""},
        {"key": "payoff", "label": "进展", "ok": False, "value": 4.0, "fix": ""},
        {"key": "desire", "label": "追读", "ok": True, "value": 7.0, "fix": ""},
        {"key": "scene_flow", "label": "场与场衔接", "ok": False, "value": 4.0, "fix": ""},
        {"key": "conflict_resolution", "label": "冲突解决", "ok": False, "value": 3.5, "fix": ""},
    ]}
    m = ac.merge(code, model)
    assert m["total"] == code["total"] + 5
    assert any(d["key"] == "scene_flow" and not d["ok"] for d in m["dims"])
    assert any(d["key"] == "conflict_resolution" and not d["ok"] for d in m["dims"])
    assert m["pass"] is False
