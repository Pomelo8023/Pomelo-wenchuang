# -*- coding: utf-8 -*-
"""改稿提示词与净化回调的结构性回归测试。

背景：
1. 精简/扩写提示词曾经只写了字数要求、没把章节原文塞进 prompt，模型收到的是
   “请提供原文”，换模型后表现为“精简没删动”并把整稿判废重写；
2. 改稿稿子里顺手带进时代违和词时，先净化再校验，不整份丢弃。
"""
from engine import length_guard as lg


def test_trim_prompt_contains_source_text():
    src = "李响把收音机摆上木桌，用袖口擦了擦外壳的灰。\n\n" * 20
    prompt = lg._trim_prompt(src, 100, 200, 3, "主角李响，1977年")
    assert src[:80] in prompt
    assert "第3章原文开始" in prompt


def test_expand_prompt_contains_source_text():
    src = "李响低头拧着收音机的旋钮。\n\n" * 5
    prompt = lg._expand_prompt(src, 300, 500, 2, "主角李响")
    assert src[:60] in prompt
    assert "第2章原文开始" in prompt


def test_fix_clean_applies_before_validate():
    body = "李响把收音机摆上木桌，袖口擦了擦灰。院子里铁锹响了一声。"
    long_draft = "\n\n".join([body] * 16)

    def fake_chat(messages, **kw):
        # 选句精简：每次挑前 3 句删（模型只输出 JSON 编号，不重写正文）
        return "[1, 2, 3]"

    seen = {}

    def validate(t):
        seen["text"] = t
        return {"ok": True, "problems": []}

    res = lg.fix(long_draft, 200, 280, fake_chat, chapter=1, passes=0,
                 context="test", validate=validate)
    assert res["before"] > 280
    assert res["after"] <= 280
    assert res["after"] >= 200
    assert "李响" in res["text"]
    assert "李响" in seen.get("text", "")