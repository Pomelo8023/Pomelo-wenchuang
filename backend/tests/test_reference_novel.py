# -*- coding: utf-8 -*-
"""参考小说：上传解析、参考方式注入大纲/写作上下文、删除。"""
import json

from fastapi.testclient import TestClient

from engine import context, reference_novel as rn


def _client():
    import main
    return TestClient(main.app)


def _sample_book():
    ch1 = "陆沉睁开眼时，土屋的窗纸正被北风吹得作响。灶台冷透，米缸里只剩一把糙米。" * 8
    ch2 = "他推着独轮车走了三十里，城门口的守卫要收两文钱过路费，他摸出最后一枚铜板。" * 8
    ch3 = "黑衣人把一柄断刀放在桌上，说北边有一支队伍正在找会算账的人。" * 8
    return f"第1章 雪夜醒来\n{ch1}\n\n第2章 进城卖炭\n{ch2}\n\n第3章 北境来客\n{ch3}"


def test_decode_text_handles_gb18030_and_utf8_bom():
    text = "第一章 测试\n内容"
    assert rn.decode_text(text.encode("gb18030")) == text
    assert rn.decode_text(text.encode("utf-8-sig")) == text
    assert rn.decode_text(text.encode("utf-16")) == text


def test_split_chapters_and_markdown_headings():
    book = _sample_book()
    chs = rn.split_chapters(book)
    assert len(chs) == 3
    assert chs[0]["title"].startswith("第1章")
    assert "土屋" in book[chs[0]["start"]:chs[0]["end"]]
    assert "独轮车" in book[chs[1]["start"]:chs[1]["end"]]

    md = "# 我的书\n\n## 第一章 起\n" + "正文内容。" * 20 + "\n\n## 第二章 承\n" + "后续内容。" * 20
    mc = rn.split_chapters(md, "我的书.md")
    assert len(mc) == 3 or len(mc) == 2  # 允许首行书名也被当成一个标题段
    assert mc[0]["title"]


def test_upload_describe_delete_and_settings_api(tmp_path, monkeypatch):
    import config
    from routes import project as project_routes
    monkeypatch.setattr(project_routes, "PROJECTS_DIR", config.PROJECTS_DIR)

    c = _client()
    assert c.post("/api/projects", json={"name": "ref-book", "title": "参考测试"}).status_code == 200

    files = {"file": ("参考小说.txt", _sample_book().encode("gb18030"), "text/plain")}
    r = c.post("/api/projects/ref-book/reference", files=files)
    assert r.status_code == 200, r.text
    ref = r.json()["reference"]
    assert ref["exists"] is True
    assert ref["filename"] == "参考小说.txt"
    assert ref["chapters"] == 3
    assert ref["chars"] > 100

    # 设置接口带上参考元信息，且正文没有重复塞进 settings
    s = c.get("/api/projects/ref-book/settings").json()
    assert s["reference"]["exists"] is True
    assert s["reference"]["chapters"] == 3

    # 参考方式保存进 canon
    r = c.post("/api/projects/ref-book/settings", json={"reference_mode": "rewrite"})
    assert r.status_code == 200
    canon_file = config.PROJECTS_DIR / "ref-book" / "story" / "state" / "canon.json"
    assert json.loads(canon_file.read_text(encoding="utf-8"))["reference_mode"] == "rewrite"

    # 错误类型 / 空文件
    r = c.post("/api/projects/ref-book/reference", files={"file": ("a.pdf", b"hello", "application/pdf")})
    assert r.status_code == 400
    r = c.post("/api/projects/ref-book/reference", files={"file": ("空.txt", b"   \n  ", "text/plain")})
    assert r.status_code == 400

    # 删除：文件被清掉，canon 的 reference_mode 也清掉
    r = c.delete("/api/projects/ref-book/reference")
    assert r.status_code == 200
    assert not (config.PROJECTS_DIR / "ref-book" / "reference").exists()
    assert json.loads(canon_file.read_text(encoding="utf-8"))["reference_mode"] == ""
    s = c.get("/api/projects/ref-book/settings").json()
    assert s["reference"]["exists"] is False


def test_upload_rejects_missing_project():
    c = _client()
    r = c.post("/api/projects/no-such-book/reference", files={"file": ("a.txt", b"hello world", "text/plain")})
    assert r.status_code == 404


