# -*- coding: utf-8 -*-
"""AI 一键生成设定 -> 保存 -> 开写校验 这条链路的关键一致性测试。"""
import json

from fastapi.testclient import TestClient

from engine import canon_consistency as cc


def _client():
    import main
    return TestClient(main.app)


def _canon(tmp_path, name):
    return json.loads((tmp_path / name / "story" / "state" / "canon.json").read_text(encoding="utf-8"))


def test_repair_syncs_protagonist_from_name():
    """历史数据只有 protagonist_name 时，repair 要把 protagonist 也补齐。"""
    canon = {"protagonist_name": "林远", "protagonist": "", "words_min": 2000, "words_max": 2000}
    res = cc.repair(canon)
    assert res["canon"]["protagonist"] == "林远"
    assert res["canon"]["protagonist_name"] == "林远"
    assert cc.check(res["canon"])["ok"] is True


def test_save_settings_syncs_protagonist_and_overwrites_stale_field(tmp_path, monkeypatch):
    import config
    from routes import project as project_routes
    monkeypatch.setattr(project_routes, "PROJECTS_DIR", tmp_path)
    c = _client()
    r = c.post("/api/projects", json={"name": "setup-sync", "title": "设定同步"})
    assert r.status_code == 200

    # 模拟历史遗留：canon 里只有旧的 protagonist，没有 protagonist_name
    cp = config.PROJECTS_DIR / "setup-sync" / "story" / "state" / "canon.json"
    legacy = {"title": "设定同步", "protagonist": "旧主角"}
    cp.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

    # 页面加载时应从 protagonist 回填 protagonist_name
    r = c.get("/api/projects/setup-sync/settings")
    assert r.status_code == 200
    assert r.json()["protagonist_name"] == "旧主角"

    # 表单保存新主角名后，两处一起更新，不能留旧值
    r = c.post("/api/projects/setup-sync/settings", json={"title": "设定同步", "protagonist_name": "陈锋"})
    assert r.status_code == 200
    canon = _canon(config.PROJECTS_DIR, "setup-sync")
    assert canon["protagonist"] == "陈锋"
    assert canon["protagonist_name"] == "陈锋"
    assert cc.check(canon)["errors"] == []


