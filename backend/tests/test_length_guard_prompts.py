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


def test_short_chapter_expands_one_block_instead_of_whole_chapter():
    """偏短只局部扩写一段并替换该段，不再重发整章/让模型重写整章。"""
    calls = []

    def fake_chat(messages, **kw):
        calls.append(messages[0]["content"] + "\n" + messages[1]["content"])
        return "李响把收音机摆到桌上，拧开背板检查线圈。" * 20

    res = lg.fix("李响修收音机。" * 15, 300, 500, fake_chat, chapter=1,
                 passes=2, context="测试")
    assert res["fixed"]
    assert calls and all("接着上文往下写" not in c for c in calls)
    assert all("把这一段写厚" in c for c in calls)
    assert all("不要输出其他段落" in c for c in calls)


def test_fix_clean_applies_before_validate():
    body = "李响把收音机摆上木桌，袖口擦了擦灰。院子里铁锹响了一声。"
    long_draft = "\n\n".join([body] * 12)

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

def test_trim_too_many_selected_is_clamped_to_subset():
    """模型一次挑太多句时，程序从已选编号里取子集，不判废重试也不重写整章。"""
    src = "\n\n".join(f"第{i:02d}句" + "字" * 96 + "。" for i in range(1, 25))
    assert lg.count(src) == 2424

    def fake_chat(messages, **kw):
        return "[" + ",".join(str(i) for i in range(1, 25)) + "]"

    res = lg._trim_by_ids(fake_chat, src, 1800, 2200, 1, cut_min=240, cut_max=360)
    new, ok, why = res
    assert ok, why
    assert 1800 <= lg.count(new) <= 2200
    # 只删了模型选中的句子，且删掉 2–4 句（每句 100 字）
    removed = 24 - len([p for p in new.split("\n\n") if p.strip()])
    assert 2 <= removed <= 4


def test_severely_short_default_passes_still_expands_locally():
    """明显偏短（<下限72%）也走局部扩写，不能直接返回让外层整章重写。"""
    calls = []

    def fake_chat(messages, **kw):
        calls.append(messages[0]["content"])
        return "李响把收音机摆到桌上，拧开背板检查线圈，手指顺着铜线一点点找断点。" * 32

    res = lg.fix("李响修收音机。" * 15, 1000, 1400, fake_chat, chapter=1, context="测试")
    assert calls, "默认 passes 也应当尝试局部扩写"
    assert res["fixed"]


def test_final_gate_length_is_warning_not_blocking():
    """字数偏差只记警告，不再作为落库拒收项。"""
    from engine import final_gate as fg

    r = fg.check("他走了。" * 20, 100, 2000)
    assert r["ok"] is True, r["problems"]
    assert any("字数" in w for w in r["warnings"])


def test_trim_only_sends_candidate_paragraphs_not_whole_chapter():
    """精简提示只带候选段落（≤约 1200 字），不把整章句子清单全发出去。"""
    paras = []
    for i in range(1, 11):
        # 每段约 190 字（多句），带各自专属标记
        paras.append(f"段{i:02d}专属标记" + "描写内容。" * 36)
    src = "\n\n".join(paras)
    seen = {}

    def fake_chat(messages, **kw):
        seen["user"] = messages[1]["content"]
        return "[" + ",".join(str(i) for i in range(1, 60)) + "]"

    new, ok, why = lg._trim_by_ids(fake_chat, src, 1450, 1750, 1, cut_min=80, cut_max=180)
    assert ok, why
    prompt = seen["user"]
    included = sum(1 for i in range(1, 11) if f"段{i:02d}专属标记" in prompt)
    assert included <= 6, f"候选段落过多：{included}"
    assert len(prompt) < len(src) + 500


def test_expand_only_sends_chosen_paragraph_and_neighbors():
    """局部扩写只发选中的段落和前后各 100 字衔接，不把全文都发出去。"""
    paras = [f"第{i}段开头" + "普通叙述内容。" * 28 + f"第{i}段结尾" for i in range(1, 6)]
    src = "\n\n".join(paras)
    seen = {}

    def fake_chat(messages, **kw):
        seen["prompt"] = messages[1]["content"]
        return "李响把收音机摆到桌上，拧开背板检查线圈，手指顺着铜线一点点找断点。" * 22

    lo = lg.count(src) + 300
    hi = lg.count(src) + 900
    new, ok, why = lg._expand(fake_chat, src, lo, hi, 1, context="测试")
    assert ok, why
    prompt = seen["prompt"]
    # 只应出现被选段的完整正文 + 相邻段的短衔接，不应出现所有 5 段的完整正文
    assert "不要输出其他段落" in prompt
    assert len(prompt) < len(src) + 700
    # 未被选中的段落原样保留：新旧文本里都应能找到其余 4 段完整内容
    kept_old = [p for p in src.split("\n\n") if p in prompt]
    assert len(kept_old) <= 1
    unchanged = [p for p in src.split("\n\n") if p in new]
    assert len(unchanged) == 4
    assert lg.count(new) > lg.count(src)
