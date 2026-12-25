# -*- coding: utf-8 -*-
"""写作记忆库补全：摘要 / 时间线 / 感情线 / 世界观扩展都进入下一章提示"""
import json

import config
from database import crud
from engine import context, handoff


def test_memory_blocks_reach_next_chapter_brief(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj_dir = config.get_project_dir("memory-book")
    db = config.get_project_db("memory-book")
    crud.init_db(db)
    conn = crud.get_conn(db)

    ch3_text = "苏晴拿出工业券。李响把电子管收好，反手关上了土屋门。"
    rec = handoff.make_record(3, ch3_text, plan={"ends_at": "李响在土屋门口收好电子管"})
    crud.save_chapter(conn, 1, "第一章", "李响把电子管收好，反手关上了土屋门。",
                      summary="李响拿到电子管并修好收音机")
    crud.save_chapter(conn, 2, "第二章", "李响去供销社。", summary="李响在供销社遇见苏晴")
    crud.save_chapter(conn, 3, "第三章", ch3_text, summary="苏晴拿出工业券试探李响",
                      commit_json=json.dumps({"handoff": rec}, ensure_ascii=False))

    crud.upsert_character(conn, {
        "id": "char_李响", "name": "李响", "aliases": "[]", "role_type": "protagonist",
        "realm": "", "personality": "谨慎", "abilities": "[]", "state": "手里有肉票",
        "first_chapter": 1, "last_chapter": 3, "notes": "", "archetype": "protagonist",
    })
    crud.upsert_character(conn, {
        "id": "char_苏晴", "name": "苏晴", "aliases": "[]", "role_type": "main",
        "realm": "", "personality": "精明", "abilities": "[]", "state": "在供销社当售货员",
        "first_chapter": 2, "last_chapter": 3, "notes": "", "archetype": "female",
    })
    crud.add_relationship(conn, "李响", "苏晴", "lover", 30, 2)
    crud.add_event(conn, 2, "dialogue", "李响在供销社用肉票换到工业券", 8)
    crud.add_event(conn, 3, "discovery", "苏晴发现电子管不是普通零件", 7)
    conn.execute("INSERT INTO world_extensions (ext_type, name, first_chapter) VALUES ('locations','供销社',2)")
    conn.execute("INSERT INTO world_extensions (ext_type, name, first_chapter) VALUES ('items','工业券',2)")
    conn.execute("INSERT INTO world_extensions (ext_type, name, first_chapter) VALUES ('factions','县医院',2)")
    conn.execute("INSERT INTO protagonist_views (chapter, saw, heard, thoughts, feelings) VALUES (?,?,?,?,?)",
                 (3, "苏晴手里的工业券", "收音机里传出杂音", "她在试探我", "警觉"))
    conn.commit()

    plan = {"goal": "去供销社修收音机", "conflict": "苏晴不肯交工业券",
            "ends_at": "李响在供销社门口拿出电子管", "characters": ["李响", "苏晴"]}
    brief = context.build_task_brief(conn, 4, 10, beat=plan, proj_dir=proj_dir, plan=plan)

    assert "【上一章交接便条·硬约束" in brief
    assert "【近5章回顾" in brief and "苏晴拿出工业券试探李响" in brief
    assert "【近期时间线" in brief and "李响在供销社用肉票换到工业券" in brief
    assert "【感情线" in brief and "李响↔苏晴" in brief and "+30" in brief
    assert "【世界观·已出现元素" in brief and "供销社" in brief and "工业券" in brief
    assert brief.index("【世界观·已出现元素") < brief.index("【感情线")
    assert brief.index("【感情线") < brief.index("【近5章回顾")
    assert brief.index("【近5章回顾") < brief.index("【近期时间线")
    assert len(brief) <= context.BRIEF_BUDGET
    conn.close()


def test_task_brief_prefers_single_truth_block_over_legacy_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj_dir = config.get_project_dir("truth-book")
    db = config.get_project_db("truth-book")
    crud.init_db(db)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章", "林川把上海牌手表锁进抽屉。", summary="林川拆表后把表锁进抽屉")
    crud.upsert_character(conn, {
        "id": "char_林川", "name": "林川", "aliases": "[]", "role_type": "protagonist",
        "realm": "", "personality": "沉静", "abilities": "[]", "state": "旧库里的状态",
        "first_chapter": 1, "last_chapter": 1, "notes": "", "archetype": "sage",
    })
    crud.add_event(conn, 1, "discovery", "旧库事件：林川拆表", 8)
    conn.execute("INSERT INTO protagonist_views (chapter, saw, heard, thoughts, feelings) VALUES (?,?,?,?,?)",
                 (1, "旧视角", "", "", ""))
    conn.commit()
    from engine import truth_store as ts
    pp = {"characters": [{"name": "林川", "state_change": "把表锁进抽屉",
                          "quote": "林川把上海牌手表锁进抽屉。"}],
          "events": [{"type": "discovery", "summary": "林川拆表后把表锁进抽屉",
                      "quote": "林川把上海牌手表锁进抽屉。"}],
          "new_foreshadows": [], "resolved_foreshadows": []}
    ts.stage_chapter(proj_dir, 1, "第一章", "林川把上海牌手表锁进抽屉。", pp,
                     summary="林川拆表后把表锁进抽屉")
    ts.commit_staged(proj_dir)
    plan = {"goal": "修表", "conflict": "沈月不信", "ends_at": "表针重新走动", "characters": ["林川"]}
    brief = context.build_task_brief(conn, 2, 5, beat=plan, proj_dir=proj_dir, plan=plan)
    assert "【已核验前情·单一事实源" in brief
    assert "人物·林川" in brief and "原文：" in brief
    assert "【近5章回顾" not in brief
    assert "【人物当前状态】" not in brief
    assert "【未回收伏笔" not in brief and "【近期时间线" not in brief
    assert "【相关历史片段" not in brief
    assert "旧库事件" not in brief and "旧库里的状态" not in brief
    conn.close()


def test_task_brief_does_not_spoil_future_plot_from_intro_or_full_outline(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj_dir = config.get_project_dir("nospoil-book")
    db = config.get_project_db("nospoil-book")
    crud.init_db(db)
    conn = crud.get_conn(db)
    state_dir = proj_dir / "story" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "canon.json").write_text(json.dumps({
        "title": "秋光钟表铺", "genre": "年代文", "protagonist_name": "林川",
        "intro": "全书剧透：林川最后拆开表壳，用内圈刻字证明手表是沈月父亲的遗物。",
        "outline": "第一卷：误会；第二卷：林川拆表发现刻字真相；第三卷：修好表。",
        "phases": [{"chapters": "1-1", "summary": "第一幕：沈月质问林川，林川沉默指向挂钟"}],
        "world_setting": "1982年县城钟表铺", "words_min": "1500", "words_max": "1900",
    }, ensure_ascii=False), encoding="utf-8")
    plan = {"goal": "沈月质问", "characters": ["林川", "沈月"],
            "must_happen": ["沈月拍表质问", "林川指向挂钟"], "ends_at": "林川的手指停在挂钟下方"}
    brief = context.build_task_brief(conn, 1, 3, beat=plan, proj_dir=proj_dir, plan=plan)
    assert "拆开表壳" not in brief and "内圈刻字" not in brief
    assert "第二卷" not in brief
    assert "第一幕：沈月质问林川" in brief
    assert "章末停在哪：林川的手指停在挂钟下方" in brief
    conn.close()