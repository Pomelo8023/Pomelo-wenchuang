# -*- coding: utf-8 -*-
"""防覆盖闸门：已有正文的书，不能被"一键生成/导入/从旧章开跑"静默重写。"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi.testclient import TestClient
from main import app
import config

c = TestClient(app)


def _mk_book(name, chapters=1):
    assert c.post("/api/projects", json={"name": name, "title": name}).status_code in (200, 201)
    db = config.get_project_db(name)
    conn = sqlite3.connect(db)
    for i in range(1, chapters + 1):
        conn.execute(
            "INSERT OR REPLACE INTO chapters (chapter, title, content, word_count, summary, review_score) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (i, f"第{i}章", "正文" * 300, 600, "摘要", 7.0),
        )
    conn.commit()
    conn.close()
    return name


def test_outline_refuses_to_overwrite_written_book():
    _mk_book("guard-a", 1)
    r = c.post("/api/generate/outline", json={"topic": "重生1977", "project_name": "guard-a", "chapters": 3})
    assert r.status_code == 409
    assert "章正文" in r.json()["detail"]


def test_start_refuses_to_rewrite_existing_chapters():
    _mk_book("guard-b", 2)
    r = c.post("/api/generate/start", json={"project_name": "guard-b", "total_chapters": 10, "start_chapter": 1})
    assert r.status_code == 409


def test_import_refuses_to_clobber_written_book():
    _mk_book("guard-c", 1)
    r = c.post("/api/import", json={"project": "guard-c", "title": "x", "content": "第1章 新\n" + "内容" * 100})
    assert r.status_code == 409


def test_edit_chapter_keeps_summary_and_backs_up_md():
    _mk_book("guard-d", 1)
    md = Path(config.get_project_dir("guard-d")) / "正文" / "第0001章 第1章.md"
    md.parent.mkdir(parents=True, exist_ok=True)
    md.write_text("# 第1章\n\n" + "正文" * 300, encoding="utf-8")
    r = c.put("/api/projects/guard-d/chapters/1", json={"title": "改名", "content": "新正文"})
    assert r.status_code == 200 and r.json().get("status") == "saved"
    after = c.get("/api/projects/guard-d/chapters/1").json()
    assert after["title"] == "改名" and after["content"] == "新正文"
    assert after["summary"] == "摘要" and after["review_score"] == 7.0
    bdir = Path(config.get_project_dir("guard-d")) / "story" / "backup_md"
    assert list(bdir.glob("*.md")), "覆盖前应该留一份 md 备份"