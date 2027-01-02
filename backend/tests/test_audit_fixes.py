# -*- coding: utf-8 -*-
"""v2.0 用户视角审计发现的回归测试：导出路由、只读不建目录、导入进度/书名、密钥预检等。"""
import inspect
import io
import json
import os
import stat
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

import config
from database import crud


def _client():
    import main
    return TestClient(main.app), main


def _make_book(c, name="audit-book", title="审计测试书"):
    r = c.post("/api/projects", json={"name": name, "title": title})
    assert r.status_code == 200, r.text
    return name


def test_epub_and_pdf_export_routes_are_not_shadowed(tmp_path):
    c, main = _client()
    name = _make_book(c)
    db = config.get_project_db(name)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章 开端", "雨夜里，钟表铺的门被推开。")
    conn.close()

    r = c.get(f"/api/projects/{name}/export/epub")
    assert r.status_code == 200, r.text
    assert "epub" in r.headers.get("content-type", "")
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert "mimetype" in zf.namelist()
    assert zf.read("mimetype") == b"application/epub+zip"

    rp = c.get(f"/api/projects/{name}/export/pdf")
    # 环境没装 reportlab 时允许明确 503；关键是不能再被单章动态路由抢占成 422
    assert rp.status_code in (200, 503), rp.text
    if rp.status_code == 200:
        assert rp.content.startswith(b"%PDF")

    r1 = c.get(f"/api/projects/{name}/export/1")
    assert r1.status_code == 200 and "第一章 开端" in r1.text


def test_nonexistent_project_reads_404_and_create_no_dir(tmp_path):
    c, main = _client()
    ghost = "不存在的审计书"
    assert not (tmp_path / ghost).exists()

    assert c.get(f"/api/projects/{ghost}/chapters").status_code == 404
    assert c.get(f"/api/projects/{ghost}/chapters/1").status_code == 404
    assert c.get(f"/api/projects/{ghost}/progress").status_code == 404
    assert c.get(f"/api/projects/{ghost}/settings").status_code == 404
    assert c.get(f"/api/projects/{ghost}/export/epub").status_code == 404
    assert c.get(f"/api/projects/{ghost}/export/pdf").status_code == 404
    assert c.get(f"/api/projects/{ghost}/export/1").status_code == 404
    assert c.get(f"/api/projects/{ghost}/stream").status_code == 404
    assert c.get(f"/api/get_feedback/{ghost}").status_code == 404
    assert c.get(f"/api/clear_feedback/{ghost}").status_code == 404
    assert c.get(f"/api/get_modify_log/{ghost}").status_code == 404
    assert c.get("/api/stats", params={"project": ghost}).status_code == 404
    assert not (tmp_path / ghost).exists(), "只读请求不应该创建项目目录或空库"

    # 删除不存在的项目也不应把目录建出来
    assert c.delete(f"/api/projects/{ghost}").status_code == 404
    assert not (tmp_path / ghost).exists()


def test_import_syncs_title_progress_and_skips_llm_when_no_key(tmp_path, monkeypatch):
    c, main = _client()
    monkeypatch.setattr(crud, "load_keys", lambda: {})
    content = ("第1章 开端\n\n" + "雨夜里，林晚推开钟表铺的门。" * 8
               + "\n\n第2章 来客\n\n" + "老人把一只停摆的怀表推到她面前。" * 8)
    r = c.post("/api/import", json={"project": "import-audit-book", "title": "导入的书名", "content": content})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported_chapters"] == 2
    assert body["title"] == "导入的书名"
    assert body["reconstruct"].startswith("未配置模型密钥")

    projects = c.get("/api/projects").json()
    item = next(p for p in projects if p["name"] == "import-audit-book")
    assert item["title"] == "导入的书名"
    assert item["written_chapters"] == 2
    assert item["current_chapter"] == 2
    assert item["total_chapters"] == 2

    canon = json.loads((tmp_path / "import-audit-book" / "story" / "state" / "canon.json").read_text(encoding="utf-8"))
    assert canon["title"] == "导入的书名"
    # 导出也能读到书里的章节（EPUB 路由没有断）
    assert c.get("/api/projects/import-audit-book/export/epub").status_code == 200


def test_import_without_chapters_does_not_leave_empty_project(tmp_path):
    c, main = _client()
    r = c.post("/api/import", json={"project": "empty-import-book", "title": "x", "content": "没有章节标题的内容"})
    assert r.status_code == 400
    assert not (tmp_path / "empty-import-book").exists()


def test_generate_start_blocks_with_friendly_key_hint(tmp_path, monkeypatch):
    c, main = _client()
    monkeypatch.setattr(crud, "load_keys", lambda: {})
    name = _make_book(c)
    r = c.post(f"/api/projects/{name}/settings", json={
        "title": "末日车神",
        "protagonist_name": "陈锋",
        "genre": "现代都市",
        "era": "2024年，现代都市",
        "era_label": "现代都市",
        "world_setting": "2024年，现代都市，物资开始紧张。",
        "outline": "卷一：末日前的准备；卷二：城市突围。",
        "chapter_outline": "第1章：陈锋重生，开始采购物资",
    })
    assert r.status_code == 200, r.text
    r = c.post("/api/generate/start", json={
        "project_name": name, "total_chapters": 100, "words_per": 2000, "start_chapter": 1,
        "force": True,
    })
    assert r.status_code == 400, r.text
    assert "API Key" in r.json()["detail"] and "AI 模型与密钥" in r.json()["detail"]


def test_project_list_counts_written_chapters_and_meta_title(tmp_path):
    c, main = _client()
    name = _make_book(c, "count-book", "计数书")
    db = config.get_project_db(name)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章", "正文一")
    crud.save_chapter(conn, 3, "第三章", "正文三")
    crud.update_progress(conn, current_chapter=0)
    conn.close()
    # 模拟历史导入书只有 meta 标题、没有 canon.json
    canon = tmp_path / name / "story" / "state" / "canon.json"
    if canon.exists():
        canon.unlink()
    item = next(p for p in c.get("/api/projects").json() if p["name"] == name)
    assert item["title"] == "计数书"
    assert item["written_chapters"] == 2 and item["latest_chapter"] == 3


def test_me_css_is_public_static_path():
    from security import is_static_path
    assert is_static_path("/me.css")
    assert is_static_path("/style.css")


def test_save_keys_sets_owner_only_permissions(tmp_path, monkeypatch):
    kf = tmp_path / "keys-audit.json"
    monkeypatch.setattr(crud, "KEYS_FILE", kf)
    monkeypatch.setattr(crud, "load_keys", lambda: {})
    crud.save_keys({"API_KEY1": "sk-real-123456", "BASE_URL1": "https://api.deepseek.com/v1", "MODEL1": "deepseek-chat"})
    assert kf.exists()
    if os.name == "posix":
        assert stat.S_IMODE(kf.stat().st_mode) == 0o600


def test_blocking_network_routes_do_not_block_event_loop():
    import main
    from routes import keys_config
    # 两个原本 async 里直接同步联网的路由改为普通 def，交给 FastAPI 线程池执行
    assert not inspect.iscoroutinefunction(main.generate_cover)
    assert not inspect.iscoroutinefunction(main.research)
    # 测密钥保留 async 路由契约，但网络请求通过 asyncio.to_thread 卸载到线程
    assert inspect.iscoroutinefunction(keys_config.test_key_slot)
    assert "asyncio.to_thread" in inspect.getsource(keys_config.test_key_slot)
