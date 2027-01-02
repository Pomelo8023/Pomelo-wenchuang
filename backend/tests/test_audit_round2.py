# -*- coding: utf-8 -*-
"""v2.2 第二轮全链路审计回归：导入参数、文风提取防建目录、大纲字段、章节标题、反馈删除、去味双写、长章改稿。"""
import inspect
import json
from pathlib import Path

from fastapi.testclient import TestClient

import config
from database import crud


def _client():
    import main
    return TestClient(main.app), main


def _make_book(c, name, title="测试书"):
    r = c.post("/api/projects", json={"name": name, "title": title})
    assert r.status_code == 200, r.text
    return name


def test_import_file_uses_query_project_preserves_title_and_force(tmp_path, monkeypatch):
    from engine import llm as llm_mod
    c, main = _client()
    monkeypatch.setattr(crud, "load_keys", lambda: {})
    old_provider = getattr(llm_mod, "_build_providers", None)
    monkeypatch.setattr(llm_mod, "_build_providers", lambda keys: ([], []))
    name = _make_book(c, "file-import-book", "原书名")
    content = "第1章 开端\n\n" + "雨夜里，林晚推开钟表铺的门。" * 10
    files = {"file": ("upload.txt", content.encode("utf-8"), "text/plain")}

    # 前端把 project 放在查询参数里；以前误放在 FormData 导致被忽略、按文件名新建了一本书
    r = c.post(f"/api/import-file?project={name}", files=files)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported_chapters"] == 1 and body["project"] == name
    item = next(p for p in c.get("/api/projects").json() if p["name"] == name)
    assert item["title"] == "原书名"
    assert item["written_chapters"] == 1

    # 已有正文：不带 force 拒绝覆盖，带 force 才允许按章号重导
    r2 = c.post(f"/api/import-file?project={name}", files=files)
    assert r2.status_code == 409, r2.text
    r3 = c.post(f"/api/import-file?project={name}&force=true", files=files)
    assert r3.status_code == 200, r3.text
    assert r3.json()["project"] == name


def test_extract_style_does_not_create_phantom_project(monkeypatch, tmp_path):
    from engine import llm as llm_mod
    c, main = _client()
    monkeypatch.setattr(llm_mod, "chat", lambda **kw: '```json\n{"style_guide": "克制", "narrative_distance": "近"}\n```')
    ghost = "ghost-style-book"
    r = c.post("/api/extract-style", json={"project": ghost, "reference_text": "一段参考文本"})
    assert r.status_code == 404, r.text
    assert not (tmp_path / ghost).exists(), "提取文风不应给不存在的项目建目录"

    # 不选书也能提取风格，只是不写项目 meta
    r2 = c.post("/api/extract-style", json={"project": "", "reference_text": "一段参考文本"})
    assert r2.status_code == 200, r2.text
    assert r2.json()["style"]["style_guide"] == "克制"


def test_chapter_outline_writes_volume_outline_not_chapter_outline(monkeypatch, tmp_path):
    from routes import settings_outline, project as project_routes
    monkeypatch.setattr(settings_outline, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(project_routes, "PROJECTS_DIR", tmp_path, raising=False)
    c, main = _client()
    name = _make_book(c, "outline-schema-book", "大纲书")
    r = c.post(f"/api/projects/{name}/settings", json={
        "title": "大纲书", "outline": "卷一：起。", "chapter_outline": "第1章：主角登场\n第2章：第一次冲突",
    })
    assert r.status_code == 200, r.text

    monkeypatch.setattr(settings_outline, "chat", lambda *a, **kw: '```json\n{"volumes":[{"volume":1,"title":"起","chapters":"第1-60章","conflict":"冲突","climax":"高潮"}]}\n```')
    ro = c.post(f"/api/projects/{name}/chapter-outline")
    assert ro.status_code == 200, ro.text
    assert len(ro.json()["volumes"]) == 1
    canon = json.loads((tmp_path / name / "story" / "state" / "canon.json").read_text(encoding="utf-8"))
    assert isinstance(canon["chapter_outline"], str) and canon["chapter_outline"].startswith("第1章：主角登场")
    assert isinstance(canon["volume_outline"], str) and "第1-60章" in canon["volume_outline"]

    s = c.get(f"/api/projects/{name}/settings").json()
    assert isinstance(s["chapter_outline"], str) and isinstance(s["volume_outline"], str)
    got = c.get(f"/api/projects/{name}/chapter-outline").json()
    assert isinstance(got.get("chapter_outline"), str)

    # 兼容旧版误存的 dict：读设定必须返回字符串，前端按字符串 split 才不崩
    canon["chapter_outline"] = {"volumes": [{"volume": 2, "chapters": "61-120", "conflict": "旧数据"}]}
    (tmp_path / name / "story" / "state" / "canon.json").write_text(json.dumps(canon, ensure_ascii=False), encoding="utf-8")
    s2 = c.get(f"/api/projects/{name}/settings").json()
    assert isinstance(s2["chapter_outline"], str) and isinstance(s2["volume_outline"], str)


def test_save_chapter_keeps_title_and_header(tmp_path):
    from database.chapter_files import find_chapter_md
    c, main = _client()
    name = _make_book(c, "save-title-book", "标题书")
    db = config.get_project_db(name)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "自定义标题", "旧正文")
    conn.close()

    r = c.post("/api/save_chapter", json={"project": name, "chapter_num": 1, "title": "", "content": "新正文"})
    assert r.status_code == 200, r.text
    conn = crud.get_conn(db)
    try:
        row = crud.get_chapter(conn, 1)
        assert row["title"] == "自定义标题" and row["content"] == "新正文"
    finally:
        conn.close()
    md = find_chapter_md(config.get_project_dir(name), 1)
    assert md is not None and md.read_text(encoding="utf-8").startswith("# 自定义标题\n\n新正文")

    r_empty = c.post("/api/save_chapter", json={"project": name, "chapter_num": 1, "title": "", "content": "  "})
    assert r_empty.status_code == 400


