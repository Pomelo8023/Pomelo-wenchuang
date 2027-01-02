# -*- coding: utf-8 -*-
"""生成主链路修复回归：拒收草稿留档、重写强制重规划、旧记忆清理、断点工作稿、大纲容错、并发保护。"""
import json
import threading
from pathlib import Path

from fastapi.testclient import TestClient

import config
from engine import draft_store, plan_store


def _client():
    from main import app
    return TestClient(app)


def _mk_project(name):
    c = _client()
    assert c.post("/api/projects", json={"name": name, "title": name}).status_code in (200, 201)
    cp = Path(config.get_project_dir(name)) / "story" / "state" / "canon.json"
    if cp.exists():
        cp.unlink()
    return c


def _valid_canon(c):
    c.post("/api/projects/gate-race-a/settings", json={
        "title": "并发测试", "protagonist_name": "陈锋", "genre": "现代都市",
        "era": "2024年，现代都市", "era_label": "现代都市",
        "world_setting": "2024年，现代都市，物资紧张。",
        "outline": "卷一：准备物资；卷二：城市突围。",
        "chapter_outline": "第1章：陈锋开始采购物资",
    })


def test_rejected_draft_saved_and_exposed_by_api():
    c = _mk_project("draft-api-book")
    d = Path(config.get_project_dir("draft-api-book"))
    r1 = draft_store.save_rejected(d, 3, "正文草稿内容" * 30, ["引号未闭合", "结尾停在半句"], title="测试章")
    assert r1 and Path(r1["path"]).exists()
    txt = Path(r1["path"]).read_text(encoding="utf-8")
    assert "引号未闭合" in txt and "正文草稿内容" in txt
    r2 = draft_store.save_rejected(d, 4, "第二章草稿" * 30, ["主角未出场"], title="第二章")
    latest = draft_store.latest_rejected(d)
    assert latest and latest["chapter"] == 4 and "第二章草稿" in latest["content"]

    # 接口应能取到最新一份
    resp = c.get("/api/projects/draft-api-book/drafts/rejected/latest")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["chapter"] == 4 and body["reasons"] == ["主角未出场"]
    assert c.get("/api/projects/draft-api-book/drafts/rejected/latest").status_code == 200


def test_rejected_api_404_when_no_draft():
    c = _mk_project("draft-none-book")
    r = c.get("/api/projects/draft-none-book/drafts/rejected/latest")
    assert r.status_code == 404


def test_working_draft_roundtrip_plan_hash_mismatch_and_clear(tmp_path):
    plan_a = {"chapter": 2, "goal": "甲方案"}
    plan_b = {"chapter": 2, "goal": "乙方案"}
    draft = "这是写手完成的工作稿。" * 15
    assert draft_store.save_working(tmp_path, 2, draft, plan_a, source="writer") is True
    assert draft_store.load_working(tmp_path, 2, plan_a) == draft.strip()
    assert draft_store.load_working(tmp_path, 2, plan_b) is None  # 任务单重建后旧稿失效
    draft_store.clear_working(tmp_path, 2)
    assert draft_store.load_working(tmp_path, 2, plan_a) is None


def test_plan_force_rebuild_and_reuse_refreshes_word_target(tmp_path):
    plan1 = {
        "chapter": 1, "goal": "主角发现账本缺页并追查", "must_happen": ["发现缺页", "质问掌柜"],
        "ends_at": "掌柜拿出另一本账", "characters": ["林川", "掌柜"], "word_target": [1800, 2200],
        "status": "planned",
    }
    plan_store.save_plan(tmp_path, 1, plan1)
    # 旧任务单复用：字数目标跟随当前设定刷新
    got = plan_store.ensure_plan(tmp_path, 1, {"goal": "不该被使用"}, 2500, 3000)
    assert got["goal"] == "主角发现账本缺页并追查"
    assert got["word_target"] == [2500, 3000]
    # force=真：不返回旧任务单，写入新任务单
    new_beat = {
        "goal": "主角改从当铺流水查起", "must_happen": ["查当铺流水", "发现掌柜作假"],
        "ends_at": "主角拿到假账副本", "characters": ["林川", "掌柜"], "word_target": [2500, 3000],
    }
    rebuilt = plan_store.ensure_plan(tmp_path, 1, new_beat, 2500, 3000, force=True)
    assert rebuilt["goal"] == "主角改从当铺流水查起"
    assert plan_store.get_plan(tmp_path, 1)["goal"] == "主角改从当铺流水查起"


