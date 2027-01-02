# -*- coding: utf-8 -*-
"""第 3 章质量门：Mock LLM 全链路、黄金集 Mock 回归、每章生产报告、移动端冒烟入口。"""
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

import config
from database import crud
from engine import mock_llm, production_report, golden


def test_mock_llm_full_chain_commits_truth_backup_and_report(tmp_path):
    root = tmp_path / "mock_root"
    r = mock_llm.run_mock_chain(root, name="mockbook")
    assert r["ok"] is True
    assert r["progress"]["status"] == "completed"
    assert len(r["chapters"]) == 1
    ch = r["chapters"][0]
    assert ch["chapter"] == 1 and ch["title"] == "旧账本的编号"
    assert ch["word_count"] >= 1600
    assert r["call_count"] >= 5
    # 所有请求都走本地 Mock 会话，没有再打真实网络
    assert all(str(c.get("url", "")).startswith("http://mock.local") for c in r["calls"])
    # Truth 单一事实源 + 设定回执 + 备份 + 导出都真实落盘
    assert r["truth_characters"] >= 1
    assert r["truth_diff"] and int(r["truth_diff"].get("chapter")) == 1
    assert int((r["truth_diff"].get("counts") or {}).get("total") or 0) >= 1
    assert r["backup_latest"] is True
    assert r["export_exists"] is True

    rep = r["report"]
    assert rep and rep["chapter"] == 1
    assert rep["status"] in ("ok", "warn")
    assert rep["acceptance"]["pass"] is True
    assert rep["acceptance"]["score"] >= 10 and rep["acceptance"]["total"] == 11
    assert rep["scores"]["review"] == 8.0
    assert rep["tokens"]["total"] > 0 and rep["tokens"]["calls"] >= 5
    assert rep["tokens"]["estimated_calls"] == 0
    assert any(s["stage"] == "writing" for s in rep["tokens"]["by_stage"])
    assert rep["truth"]["diff"] and rep["truth"]["confirmed"] is False
    assert rep["backup"]["has_latest_bundle"] is True
    assert rep["meta"]["words"] == ch["word_count"]


def test_golden_set_mock_regression_is_offline_and_stable(tmp_path, monkeypatch):
    root = tmp_path / "golden_root"
    r = mock_llm.run_mock_chain(root, name="goldenbook")
    assert r["ok"] is True
    monkeypatch.setattr(config, "PROJECTS_DIR", root)
    b = golden.build("goldenbook", n=4)
    assert b["ok"] is True and b["items"] >= 1
    res = golden.run_mock("goldenbook", limit=1)
    assert res["ok"] is True
    assert res["mode"] == "mock"
    assert res["mock_calls"] >= 1
    assert res["total"] == 1 and res["passed"] == 1
    row = res["rows"][0]
    assert row["acceptance_pass"] is True and row["fails"] == []
    assert row["words"] >= 1600
    assert res["avg_acceptance"] == 100.0
    saved = golden.load("goldenbook")
    assert saved["runs"] and saved["runs"][-1].get("mode") == "mock"


def test_production_report_api_and_missing_chapter(tmp_path, monkeypatch):
    # conftest 已把 main.PROJECTS_DIR 指到 tmp_path；项目直接落在 tmp_path 下，隔离且与中间件一致
    root = tmp_path
    r = mock_llm.run_mock_chain(root, name="apibook")
    assert r["ok"] is True
    monkeypatch.setattr(config, "PROJECTS_DIR", root)
    from fastapi.testclient import TestClient
    import main
    client = TestClient(main.app)
    resp = client.get("/api/projects/apibook/chapters/1/report")
    assert resp.status_code == 200
    data = resp.json()
    assert data["chapter"] == 1 and data["ok"] is True
    assert data["acceptance"]["total"] == 11
    assert data["tokens"]["calls"] >= 5
    assert data["truth"]["diff"]["chapter"] == 1
    miss = client.get("/api/projects/apibook/chapters/99/report")
    assert miss.status_code == 404


def test_production_report_maps_blocking_warnings_and_truth_drops(tmp_path):
    pdir = tmp_path / "blockedbook"
    (pdir / "story" / "state").mkdir(parents=True)
    db = pdir / "story.db"
    crud.init_db(db)
    conn = sqlite3.connect(str(db))
    try:
        commit = {
            "acceptance": {"pass": False, "score": 7, "total": 11,
                           "dims": [{"key": "ending", "label": "章末钩子", "ok": False, "value": "无"},
                                    {"key": "opening", "label": "开场钩子", "ok": True, "value": "有对话"}],
                           "hard_fail": []},
            "review_report": {"ok": False, "blocking": [{"code": "final_gate", "message": "字数 900 低于下限 1620"}],
                              "warnings": ["成品验收未过（7/11）"], "findings": {"banned_hits": ["系统"]}},
            "truth_record": {"counts": {"characters": 0, "events": 0, "dropped": 1}, "dropped": ["无证据事实"]},
        }
        conn.execute(
            "INSERT INTO chapters (chapter,title,content,summary,word_count,review_score,commit_json,created_at) "
            "VALUES (1,?,?,?,?,?,?,?)",
            ("试章", "正文" * 500, "摘要", 1000, 5.0, json.dumps(commit, ensure_ascii=False), "2027-01-02 10:00:00"),
        )
        conn.execute(
            "INSERT INTO token_usage (chapter,input_tokens,output_tokens,total_tokens,calls,estimated_calls,detail_json,created_at) "
            "VALUES (1,1000,500,1500,4,1,?,?)",
            (json.dumps({"by_stage": {"writing": {"calls": 1, "total_tokens": 900}}, "cached_tokens": 200}), "2027-01-02 10:01:00"),
        )
        conn.commit()
    finally:
        conn.close()

    rep = production_report.build(pdir, 1)
    assert rep is not None
    assert rep["status"] == "blocked"
    assert rep["acceptance"]["pass"] is False
    assert rep["acceptance"]["fails"][0]["label"] == "章末钩子"
    joined = "；".join(rep["warnings"])
    assert "字数 900 低于下限 1620" in joined
    assert "Truth 证据核验丢弃 1 项" in joined
    assert any("估算" in n for n in rep["notes"])
    assert rep["tokens"]["cached_tokens"] == 200
    assert production_report.build(pdir, 2) is None


def test_mobile_e2e_smoke_optional():
    if os.environ.get("POMELO_E2E") != "1":
        pytest.skip("设置 POMELO_E2E=1 运行移动端 Playwright 冒烟（python3 backend/tools/e2e_smoke.py）")
    tools_dir = Path(__file__).resolve().parents[1] / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import e2e_smoke
    if not e2e_smoke._find_chromium():
        pytest.skip("本机没有可用 Chromium")
    res = e2e_smoke.run_smoke()
    assert res["ok"] is True, res
