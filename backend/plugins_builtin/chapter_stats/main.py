# -*- coding: utf-8 -*-
"""示例插件：章节统计（纯本地，不调用模型，只读正文，不改主线）。

把它当模板：复制本目录到 plugins/<新id>/，改 plugin.json 的 id/name/hooks，
在 main.py 里写自己的逻辑即可。返回值建议带 title / summary / metrics / items，
「插件」页会通用渲染。
"""
import re
from collections import Counter

_STOP = set("的了是在我不有这个们中来到时上大为和就以可而但也都将会与着被把让给向从对及之其很更最又还只才便却再已曾能要想说道看听走回")


def register(api):
    api.on("chapter.after_commit", on_chapter_after_commit)
    api.on("book.completed", on_book_completed)


def on_chapter_after_commit(ctx):
    text = str(ctx.get("text") or "")
    if not text.strip():
        return None
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    sentences = [s.strip() for s in re.split(r"[。！？!?…]+", text) if s.strip()]
    words = len(re.findall(r"[\u4e00-\u9fff]", text))
    dialogue = len(re.findall(r"[\u201c\u201d\"「」]", text)) // 2
    avg = round(words / max(len(sentences), 1), 1)
    grams = Counter(re.findall(r"[\u4e00-\u9fff]{2}", text))
    top = [(w, n) for w, n in grams.most_common(40)
           if n >= 2 and not any(ch in _STOP for ch in w)][:5]
    summary = f"本章 {words} 个汉字，{len(paras)} 段，{len(sentences)} 句，对话引号 {dialogue} 处"
    return {
        "title": "章节统计",
        "summary": summary,
        "metrics": {
            "汉字数": words,
            "段落数": len(paras),
            "句数": len(sentences),
            "平均句长": avg,
            "对话引号": dialogue,
        },
        "items": [f"高频词：{w} ×{n}" for w, n in top],
    }


def on_book_completed(ctx):
    return {
        "title": "全书统计",
        "summary": f"全书 {int(ctx.get('chapters') or 0)} 章已生成；可继续在「插件运行结果」里回看每章统计。",
        "metrics": {"章数": int(ctx.get("chapters") or 0)},
        "items": [],
    }