def test_outline_json_parse_and_auto_repair(monkeypatch):
    from routes import settings_outline
    assert settings_outline._parse_outline_json('```json\n{"title": "雪夜"}\n```') == {"title": "雪夜"}
    assert settings_outline._parse_outline_json('说明文字\n{"title": "雪夜"}\n结束') == {"title": "雪夜"}

    calls = {"n": 0}
    good = json.dumps({
        "title": "雪夜", "protagonist_name": "陆沉", "world_setting": "北境边城，冬季漫长。",
        "outline": "卷一：雪夜醒来；卷二：进城。", "chapter_outline": "第1章：陆沉醒来",
        "era": "古代王朝", "era_label": "古代", "genre": "古代权谋", "forbidden_words": "手机,电脑",
    }, ensure_ascii=False)

    def _fake_chat(messages, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return '{"title": "雪夜", "protagonist_name": "陆沉",'  # 截断的非法 JSON
        return good

    monkeypatch.setattr(settings_outline, "chat", _fake_chat)
    c = _mk_project("outline-repair-book")
    r = c.post("/api/generate/outline", json={
        "topic": "古代边城小人物崛起", "style": "古代权谋", "chapters": 30,
        "project_name": "outline-repair-book",
    })
    assert r.status_code == 200, r.text
    assert r.json()["saved"] is True and calls["n"] == 2


def test_outline_prompt_caps_chapter_list_for_long_books(monkeypatch):
    from routes import settings_outline
    captured = {}

    def _fake_chat(messages, **kw):
        captured["prompt"] = messages[0]["content"]
        return json.dumps({"title": "长书", "protagonist_name": "陆沉", "world_setting": "北境。",
                           "outline": "卷一：起。", "chapter_outline": "第1章：起",
                           "era": "古代王朝", "era_label": "古代", "genre": "古代权谋",
                           "forbidden_words": "手机"}, ensure_ascii=False)

    monkeypatch.setattr(settings_outline, "chat", _fake_chat)
    c = _mk_project("outline-long-book")
    r = c.post("/api/generate/outline", json={
        "topic": "古代边城", "style": "古代权谋", "chapters": 300, "project_name": "outline-long-book",
    })
    assert r.status_code == 200, r.text
    p = captured["prompt"]
    assert "只列前 120 章逐章大纲" in p and "总章节数 300 章" in p


def test_start_refuses_when_other_book_running_without_stopping_it(monkeypatch):
    import main
    c = _mk_project("gate-race-a")
    _valid_canon(c)
    _mk_project("gate-race-b")

    class _Alive:
        def is_alive(self):
            return True

    ev = threading.Event()
    old = dict(main.running_jobs)
    called = {"spawn": 0}
    monkeypatch.setattr(main, "spawn_engine_job", lambda *a, **kw: called.__setitem__("spawn", called["spawn"] + 1))
    main.running_jobs.clear()
    main.running_jobs["gate-race-a"] = {"thread": _Alive(), "stop_event": ev}
    try:
        r = c.post("/api/generate/start", json={
            "project_name": "gate-race-b", "total_chapters": 10, "start_chapter": 1, "words_per": 2000,
        })
        # gate-race-b 没设 canon 会被设定闸门拦；先补 canon 再测并发拦截
        if r.status_code == 409 and "主角名" in r.text:
            c.post("/api/projects/gate-race-b/settings", json={
                "title": "并发测试B", "protagonist_name": "陈锋", "genre": "现代都市",
                "era": "2024年，现代都市", "era_label": "现代都市",
                "world_setting": "2024年，现代都市，物资紧张。",
                "outline": "卷一：准备物资。", "chapter_outline": "第1章：开始采购物资",
            })
            r = c.post("/api/generate/start", json={
                "project_name": "gate-race-b", "total_chapters": 10, "start_chapter": 1, "words_per": 2000,
            })
        assert r.status_code == 409, r.text
        assert "gate-race-a" in r.text
        assert not ev.is_set()  # 不再静默停掉另一本
        assert called["spawn"] == 0
    finally:
        main.running_jobs.clear()
        main.running_jobs.update(old)


def test_engine_and_frontend_wiring_for_fixes():
    root = Path(__file__).resolve().parent.parent
    eng = (root / "engine" / "engine.py").read_text(encoding="utf-8")
    assert "_drafts.save_rejected(" in eng
    assert "_drafts.save_working(" in eng and "_drafts.load_working(" in eng
    assert "force=_force_this_plan" in eng
    assert "_try_fix_duplicates_once(" in eng
    assert "DELETE FROM events WHERE chapter=?" in eng
    assert "_drafts.add_rewrite_mark(" in eng
    appjs = (root / "web" / "app.js").read_text(encoding="utf-8")
    assert "force_replan: true" in appjs and "viewRejectedDraft" in appjs
    idx = (root / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="rewriteNote"' in idx and "viewRejectedDraft()" in idx


def test_duplicate_fix_only_once_per_draft(monkeypatch):
    from engine import engine as eng
    calls = {"n": 0}

    def _fake_fix(project_name, draft, problems, canon, plan, chapter, emit):
        calls["n"] += 1
        return draft, False  # 模拟模型也修不掉

    monkeypatch.setattr(eng, "_try_fix_duplicates", _fake_fix)
    state = {}
    d1 = "同一段重复内容" * 20
    eng._try_fix_duplicates_once(state, "p", d1, ["段落复读"], {}, {}, 1, lambda *a: None)
    eng._try_fix_duplicates_once(state, "p", d1, ["段落复读"], {}, {}, 1, lambda *a: None)
    assert calls["n"] == 1, "同一份草稿不应重复调用模型修复"
    d2 = d1 + "改过"
    eng._try_fix_duplicates_once(state, "p", d2, ["段落复读"], {}, {}, 1, lambda *a: None)
    assert calls["n"] == 2


def test_romance_strength_rolls_back_when_chapter_rewritten(tmp_path):
    from database import crud
    from engine import commit_stage as cs
    db = tmp_path / "romance.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    emit = lambda e: None
    try:
        cs.persist_romance(conn, chapter=1, pp={"romance_changes": [
            {"entity1": "林川", "entity2": "沈月", "strength_delta": 10}]}, emit=emit)
        cs.persist_romance(conn, chapter=2, pp={"romance_changes": [
            {"entity1": "林川", "entity2": "沈月", "strength_delta": 5}]}, emit=emit)
        rel = crud.list_relationships(conn)[0]
        assert rel["strength"] == 15 and rel["last_chapter"] == 2

        # 重写第2章：先回滚旧 +5，再记新 -3 → 10 - 3 = 7，而不是 15 - 3 = 12
        cs.persist_romance(conn, chapter=2, pp={"romance_changes": [
            {"entity1": "林川", "entity2": "沈月", "strength_delta": -3}]}, emit=emit)
        rel = crud.list_relationships(conn)[0]
        assert rel["strength"] == 7
        rows = conn.execute("SELECT chapter, delta FROM relationship_changes WHERE chapter=2").fetchall()
        assert [(r["chapter"], r["delta"]) for r in rows] == [(2, -3)]

        # 再重写第2章且不再有感情变化 → 回到第1章后的 10
        cs.persist_romance(conn, chapter=2, pp={"romance_changes": []}, emit=emit)
        rel = crud.list_relationships(conn)[0]
        assert rel["strength"] == 10 and rel["last_chapter"] == 1
        assert conn.execute("SELECT COUNT(*) FROM relationship_changes WHERE chapter=2").fetchone()[0] == 0
    finally:
        conn.close()


def test_romance_relationship_created_in_rewritten_chapter_is_removed(tmp_path):
    from database import crud
    from engine import commit_stage as cs
    db = tmp_path / "romance2.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    emit = lambda e: None
    try:
        cs.persist_romance(conn, chapter=1, pp={"romance_changes": [
            {"entity1": "林川", "entity2": "沈月", "strength_delta": 5}]}, emit=emit)
        cs.persist_romance(conn, chapter=2, pp={"romance_changes": [
            {"entity1": "赵德发", "entity2": "沈月", "strength_delta": 4}]}, emit=emit)
        assert len(crud.list_relationships(conn)) == 2
        cs.persist_romance(conn, chapter=2, pp={"romance_changes": []}, emit=emit)
        rels = crud.list_relationships(conn)
        assert len(rels) == 1 and rels[0]["strength"] == 5
    finally:
        conn.close()


def test_patrol_range_checks_rewritten_and_downstream_chapters(tmp_path, monkeypatch):
    from database import crud
    from engine import patrol
    db = tmp_path / "patrol.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    try:
        for i in range(1, 14):
            conn.execute(
                "INSERT OR REPLACE INTO chapters (chapter, title, content, word_count, summary) VALUES (?,?,?,?,?)",
                (i, f"第{i}章", f"第{i}章正文内容" * 20, 800, "")
            )
        conn.commit()
        captured = {}

        def _fake_chat(messages, **kw):
            captured["prompt"] = messages[0]["content"]
            return '{"issues": ["第4章人物称呼前后不一致"]}'

        monkeypatch.setattr(patrol, "chat", _fake_chat)
        issues = patrol.patrol_range(conn, 3, 12, max_chapters=10)
        assert issues == ["第4章人物称呼前后不一致"]
        p = captured["prompt"]
        assert "第3章" in p and "第12章" in p
        assert "第2章" not in p and "第13章" not in p
    finally:
        conn.close()


def test_engine_rewrite_consistency_wiring():
    root = Path(__file__).resolve().parent.parent
    eng = (root / "engine" / "engine.py").read_text(encoding="utf-8")
    assert "patrol_range" in eng and "REWRITE_PATROL" in eng
    cs = (root / "engine" / "commit_stage.py").read_text(encoding="utf-8")
    assert "rollback_romance_chapter" in cs and "relationship_changes" in cs
    schema = (root / "database" / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS relationship_changes" in schema
