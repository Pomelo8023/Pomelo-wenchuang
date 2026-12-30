# -*- coding: utf-8 -*-
"""单章流水线共享对象/预算/合并修复的回归测试。"""
import json

import pytest

from engine import llm, director, chapter_pipeline as P, rewrite
from engine.plan_store import brief_block as plan_brief_block


def test_budget_blocks_before_network_and_is_not_caught_by_except_exception():
    tr = llm.start_token_tracking(max_calls=2, max_tokens=1000)
    try:
        tr.add(100, 50, 150, role="planner", stage="plan")
        tr.add(100, 50, 150, role="writer", stage="writing")
        assert tr.snapshot()["by_stage"]["plan"]["calls"] == 1
        assert tr.snapshot()["budget"]["exceeded"] is True
        with pytest.raises(llm.BudgetExceeded):
            llm.chat([{"role": "user", "content": "x"}], stage="clerk")
        swallowed = False
        try:
            try:
                raise llm.BudgetExceeded("stop")
            except Exception:
                swallowed = True
        except llm.BudgetExceeded:
            pass
        assert swallowed is False
    finally:
        llm.stop_token_tracking()


def test_token_budget_blocks_by_tokens_too():
    tr = llm.start_token_tracking(max_calls=0, max_tokens=500)
    try:
        tr.add(300, 250, 550, role="writer", stage="writing")
        with pytest.raises(llm.BudgetExceeded):
            llm.chat([{"role": "user", "content": "x"}], stage="postprocess")
    finally:
        llm.stop_token_tracking()


def test_budget_disabled_by_default_keeps_old_behaviour():
    tr = llm.start_token_tracking()
    try:
        for _ in range(50):
            tr.add(10, 5, 15)
        assert tr.snapshot()["budget"]["exceeded"] is False
    finally:
        llm.stop_token_tracking()


def test_contract_brief_block_matches_plan_store_and_is_single_source():
    plan = {
        "chapter": 7,
        "goal": "拿到账本",
        "must_happen": ["先对峙", "再翻盘"],
        "must_not": ["不要死人"],
        "ends_at": "主角拿着账本走出门",
        "characters": ["李响", "赵大柱"],
        "word_target": [1800, 2200],
        "forbidden_zones": ["系统提示音"],
    }
    c = P.ChapterContract.from_plan(plan, canon={"forbidden_words": "激光枪"})
    block = c.brief_block()
    assert block == plan_brief_block(plan)
    assert "拿到账本" in block and "不要死人" in block and "主角拿着账本走出门" in block
    assert "激光枪" in c.forbidden and "系统提示音" in c.forbidden
    assert "目标：拿到账本" in c.compact_block()


def test_review_report_downgrades_llm_state_style_and_continuity_to_warnings():
    """场记/状态账本/风格分都是 LLM 或统计判断：落库只记警告，不再把整本书卡停。"""
    draft = "第一段他拿着钥匙。\n\n第二段钥匙从口袋里掉出来。"
    clerk = {
        "state_problems": ["物件归属矛盾：第2段写「李响」持有「钥匙」，但前文已转到「赵大柱」手里且中间没有转回"],
        "continuity_problems": ["跨章衔接矛盾（第2段）：前文『他拿着钥匙』与本章第2段『钥匙从口袋里掉出来』冲突"],
        "ledger": {}, "new_props": ["粮票"],
    }
    pre = P.build_review(3, {"chapter": 3}, draft, clerk=clerk,
                         style={"score": 45, "fails": [{"label": "比喻密度"}]}, final=False)
    assert pre.ok  # 修复前只记发现
    assert pre.findings["new_props"] == ["粮票"]
    fin = P.build_review(3, {"chapter": 3}, draft, clerk=clerk,
                         style={"score": 25, "fails": [{"label": "比喻密度"}]}, final=True)
    assert fin.ok and not fin.blocking
    assert any("状态账本提示（不拒收）" in w for w in fin.warnings)
    assert any("风格指纹 25 分" in w for w in fin.warnings)
    assert any("连贯性提示（不拒收）" in w for w in fin.warnings)


def test_review_report_blocks_gate_failure_but_not_soft_acceptance_dims():
    acc = {"score": 15, "total": 20, "pass": False,
           "dims": [{"key": "hook", "label": "开场钩子", "ok": False},
                    {"key": "dialogue", "label": "对话占比", "ok": False}],
           "hard_fail": ["ending"]}
    gate = {"ok": False, "problems": ["字数 1500 低于下限 1800"], "warnings": []}
    r = P.build_review(1, None, "正文", gate=gate, acc=acc, final=True)
    msgs = "；".join(r.blocking_messages())
    assert "字数 1500" in msgs
    assert "成品验收未过" not in msgs
    assert any("成品验收未过" in w for w in r.warnings)


def test_review_report_blocks_acceptance_meta_only():
    soft = {"score": 10, "total": 12, "pass": False, "hard_fail": ["ending"],
            "dims": [{"key": "ending", "label": "章末钩子", "ok": False}]}
    r1 = P.build_review(1, None, "正文", acc=soft, final=True)
    assert r1.ok
    meta = {"score": 10, "total": 12, "pass": False, "hard_fail": ["meta"],
            "dims": [{"key": "meta", "label": "无作者腔", "ok": False}]}
    r2 = P.build_review(1, None, "正文", acc=meta, final=True)
    assert r2.ok and not r2.blocking
    assert any("作者腔" in w for w in r2.warnings)