def test_feedback_add_delete_atomic_and_ghost_safe(tmp_path):
    c, main = _client()
    name = _make_book(c, "feedback-book")
    for text in ("建议一", "建议二", "建议三"):
        r = c.post("/api/add_feedback", json={"project": name, "chapter_num": 1, "feedback": text})
        assert r.status_code == 200, r.text
    before = c.get(f"/api/get_feedback/{name}").json()["feedback"]
    assert [x["feedback"] for x in before] == ["建议一", "建议二", "建议三"]
    r = c.delete(f"/api/feedback/{name}/1")
    assert r.status_code == 200 and r.json()["count"] == 2
    after = c.get(f"/api/get_feedback/{name}").json()["feedback"]
    assert [x["feedback"] for x in after] == ["建议一", "建议三"]
    assert after[0]["time"] == before[0]["time"], "删除其他条不应重写剩余条目时间"

    ghost = "ghost-feedback-book"
    r2 = c.delete(f"/api/feedback/{ghost}/0")
    assert r2.status_code == 404
    r3 = c.post("/api/add_feedback", json={"project": ghost, "chapter_num": 1, "feedback": "x"})
    assert r3.status_code == 404
    assert not (tmp_path / ghost).exists()


def test_fix_chapter_length_is_sync_route():
    from routes import project as project_routes
    assert not inspect.iscoroutinefunction(project_routes.fix_chapter_length)


def test_chat_ai_reads_requested_chapter_once(monkeypatch, tmp_path):
    from engine import llm as llm_mod
    c, main = _client()
    name = _make_book(c, "chat-once-book")
    db = config.get_project_db(name)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "开端", "正文正文")
    conn.close()
    body_dir = tmp_path / name / "正文"
    body_dir.mkdir(parents=True, exist_ok=True)
    (body_dir / "第0001章 开端.md").write_text("# 开端\n\nUNIQUE_CHAPTER_BODY_XYZ", encoding="utf-8")

    captured = {}
    def fake_chat(**kw):
        captured.update(kw)
        return "好的"
    monkeypatch.setattr(llm_mod, "chat", fake_chat)
    r = c.post("/api/chat", json={"project": name, "message": "帮我看看第1章怎么样", "history": []})
    assert r.status_code == 200, r.text
    system = captured["messages"][0]["content"]
    # 章节列表预览里会有正文前 200 字，因此这里检查完整正文区块只注入一次
    assert system.count("【用户询问的章节完整内容】") == 1, "章节正文不应重复注入两遍"


def test_deslop_writes_md_and_db(monkeypatch, tmp_path):
    from engine import llm as llm_mod, guard as guard_mod
    from database.chapter_files import save_chapter_both, find_chapter_md
    c, main = _client()
    name = _make_book(c, "deslop-book")
    old = "他缓缓走进屋里，心中不由得一紧。" * 4
    save_chapter_both(name, 1, "去味章", old, with_header=True)
    new = "他推门进屋，手心里全是汗。" * 4
    monkeypatch.setattr(llm_mod, "chat", lambda **kw: new)
    monkeypatch.setattr(guard_mod, "guard_revision", lambda seg, out, *a, **k: {"ok": True, "text": out})
    r = c.post("/api/deslop", json={"project": name, "chapter": 1})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True
    md = find_chapter_md(tmp_path / name, 1)
    assert md is not None and new in md.read_text(encoding="utf-8") and md.read_text(encoding="utf-8").startswith("# 去味章")
    conn = crud.get_conn(config.get_project_db(name))
    try:
        assert crud.get_chapter(conn, 1)["content"] == new
    finally:
        conn.close()

    # 模型原样返回时不再假装 changed
    monkeypatch.setattr(llm_mod, "chat", lambda **kw: old)
    # 当前数据库是 new，模型对 new 原样返回才应 changed=False
    monkeypatch.setattr(llm_mod, "chat", lambda **kw: new)
    r2 = c.post("/api/deslop", json={"project": name, "chapter": 1})
    assert r2.status_code == 200 and r2.json()["changed"] is False


def test_chat_edit_keeps_long_chapter_and_raises_token_budget(monkeypatch, tmp_path):
    from engine import llm as llm_mod, guard as guard_mod
    from database.chapter_files import save_chapter_both
    c, main = _client()
    name = _make_book(c, "long-edit-book")
    old = "开头UNIQUE_START" + "甲" * 4000 + "结尾UNIQUE_TAIL"
    save_chapter_both(name, 1, "长章", old, with_header=True)
    seen = {}
    def fake_stream(**kw):
        seen.update(kw)
        kw["on_delta"]("修订后的正文")
    monkeypatch.setattr(llm_mod, "chat_stream", fake_stream)
    monkeypatch.setattr(guard_mod, "guard_revision", lambda src, out, *a, **k: {"ok": True, "text": out})
    with c.stream("POST", "/api/chat-edit", json={"project": name, "chapter": 1, "instruction": "微调"}) as r:
        assert r.status_code == 200
        body = "".join(r.iter_text())
    assert "data: [DONE]" in body and "未保存" not in body
    assert seen["max_tokens"] > 3500, "长章节不应再用固定 3500 tokens 截断"
    prompt = seen["messages"][0]["content"]
    assert "开头UNIQUE_START" in prompt and "结尾UNIQUE_TAIL" in prompt
    conn = crud.get_conn(config.get_project_db(name))
    try:
        row = crud.get_chapter(conn, 1)
        assert row["content"] == "修订后的正文" and row["title"] == "长章"
    finally:
        conn.close()
