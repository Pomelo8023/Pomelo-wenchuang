# -*- coding: utf-8 -*-
"""输出契约层：剥思考段、拆围栏、去废话，别把正文改坏。"""
from engine import output_contract as oc

BODY = """“账，对不上。”
老周把算盘往桌上一推，珠子哗啦散了半边。

“哪儿对不上？”我伸手去翻账本。
他不说话，只把那张红头文件按在桌上，指尖点着第三行。
"""


def test_strip_thinking_block():
    raw = "<thinking>先判断年代：1977 年，不能出现手机。</thinking>\n" + BODY
    assert oc.clean(raw).startswith("“账，对不上。”")


def test_strip_reasoning_titled_section():
    raw = "思考过程：这一章要写账目冲突，节奏快一点。\n\n" + BODY
    assert "思考过程" not in oc.clean(raw)
    assert "账，对不上" in oc.clean(raw)


def test_strip_code_fence():
    raw = "```markdown\n" + BODY + "```"
    out = oc.clean(raw)
    assert not out.startswith("```")
    assert out.endswith("第三行。")


def test_strip_preamble():
    raw = "好的，以下是第 58 章的正文：\n" + BODY
    out = oc.clean(raw)
    assert out.startswith("“账，对不上。”")


def test_strip_wordcount_tail():
    raw = BODY + "\n（本章 2013 字，符合 1900–2100 字要求）"
    out = oc.clean(raw)
    assert "2013" not in out
    assert out.endswith("第三行。")


def test_json_not_broken():
    raw = '好的，以下是结果：\n```json\n{"title": "账目惊魂", "events": ["对账"]}\n```'
    data = oc.extract_json(raw)
    assert data == {"title": "账目惊魂", "events": ["对账"]}
    # 清洗后的 JSON 仍可解析
    import json
    assert json.loads(oc.clean('```json\n{"a": 1}\n```')) == {"a": 1}


def test_clean_text_is_untouched():
    assert oc.is_clean(BODY)
    assert oc.clean(BODY) == BODY.strip()


def test_body_with_blank_prefix_survives():
    raw = "我明白了。\n" + BODY
    assert oc.clean(raw).startswith("我明白了。")


def test_strip_planning_heading_block():
    """实测 agnes-3.0-flash 会先输出"**【构思分析】**"再写正文。"""
    raw = ("**【构思分析】**\n"
           "设定在1977年，公社食堂是大锅饭的中心。\n"
           "情节上不直接点破贪污，而是通过细微观察。\n\n"
           "---\n" + BODY)
    out = oc.clean(raw)
    assert "构思" not in out and "设定在1977" not in out
    assert out.startswith("“账，对不上。”")