def test_repair_plan_merges_multiple_issues_on_same_paragraph_and_respects_switches():
    draft = "第一段正常。\n\n第二段他掏出粮票，眼神像生锈的机器。\n\n第三段他掏出粮票。"
    report = P.build_review(
        2, {"chapter": 2, "goal": "拿到粮票"}, draft,
        clerk={"state_problems": ["物件转手矛盾：第2段从「李响」转出「粮票」，但前文已转到「赵大柱」手里且中间没有转回"],
               "continuity_problems": [], "ledger": {}, "new_props": ["粮票"]},
        final=False)
    report.findings["banned_hits"] = ["像生锈的机器"]
    report.findings["repeated_phrases"] = ["掏出粮票"]
    plan = P.build_repair_plan(report, draft, P.ChapterContract.from_plan({"chapter": 2}), {})
    hit2 = [x for x in plan["issues"] if x["index"] == 1]
    assert hit2 and {"state", "terms", "repeated"} <= set(hit2[0]["kinds"])
    assert hit2[0]["instruction"].count("；") >= 2
    # 关掉状态修复：不再出现 state 类
    plan2 = P.build_repair_plan(report, draft, None, {"targeted_state_repair": False})
    assert all("state" not in x["kinds"] for x in plan2["issues"])
    assert any(s.get("kind") == "state" for s in plan2["skipped"])


def test_repair_batch_one_call_only_touches_allowed_paragraph_and_rejects_banned(monkeypatch):
    draft = "第一段正常内容。\n\n第二段他掏出粮票，表情很得意。\n\n第三段结束。"
    plan = {"contract": "目标：核对粮票", "global_notes": [],
            "issues": [{"index": 1, "instruction": "把粮票换成饭盒", "kinds": ["state"]}]}
    seen = {}

    def fake_chat(messages, **kw):
        seen["kw"] = kw
        seen["p"] = messages[0]["content"]
        return json.dumps({"paras": [
            {"index": 0, "new": "第一段被擅自改了。"},
            {"index": 1, "new": "第二段他掏出粮票，表情更得意了。"},
            {"index": 1, "new": "第二段他掏出饭盒，表情很得意。"},
            {"index": 2, "new": "第三段。"},
        ]}, ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    r = rewrite.repair_batch("测试", draft, plan, forbid_terms=["粮票"])
    assert seen["kw"]["stage"] == "repair"
    assert "第二段他掏出粮票" in seen["p"]
    assert "第一段正常内容" not in seen["p"]  # 未命中的段不发给模型
    assert r["changed"] == 1 and r["indices"] == [1]
    assert "饭盒" in r["draft"] and "第一段正常内容。" in r["draft"] and "第三段结束。" in r["draft"]


def test_director_inline_scenes_and_self_check_use_one_call(monkeypatch):
    calls = {"n": 0}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        return json.dumps({
            "goal": "拿回收音机", "must_happen": ["赵大柱刁难", "李响修好收音机", "赵大柱认栽"],
            "must_not": ["不要死人"], "ends_at": "李响抱着修好的收音机站在柜台前", "characters": ["李响", "赵大柱"],
            "conflict": "收音机被扣", "scenes": [
                {"scene_no": 1, "goal": "赵大柱刁难", "location": "柜台", "characters": ["李响", "赵大柱"], "conflict": "要扣收音机", "transition": "李响拿出工具", "length": "500"},
                {"scene_no": 2, "goal": "李响修好收音机", "location": "柜台", "characters": ["李响", "赵大柱"], "conflict": "当众修好", "transition": "赵大柱脸色变了", "length": "500"},
                {"scene_no": 3, "goal": "赵大柱认栽", "location": "柜台", "characters": ["李响", "赵大柱"], "conflict": "认账归还", "transition": "收尾", "length": "500"},
            ],
            "self_check": {"ok": True, "issues": []},
        }, ensure_ascii=False)

    monkeypatch.setattr(director, "chat", fake_chat)
    monkeypatch.setattr(director, "generate_scenes", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应再单独调场景拆解")))
    beat = director.generate_chapter_beat(1, 10, {"title": "书", "words_per": 2000}, {}, [], scenes_enabled=True)
    assert calls["n"] == 1
    assert len(beat["scenes"]) == 3 and beat["_self_check"]["ok"] is True
    r = director.plan_self_check(beat)
    assert r == {"ok": True, "issues": []}
    assert calls["n"] == 1  # 自检复用同一次规划结果


def test_director_self_check_reported_issue_is_not_swallowed(monkeypatch):
    monkeypatch.setattr(director, "chat", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应再调模型")))
    beat = {"must_happen": ["李响拿到券"], "characters": ["李响"], "ends_at": "李响拿着券", "must_not": [],
            "_self_check": {"ok": False, "issues": ["必发生与章末落点持有者不一致"]}}
    r = director.plan_self_check(beat)
    assert r["ok"] is False and "持有者不一致" in r["issues"][0]

def test_review_report_softens_missing_node_banned_and_audit_findings():
    gate = {"ok": False, "problems": ["缺少任务单必写节点：有人/人影 在本章没出场"], "warnings": []}
    r = P.build_review(1, None, "正文", gate=gate, banned_hits=["微微"], final=True)
    assert r.ok and not r.blocking
    assert any("缺少任务单必写节点" in w for w in r.warnings)
    assert any("禁写/口癖词提示（不拒收）" in w for w in r.warnings)
    # 真正的结构废稿仍然拦截
    bad = {"ok": False, "problems": ["引号未闭合（“×3 / ”×2），正文疑似被截断"], "warnings": []}
    r2 = P.build_review(1, None, "正文", gate=bad, final=True)
    assert not r2.ok and any("引号未闭合" in m for m in r2.blocking_messages())
