# -*- coding: utf-8 -*-
"""套话/句式复读定向修改：只改问题段，改完必须真的变少才采用。"""
from engine import rewrite


def _draft():
    p1 = "李响站在小作坊中央，眼中闪过一丝坚定，眼中闪过一丝犹豫，眼中闪过一丝无奈，眼中闪过一丝喜悦。"
    p2 = "队长蹲在门槛上抽旱烟，烟雾在屋檐下散开。院子里的鸡扑棱着翅膀跳上枣树，抖落两片黄叶。"
    return p1 + "\n\n" + p2


def test_soften_phrases_only_touches_hit_paragraph(monkeypatch):
    def fake_chat(**kw):
        return "李响站在小作坊中央，攥紧了手里的螺丝刀。他盯着那台拆到一半的收音机，喉结动了动，终于开口。"

    monkeypatch.setattr(rewrite.llm, "chat", fake_chat)
    d = _draft()
    r = rewrite.soften_phrases("测试本", d, ["眼中闪过一丝"], limit=3)
    assert r["changed"] == 1
    assert "眼中闪过一丝" not in r["draft"]
    assert "队长蹲在门槛上抽旱烟" in r["draft"]


def test_soften_phrases_rejects_no_reduction(monkeypatch):
    def fake_chat(**kw):
        # 字数够、但套话一点没少：不能采用
        return "李响站在小作坊中央，眼中闪过一丝坚定，眼中闪过一丝犹豫，眼中闪过一丝无奈，眼中闪过一丝喜悦。"

    monkeypatch.setattr(rewrite.llm, "chat", fake_chat)
    d = _draft()
    r = rewrite.soften_phrases("测试本", d, ["眼中闪过一丝"], limit=3)
    assert r["changed"] == 0
    assert r["draft"] == d