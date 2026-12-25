# -*- coding: utf-8 -*-
from engine import engine as E


def test_mechanical_dedupe_removes_near_duplicate_paragraph_and_sentence():
    draft = (
        "林川把上海牌手表放在柜台上，没有抬头。\n\n"
        "铺子里只剩挂钟沉闷的滴答声，一下，又一下，敲得人心发紧。\n\n"
        "沈月盯着那块表，手指攥紧了衣角，半天没有说话。\n\n"
        "铺子里安静得只剩挂钟沉闷的滴答声，一下又一下，敲得人心发紧。\n\n"
        "林川拿起螺丝刀，低头拆开后盖，动作很稳，没有解释。"
    )
    out = E._mechanical_dedupe(draft)
    assert out.count("滴答声") == 1
    assert "沈月盯着那块表" in out and "林川拿起螺丝刀" in out


def test_try_fix_duplicates_falls_back_to_mechanical_when_llm_repair_fails(monkeypatch):
    draft = (
        "林川把上海牌手表放在柜台上，没有抬头。\n\n"
        "铺子里只剩挂钟沉闷的滴答声，一下，又一下，敲得人心发紧。\n\n"
        "沈月盯着那块表，手指攥紧了衣角，半天没有说话。\n\n"
        "铺子里安静得只剩挂钟沉闷的滴答声，一下又一下，敲得人心发紧。\n\n"
        "林川拿起螺丝刀，低头拆开后盖，动作很稳，没有解释。\n\n"
        "沈月往后退了半步，鞋跟磕在木地板上，发出一声轻响。\n\n"
        "窗外有风，吹得柜台上的旧账页翻了翻，又落回去。"
    )
    monkeypatch.setattr(E.targeted, "repair_issue", lambda *a, **k: {"ok": False})
    notes = []
    out, fixed = E._try_fix_duplicates("测试项目", draft, ["剧情重复：第2段与第4段近似重复"], {}, {}, 1, notes.append)
    assert fixed is True and out.count("滴答声") == 1
    assert any("机械去重" in str(x) for x in notes)


def test_mechanical_dedupe_drops_ending_recap():
    draft = (
        "林川把上海牌手表放在柜台上，没有抬头，指尖还沾着机油。\n\n"
        "沈月盯着那块表，手指攥紧了衣角，半天没有说话，胸口起伏得厉害。\n\n"
        "墙上挂钟滴答响着，一声压着一声，铺子里没有人先开口。\n\n"
        "林川抬起手，指了指挂钟，又把手慢慢放回柜台上，没有解释。\n\n"
        "林川把上海牌手表放在柜台上没有抬头指尖还沾着机油，沈月盯着那块表手指攥紧了衣角半天没有说话。"
    )
    out = E._mechanical_dedupe(draft)
    assert out.count("指尖还沾着机油") == 1
    assert "林川抬起手，指了指挂钟" in out