# -*- coding: utf-8 -*-
"""文风确定性护栏：错字、长段拆短、比喻/套话/物件称谓体检。"""
from engine import prose_guard as pg


def test_fix_typos_and_split_long_paragraph():
    long_para = ("林川把放大镜凑近表壳，指尖沿着内圈慢慢摸过去，那里有一道浅浅的刻痕。" * 4).strip()
    assert len(long_para) > 120
    out = pg.apply("他摩挅着表壳。\n\n" + long_para)
    assert "摩挅" not in out["text"] and "摩挲" in out["text"]
    assert out["paragraphs_split"] >= 1
    paras = out["text"].split("\n\n")
    assert len(paras) >= 3
    assert all(len(p) <= 140 for p in paras)   # 单句超长时允许略超，整体必须拆开
    assert pg._clean_len(out["text"]) == pg._clean_len("他摩挅着表壳。" + long_para)


def test_audit_detects_object_alias_mixing():
    canon = {"must_include": "上海牌手表,放大镜", "intro": "一只上海牌手表"}
    text = "沈月盯着那块怀表，又看了看柜台上的上海牌手表。"
    rep = pg.audit(text, canon=canon)
    assert any(i["key"] == "object_alias" for i in rep["issues"])
    assert rep["score"] < 100


def test_audit_detects_excess_similes_and_slop():
    canon = {"must_include": "上海牌手表"}
    text = ("他像被钉在原地，仿佛听见金属的心脏重新跳动，脸色白得像是纸。"
            "瞳孔骤缩，嘴角勾起，呼吸一滞。" * 5)
    rep = pg.audit(text, canon=canon)
    keys = {i["key"] for i in rep["issues"]}
    assert "simile" in keys and "slop" in keys
    assert rep["score"] < 80


def test_strip_meta_phrases_keeps_story_text():
    text = ("场景转换至柜台内侧，沈月紧绷的肩膀终于松落。\n\n"
            "（镜头切换）林川把后盖扣回去。\n\n"
            "画面一转：秋雨打在青石板上。\n\n"
            "【场景转换】")
    out = pg.apply(text)
    assert "场景转换" not in out["text"] and "镜头切换" not in out["text"] and "画面一转" not in out["text"]
    assert "沈月紧绷的肩膀终于松落" in out["text"]
    assert "林川把后盖扣回去" in out["text"]
    assert "秋雨打在青石板上" in out["text"]
    assert len(out["meta"]) >= 4


def test_meta_phrase_audit_flags_residual():
    rep = pg.audit("场景转换至柜台内侧，沈月肩膀松落。", canon={})
    assert any(i["key"] == "meta" for i in rep["issues"])


def test_female_character_throat_fix():
    canon = {"protagonist_name": "林川", "intro": "钟表铺里只有修表匠林川和师妹沈月。"}
    plan = {"characters": ["林川", "沈月"]}
    text = "沈月没接话。她盯着那块手表，喉结滚动了一下。\n\n林川喉结动了动，没有说话。"
    out = pg.apply(text, canon=canon, plan=plan)
    assert "喉结" not in out["text"].split("\n\n")[0]
    assert "喉咙发紧" in out["text"]
    # 男性角色不受影响
    assert "林川喉结" in out["text"]
    assert out["body"]