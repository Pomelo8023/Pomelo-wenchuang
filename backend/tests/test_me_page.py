# -*- coding: utf-8 -*-
"""「我的」页接口与静态结构回归：概览统计、草稿缓存清理、备份列表、本地反馈。"""
import json
import sqlite3

from fastapi.testclient import TestClient


def _make_project(root, name="书一", title="测试书"):
    proj = root / name
    (proj / "story" / "state").mkdir(parents=True)
    (proj / "story" / "drafts").mkdir(parents=True)
    (proj / "备份").mkdir(parents=True)
    (proj / "story" / "state" / "canon.json").write_text(
        json.dumps({"title": title}, ensure_ascii=False), encoding="utf-8"
    )
    conn = sqlite3.connect(proj / "story.db")
    conn.execute("CREATE TABLE chapters (num INTEGER, title TEXT, content TEXT, word_count INTEGER)")
    conn.executemany(
        "INSERT INTO chapters VALUES (?, ?, ?, ?)",
        [(1, "第一章", "正文", 100), (2, "第二章", "正文", 200)],
    )
    conn.commit()
    conn.close()
    (proj / "story" / "drafts" / "第1章_拒收_20260101_120000.txt").write_text("拒收稿", encoding="utf-8")
    (proj / "story" / "drafts" / "第1章_拒收_20260101_120000.json").write_text("{}", encoding="utf-8")
    (proj / "story" / "drafts" / "working_2.json").write_text("{}", encoding="utf-8")
    (proj / "备份" / "story_latest.db").write_bytes(b"backup-bytes")
    return proj


def test_me_overview_cache_clear_and_backups(monkeypatch, tmp_path):
    import main
    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path)
    _make_project(tmp_path)
    client = TestClient(main.app)

    r = client.get("/api/me/overview")
    assert r.status_code == 200
    d = r.json()
    assert d["projects"] == 1
    assert d["chapters"] == 2
    assert d["words"] == 300
    assert d["cache_files"] == 3
    assert d["rejected_drafts"] == 2
    assert d["working_drafts"] == 1
    assert d["cache_bytes"] > 0
    assert d["backup_files"] == 1
    assert d["backup_bytes"] > 0
    assert d["storage_bytes"] > d["cache_bytes"]

    b = client.get("/api/me/backups")
    assert b.status_code == 200
    assert b.json()["backups"][0]["title"] == "测试书"

    c = client.post("/api/me/cache/clear")
    assert c.status_code == 200
    assert c.json()["removed"] == 3
    assert c.json()["freed_bytes"] > 0
    d2 = client.get("/api/me/overview").json()
    assert d2["cache_files"] == 0
    assert d2["chapters"] == 2
    assert d2["backup_files"] == 1
    # 备份与正文不受清理影响
    assert (tmp_path / "书一" / "备份" / "story_latest.db").exists()
    assert (tmp_path / "书一" / "story.db").exists()


def test_me_feedback_local_save_and_validation(monkeypatch, tmp_path):
    import main
    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path)
    client = TestClient(main.app)

    bad = client.post("/api/me/feedback", json={"content": "   "})
    assert bad.status_code == 400
    too_long = client.post("/api/me/feedback", json={"content": "字" * 2001})
    assert too_long.status_code == 400

    ok = client.post("/api/me/feedback", json={"content": "存储页很好用", "contact": "me@example.com"})
    assert ok.status_code == 200
    data = ok.json()
    assert data["ok"] is True and data["id"]
    saved = json.loads((tmp_path / "_app_feedback.json").read_text(encoding="utf-8"))
    assert saved[-1]["content"] == "存储页很好用"
    assert saved[-1]["contact"] == "me@example.com"


def test_me_static_page_and_styles_present():
    import main
    client = TestClient(main.app)
    html = client.get("/").text
    assert 'id="page-me"' in html
    assert 'data-page="me"' in html
    assert 'href="/me.css?v=1"' in html
    assert 'id="page-me-storage"' in html
    css = client.get("/me.css")
    assert css.status_code == 200
    assert ".me-page" in css.text
    js = client.get("/app.js").text
    assert "function loadMe(" in js and "function clearMeCache(" in js
    assert "function openMeDetail(" in js