def test_gen_outline_persists_protagonist_and_chapter_outline_without_volumes(monkeypatch):
    """模型没返回 volumes 时，后端也必须把主角名与每章大纲写进 canon。"""
    import config
    from routes import settings_outline

    ai_payload = {
        "title": "末日车神",
        "protagonist_name": "陈锋",
        "protagonist_realm": "修车工",
        "world_setting": "2024年，现代都市，末日爆发前72小时，燃油与零件紧缺。",
        "outline": "卷一：末日前的准备；卷二：城市突围；卷三：废弃工厂争夺战；卷四：新秩序。",
        "chapter_outline": "第1章：陈锋重生，开始紧急采购物资\n第2章：改装卡车，安装装甲板",
        "era": "现代都市", "era_year": 2024, "genre": "都市重生智斗",
        "forbidden_words": "灵力,修仙",
    }
    monkeypatch.setattr(settings_outline, "chat", lambda *a, **kw: json.dumps(ai_payload, ensure_ascii=False))

    c = _client()
    assert c.post("/api/projects", json={"name": "ai-book", "title": "ai-book"}).status_code == 200
    r = c.post("/api/generate/outline", json={
        "topic": "末日修车工重生囤货", "style": "都市重生智斗", "chapters": 100,
        "project_name": "ai-book",
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["saved"] is True
    assert data["protagonist_name"] == "陈锋"

    canon = _canon(config.PROJECTS_DIR, "ai-book")
    assert canon["protagonist"] == "陈锋"
    assert canon["protagonist_name"] == "陈锋"
    assert canon["chapter_outline"].startswith("第1章：陈锋重生")
    assert cc.check(canon)["ok"] is True, cc.check(canon)["errors"]


def test_gen_outline_accepts_protagonist_alias(monkeypatch):
    """模型只给了 protagonist 字段时，也要归一成 protagonist_name。"""
    import config
    from routes import settings_outline

    ai_payload = {
        "title": "长夜行", "protagonist": "陆沉",
        "world_setting": "古代边城，冬季漫长，粮草和盐铁都由官府控制。",
        "outline": "卷一：边城求活；卷二：商路之争；卷三：北境风云；卷四：定鼎天下。",
        "chapter_outline": "第1章：陆沉在雪夜醒来",
        "era": "古代王朝", "era_label": "古代", "genre": "古代权谋",
        "forbidden_words": "手机,电脑",
    }
    monkeypatch.setattr(settings_outline, "chat", lambda *a, **kw: json.dumps(ai_payload, ensure_ascii=False))

    c = _client()
    assert c.post("/api/projects", json={"name": "alias-book", "title": "alias-book"}).status_code == 200
    r = c.post("/api/generate/outline", json={
        "topic": "古代边城小人物崛起", "style": "古代权谋", "chapters": 100,
        "project_name": "alias-book",
    })
    assert r.status_code == 200, r.text
    assert r.json()["protagonist_name"] == "陆沉"
    canon = _canon(config.PROJECTS_DIR, "alias-book")
    assert canon["protagonist"] == canon["protagonist_name"] == "陆沉"
    assert cc.check(canon)["ok"] is True, cc.check(canon)["errors"]


def test_get_settings_formats_structured_fields_for_textarea(tmp_path, monkeypatch):
    """canon 里是结构化列表时，设置页拉到的必须是可读文本，不能是 [object Object]。"""
    from routes import project as project_routes
    monkeypatch.setattr(project_routes, "PROJECTS_DIR", tmp_path)
    c = _client()
    assert c.post("/api/projects", json={"name": "fmt-book", "title": "格式"}).status_code == 200
    canon = {
        "title": "格式", "protagonist": "林远", "protagonist_name": "林远",
        "phases": [{"chapters": "1-25", "summary": "主角登场"}],
        "chapter_outline": [{"chapter_range": "1-2", "summary": "雪夜醒来"}],
        "volume_outline": [{"volume": 1, "title": "破局", "chapters": "1-30", "conflict": "活下去"}],
    }
    (tmp_path / "fmt-book" / "story" / "state" / "canon.json").write_text(
        json.dumps(canon, ensure_ascii=False), encoding="utf-8")
    r = c.get("/api/projects/fmt-book/settings")
    assert r.status_code == 200
    s = r.json()
    assert "1-25" in s["phases"] and "主角登场" in s["phases"]
    assert "雪夜醒来" in s["chapter_outline"]
    assert "破局" in s["volume_outline"]
    assert "[object Object]" not in json.dumps(s, ensure_ascii=False)


def test_start_gate_passes_after_saving_ai_settings(monkeypatch):
    """空设定会被拦；把『AI 一键生成后表单里的设定』保存进去，再开写就必须放行。"""
    import main
    from routes import project as project_routes

    monkeypatch.setattr(main, "spawn_engine_job", lambda *a, **kw: None)
    monkeypatch.setattr(main, "_llm_providers_configured", lambda: True)
    c = _client()
    assert c.post("/api/projects", json={"name": "gate-book", "title": "gate-book"}).status_code == 200

    base = {"project_name": "gate-book", "total_chapters": 100, "words_per": 2000, "start_chapter": 1}
    r = c.post("/api/generate/start", json=base)
    assert r.status_code == 409
    assert "主角名" in r.json()["detail"]

    r = c.post("/api/projects/gate-book/settings", json={
        "title": "末日车神",
        "protagonist_name": "陈锋",
        "genre": "现代都市",
        "era": "2024年，现代都市",
        "era_label": "现代都市",
        "world_setting": "2024年，现代都市，末日爆发前72小时。城市依赖燃油车和无线电，物资开始紧张。",
        "outline": "卷一：末日前的准备，陈锋囤积物资并改装卡车；卷二：城市突围，与尸潮和掠夺者周旋；卷三：废弃工厂争夺战；卷四：建立新秩序。",
        "chapter_outline": "第1章：陈锋重生，开始紧急采购物资\n第2章：改装卡车，安装装甲板",
    })
    assert r.status_code == 200

    r = c.post("/api/generate/start", json=base)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "started"


def test_gen_outline_rejects_deleted_project_without_creating_dir(tmp_path, monkeypatch):
    """已删除项目用 body 里的旧项目名点“AI 生成大纲”，必须 404 且不能重建目录。"""
    import main
    from routes import settings_outline

    monkeypatch.setattr(main, "_CLEARED_PROJECTS", set(main._CLEARED_PROJECTS))
    called = {"chat": 0}
    def _boom(*a, **kw):
        called["chat"] += 1
        return "{}"
    monkeypatch.setattr(settings_outline, "chat", _boom)

    c = _client()
    assert c.post("/api/projects", json={"name": "gone-gen", "title": "旧书"}).status_code == 200
    assert c.delete("/api/projects/gone-gen").status_code == 200
    r = c.post("/api/generate/outline", json={
        "topic": "旧书续写", "style": "都市", "chapters": 10, "project_name": "gone-gen",
    })
    assert r.status_code == 404
    assert called["chat"] == 0
    assert not (tmp_path / "gone-gen").exists()


def test_cleared_project_stays_blocked_even_if_dir_recreated(tmp_path, monkeypatch):
    """删掉的项目即使目录又被建出来，旧页面的请求也不能把它复活；同名新建则要放行。"""
    import main
    from routes import project as project_routes

    monkeypatch.setattr(main, "_CLEARED_PROJECTS", set(main._CLEARED_PROJECTS))
    monkeypatch.setattr(project_routes, "PROJECTS_DIR", tmp_path)
    c = _client()
    assert c.post("/api/projects", json={"name": "ghost-book", "title": "幽灵书"}).status_code == 200
    assert c.delete("/api/projects/ghost-book").status_code == 200

    # 模拟旧页面/并发请求把目录重新 mkdir 出来
    (tmp_path / "ghost-book" / "story" / "state").mkdir(parents=True, exist_ok=True)
    r = c.get("/api/projects/ghost-book/settings")
    assert r.status_code == 404
    r = c.post("/api/projects/ghost-book/settings", json={"title": "幽灵书", "protagonist_name": "张三"})
    assert r.status_code == 404

    # 目录清掉后，用户主动新建同名书：应该解除墓碑并正常可用
    import shutil
    shutil.rmtree(tmp_path / "ghost-book", ignore_errors=True)
    r = c.post("/api/projects", json={"name": "ghost-book", "title": "重开一本"})
    assert r.status_code == 200, r.text
    assert c.get("/api/projects/ghost-book/settings").status_code == 200