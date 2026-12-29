# -*- coding: utf-8 -*-
"""章末交接便条：生成 / 存储 hash / 顶置注入 / 跨章只按便条核对"""
import json

from engine import handoff, continuity_guard as cg


def _ledger():
    return {
        "props": ["肉票", "电子管"],
        "prop_events": [
            {"para": 2, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "李响"},
            {"para": 5, "prop": "电子管", "action": "hold", "person": "李响"},
        ],
        "presence_events": [
            {"para": 6, "person": "赵大柱", "action": "exit"},
            {"para": 7, "person": "老周", "action": "enter"},
        ],
    }


def test_build_note_prefers_actual_ending_over_stale_plan():
    plan = {"ends_at": "李响蹲在土屋门口，手里攥着电子管"}
    note = handoff.build_note(
        2, "赵大柱被李响推出土屋，门从里面关上了。\n李响把电子管揣进口袋，转身看向院门。",
        {}, plan, _ledger())
    assert "第2章交接便条" in note
    assert "章末落点" not in note, "正文没有停在任务单落点时，不能把旧落点写进便条"
    assert "肉票→李响" in note and "电子管→李响" in note
    assert "已离场：赵大柱" in note
    assert "最后画面（以正文为准）：" in note and "李响把电子管揣进口袋" in note
    assert len(note) <= 280


def test_build_note_keeps_ends_at_when_text_really_stops_there():
    ends = "李响蹲在土屋门口，手里攥着电子管"
    note = handoff.build_note(2, "前文略。\n" + ends + "。", {}, {"ends_at": ends}, _ledger())
    assert "章末落点：" + ends in note
    assert "最后画面（以正文为准）" in note


def test_handoff_record_hash_rejects_edited_chapter():
    text = "李响把电子管揣进口袋。"
    rec = handoff.make_record(2, text, plan={"ends_at": "李响在土屋门口"})
    raw = json.dumps({"handoff": rec}, ensure_ascii=False)
    assert handoff.note_from_record(raw, text) == rec["note"]
    assert handoff.note_from_record(raw, text + "（人工改写）") == ""
    assert handoff.note_from_record("not-json", text) == ""


def test_cross_chapter_prefers_handoff_note(monkeypatch):
    seen = {}

    def fake(**kw):
        seen["prompt"] = kw["messages"][0]["content"]
        return json.dumps({"problems": []}, ensure_ascii=False)

    monkeypatch.setattr(cg, "chat", fake)
    note = "第2章交接便条：李响手里是电子管，赵大柱已离场。"
    out = cg.check_cross_chapter("清晨，李响攥着工业券。", "OLD_TAIL_SHOULD_NOT_BE_USED",
                                 {"protagonist_name": "李响"}, {}, prev_note=note)
    assert out["ok"] is True
    assert "上一章交接便条" in seen["prompt"] and note[:12] in seen["prompt"]
    assert "OLD_TAIL_SHOULD_NOT_BE_USED" not in seen["prompt"]


def test_planner_and_auditor_also_see_prev_handoff(monkeypatch):
    from engine import director
    seen = []

    def fake(**kw):
        p = kw["messages"][0]["content"]
        seen.append(p)
        if "检查下面这张章节任务单" in p:
            return json.dumps({"ok": True, "issues": []}, ensure_ascii=False)
        if "连续两次没过质检" in p:
            return json.dumps({"goal": "g", "characters": ["李响"], "must_happen": ["a", "b"],
                               "must_not": ["x"], "ends_at": "e"}, ensure_ascii=False)
        return json.dumps({"goal": "g", "characters": ["李响"], "must_happen": ["a", "b"],
                           "must_not": ["x", "y"], "ends_at": "e"}, ensure_ascii=False)

    monkeypatch.setattr(director, "chat", fake)
    note = "第2章交接便条：李响手里是电子管，赵大柱已离场。"
    director.generate_chapter_beat(3, 10, {"genre": "年代文"}, {}, [], scenes_enabled=False,
                                   prev_handoff=note)
    director.audit_beat_consistency({"goal": "g", "characters": ["李响"], "must_happen": ["a"],
                                     "must_not": ["b"], "ends_at": "e"}, prev_handoff=note)
    director.simplify_beat(3, {"goal": "g", "characters": ["李响"], "must_happen": ["a", "b"],
                               "must_not": ["x"], "ends_at": "e"}, {"words_per": 2000}, "rej",
                           prev_handoff=note)
    assert len(seen) == 3
    assert all(note in p for p in seen), "任务单规划、自洽审查、简化都必须看到上一章交接便条"


def test_context_puts_handoff_at_front(tmp_path, monkeypatch):
    import config
    from database import crud
    from engine import context

    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj_dir = config.get_project_dir("handoff-book")
    db = config.get_project_db("handoff-book")
    crud.init_db(db)
    conn = crud.get_conn(db)
    rec = handoff.make_record(
        1, "李响把电子管收好，反手关上了土屋门。",
        plan={"ends_at": "李响在土屋门口收好电子管"},
    )
    crud.save_chapter(conn, 1, "第一章", "李响把电子管收好，反手关上了土屋门。",
                      summary="", commit_json=json.dumps({"handoff": rec}, ensure_ascii=False))
    plan = {"goal": "去供销社修收音机", "ends_at": "李响拿出电子管", "characters": ["李响"]}
    brief = context.build_task_brief(conn, 2, 10, beat=plan, proj_dir=proj_dir, plan=plan)
    assert brief.startswith("【上一章交接便条·硬约束（本章开头先接住）】")
    assert "第1章交接便条" in brief and "电子管" in brief
    assert brief.index("【上一章交接便条") < brief.index("【本章任务单")
    conn.close()