def test_gen_outline_uses_reference_and_allows_empty_topic(monkeypatch):
    import config
    from routes import settings_outline

    captured = {}

    def _fake_chat(messages, **kw):
        captured["prompt"] = messages[0]["content"]
        return json.dumps({
            "title": "雪原新途", "protagonist_name": "陆沉",
            "world_setting": "北境边城，冬季漫长。", "outline": "卷一：离开土屋；卷二：北境队伍；卷三：立身。",
            "chapter_outline": "第1章：陆沉推着独轮车离开土屋\n第2章：城门口遇见黑衣人",
            "era": "古代王朝", "era_label": "古代", "genre": "古代权谋",
            "forbidden_words": "手机,电脑",
        }, ensure_ascii=False)

    monkeypatch.setattr(settings_outline, "chat", _fake_chat)
    c = _client()
    assert c.post("/api/projects", json={"name": "ref-gen", "title": "参考生成"}).status_code == 200
    files = {"file": ("参考小说.md", _sample_book().encode("utf-8"), "text/markdown")}
    assert c.post("/api/projects/ref-gen/reference", files=files).status_code == 200

    r = c.post("/api/generate/outline", json={
        "topic": "", "style": "自动", "chapters": 30,
        "project_name": "ref-gen", "reference_mode": "continue",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["saved"] is True
    assert data["reference_mode"] == "continue"
    prompt = captured["prompt"]
    assert "参考小说" in prompt and "北境来客" in prompt
    assert "接着原文续写" in prompt
    assert "按参考小说方式生成" in prompt

    canon = json.loads((config.PROJECTS_DIR / "ref-gen" / "story" / "state" / "canon.json").read_text(encoding="utf-8"))
    assert canon["reference_mode"] == "continue"
    assert canon["protagonist"] == "陆沉"


def test_gen_outline_rewrite_mode_injects_chapter_order_rules(monkeypatch):
    from routes import settings_outline
    captured = {}

    def _fake_chat(messages, **kw):
        captured["prompt"] = messages[0]["content"]
        return json.dumps({
            "title": "雪夜", "protagonist_name": "陆沉",
            "world_setting": "北境边城。", "outline": "卷一：改写。",
            "chapter_outline": "第1章：雪夜醒来\n第2章：进城卖炭",
            "era": "古代王朝", "era_label": "古代", "genre": "古代权谋",
            "forbidden_words": "手机,电脑",
        }, ensure_ascii=False)

    monkeypatch.setattr(settings_outline, "chat", _fake_chat)
    c = _client()
    assert c.post("/api/projects", json={"name": "ref-rewrite", "title": "改"}).status_code == 200
    files = {"file": ("原书.txt", _sample_book().encode("utf-8"), "text/plain")}
    assert c.post("/api/projects/ref-rewrite/reference", files=files).status_code == 200
    r = c.post("/api/generate/outline", json={
        "topic": "", "style": "自动", "chapters": 20,
        "project_name": "ref-rewrite", "reference_mode": "rewrite",
    })
    assert r.status_code == 200, r.text
    assert "改写原文" in captured["prompt"]
    assert "不得整段照抄" in captured["prompt"]


def test_chapter_brief_for_rewrite_and_continue(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj = tmp_path / "brief-book"
    proj.mkdir()
    book = _sample_book()
    meta = rn.save_upload(proj, "参考.txt", book.encode("utf-8"))
    assert meta["chapters"] == 3

    # 改写：每章拿到对应原文片段和改写硬要求
    b1 = rn.chapter_brief(proj, {"reference_mode": "rewrite"}, 1, 3)
    assert "【参考原文·第1章" in b1 and "陆沉睁开眼" in b1
    assert "改写硬要求" in b1 and "不得整段照抄原文" in b1
    b2 = rn.chapter_brief(proj, {"reference_mode": "rewrite"}, 2, 3)
    assert "独轮车" in b2 and b2 != b1

    # 续写：只有第一章拿原书结尾锚点，后续章节靠已写正文衔接
    c1 = rn.chapter_brief(proj, {"reference_mode": "continue"}, 1, 3)
    assert "续写锚点" in c1 and "北境来客" in c1
    assert rn.chapter_brief(proj, {"reference_mode": "continue"}, 2, 3) == ""
    # 只学文风不改写：写作阶段不注入原文
    assert rn.chapter_brief(proj, {"reference_mode": "style"}, 1, 3) == ""


def test_build_task_brief_injects_reference_anchor_without_breaking_style_mode(tmp_path, monkeypatch):
    import config
    from database import crud
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    proj = config.get_project_dir("ctx-book")
    rn.save_upload(proj, "参考.txt", _sample_book().encode("utf-8"))
    cp = proj / "story" / "state" / "canon.json"
    cp.parent.mkdir(parents=True, exist_ok=True)
    db = config.get_project_db("ctx-book")
    crud.init_db(db)
    conn = crud.get_conn(db)

    cp.write_text(json.dumps({
        "title": "续写测试", "protagonist_name": "陆沉", "genre": "古代权谋",
        "reference_mode": "rewrite",
    }, ensure_ascii=False), encoding="utf-8")
    brief = context.build_task_brief(conn, 1, 3, proj_dir=proj)
    assert "【参考原文·第1章" in brief and "改写硬要求" in brief

    # 切回只学文风：写作阶段不注入参考原文，长度回到原预算内
    cp.write_text(json.dumps({
        "title": "续写测试", "protagonist_name": "陆沉", "genre": "古代权谋",
        "reference_mode": "style",
    }, ensure_ascii=False), encoding="utf-8")
    brief2 = context.build_task_brief(conn, 1, 3, proj_dir=proj)
    assert "【参考原文" not in brief2
    assert len(brief2) <= context.BRIEF_BUDGET
    conn.close()