# -*- coding: utf-8 -*-
"""线路入职考试：判卷逻辑的回归测试（不联网）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import model_probe


def test_analyze_good_answer():
    txt = ("雪没到膝盖，他每走一步都要先把脚拔出来。走到第三棵歪脖子松树底下，"
           "他停住了。那串脚印比他的脚短半个指头，边缘整齐，踩下去的时候雪还是软的，"
           "现在已经被风吹硬了一层壳。他蹲下去，用拇指把脚印边缘的雪刮开，"
           "底下露出一道浅浅的横纹——不是兽爪，是鞋底的针脚。")
    r = model_probe.analyze(txt, "", 3200)
    assert r["flags"]["thinking_leak"] is False
    assert r["flags"]["code_fence"] is False
    assert r["flags"]["tail_note"] is False
    assert r["flags"]["empty"] is False


def test_analyze_detects_thinking_leak_and_fence():
    txt = "【构思分析】先想一下猎人的动机。\n```\n雪很厚。\n```\n（本章共 350 字）"
    r = model_probe.analyze(txt, "", 8000)
    assert r["flags"]["thinking_leak"] is True
    assert r["flags"]["code_fence"] is True
    assert r["flags"]["tail_note"] is True
    assert r["needs_disable_thinking"] is True


def test_analyze_detects_thinking_eats_output():
    r = model_probe.analyze("", "让我先分析一下题目……" * 20, 45000)
    assert r["flags"]["thinking_eats_output"] is True
    assert r["flags"]["empty"] is True
    assert r["needs_disable_thinking"] is True
    assert any("思考把正文吃光" in i for i in r["issues"])


def test_analyze_detects_preamble_and_short():
    r = model_probe.analyze("好的，以下是正文：\n雪很厚，他走了。", "", 2000)
    assert r["flags"]["preamble"] is True
    assert r["flags"]["too_short"] is True


def test_run_reports_missing_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(model_probe.llm, "_load_keys", lambda: {})
    r = model_probe.run(7, save=False)
    assert r["ok"] is False
    assert "没配齐" in r["error"]
