# -*- coding: utf-8 -*-
"""输出契约层：把"会思考的模型"拉回"按格式交作业"。

推理模型（agnes-3.0-flash 这类）常见的四种不听话：
1. 把思考过程写进正文（<thinking>、思考过程：、"我先分析一下"）
2. 用 ``` 围栏包住正文或 JSON
3. 前面加一句"好的，以下是第 58 章："
4. 结尾补"（本章 2100 字，符合要求）""【完】"

这一层只做机械清洗，不改语义、不猜内容；洗不干净就原样返回，绝不吞正文。
"""
import json
import re

# 成对标签型思考段
_TAG_PAIRS = [
    (r"<thinking>.*?</thinking>", re.S),
    (r"<thought>.*?</thought>", re.S),
    (r"<reasoning>.*?</reasoning>", re.S),
    (r"<analysis>.*?</analysis>", re.S),
    (r"【思考】.*?【/思考】", re.S),
    (r"\[思考\].*?\[/思考\]", re.S),
    (r"<\|begin_of_thought\|>.*?<\|end_of_thought\|>", re.S),
]

# 无标签、以标题起头的思考段（实测模型会写"**【构思分析】**"这种）
_HEAD_LINE = re.compile(
    r"^[ \t]*(?:\*\*)?【?(?:构思分析|本章构思|构思|写作思路|本章思路|写作计划|剧情设计|人物设计|"
    r"段落设计|设计思路|思考过程|推理过程|分析过程|思路分析|让我想想|先分析一下|我先分析)】?(?:\*\*)?(?:\s*[：:][^\n]*)?[ \t]*$",
    re.M,
)

# 思考段结束标记：正文真正开始的地方
_BODY_START = re.compile(r"^[ \t]*(?:正文|正\s*文|以下是正文|---+|第[0-9一二三四五六七八九十]+章)", re.M)

# 开场废话（只删第一行、且必须带冒号或"以下是"）
_PREAMBLE = re.compile(
    r"^[ \t]*(?:\*\*)?(?:好的|好|明白|了解|收到|没问题)[^\n]{0,40}?"
    r"(?:以下是|下面是|我来|这就)[^\n]{0,60}?[：:]\s*\n?",
)

# 结尾元信息
_TAIL = re.compile(
    r"\n?[ \t]*(?:[（(]\s*(?:本章|全文|以上)?\s*(?:共)?\s*\d+\s*字[^)）]*[)）]|【完】|（完）|\(完\)|全文完)\s*$"
)

_FENCE = re.compile(r"^[ \t]*```[a-zA-Z0-9+-]*[ \t]*\n?|\n?[ \t]*```[ \t]*$")


def strip_reasoning(text: str) -> str:
    if not text:
        return ""
    out = text
    for pat, flags in _TAG_PAIRS:
        out = re.sub(pat, "", out, flags=flags)
    # 标题起头的思考段：删到"正文真正开始"处（正文/---/第X章），找不到就删到空行
    m = _HEAD_LINE.search(out)
    while m:
        start, rest = m.start(), out[m.end():]
        b = _BODY_START.search(rest)
        if b:
            out = out[:start] + rest[b.start():]
        else:
            end = rest.find("\n\n")
            out = out[:start] + (rest[end + 2:] if end >= 0 else "")
        m = _HEAD_LINE.search(out)
    return out


def strip_fence(text: str) -> str:
    if not text:
        return ""
    t = text.strip()
    if t.startswith("```") and t.count("```") >= 2:
        t = _FENCE.sub("", t, count=2 if t.endswith("```") else 1).strip()
    return t


def strip_preamble(text: str) -> str:
    if not text:
        return ""
    # 只处理开头 3 行以内，避免误删正文里的"我明白了"
    head, sep, tail = text.partition("\n")
    m = _PREAMBLE.match(head + (sep + tail if sep else ""))
    if m and len(m.group(0)) < 120:
        return text[m.end():].lstrip()
    return text


def strip_tail(text: str) -> str:
    return _TAIL.sub("", text or "").rstrip()


def clean(text: str) -> str:
    """通用清洗：任何模型的输出都过一遍，顺序很重要（先剥壳再修边）。"""
    if not text:
        return ""
    t = strip_reasoning(text)
    t = strip_fence(t)
    t = re.sub(r"^[ \t]*-{3,}[ \t]*\n", "", t)
    t = strip_preamble(t)
    t = strip_tail(t)
    return t.strip()


def extract_json(text: str):
    """从夹了废话/围栏的输出里抠出第一个完整 JSON 对象；失败返回 None。"""
    if not text:
        return None
    t = strip_fence(strip_reasoning(text))
    for m in re.finditer(r"\{", t):
        depth, in_str, esc = 0, False, False
        for i in range(m.start(), len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[m.start():i + 1])
                    except Exception:
                        break
    return None


def looks_like_json(text: str) -> bool:
    t = (text or "").lstrip()
    return t.startswith("{") or t.startswith("[")


def is_clean(text: str) -> bool:
    """给测试和日志用：判断一段输出是否还需要清洗。"""
    return clean(text) == (text or "").strip()
