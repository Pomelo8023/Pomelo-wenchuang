# -*- coding: utf-8 -*-
"""图纸校验：没图纸不许开工。

上一本书的教训：title/protagonist/world 全空、大纲是"主线事件N / 推进主线"，
引擎照样开写，模型只能靠题材默认值即兴，三章一个模子。
这里在开写前把这种"空心书"拦下来，并给出具体的补哪一项。
"""
import re

PLACEHOLDER_TITLE = re.compile(r"^主线事件\s*\d+$")
PLACEHOLDER_SUMMARY = {"推进主线", "推进剧情", "待定", "略", "同上", "…", "..."}
RANGE_RE = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")


def _event_range(ev):
    if not isinstance(ev, dict):
        return None
    r = str(ev.get("chapter_range") or ev.get("chapters") or "").strip()
    m = RANGE_RE.match(r)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def event_is_real(ev) -> bool:
    if not isinstance(ev, dict):
        return False
    title = str(ev.get("title") or "").strip()
    summary = str(ev.get("summary") or "").strip()
    if not title or PLACEHOLDER_TITLE.match(title):
        return False
    if summary in PLACEHOLDER_SUMMARY or len(summary) < 6:
        return False
    rg = _event_range(ev)
    if rg and rg[0] > rg[1]:
        return False
    return True


def check(canon: dict) -> dict:
    """返回 {ok, blockers, warnings, stats}；blockers 非空就不许开写。"""
    canon = canon or {}
    blockers, warnings = [], []

    # 字段名在历史版本里换过：world / world_setting / worldview / setting，
    # protagonist / protagonist_name。只要有一个非空就算填了，别拿旧字段名把书拦死。
    def _first(*keys):
        for k in keys:
            v = str(canon.get(k) or "").strip()
            if v:
                return v
        return ""

    for label, keys in (
        ("书名", ("title", "book_title")),
        ("主角", ("protagonist", "protagonist_name")),
        ("世界观", ("world", "world_setting", "worldview", "setting", "world_building")),
    ):
        if not _first(*keys):
            blockers.append(f"{label}没填")

    # 大纲有两种历史形态：结构化 {"events":[...]} 和整段文字（手写的卷/幕梗概）。
    # 整段文字也算有图纸，别把能写的书拦死；只是提醒节拍会更粗。
    outline = canon.get("outline") or {}
    text_outline = ""
    if isinstance(outline, str):
        text_outline = outline.strip()
        outline = {}
    elif not isinstance(outline, dict):
        outline = {}
    raw_events = outline.get("events") or []
    events = [e for e in raw_events if isinstance(e, dict)]
    # 老版本把分章梗概存在顶层 chapter_outline 里，也认
    if not events:
        co = canon.get("chapter_outline")
        if isinstance(co, list):
            events = [e for e in co if isinstance(e, dict)]
    stats = {"events": len(events), "real": 0, "duplicated": 0}

    if not events:
        if len(text_outline) >= 40:
            warnings.append("大纲是整段文字、没有分章事件：不影响开写，但节拍与伏笔会更粗")
        else:
            blockers.append("没有大纲事件（点“AI 生成大纲”或手写分章梗概）")
    else:
        real = [e for e in events if event_is_real(e)]
        stats["real"] = len(real)
        bad_range = [e for e in events if (_event_range(e) or (0, 0))[0] > (_event_range(e) or (0, 0))[1]]
        if bad_range:
            blockers.append(f"{len(bad_range)} 条大纲的章节区间是倒着的（如 101-100）")
        if not real:
            blockers.append("大纲全是占位内容（主线事件N / 推进主线），模型没有可写的东西")
        else:
            sums = [str(e.get("summary") or "").strip() for e in real]
            dup = len(sums) - len(set(sums))
            stats["duplicated"] = dup
            if len(real) >= 5 and dup >= len(real) // 2:
                blockers.append(f"大纲 {len(real)} 条里有 {dup} 条梗概重复，等于没大纲")
            # 覆盖度：总章数远大于事件覆盖的章数
            covered = 0
            for e in real:
                rg = _event_range(e)
                if rg:
                    covered += max(0, rg[1] - rg[0] + 1)
            total = int(canon.get("chapters") or 0) or 0
            if total and covered and covered < total * 0.5:
                warnings.append(f"大纲只覆盖约 {covered}/{total} 章，后面会没图纸")

    for key, label in (("villain", "反派"), ("gold_finger", "金手指/核心优势")):
        if not str(canon.get(key) or "").strip():
            warnings.append(f"{label}没填，冲突会没有对手盘")

    return {"ok": not blockers, "blockers": blockers, "warnings": warnings, "stats": stats}


def dedupe_events(events):
    """同梗概的事件只留第一条，返回 (新列表, 删除数)。"""
    seen, out = set(), []
    for e in events or []:
        key = str((e or {}).get("summary") or "").strip()
        if key and key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out, len(events or []) - len(out)
