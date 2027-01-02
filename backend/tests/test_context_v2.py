# -*- coding: utf-8 -*-
"""上下文 2.0：中文二元组 FTS、按章时点前情块、已核验事实与历史回扣素材。"""
import json

import config
from database import crud
from engine import context, truth_store as ts


def _new_book(tmp_path, monkeypatch, name):
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj_dir = config.get_project_dir(name)
    db = config.get_project_db(name)
    crud.init_db(db)
    return proj_dir, db, crud.get_conn(db)


def test_chinese_bigram_fts_matches_two_and_three_char_terms(tmp_path, monkeypatch):
    proj_dir, db, conn = _new_book(tmp_path, monkeypatch, "fts-book")
    crud.save_chapter(conn, 1, "第一章", "林婉儿推开门，看见苏牧站在雪地里。")
    crud.save_chapter(conn, 2, "第二章", "玉佩发光，玉佩里的纹路指向码头。玉佩被收进木盒。")
    # 默认 FTS5 对中文整句失效；二元组索引应能命中 2 字/3 字词
    assert context.search_relevant(conn, "苏牧")
    assert context.search_relevant(conn, "林婉儿")
    hits = context.search_relevant(conn, "玉佩")
    assert hits and hits[0]["chapter"] == 2
    # 只允许检索当前章之前，不能把后面章节查出来
    assert all(h["chapter"] < 2 for h in context.search_relevant(conn, "玉佩", before_chapter=2))
    conn.close()


def test_fts_index_backfills_existing_chapters(tmp_path, monkeypatch):
    """旧书升级：init_db 后即使没有重新保存章节，也能从 chapters 回填二元组索引。"""
    import sqlite3
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE chapters (chapter INTEGER PRIMARY KEY, title TEXT, content TEXT, summary TEXT, word_count INTEGER, review_score REAL, commit_json TEXT, audit_json TEXT)")
    conn.execute("INSERT INTO chapters (chapter,title,content,summary,word_count) VALUES (1,'第一章','老书里藏着青铜钥匙。','',10)")
    conn.commit()
    conn.close()
    crud.init_db(db)
    conn = crud.get_conn(db)
    hits = context.search_relevant(conn, "青铜钥匙")
    assert hits and hits[0]["chapter"] == 1
    conn.close()


def test_truth_context_is_as_of_chapter_and_includes_verified_facts(tmp_path):
    proj = tmp_path / "asof-book"
    proj.mkdir()
    txt1 = "林川把上海牌手表锁进抽屉，钥匙压在台灯下面。"
    txt2 = "林川把抽屉钥匙交给了沈月，自己去了码头。"
    ts.stage_chapter(proj, 1, "第一章", txt1, {
        "characters": [{"name": "林川", "state_change": "把表锁进抽屉", "quote": "林川把上海牌手表锁进抽屉"}],
        "events": [], "new_foreshadows": [{"summary": "台灯下的钥匙", "quote": "钥匙压在台灯下面", "strength": "high"}],
        "resolved_foreshadows": [],
    }, summary="林川藏表", story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(proj)
    ts.stage_chapter(proj, 2, "第二章", txt2, {
        "characters": [{"name": "林川", "state_change": "把钥匙交给沈月", "quote": "林川把抽屉钥匙交给了沈月"}],
        "events": [], "new_foreshadows": [{"summary": "码头上的陌生人", "quote": "自己去了码头", "strength": "medium"}],
        "resolved_foreshadows": [],
    }, summary="林川去码头", story_delta={"new_facts": ["林川把钥匙交给沈月"]})
    ts.commit_staged(proj)

    # 生成第 2 章时：只能看到第 1 章状态/伏笔/事实，不能看到第 2 章刚发生的变化
    block2 = ts.context_block(proj, 2, max_chars=620, focus="林川 码头")
    assert "把表锁进抽屉" in block2 and "把钥匙交给沈月" not in block2
    assert "台灯下的钥匙" in block2 and "码头上的陌生人" not in block2
    assert "事实·" in block2 and "上海牌手表被锁进抽屉" in block2
    assert "林川把钥匙交给沈月" not in block2

    # 生成第 3 章时：第 2 章状态/伏笔/事实都生效
    block3 = ts.context_block(proj, 3, max_chars=900, focus="林川 码头 钥匙")
    assert "把钥匙交给沈月" in block3
    assert "码头上的陌生人" in block3
    assert "林川把钥匙交给沈月" in block3
    assert len(block3) <= 900


def test_truth_context_focus_prefers_relevant_character(tmp_path):
    proj = tmp_path / "focus-book"
    proj.mkdir()
    ts.stage_chapter(proj, 1, "第一章", "林川和沈月说话，角落里的周七抬起头。", {
        "characters": [
            {"name": "林川", "state_change": "站在门口", "quote": "林川和沈月说话"},
            {"name": "沈月", "state_change": "坐在柜台后", "quote": "沈月说话"},
            {"name": "周七", "state_change": "在角落修表", "quote": "角落里的周七抬起头"},
        ],
        "events": [], "new_foreshadows": [], "resolved_foreshadows": [],
    }, summary="三人同框")
    ts.commit_staged(proj)
    block = ts.context_block(proj, 2, max_chars=620, focus="周七要交一块怀表")
    assert "周七" in block


def test_brief_with_truth_adds_facts_and_callback_without_future_leak(tmp_path, monkeypatch):
    proj_dir, db, conn = _new_book(tmp_path, monkeypatch, "callback-book")
    crud.save_chapter(conn, 1, "第一章", "林川把上海牌手表锁进抽屉，钥匙压在台灯下面。", summary="林川把表锁进抽屉")
    crud.save_chapter(conn, 2, "第二章", "林川去码头找老周。", summary="林川去码头")
    crud.save_chapter(conn, 3, "第三章", "未来剧透词：林川其实是沈月失散的哥哥。", summary="未来真相")
    ts.stage_chapter(proj_dir, 1, "第一章", "林川把上海牌手表锁进抽屉，钥匙压在台灯下面。", {
        "characters": [{"name": "林川", "state_change": "把表锁进抽屉", "quote": "林川把上海牌手表锁进抽屉"}],
        "events": [], "new_foreshadows": [], "resolved_foreshadows": [],
    }, summary="林川藏表", story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(proj_dir)

    plan = {"goal": "修表找线索", "conflict": "沈月不信", "ends_at": "台灯下的钥匙出现", "characters": ["林川"]}
    brief = context.build_task_brief(conn, 2, 5, beat=plan, proj_dir=proj_dir, plan=plan)
    assert "【已核验前情·单一事实源" in brief
    assert "事实·" in brief and "上海牌手表被锁进抽屉" in brief
    assert "【历史回扣素材（仅用于呼应前文" in brief
    assert "台灯" in brief
    # 旧版无区分的历史片段块不应再出现
    assert "【相关历史片段" not in brief
    # 重写/生成第 2 章时，第 3 章的未来剧透不能被检索进上下文
    assert "未来剧透词" not in brief and "失散的哥哥" not in brief
    conn.close()
