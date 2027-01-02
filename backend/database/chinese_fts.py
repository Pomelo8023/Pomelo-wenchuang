# -*- coding: utf-8 -*-
"""中文友好的 FTS5 辅助：把文本切成连续二元组，写入 FTS5 的 unicode61 索引。

为什么需要：SQLite 默认 FTS5 分词器会把一整段连续中文当成一个 token，
MATCH 查询一个普通中文词几乎永远不命中，实际只能回退 LIKE 全表扫描。
二元组索引无需任何第三方分词库，中文 2 字及以上的词都能按短语命中。
"""
import re

_RUN_RE = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def _runs(text) -> list[str]:
    return [r.lower() for r in _RUN_RE.findall(str(text or ""))]


def bigram_text(text) -> str:
    """把原文转成空格分隔的二元组 token 串，供 FTS5 建立索引。"""
    out = []
    for run in _runs(text):
        if len(run) < 2:
            continue
        out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return " ".join(out)


def bigram_match_query(keyword) -> str:
    """把查询词转成 FTS5 MATCH 表达式；词内二元组用短语匹配，多个词用 AND。"""
    phrases = []
    for run in _runs(keyword):
        if len(run) < 2:
            continue
        grams = [run[i:i + 2] for i in range(len(run) - 1)]
        phrases.append('"' + " ".join(grams) + '"')
    return " AND ".join(phrases)
