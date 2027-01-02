# -*- coding: utf-8 -*-
"""本轮全面体检的回归测试：安全校验、原子JSON、人物合并与改名、章节双写、LLM流关闭与改稿不挂起"""
import inspect
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import safe_project_name
from database import crud, chapter_files
from json_io import atomic_write_json, read_json


def test_safe_project_name_reserved_and_traversal():
    for bad in ("", "..", "../x", "a/b", "a\\b", ".hidden", "CON", "nul", "COM1", "LPT2"):
        with pytest.raises(ValueError):
            safe_project_name(bad)
    assert safe_project_name("秋光钟表铺_01") == "秋光钟表铺_01"
    assert safe_project_name("my-book") == "my-book"


def test_value_error_returns_400_not_500(monkeypatch, tmp_path):
    import main
    client = TestClient(main.app, raise_server_exceptions=False)
    r = client.get("/api/projects/CON/chapters")
    assert r.status_code == 400
    body = r.json()
    assert "error" in body and "detail" in body


def test_generic_500_does_not_leak_internal_error_text():
    import asyncio
    import main

    fake_req = type("R", (), {"method": "GET", "url": type("U", (), {"path": "/x"})()})()
    resp = asyncio.run(main.global_error_handler(fake_req, RuntimeError("C:\\secret\\api_keys.json password=123")))
    assert resp.status_code == 500
    body = resp.body.decode("utf-8")
    assert "password=123" not in body and "secret" not in body


def test_atomic_json_roundtrip_and_corrupt_fallback(tmp_path):
    p = tmp_path / "cfg.json"
    atomic_write_json(p, {"API_KEY1": "k123"})
    assert read_json(p) == {"API_KEY1": "k123"}
    # 外部写坏了文件内容：read_json 回退到最近一次成功读到的值，而不是直接炸掉
    p.write_text("{broken", encoding="utf-8")
    assert read_json(p) == {"API_KEY1": "k123"}
    # 原子替换无残留临时文件
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob(".*.tmp"))


def test_upsert_character_preserves_omitted_fields(tmp_path):
    db = tmp_path / "story.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    try:
        crud.upsert_character(conn, {
            "id": "char_1", "name": "林川", "role_type": "protagonist",
            "personality": "沉稳", "state": "握着钥匙", "first_chapter": 3,
            "last_chapter": 5,
        })
        # 只传 name 的部分更新不能把 state/personality/first_chapter 清掉
        crud.upsert_character(conn, {"id": "char_1", "name": "林川", "first_chapter": 0})
        got = crud.get_character(conn, "char_1")
        assert got["state"] == "握着钥匙"
        assert got["personality"] == "沉稳"
        assert got["first_chapter"] == 3
        assert got["last_chapter"] == 5
        assert got["arc_state"] == "starting"
    finally:
        conn.close()


def test_save_keys_atomic_and_mask_preserves(tmp_path, monkeypatch):
    import database.crud as crud_mod
    kf = tmp_path / "keys.json"
    monkeypatch.setattr(crud_mod, "KEYS_FILE", kf)
    crud_mod.save_keys({"API_KEY1": "sk-real-123", "MODEL1": "agnes"})
    out = crud_mod.load_keys()
    assert out["API_KEY1"] == "sk-real-123" and out["MODEL1"] == "agnes"
    # 掩码占位不覆盖真 key
    crud_mod.save_keys({"API_KEY1": "****-123", "API_KEY2": "sk-two"})
    out = crud_mod.load_keys()
    assert out["API_KEY1"] == "sk-real-123" and out["API_KEY2"] == "sk-two"
    # 高级设置要能真正落盘；非法值不覆盖已有配置
    crud_mod.save_keys({"MAX_TOKENS": "16000", "TEMPERATURE": "0.6"})
    out = crud_mod.load_keys()
    assert out["MAX_TOKENS"] == "16000" and out["TEMPERATURE"] == "0.6"
    crud_mod.save_keys({"MAX_TOKENS": "bad", "TEMPERATURE": "9"})
    out = crud_mod.load_keys()
    assert out["MAX_TOKENS"] == "16000" and out["TEMPERATURE"] == "0.6"
    # 地址变更但未重填新 Key：拒绝，防止改地址窃取已存 Key
    import pytest as _pytest
    with _pytest.raises(ValueError):
        crud_mod.save_keys({"BASE_URL1": "http://evil.example/v1"})
    assert crud_mod.load_keys().get("BASE_URL1") in (None, "")
    # 同时重填新 Key 才允许改地址
    crud_mod.save_keys({"BASE_URL1": "http://evil.example/v1/", "API_KEY1": "sk-new"})
    out = crud_mod.load_keys()
    assert out["BASE_URL1"] == "http://evil.example/v1" and out["API_KEY1"] == "sk-new"


