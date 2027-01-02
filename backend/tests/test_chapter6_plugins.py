# -*- coding: utf-8 -*-
"""第 6 章：前端增量治理 + 本地插件化扩展。

验收底线：
- 插件默认停用、手动启用，目录/清单非法不能启用；
- 启用后章节落库/全书完成时生成结构化结果，且不改正文/设定/评分；
- 插件抛异常、改 ctx 不影响主线与其它插件；
- 引擎整条 mock 链路（11/11）在插件启用后仍通过；
- API 与项目结果只读接口可用；真实目录不被测试污染。
"""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
import main
from engine import plugins, mock_llm


@pytest.fixture()
def pdir(tmp_path, monkeypatch):
    d = tmp_path / "plugins"
    d.mkdir()
    monkeypatch.setattr(config, "PLUGINS_DIR", d)
    return d


def _write_plugin(root: Path, pid: str, hooks, code: str, manifest_extra=None):
    d = root / pid
    d.mkdir(parents=True, exist_ok=True)
    mf = {
        "id": pid, "name": "测试插件-" + pid, "version": "1.0.0",
        "description": "测试", "author": "pytest", "entry": "main.py",
        "hooks": list(hooks), "permissions": ["read:chapter"],
    }
    if manifest_extra:
        mf.update(manifest_extra)
    (d / "plugin.json").write_text(json.dumps(mf, ensure_ascii=False), encoding="utf-8")
    (d / "main.py").write_text(code, encoding="utf-8")
    return d


def test_install_example_state_and_validation(pdir):
    assert plugins.list_plugins() == []
    item = plugins.install_example()
    assert item["id"] == "chapter_stats" and item["valid"] is True
    assert item["enabled"] is False and item["created"] is True
    assert plugins.install_example()["created"] is False
    # 默认停用，不写 _state.json 就不执行
    assert plugins.fire("chapter.after_commit", {"project": "p", "project_dir": "/tmp/x", "chapter": 1, "text": "x"}) == []

    on = plugins.set_enabled("chapter_stats", True)
    assert on["enabled"] is True
    assert json.loads((pdir / "_state.json").read_text(encoding="utf-8"))["chapter_stats"]["enabled"] is True
    off = plugins.set_enabled("chapter_stats", False)
    assert off["enabled"] is False

    with pytest.raises(KeyError):
        plugins.set_enabled("nope", True)
    with pytest.raises(ValueError):
        plugins.set_enabled("../evil", True)

    # 非法清单：id 与目录名不一致 / entry 越界 / 未知钩子
    d = pdir / "bad_id"
    d.mkdir()
    (d / "plugin.json").write_text(json.dumps({"id": "other", "name": "x", "version": "1", "hooks": ["chapter.after_commit"], "entry": "main.py"}), encoding="utf-8")
    (d / "main.py").write_text("def register(api): pass\n", encoding="utf-8")
    bad = plugins.get_plugin("bad_id")
    assert bad and bad["valid"] is False and "目录名" in bad["error"]
    with pytest.raises(ValueError):
        plugins.set_enabled("bad_id", True)

    _write_plugin(pdir, "bad_entry", ["chapter.after_commit"], "", manifest_extra={"entry": "../evil.py"})
    assert plugins.get_plugin("bad_entry")["valid"] is False
    _write_plugin(pdir, "bad_hook", ["chapter.nope"], "def register(api): pass\n")
    assert plugins.get_plugin("bad_hook")["valid"] is False


