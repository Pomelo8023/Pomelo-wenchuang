# -*- coding: utf-8 -*-
import sys, pathlib, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from engine import rulebook as rb
from engine import incidents as inc


def test_levels():
    assert rb.level_of("ERA_CONFLICT") == "auto_fix"
    assert rb.level_of("NO_PROTAGONIST") == "ask_human"
    assert rb.level_of("OFFTOPIC") == "auto_redo"
    assert rb.level_of("THIN_WORLD") == "warn"
    assert rb.level_of("NOT_A_RULE") == "ask_human"


def test_decide_split():
    fs = [{"code": "ERA_CONFLICT", "msg": "a"},
          {"code": "NO_PROTAGONIST", "msg": "b"},
          {"code": "THIN_WORLD", "msg": "c"}]
    d = rb.decide(fs)
    assert [f["code"] for f in d["auto_fix"]] == ["ERA_CONFLICT"]
    assert [f["code"] for f in d["must_ask"]] == ["NO_PROTAGONIST"]
    assert d["can_start"] is False


def test_auto_downgrade():
    stats = {"ERA_CONFLICT": {"blocked": 5, "fixed": 0}}
    assert rb.level_of("ERA_CONFLICT", stats) == "warn"
    stats2 = {"ERA_CONFLICT": {"blocked": 5, "fixed": 2}}
    assert rb.level_of("ERA_CONFLICT", stats2) == "auto_fix"


def test_incidents_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        proj = pathlib.Path(d)
        inc.log(proj, "ERA_CONFLICT", "冲突", "blocked")
        inc.log(proj, "ERA_CONFLICT", "冲突", "blocked")
        inc.log(proj, "AUTO_FIX", "已修", "fixed")
        rows = inc.read(proj)
        assert len(rows) == 3
        st = inc.stats(proj)
        assert st["ERA_CONFLICT"]["blocked"] == 2
        assert st["AUTO_FIX"]["fixed"] == 1

def test_scope_filters_modern_only_rules():
    # 现代书不该被"古代穿帮"类规则打扰
    res = {"era_kind": "modern",
           "errors": [{"code": "OUTLINE_ANACHRONISM", "msg": "x"}],
           "warnings": [{"code": "THIN_WORLD", "msg": "y"}]}
    rb.annotate(res)
    assert [e["code"] for e in res["errors"]] == []
    assert [w["code"] for w in res["warnings"]] == ["THIN_WORLD"]


def test_scope_keeps_ancient_rules():
    res = {"era_kind": "ancient",
           "errors": [{"code": "OUTLINE_ANACHRONISM", "msg": "x"}], "warnings": []}
    rb.annotate(res)
    assert res["errors"][0]["level"] == "ask_human"
    assert rb.applicable("ANACHRONISM_TEXT", "ancient") is True
    assert rb.applicable("ANACHRONISM_TEXT", "modern") is False
    assert rb.applicable("WORDS_RANGE", "modern") is True


def test_top_ranking():
    with tempfile.TemporaryDirectory() as d:
        proj = pathlib.Path(d)
        for _ in range(3):
            inc.log(proj, "OFFTOPIC", "没主角", "redo")
        inc.log(proj, "AUTO_FIX", "修好", "fixed")
        top = inc.top(proj, 2)
        assert top[0]["code"] == "OFFTOPIC" and top[0]["total"] == 3
        assert top[1]["code"] == "AUTO_FIX"