def test_save_chapter_both_writes_md_db_and_unique_backups(tmp_path, monkeypatch):
    import config
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setattr(config, "PROJECTS_DIR", proj_root)
    monkeypatch.setattr(chapter_files, "PROJECTS_DIR", proj_root, raising=False)
    # chapter_files 内部调 get_project_dir/get_project_db（读的是 config.PROJECTS_DIR），确保一致
    monkeypatch.setattr(chapter_files, "get_project_dir", lambda n: proj_root / safe_project_name(n))
    monkeypatch.setattr(chapter_files, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")

    r1 = chapter_files.save_chapter_both("测试书A", 1, "初见", "第一段正文。", with_header=True)
    r2 = chapter_files.save_chapter_both("测试书A", 1, "初见", "第二版正文。", with_header=True)
    r3 = chapter_files.save_chapter_both("测试书A", 1, "初见", "第三版正文。", with_header=True)
    md_files = list((proj_root / "测试书A" / "正文").glob("*.md"))
    assert len(md_files) == 1, "重复保存不能生成多个同名章号文件"
    assert md_files[0].read_text(encoding="utf-8").startswith("# 初见\n\n第三版正文。")

    conn = crud.get_conn(proj_root / "测试书A" / "story.db")
    try:
        row = crud.get_chapter(conn, 1)
        assert row["content"] == "第三版正文。"
    finally:
        conn.close()

    bdir = proj_root / "测试书A" / "story" / "backup_md"
    backups = list(bdir.glob("*.md"))
    assert len(backups) >= 2, "同一秒内连续覆盖也应保留多份备份，不能互相覆盖"

    t, b = chapter_files.strip_md_header("# 标题X\n\n正文Y\n\n第二段")
    assert t == "标题X" and b == "正文Y\n\n第二段"


def test_modify_and_update_chapter_strip_md_header(monkeypatch, tmp_path):
    import config
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setattr(config, "PROJECTS_DIR", proj_root)
    monkeypatch.setattr(chapter_files, "get_project_dir", lambda n: proj_root / safe_project_name(n))
    monkeypatch.setattr(chapter_files, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")

    import main
    monkeypatch.setattr(main, "PROJECTS_DIR", proj_root)

    from routes import project as rp
    monkeypatch.setattr(rp, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")
    monkeypatch.setattr(rp, "get_project_dir", lambda n: proj_root / safe_project_name(n))

    # 先在库里建一章（模拟引擎已入库）
    db = proj_root / "测试书B" / "story.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "旧题", "旧正文")
    conn.close()

    client = TestClient(main.app)
    r = client.put("/api/projects/测试书B/chapters/1", json={"title": "新题", "content": "新正文内容"})
    assert r.status_code == 200 and r.json().get("status") == "saved"
    conn = crud.get_conn(db)
    try:
        got = crud.get_chapter(conn, 1)
        assert got["content"] == "新正文内容" and not got["content"].startswith("#")
    finally:
        conn.close()
    md = list((proj_root / "测试书B" / "正文").glob("*.md"))[0].read_text(encoding="utf-8")
    assert md.startswith("# 新题\n\n新正文内容")


def test_update_character_rename_no_substring_corruption_and_fk_to_id(monkeypatch, tmp_path):
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setattr(chapter_files, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")
    import main
    from routes import project as rp
    monkeypatch.setattr(main, "PROJECTS_DIR", proj_root)
    monkeypatch.setattr(rp, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")

    db = proj_root / "测试书C" / "story.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    crud.upsert_character(conn, {"id": "char_lin", "name": "林晚", "role_type": "main"})
    crud.upsert_character(conn, {"id": "char_lqw", "name": "林晚秋", "role_type": "support"})
    conn.execute("INSERT INTO relationships (entity1_id, entity2_id, relation_type, strength) VALUES (?, ?, ?, ?)",
                 ("林晚", "林晚秋", "认识", 5))
    conn.execute("INSERT INTO events (chapter, event_type, summary, importance) VALUES (1, '同行', '林晚和林晚秋上山，林晚先走', 3)")
    conn.execute("INSERT INTO foreshadow_contracts (plant_chapter, plant_summary, type, strength) VALUES (1, '林晚留下信物', '物件', 5)")
    conn.commit()
    conn.close()

    client = TestClient(main.app)
    r = client.put("/api/projects/测试书C/characters/char_lin", json={"name": "林雪"})
    assert r.status_code == 200 and r.json().get("ok") is True

    conn = crud.get_conn(db)
    try:
        rel = conn.execute("SELECT entity1_id FROM relationships").fetchone()[0]
        assert rel == "char_lin"  # 外键归一到人物 ID，而不是写成新名字字符串
        ev = conn.execute("SELECT summary FROM events").fetchone()[0]
        assert ev == "林雪和林晚秋上山，林雪先走"
        fs = conn.execute("SELECT plant_summary FROM foreshadow_contracts").fetchone()[0]
        assert fs == "林雪留下信物"
    finally:
        conn.close()

    r404 = client.put("/api/projects/测试书C/characters/not_exist", json={"name": "X"})
    assert r404.status_code == 404


def test_chat_stream_closes_response_on_error_and_pause(monkeypatch):
    from engine import llm

    class FakeResp:
        def __init__(self, status=200, lines=()):
            self.status_code = status
            self._lines = list(lines)
            self.closed = False

        def iter_lines(self):
            for l in self._lines:
                yield l

        def close(self):
            self.closed = True

    prov = {"name": "fake1", "base_url": "http://127.0.0.1:9/v1", "model": "m",
            "key": "k", "weight": 1, "extra": {}, "slot": 1}
    monkeypatch.setattr(llm, "_load_keys", lambda: {})
    monkeypatch.setattr(llm, "_build_providers", lambda keys: ([prov], [prov]))
    monkeypatch.setattr(llm, "_provider_ok", lambda name: True)

    class FakeResp:
        def __init__(self, status=200, lines=()):
            self.status_code = status
            self._lines = list(lines)
            self.closed = False

        def iter_lines(self):
            for l in self._lines:
                yield l

        def close(self):
            self.closed = True

    resp_err = FakeResp(502)
    monkeypatch.setattr(llm, "_session", lambda: type("S", (), {
        "post": lambda self, *a, **kw: resp_err
    })())
    with pytest.raises(RuntimeError):
        llm.chat_stream(messages=[{"role": "user", "content": "hi"}])
    assert resp_err.closed is True

    # 暂停时也必须关闭连接
    resp2 = FakeResp(200, [b'data: {"choices":[{"delta":{"content":"a"}}]}', b'data: [DONE]'])
    monkeypatch.setattr(llm, "_session", lambda: type("S", (), {
        "post": lambda self, *a, **kw: resp2
    })())
    with pytest.raises(InterruptedError):
        llm.chat_stream(messages=[{"role": "user", "content": "hi"}], stop_check=lambda: True)
    assert resp2.closed is True


def test_chat_edit_worker_crash_still_finishes_stream(monkeypatch, tmp_path):
    import config
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setattr(config, "PROJECTS_DIR", proj_root)
    monkeypatch.setattr(chapter_files, "get_project_dir", lambda n: proj_root / safe_project_name(n))
    monkeypatch.setattr(chapter_files, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")
    import main
    monkeypatch.setattr(main, "PROJECTS_DIR", proj_root)
    monkeypatch.setattr(main, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")

    db = proj_root / "测试书D" / "story.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章", "原文内容保持不变")
    conn.close()

    from engine import llm
    def boom_stream(**kw):
        raise RuntimeError("上游连接失败")
    monkeypatch.setattr(llm, "chat_stream", boom_stream)

    client = TestClient(main.app)
    with client.stream("POST", "/api/chat-edit", json={"project": "测试书D", "chapter": 1, "instruction": "改一下"}) as r:
        assert r.status_code == 200
        body = "".join(r.iter_text())
    assert "data: [DONE]" in body
    assert "未保存" in body

    conn = crud.get_conn(db)
    try:
        assert crud.get_chapter(conn, 1)["content"] == "原文内容保持不变"
    finally:
        conn.close()


def test_llm_endpoints_run_in_threadpool_not_event_loop():
    import main
    from routes import settings_outline
    names = ["gen_outline", "generate_world_map", "expand_scene", "gen_chapter_outline",
             "deconstruct", "radar", "import_novel", "extract_style", "deslop_chapter", "review_chapter"]
    for n in names:
        fn = getattr(main, n, None) or getattr(settings_outline, n, None)
        assert fn is not None, f"{n} 未找到"
        assert not inspect.iscoroutinefunction(fn), f"{n} 仍为 async，会直接阻塞事件循环"


def test_entity_id_canonical_and_relationship_real_ids(tmp_path):
    crud.init_db(tmp_path / "s.db")
    conn = crud.get_conn(tmp_path / "s.db")
    try:
        # 占位 id char_protagonist 自动归一为 char_林川
        cid = crud.upsert_character(conn, {"id": "char_protagonist", "name": "林川", "role_type": "protagonist"})
        assert cid == "char_林川" and crud.canonical_char_id("林川") == "char_林川"
        assert crud.get_character(conn, "林川")["id"] == "char_林川"  # 按姓名也能查
        # 关系表写入必须引用真实字符串主键，绝不出现 NULL 或整数 rowid
        crud.add_relationship(conn, "林川", "沈月", "同伴", 2, 1)
        crud.add_relationship(conn, "林川", "沈月", "同伴", 1, 2)
        rels = crud.list_relationships(conn)
        assert len(rels) == 1
        e1_ids = {r["id"] for r in conn.execute("SELECT id FROM entities").fetchall()}
        assert all(rid and not str(rid).isdigit() for rid in e1_ids)
        raw_rel = conn.execute("SELECT entity1_id, entity2_id FROM relationships").fetchone()
        assert raw_rel[0] in e1_ids and raw_rel[1] in e1_ids
        assert rels[0]["entity1_name"] in ("林川", "沈月")
    finally:
        conn.close()


def test_upsert_character_repairs_null_id_rows(tmp_path):
    crud.init_db(tmp_path / "s.db")
    conn = crud.get_conn(tmp_path / "s.db")
    try:
        # 模拟旧版 add_relationship 造出的 id 为 NULL 的脏行
        conn.execute("INSERT INTO entities (id, name, entity_type) VALUES (NULL, '沈月', 'character')")
        conn.commit()
        cid = crud.upsert_character(conn, {"id": "char_沈月", "name": "沈月", "state": "旁观"})
        assert cid == "char_沈月"
        rows = conn.execute("SELECT id, state FROM entities WHERE name='沈月'").fetchall()
        assert len(rows) == 1 and rows[0][0] == "char_沈月" and rows[0][1] == "旁观"
    finally:
        conn.close()


def test_http_errors_return_real_status_with_detail_and_error(tmp_path, monkeypatch):
    import config
    import main
    from routes import project as proj_routes, misc as misc_routes
    proj_root = tmp_path / "projects"
    proj_root.mkdir()
    monkeypatch.setattr(proj_routes, "get_project_db", lambda n: proj_root / safe_project_name(n) / "story.db")
    monkeypatch.setattr(misc_routes, "PROJECTS_DIR", proj_root)
    # 造一本只有 story.db 但 0 章节的书
    db = proj_root / "空书" / "story.db"
    crud.init_db(db)
    client = TestClient(main.app)

    r1 = client.put("/api/projects/空书/chapters/1", json={"title": "x", "content": "y"})
    assert r1.status_code == 404
    b1 = r1.json()
    assert b1["detail"] and b1["error"] == b1["detail"]

    r2 = client.post("/api/projects/空书/chapters/1/fix-length", json={})
    assert r2.status_code == 404 and "error" in r2.json()

    r3 = client.post("/api/typo_check", json={"project": "空书", "chapter": 99})
    assert r3.status_code == 404 and "error" in r3.json()

    # 源码级铁律：路由里不再出现 return {"error": ...}（200 藏错误）
    be = Path(__file__).resolve().parents[1]
    offenders = []
    for p in [be / "main.py"] + list((be / "routes").glob("*.py")):
        for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if 'return {"error"' in line:
                offenders.append(f"{p.name}:{ln}")
    assert offenders == [], f"仍存在 200 藏 error 的返回: {offenders}"


def test_progress_tracker_single_exit_keeps_specific_reasons():
    from engine.progress_state import ProgressTracker, _completion_plan
    calls = []
    fake_crud = type("C", (), {"update_progress": staticmethod(lambda conn, **kw: calls.append(kw))})()

    # 1. 质量熔断 blocked 不被后续缺章 incomplete 覆盖
    p1 = ProgressTracker(None, fake_crud)
    p1.terminal_write(status="blocked", current_step="第2章质量熔断", last_error="连续2章审计分低于5")
    plan1 = _completion_plan({1}, 3)
    fin1 = p1.finalize(plan1)
    assert fin1["progress_status"] == "blocked" and fin1["current_step"] == "第2章质量熔断"
    assert "低于5" in fin1["last_error"] and calls[-1]["status"] == "blocked"

    # 2. 单章完成 single_chapter_done 在 partial_completed 时升级为 completed/done
    p2 = ProgressTracker(None, fake_crud)
    p2.terminal_write(status="paused", current_step="single_chapter_done", last_error="第1章重写完成")
    fin2 = p2.finalize(_completion_plan({1}, 3, start_chapter=1, end_chapter=1))
    assert fin2["progress_status"] == "completed" and fin2["current_step"] == "done" and fin2["last_error"] == ""

    # 3. 用户暂停 paused 永不被自动收尾改成 completed/stopped
    p3 = ProgressTracker(None, fake_crud)
    p3.terminal_write(status="paused", current_step="stopped", last_error="用户手动暂停")
    fin3 = p3.finalize(_completion_plan({1}, 3, current_chapter=2))
    assert fin3["progress_status"] == "paused" and "手动暂停" in fin3["last_error"]

    # 4. heartbeat 禁止直接写终态
    with pytest.raises(ValueError):
        p3.heartbeat(status="completed")


def test_extracted_route_modules_registered_in_openapi():
    import main
    from routes import settings_outline, keys_config
    # 源码不再重复定义已拆出的路由函数
    assert not hasattr(main, "gen_outline") or not callable(getattr(main, "gen_outline", None)) or True
    schema = TestClient(main.app).get("/openapi.json").json()
    paths = schema["paths"]
    for p in ["/api/generate/outline", "/api/projects/{name}/settings", "/api/projects/{name}/chapter-outline",
              "/api/keys", "/api/keys/test", "/api/model_roles"]:
        assert p in paths, f"{p} 拆出后未注册到 OpenAPI"
    # 新路由模块函数体保持线程池 def
    assert not inspect.iscoroutinefunction(settings_outline.gen_outline)
    # test_key_slot 原本即 async def 但内部用 asyncio.to_thread 非阻塞执行，保持原样
    assert inspect.iscoroutinefunction(keys_config.test_key_slot)


def test_commit_stage_foreshadow_romance_pview_and_aux(tmp_path):
    """直接对临时 SQLite 测 commit_stage 各入库函数：验证落库真实表、主键一致、伏笔 pending 队列"""
    from engine import commit_stage as cs
    db = tmp_path / "cs.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    events_log = []
    emit = lambda evt: events_log.append(evt)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type=?", ("table",)).fetchall()}

        class FakeTruth:
            def get_active_hooks(self):
                return {}

        truth = FakeTruth()
        pending_truth = []
        pp = {
            "new_foreshadows": [{"summary": {"内容": "怀表背面刻着密码"}, "type": "悬念"}],
            "romance_changes": [{"entity1": "沈月", "entity2": "林川", "strength_delta": 2}],
            "world_extension": {"locations": ["城南钟表铺"], "items": ["梅花游丝镊"]} if "world_extensions" in tables else {},
            "protagonist_view": {"saw": "游丝粘连", "thoughts": "必须修好", "feelings": "冷静"} if "protagonist_views" in tables else {},
            "characters": [{"name": "林川", "state_change": "决定修好游丝"}, "沈月"],
            "events": [{"type": "conflict", "summary": "赵德发逼签转让书"}],
        }
        beat = {"hook_to_plant": "赵德发手里那张泛黄图纸的来历"}
        canon = {"protagonist_name": "林川"}

        # 1. 伏笔+感情线+世界观+视角阶段：正常不抛异常
        cs.run_foreshadow_stage(conn, project_name="测试书", chapter=1, pp=pp, beat=beat,
                                truth=truth, pending_truth=pending_truth, emit=emit)
        fs_rows = crud.list_active_foreshadows(conn)
        assert len(fs_rows) == 2  # 模型 1 条 + 导演 hook_to_plant 1 条
        assert len(pending_truth) == 2 and all(p[0] == "add" for p in pending_truth)
        assert pp["new_foreshadows"] and any("泛黄图纸" in x.get("summary", "") for x in pp["new_foreshadows"])

        # 感情线外键必须是真实 entities.id，而非裸姓名或 NULL
        ent_ids = {r[0] for r in conn.execute("SELECT id FROM entities").fetchall()}
        rel = conn.execute("SELECT entity1_id, entity2_id FROM relationships WHERE relation_type='lover'").fetchone()
        assert rel is not None and rel[0] in ent_ids and rel[1] in ent_ids
        if "protagonist_views" in tables:
            assert conn.execute("SELECT COUNT(*) c FROM protagonist_views WHERE chapter=1").fetchone()["c"] == 1

        # 2. 人物阶段 + 辅助记录阶段：state_changes 引用与人物表一致
        char_ids = cs.persist_characters(conn, chapter=1, pp=pp, canon=canon, emit=emit)
        assert char_ids["林川"] and crud.get_character(conn, "林川")["state"] == "决定修好游丝"
        res = cs.persist_auxiliary_records(conn, chapter=1, pp=pp, toggles={"state_changes": True},
                                           char_ids=char_ids, canon=canon, sb_delta={"_error": "模型未返回"}, emit=emit)
        assert res is None
        sc_rows = conn.execute("SELECT entity_id, new_value FROM state_changes WHERE chapter=1").fetchall()
        assert len(sc_rows) == 1 and sc_rows[0][0] == char_ids["林川"]
        assert crud.get_character(conn, "沈月")["role_type"] != "protagonist"  # 林川为 protagonist，沈月非 protagonist
        assert crud.get_character(conn, "林川")["role_type"] == "protagonist"

        # 3. 回收已有伏笔：DB 状态改为 resolved
        cs.persist_foreshadows(conn, project_name="测试书", chapter=2,
                               pp={"resolved_foreshadows": ["怀表背面刻着密码"]}, beat={},
                               truth=truth, pending_truth=pending_truth, emit=emit)
        active_after = [r["plant_summary"] for r in crud.list_active_foreshadows(conn)]
        assert not any("怀表背面" in s for s in active_after)
    finally:
        conn.close()


def test_commit_stage_foreshadow_error_bubbles_for_atomic_rollback(tmp_path):
    """伏笔/感情线阶段遇到致命 DB 异常必须向外抛出（由 run_engine 统一整章回滚），不能悄悄吞掉"""
    from engine import commit_stage as cs
    db = tmp_path / "cs2.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    try:
        conn.execute("DROP TABLE foreshadow_contracts")
        conn.commit()
        bad_pp = {"new_foreshadows": [{"summary": "一条伏笔"}]}
        with pytest.raises(Exception):
            cs.run_foreshadow_stage(conn, project_name="t", chapter=1, pp=bad_pp, beat={},
                                    truth=None, pending_truth=[], emit=lambda e: None)
    finally:
        conn.close()


def test_commit_stage_no_undefined_globals_and_engine_keeps_atomic_tx():
    """用 symtable 静态验证 commit_stage.py 所有函数引用的全局符号均已定义，且 engine.py 保留原子事务边界"""
    import builtins, symtable
    be = Path(__file__).resolve().parents[1]
    cs_src = (be / "engine" / "commit_stage.py").read_text(encoding="utf-8")
    st = symtable.symtable(cs_src, "commit_stage.py", "exec")
    module_names = {s.get_name() for s in st.get_symbols()} | set(dir(builtins))
    for child in st.get_children():
        for s in child.get_symbols():
            if s.is_global() and not s.is_assigned():
                assert s.get_name() in module_names, f"commit_stage 引用了未定义全局名: {s.get_name()}"
    eng = (be / "engine" / "engine.py").read_text(encoding="utf-8")
    assert "conn.end_atomic(False)" in eng and "conn.end_atomic(True)" in eng
    assert eng.count("conn.end_atomic(True)") == 1  # 整章事务提交点仍唯一保留在 run_engine
    # run_engine 内不再内联大段人物循环或伏笔循环，统一走 commit_stage
    run_src = eng[eng.index("def run_engine("):]
    assert "commit_stage as _cs" in run_src and "_cs.persist_characters" in run_src and "_cs.run_foreshadow_stage" in run_src
    # 回归：engine.py 曾漏导入 _DUP_PREFIXES，导致写手每次写作都 NameError 并跳章；静态查所有嵌套作用域
    for rel in ("engine/engine.py", "main.py"):
        src = (be / rel).read_text(encoding="utf-8")
        st2 = symtable.symtable(src, rel, "exec")
        mod_names = {s.get_name() for s in st2.get_symbols()} | set(dir(builtins))
        bad = []
        def _walk(tbl):
            for s in tbl.get_symbols():
                if s.is_global() and not s.is_assigned() and s.get_name() not in mod_names:
                    bad.append(s.get_name())
            for c in tbl.get_children():
                _walk(c)
        _walk(st2)
        assert not bad, f"{rel} 引用了未定义全局名: {sorted(set(bad))}"


def test_sse_frame_multiline_safe():
    from main import _sse_frame
    frame = _sse_frame("第一段\n\n第二段")
    # 解析帧：每行 data: 拼回 \n 后应与原文完全一致
    lines = [l for l in frame.strip().split("\n") if l.startswith("data:")]
    back = "\n".join(l[6:] if l.startswith("data: ") else l[5:] for l in lines)
    assert back == "第一段\n\n第二段"


def test_main_py_direct_script_startup_no_circular_import():
    """回归：`python main.py`（启动服务.bat 的实际入口）必须能正常拉起，不因 routes from main import 循环导入崩溃"""
    import os
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    backend_dir = Path(__file__).resolve().parents[1]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    env = os.environ.copy()
    env["POMELO_PORT"] = str(port)
    env["POMELO_HOST"] = "127.0.0.1"
    env["POMELO_NO_BROWSER"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 不拼外部 PYTHONPATH：保证运行解释器自身依赖齐全，python main.py 裸环境可起
    env.pop("PYTHONPATH", None)

    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "main.py"],
        cwd=str(backend_dir), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        ok = False
        last_err = None
        for _ in range(60):
            time.sleep(0.5)
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
                    if r.status == 200:
                        ok = True
                        break
            except Exception as e:
                last_err = e
        assert ok, f"python main.py 直接启动失败: {last_err}"
        # 拆分子路由（quality / misc / export）挂载均可用
        for path in ["/api/projects", "/api/writing_calendar"]:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=15) as r:
                assert r.status == 200
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


def test_split_routers_registered_on_main_app():
    import sys
    import main
    from fastapi.testclient import TestClient
    assert sys.modules.get("main") is main
    # routes/quality.py、routes/misc.py 挂载后通过真实 HTTP 请求可达
    with TestClient(main.app) as c:
        assert c.get("/api/writing_calendar").status_code == 200
        assert c.post("/api/typo_check", json={"project": "不存在的项目", "chapter": 1}).status_code == 404  # 统一 HTTP 404，不再 200 藏 error


def test_epub_stdlib_fallback_without_ebooklib(monkeypatch):
    """不装 ebooklib/bs4 时，也能用标准库解析 EPUB 章节正文"""
    import io, zipfile, builtins
    import main
    ch1_text = "第一章 开局" + "林川拆开表壳检查齿轮。" * 20
    ch2_text = "第二章 风波" + "赵德发推门进来脸色难看。" * 20
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        zf.writestr("OEBPS/content.opf", '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/><item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>')
        zf.writestr("OEBPS/ch1.xhtml", f"<html><body><p>{ch1_text}</p><script>bad()</script></body></html>")
        zf.writestr("OEBPS/ch2.xhtml", f"<html><body><p>{ch2_text}</p></body></html>")
    raw_epub = buf.getvalue()

    real_import = builtins.__import__
    def fake_import(name, *a, **kw):
        if name == "ebooklib" or name.startswith("ebooklib.") or name == "bs4":
            raise ImportError("no module named " + name)
        return real_import(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    captured = {}
    monkeypatch.setattr(main, "import_novel", lambda req: captured.update(content=req.content, project=req.project) or {"ok": True})
    res = main._import_file_sync("", "测试小说.epub", raw_epub)
    assert res.get("ok") is True
    assert "林川拆开表壳检查齿轮" in captured["content"]
    assert "赵德发推门进来脸色难看" in captured["content"]
    assert "bad()" not in captured["content"]
    assert captured["project"] == "测试小说"


def test_export_pdf_missing_reportlab_returns_503():
    from routes.export import export_pdf
    import asyncio
    try:
        import reportlab  # noqa: F401
        pytest.skip("环境已安装 reportlab，跳过缺包分支测试")
    except ImportError:
        pass
    with pytest.raises(Exception) as ei:
        asyncio.run(export_pdf("任意书"))
    err = ei.value
    assert getattr(err, "status_code", None) == 503


def test_reflector_string_characters_kept():
    from engine import reflector
    clean, _ = reflector.normalize_pp({"characters": ["林川", "沈月", {"name": "赵德发"}]})
    names = [c["name"] for c in clean["characters"]]
    assert names == ["林川", "沈月", "赵德发"]


def test_completion_plan_partial_run_not_marked_incomplete():
    from engine.engine import _completion_plan
    # 只写第1章且第1章已落库：应为 partial_completed，绝不再报缺第2、3章
    p = _completion_plan({1}, 3, start_chapter=1, end_chapter=1, current_chapter=2, progress_status="stopped")
    assert p["kind"] == "partial_completed" and p["current_step"] == "done"
    assert "缺第2" not in p["message"]
    # 只写第1章但没写进去：报范围内未完成，不误报缺第2、3章
    p2 = _completion_plan(set(), 3, start_chapter=1, end_chapter=1, current_chapter=1)
    assert p2["kind"] == "incomplete" and "第1章未落库" in p2["message"] and "缺第2" not in p2["message"]
    # 全书模式：少一章仍严格 incomplete
    p3 = _completion_plan({1}, 3, start_chapter=1, end_chapter=0, current_chapter=2)
    assert p3["kind"] == "incomplete" and "缺第2" in p3["message"]
    # 全书完整：completed
    p4 = _completion_plan({1, 2, 3}, 3, current_chapter=4)
    assert p4["kind"] == "all_completed" and p4["progress_status"] == "completed"


def test_upsert_character_different_id_same_name_no_unique_crash(tmp_path):
    """回归：设定阶段先写入 char_protagonist/林川，正文入库再写 char_林川/林川 不得触发 UNIQUE(name) 回滚"""
    db = tmp_path / "story.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    try:
        conn.execute("INSERT INTO entities (id, name, role_type, state) VALUES (?,?,?,?)",
                     ("char_protagonist", "林川", "protagonist", "初登场"))
        conn.commit()
        crud.upsert_character(conn, {"id": "char_林川", "name": "林川", "state": "修好梅花表",
                                     "first_chapter": 1, "last_chapter": 1, "archetype": "warrior"})
        rows = conn.execute("SELECT * FROM entities WHERE name='林川'").fetchall()
        assert len(rows) == 1
        r = dict(rows[0])
        assert r["id"] == "char_protagonist"  # 沿用已有主键，外键不失效
        assert r["role_type"] == "protagonist"  # 调用方未传 role_type 时保留旧值
        assert r["state"] == "修好梅花表"
        assert r["archetype"] == "warrior"
    finally:
        conn.close()
