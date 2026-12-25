# -*- coding: utf-8 -*-
"""句式体检：不花模型，纯统计，几毫秒出结果。

看四件事：
1. 节奏：连续三句长度接近 = 读起来像电报；句长曲线直接画出来
2. 用词：冷笑 / 瞳孔骤缩 / 缓缓 这类高频词计数，超阈值提示换写法
3. 结构：连续段落同一开头、超长段落（手机上滑不完）
4. 标点：感叹号、破折号、省略号的密度

输出 score(0-10) + 三个分项 + 问题清单 + 句长曲线，供前端直接渲染。
"""
import re

from engine.text_utils import split_paras as _paras

SENT_RE = re.compile(r'[^。！？…\n]+[。！？…]+[”"』」]?')

DIALOGUE_RE = re.compile(r'[“「][^”」]*[”」]')

# 网文里最容易变成口癖的词：超过阈值就提示换写法
CLICHE = [
    ("冷笑", "表情词"), ("嘴角", "表情词"), ("瞳孔", "表情词"), ("眼底", "表情词"),
    ("脸色一变", "表情词"), ("倒吸一口凉气", "表情词"), ("心中一凛", "表情词"),
    ("缓缓", "副词"), ("淡淡", "副词"), ("微微", "副词"), ("轻轻", "副词"),
    ("猛地", "副词"), ("顿时", "副词"), ("不由", "副词"), ("忍不住", "副词"),
    ("瞬间", "虚词"), ("仿佛", "虚词"), ("似乎", "虚词"), ("竟然", "虚词"),
]

LONG_PARA = 220


def _sentences(text):
    out = []
    for p in _paras(text):
        for m in SENT_RE.finditer(p):
            s = m.group(0).strip()
            if len(s) >= 4:
                out.append(s)
    return out


def _dialogue_ratio(text):
    total = len(re.sub(r'\s', '', text or ""))
    if not total:
        return 0.0
    chars = sum(len(m.group(0)) for m in DIALOGUE_RE.finditer(text or ""))
    return round(chars * 100.0 / total, 1)


def _flat_runs(lens, gap=3, min_len=6):
    """找连续三句以上长度接近的片段"""
    runs, i, n = [], 0, len(lens)
    while i < n:
        j = i + 1
        while j < n and abs(lens[j] - lens[j - 1]) <= gap:
            j += 1
        if j - i >= 3 and sum(lens[i:j]) / (j - i) >= min_len:
            runs.append((i, j))
        i = j if j > i + 1 else i + 1
    return runs


def scan(text: str) -> dict:
    text = text or ""
    paras = _paras(text)
    sents = _sentences(text)
    lens = [len(s) for s in sents]
    n = len(lens)
    issues = []

    if n < 5:
        return {"ok": False, "error": "正文太短，无法体检"}

    avg = sum(lens) / n
    std = (sum((x - avg) ** 2 for x in lens) / n) ** 0.5

    # 1. 节奏
    runs = _flat_runs(lens)
    rhythm = 10.0
    for a, b in runs[:6]:
        rhythm -= 1.1
        issues.append({
            "kind": "节奏", "level": "warn",
            "where": f"第{a + 1}–{b}句",
            "text": f"连续 {b - a} 句都在 {min(lens[a:b])}–{max(lens[a:b])} 字，读起来是一条平线",
            "hint": f"挑一句压到 6–8 字给结论，或拉长一句讲因果。示例句：{sents[a][:24]}…",
        })
    if std < 6:
        rhythm -= 1.2
        issues.append({"kind": "节奏", "level": "warn", "where": "全章",
                       "text": f"句长标准差 {std:.1f}，整体起伏偏小",
                       "hint": "长句讲关系、短句下判断，段末压一句短的定调"})
    rhythm = max(0.0, min(10.0, rhythm))

    # 2. 用词
    words = 10.0
    hits = []
    for w, kind in CLICHE:
        c = text.count(w)
        if c:
            hits.append((w, c, kind))
    hits.sort(key=lambda x: -x[1])
    for w, c, kind in hits:
        limit = max(3, round(n / 12))
        if c > limit:
            words -= 0.8
            issues.append({
                "kind": "用词", "level": "warn", "where": f"全书本章 {c} 次",
                "text": f"「{w}」出现 {c} 次（{kind}），超出本章建议上限 {limit}",
                "hint": "同义替换或直接删掉：表情靠动作，副词删一半通常更好",
            })
    words = max(0.0, min(10.0, words))

    # 3. 结构
    structure = 10.0
    openers = [p[:2] for p in paras if len(p) >= 2]
    for i in range(len(openers) - 2):
        if openers[i] == openers[i + 1] == openers[i + 2]:
            structure -= 1.0
            issues.append({"kind": "结构", "level": "warn", "where": f"第{i + 1}–{i + 3}段",
                           "text": f"连续三段都以「{openers[i]}」开头",
                           "hint": "换主语或换句式开头，别让读者预判下一段"})
            break
    for i, p in enumerate(paras):
        if len(p) > LONG_PARA:
            structure -= 0.6
            issues.append({"kind": "结构", "level": "warn", "where": f"第{i + 1}段",
                           "text": f"这一段 {len(p)} 字，手机上一屏放不下",
                           "hint": "在转折或动作切换处断开，长段是手机阅读的头号杀手"})
    structure = max(0.0, min(10.0, structure))

    # 4. 标点密度
    ex = text.count("！")
    dash = text.count("——") + text.count("--")
    ell = text.count("……")
    if ex and ex * 200 > len(text):
        issues.append({"kind": "标点", "level": "info", "where": "全章",
                       "text": f"感叹号 {ex} 个，密度偏高", "hint": "情绪靠内容，不靠标点堆"})
    if dash * 300 > len(text):
        issues.append({"kind": "标点", "level": "info", "where": "全章",
                       "text": f"破折号 {dash} 处，容易变成固定句式", "hint": "改用句号断开，节奏更干脆"})

    score = round(rhythm * 0.4 + words * 0.3 + structure * 0.3, 1)
    order = {"warn": 0, "info": 1}
    issues.sort(key=lambda x: order.get(x["level"], 2))

    return {
        "ok": True,
        "score": score,
        "components": {"rhythm": round(rhythm, 1), "words": round(words, 1),
                       "structure": round(structure, 1)},
        "metrics": {
            "sents": n, "paras": len(paras), "avg_len": round(avg, 1),
            "std": round(std, 1), "dialogue": _dialogue_ratio(text),
            "chars": len(text),
        },
        "curve": lens[:90],
        "issues": issues[:14],
    }
