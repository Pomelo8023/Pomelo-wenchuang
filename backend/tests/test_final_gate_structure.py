# -*- coding: utf-8 -*-
"""落库闸门新增结构拦截：剧情近重复 / 结尾复述 / 审核硬伤不落库 / 写前结构约束。"""
from engine import final_gate as fg
from engine import writer
from engine import length_guard as lg


def test_near_duplicate_scene_blocked():
    a = "他抓起铁锤，走向那辆锈迹斑斑的自行车。"
    b = "他抓起铁锤，走向那辆锈迹斑斑的飞鸽二八大杠。"
    text = "李响蹲在门槛上数着工业券，盘算明天去供销社换粮食。\n\n" + a + "\n\n" + b
    r = fg.check(text)
    assert not r["ok"]
    assert r["near_dups"] >= 1
    assert any("剧情重复" in p for p in r["problems"])


def test_ending_recap_blocked():
    body = "王队长把零钱拍在桌上，又把那张工业券塞回李响手里，推开门走了。" * 2
    ending = "李响攥着那张工业券走出王队长家门，想起王队长把零钱拍在桌上，又把那张工业券塞回李响手里，心里盘算着明天一定要换到粮食。"
    text = body + "\n\n李响站在院门口，把券按进棉袄内兜。\n\n" + ending
    r = fg.check(text)
    assert not r["ok"]
    assert r["ending_recap"] is True
    assert any("复述" in p or "总结" in p for p in r["problems"])


def test_audit_fail_count_gate():
    ok_text = "李响把收音机摆上木桌，用袖口擦了擦外壳的灰。\n\n他低头拧了拧旋钮。"
    assert fg.check(ok_text, audit_fail_count=6)["ok"] is True
    r = fg.check(ok_text, audit_fail_count=18)
    assert not r["ok"] and any("硬伤" in p for p in r["problems"])
    r2 = fg.check(ok_text, audit39={"fail_count": 10})
    assert not r2["ok"]


def test_writer_prompts_have_scene_transition_and_conflict_closure():
    sys_p = writer._scene_sys_prompt("", "", False)
    assert "硬切" not in sys_p
    assert "冲突推进严格按任务单" in sys_p and "换场要有交代" in sys_p
    brief = writer._scene_brief("任务单", {"goal": "修收音机"}, 2, 3, 300, 500, "上一场结尾", "")
    assert "与此同时" in brief and "不要重演" in brief


def test_trim_rejects_overshoot_then_retries():
    base = "李响把收音机摆上木桌，袖口擦了擦灰。院子里铁锹响了一声。"
    src = "\n\n".join([base] * 15)   # 30 句，每句约 14–16 字，共约 420 字
    n_sent = 30
    calls = {"n": 0}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        prompt = messages[1]["content"]
        if calls["n"] == 1:
            # 第1次挑走 22 句（约 300 多字），砍过头，远低于下限
            return "[" + ",".join(str(i) for i in range(1, 23)) + "]"
        assert "第2次提醒" in prompt
        # 第2次删 10 句，落在 [lo,hi]
        return "[" + ",".join(str(i) for i in range(1, 11)) + "]"

    res = lg.fix(src, 240, 300, fake_chat, chapter=1, passes=0, context="test")
    assert calls["n"] >= 2
    assert res["after"] <= 300 and res["after"] >= 240
    assert any(("砍过头" in x or "选句过多" in x or "选句太多" in x) for x in res["rejected"])