def test_fire_saves_artifact_isolates_errors_and_ctx_mutation(pdir, tmp_path):
    plugins.install_example()
    plugins.set_enabled("chapter_stats", True)
    # 会在 ctx 里乱改、并且抛异常的插件
    _write_plugin(pdir, "boom", ["chapter.after_commit"], """
def register(api):
    def boom(ctx):
        ctx["chapter"] = 999
        ctx["meta"]["word_count"] = -1
        raise RuntimeError("炸了")
    api.on("chapter.after_commit", boom)
""")
    _write_plugin(pdir, "mutator", ["chapter.after_commit"], """
HOOKS = {"chapter.after_commit": lambda ctx: (ctx.__setitem__("chapter", 888), {"title": "m"})[1]}
""")
    plugins.set_enabled("boom", True)
    plugins.set_enabled("mutator", True)

    proj = tmp_path / "book"
    (proj / "story").mkdir(parents=True)
    runs = plugins.fire("chapter.after_commit", {
        "project": "book", "project_dir": str(proj), "chapter": 1, "title": "第一章",
        "text": "林川把表锁进抽屉。他说：“别动。”\n\n窗外的雨还在下，雨声很轻。",
        "summary": "摘要", "review_score": 8, "meta": {"word_count": 26},
    })
    by = {r["plugin_id"]: r for r in runs}
    assert by["boom"]["ok"] is False and "炸了" in by["boom"]["error"]
    assert by["mutator"]["ok"] is True
    assert by["chapter_stats"]["ok"] is True
    # 插件改 ctx 没有影响核心落盘路径
    art = proj / "story" / "plugins" / "chapter_stats" / "ch0001.json"
    assert art.exists()
    payload = json.loads(art.read_text(encoding="utf-8"))
    assert payload["hook"] == "chapter.after_commit" and payload["chapter"] == 1
    assert payload["data"]["title"] == "章节统计"
    assert payload["data"]["metrics"]["汉字数"] > 0
    assert "本章" in payload["data"]["summary"]
    mut_art = proj / "story" / "plugins" / "mutator" / "ch0001.json"
    assert mut_art.exists() and json.loads(mut_art.read_text(encoding="utf-8"))["chapter"] == 1
    # 运行状态被记录，失败不向上抛
    runtime = json.loads((pdir / "_runtime.json").read_text(encoding="utf-8"))
    assert runtime["boom"]["ok"] is False and "炸了" in runtime["boom"]["last_error"]
    assert runtime["chapter_stats"]["ok"] is True and runtime["chapter_stats"]["runs"] == 1

    # 停用后不再执行、不再写新文件
    plugins.set_enabled("chapter_stats", False)
    plugins.set_enabled("boom", False)
    plugins.set_enabled("mutator", False)
    assert plugins.fire("chapter.after_commit", {"project": "book", "project_dir": str(proj), "chapter": 2, "text": "x"}) == []
    assert not (proj / "story" / "plugins" / "chapter_stats" / "ch0002.json").exists()

    # 结果读取：只读结构化数据，不执行插件
    res = plugins.list_results(proj, limit=10)
    assert res["count"] >= 2
    stat = [x for x in res["items"] if x["plugin_id"] == "chapter_stats"][0]
    assert stat["chapter"] == 1 and stat["summary"] and stat["metrics"]["汉字数"] > 0
    filtered = plugins.list_results(proj, limit=10, plugin_id="mutator")
    assert filtered["count"] == 1 and filtered["items"][0]["plugin_id"] == "mutator"


def test_mock_chain_with_plugin_keeps_mainline_intact(pdir, tmp_path):
    plugins.install_example()
    plugins.set_enabled("chapter_stats", True)
    res = mock_llm.run_mock_chain(root=tmp_path / "projects", name="plug-book", chapters=1)
    assert res["ok"] is True
    assert res["report"]["acceptance"]["pass"] is True
    assert res["call_count"] == 6  # 插件不调用模型，token/调用数不变
    proj = Path(res["root"])
    art = proj / "story" / "plugins" / "chapter_stats" / "ch0001.json"
    assert art.exists()
    payload = json.loads(art.read_text(encoding="utf-8"))
    assert payload["chapter"] == 1 and payload["data"]["metrics"]["汉字数"] > 0
    book = proj / "story" / "plugins" / "chapter_stats" / "book.json"
    assert book.exists() and json.loads(book.read_text(encoding="utf-8"))["hook"] == "book.completed"
    assert (proj / "story" / "state" / "truth.json").exists()
    assert (proj / "导出" / "测试书.txt").exists()
    assert any("插件「章节统计」" in str(e.get("msg") or "") for e in res["events"])
    # 插件只读：正文文本不被插件改写，正文 md 仍存在
    md = list((proj / "正文").glob("第0001章*.md"))
    assert md and "林砚" in md[0].read_text(encoding="utf-8")


def test_plugins_api_toggle_and_project_results(pdir, tmp_path):
    c = TestClient(main.app)
    r = c.get("/api/plugins")
    assert r.status_code == 200
    assert r.json()["plugins"] == [] and len(r.json()["hooks"]) == 2

    r = c.post("/api/plugins/install-example")
    assert r.status_code == 200 and r.json()["created"] is True
    assert r.json()["plugin"]["enabled"] is False

    r = c.post("/api/plugins/chapter_stats/enable")
    assert r.status_code == 200 and r.json()["plugin"]["enabled"] is True
    r = c.post("/api/plugins/chapter_stats/disable")
    assert r.status_code == 200 and r.json()["plugin"]["enabled"] is False
    assert c.post("/api/plugins/nope/enable").status_code == 404
    assert c.post("/api/plugins/..%2Fevil/enable").status_code in (400, 404, 405)
    assert c.post("/api/plugins/reload").status_code == 200

    _write_plugin(pdir, "bad_hook", ["chapter.nope"], "def register(api): pass\n")
    assert c.post("/api/plugins/bad_hook/enable").status_code == 400

    # 项目结果只读接口
    r = c.post("/api/projects", json={"name": "plug-api", "title": "插件接口测试"})
    assert r.status_code in (200, 201), r.text
    proj = tmp_path / "plug-api"
    (proj / "story").mkdir(parents=True, exist_ok=True)
    plugins.set_enabled("chapter_stats", True)
    plugins.fire("chapter.after_commit", {
        "project": "plug-api", "project_dir": str(proj), "chapter": 1, "title": "第一章",
        "text": "林川把表锁进抽屉，雨还在下。", "summary": "x", "review_score": 8,
    })
    r = c.get("/api/projects/plug-api/plugin-results")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 1 and body["items"][0]["plugin_id"] == "chapter_stats"
    assert body["items"][0]["metrics"]["汉字数"] > 0
    assert c.get("/api/projects/no-such-book/plugin-results").status_code == 404
