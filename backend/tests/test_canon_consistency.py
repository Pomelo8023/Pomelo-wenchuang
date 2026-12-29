# -*- coding: utf-8 -*-
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from engine import canon_consistency as cc


def _ancient(**kw):
    base = {
        "era": "上古神话时代", "era_label": "现代都市", "genre": "都市重生智斗",
        "world_setting": "约公元前3000年，黄河流域，九黎部落靠狩猎采集为生，盐铁粮食是硬通货。",
        "protagonist": "苏牧", "protagonist_name": "苏牧",
        "tags": ["重生", "智斗", "部落争霸", "种田"],
        "must_include": ["燧石"], "forbidden_words": ["手机", "电脑"],
        "words_min": 1900, "words_max": 2100,
    }
    base.update(kw)
    return base


def test_era_conflict_flagged():
    r = cc.check(_ancient())
    assert not r["ok"]
    assert any(e["code"] == "ERA_CONFLICT" for e in r["errors"])


def test_repair_fixes_label_and_genre():
    r = cc.repair(_ancient())
    assert r["changes"]
    fixed = cc.check(r["canon"])
    assert fixed["ok"], fixed["errors"]
    assert r["canon"]["era_label"] == "上古部落时代"
    assert "都市" not in r["canon"]["genre"]


def test_modern_book_passes():
    canon = {
        "era": "现代都市", "era_label": "现代都市", "genre": "都市悬疑",
        "world_setting": "2024年的沿海城市，主角是个刚入职的刑警。",
        "protagonist": "林深", "protagonist_name": "林深",
        "tags": ["悬疑"], "must_include": ["案卷"], "forbidden_words": ["灵力"],
        "words_min": 2000, "words_max": 2400,
    }
    assert cc.check(canon)["ok"]


def test_must_include_clash():
    r = cc.check(_ancient(must_include=["手机"]))
    assert any(e["code"] == "MUST_FORBIDDEN_CLASH" for e in r["errors"])


def test_no_protagonist():
    r = cc.check(_ancient(protagonist="", protagonist_name=""))
    assert any(e["code"] == "NO_PROTAGONIST" for e in r["errors"])


def test_words_range_reversed():
    r = cc.check(_ancient(words_min=2400, words_max=2000))
    assert any(e["code"] == "WORDS_RANGE" for e in r["errors"])


def test_scan_text_counts_modern_words():
    s = cc.scan_text("他掏出手机打电话，公司门口停着汽车。", _ancient())
    assert s["count"] >= 3
    assert s["hits"]


def test_outline_anachronism():
    r = cc.check(_ancient(outline="主角创业融资，公司上市。"))
    assert any(e["code"] == "OUTLINE_ANACHRONISM" for e in r["errors"])
