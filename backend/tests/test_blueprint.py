# -*- coding: utf-8 -*-
"""图纸校验 / 人物归一 / 道具去重：这三条是"空心书"和"人物分裂"的闸门。"""
from engine import blueprint as bp
from engine import character_guard as cg
from engine import motif_guard as mg


def _good_canon():
    return {
        "title": "重返一九七七", "protagonist": "陈岩", "world": "1977 年北方公社",
        "villain": "公社主任", "gold_finger": "四十年记忆",
        "chapters": 100,
        "outline": {"events": [
            {"no": 1, "chapter_range": "1-5", "title": "账目出错", "summary": "陈岩发现公社账目短缺三十七块六，被主任警告。"},
            {"no": 2, "chapter_range": "6-12", "title": "第一次倒腾", "summary": "陈岩用粮票换化肥，第一次赚到差价。"},
            {"no": 3, "chapter_range": "13-20", "title": "被举报", "summary": "同行举报投机倒把，陈岩被带走问话。"},
        ]},
    }


def _hollow_canon():
    c = _good_canon()
    c.update({"title": "", "protagonist": "", "world": ""})
    c["outline"] = {"events": [
        {"no": i, "chapter_range": f"{i}-100", "title": f"主线事件{i}", "summary": "推进主线"}
        for i in range(1, 6)
    ]}
    return c


def test_good_canon_passes():
    r = bp.check(_good_canon())
    assert r["ok"] is True, r["blockers"]


def test_hollow_canon_blocked():
    r = bp.check(_hollow_canon())
    assert r["ok"] is False
    text = "；".join(r["blockers"])
    assert "书名" in text and "主角" in text and "世界观" in text
    assert "占位" in text or "倒着" in text


def test_placeholder_outline_only_blocked():
    c = _good_canon()
    c["outline"] = {"events": [{"title": "主线事件1", "summary": "推进主线", "chapter_range": "1-5"}]}
    r = bp.check(c)
    assert r["ok"] is False


def test_duplicate_outline_blocked():
    c = _good_canon()
    c["outline"] = {"events": [
        {"title": f"事件{i}", "summary": "陈岩在公社食堂和人吵架。", "chapter_range": f"{i}-{i+3}"}
        for i in range(1, 8)
    ]}
    r = bp.check(c)
    assert r["ok"] is False
    assert any("重复" in b for b in r["blockers"])


def test_character_title_merges_into_fullname():
    chars = [{"name": "赵总", "first": 1, "last": 1, "state": "傲慢", "aliases": []}]
    e, why = cg.find_match("赵天霸", chars)
    assert e is chars[0] and why == "职务称呼"
    cg.absorb(e, "赵天霸", 2, "被激怒")
    assert e["name"] == "赵天霸"
    assert "赵总" in e["aliases"]
    assert e["last"] == 2


def test_two_title_names_not_merged():
    chars = [{"name": "王总", "aliases": []}]
    e, _ = cg.find_match("王经理", chars)
    assert e is None


def test_collapse_merges_existing_split():
    chars = [
        {"name": "赵总", "aliases": [], "first": 1, "last": 1},
        {"name": "赵天霸", "aliases": [], "first": 2, "last": 2},
        {"name": "苏婉", "aliases": [], "first": 1, "last": 3},
    ]
    out, logs = cg.collapse(chars)
    names = [c["name"] for c in out]
    assert "赵天霸" in names and "赵总" not in names
    assert "苏婉" in names
    assert logs


def test_motif_scan_flags_repeated_prop():
    prev = ["他端起咖啡。咖啡凉了。手机响了。"]
    new = "咖啡杯摔在桌上。他又倒了杯咖啡。苏婉送来咖啡。"
    r = mg.scan(new, prev)
    words = [x["word"] for x in r["props"]]
    assert "咖啡" in words
    assert mg.hint(r)


def test_motif_clean_text():
    r = mg.scan("他推开木门，院子里堆着刚收的玉米。", ["她在灯下缝衣服。"])
    assert r["clean"] is True
    assert mg.hint(r) == ""
