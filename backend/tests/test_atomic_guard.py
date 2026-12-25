# -*- coding: utf-8 -*-
"""新增链路的回归测试：Reflector 整形 / delta 校验 / 修订守门 / 原子提交"""
import json
import os
import tempfile

from engine import guard, reflector
from database import crud


def test_normalize_pp_dirty_data():
    dirty = {
        "title": "第54章",
        "characters": [{"name": ""}, {"name": "沈砚", "archetype": "乱写"}, {"name": "沈砚"}],
        "events": [{"type": "打斗", "summary": ""}, {"type": "fight", "summary": "巷战"}],
        "new_foreshadows": [{"summary": {"内容": "废码来源"}, "type": "悬疑", "strength": "超强"}],
        "resolved_foreshadows": ["旧伏笔", "旧伏笔"],
        "romance_changes": [{"entity1": "A", "entity2": "A", "strength_delta": 999}],
        "world_extension": {"locations": ["码头", "码头"]},
        "scores": {"satisfaction": 12, "pacing": "8分", "hook_strength": "x"},
        "overall_score": 13,
        "critical": ["问题", "问题"],
    }
    clean, rep = reflector.normalize_pp(dirty, 54)
    assert clean["title"] == ""
    assert len(clean["characters"]) == 1 and clean["characters"][0]["archetype"] == "npc"
    assert clean["scores"] == {"satisfaction": 10, "pacing": 8}
    assert clean["overall_score"] == 10
    assert clean["romance_changes"] == []
    assert clean["resolved_foreshadows"] == ["旧伏笔"]
    assert clean["new_foreshadows"][0]["summary"] == "废码来源"
    assert rep["dropped"] > 0


def test_validate_delta_rejects_junk():
    d, rep = reflector.validate_delta({
        "new_facts": ["码头有内鬼", "码头有内鬼", ""],
        "relations": [
            {"e1": "沈砚", "e2": "沈砚", "type": "enemy"},
            {"e1": "沈砚", "e2": "老K", "type": "ally", "strength": 300},
            {"e1": "沈砚", "e2": "阿七", "type": "hate", "strength": 5},
        ],
        "world_note": "夜，码头戒严",
    }, 54)
    assert d["new_facts"] == ["码头有内鬼"]
    assert len(d["relations"]) == 1 and d["relations"][0]["strength"] == 50


def test_guard_discards_ai_inflated():
    orig = "他把纸压在桌上。\n\n老K看了他一眼。\n\n" * 30
    ai = orig + "\n\n他愣了一下，瞳孔微缩，深吸一口气，不由得停下了脚步。" * 4
    g = guard.guard_revision(orig, ai, "重写")
    assert not g["ok"] and g["text"] == orig


def test_guard_discards_truncated():
    orig = "他把纸压在桌上。\n\n老K看了他一眼。\n\n" * 60
    g = guard.guard_revision(orig, orig[: len(orig) // 2], "重写")
    assert not g["ok"] and g["text"] == orig


def test_guard_allows_clean_revision():
    orig = "他把纸压在桌上。\n\n老K看了他一眼。\n\n" * 40
    same = orig.replace("他把纸压在桌上。", "他把纸拍在桌上。")
    g = guard.guard_revision(orig, same, "重写")
    assert g["ok"]


def test_atomic_rollback_and_commit():
    tmp = os.path.join(tempfile.gettempdir(), "pomelo_tx_pytest.db")
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = crud.get_conn(tmp)
    try:
        conn.execute("INSERT INTO chapters (chapter,title,content,word_count) VALUES (1,'A','x',1)")
        conn.commit()

        conn.begin_atomic("t")
        conn.execute("INSERT INTO chapters (chapter,title,content,word_count) VALUES (2,'B','x',1)")
        conn.execute("INSERT INTO chapters (chapter,title,content,word_count) VALUES (3,'C','x',1)")
        conn.commit()  # 原子段内应被吞掉
        assert conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] == 3
        conn.end_atomic(False)
        assert conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] == 1

        conn.begin_atomic("t")
        conn.execute("INSERT INTO chapters (chapter,title,content,word_count) VALUES (4,'D','x',1)")
        conn.commit()
        conn.end_atomic(True)
        assert conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] == 2
    finally:
        conn.close()
        if os.path.exists(tmp):
            os.remove(tmp)


def test_story_bible_delta_dedupe(monkeypatch):
    from engine import story_bible
    tmp = os.path.join(tempfile.gettempdir(), "pomelo_sb_pytest.db")
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = crud.get_conn(tmp)
    try:
        canon = {"story_bible": {"facts": []}}
        resp = json.dumps({
            "new_facts": ["码头有内鬼", "码头有内鬼", ""],
            "relations": [{"e1": "沈砚", "e2": "老K", "type": "enemy", "strength": 300},
                          {"e1": "沈砚", "e2": "沈砚", "type": "friend"}],
            "world_note": "夜，码头戒严",
        }, ensure_ascii=False)
        monkeypatch.setattr(story_bible, "chat", lambda *a, **kw: resp)
        d1 = story_bible.propose_delta(canon, 1, "一", "正文" * 50, {}, conn=conn)
        r1 = story_bible.apply_delta(conn, canon, 1, d1)
        conn.commit()
        assert r1["facts_added"] == 1 and r1["relations_added"] == 1

        d2 = story_bible.propose_delta(canon, 2, "二", "正文" * 50, {}, conn=conn)
        r2 = story_bible.apply_delta(conn, canon, 2, d2)
        conn.commit()
        assert r2["facts_added"] == 0
        assert conn.execute("SELECT COUNT(*) FROM relationships").fetchone()[0] == 1
    finally:
        conn.close()
        if os.path.exists(tmp):
            os.remove(tmp)

def test_guard_allows_expansion_to_min_words():
    """扩写补字场景：密度小幅上升不能把章节锁死在半长度（线上 1319 字事故）"""
    from engine import guard
    original = "他推开门。屋里没人。桌上摆着一只怀表。\n" * 20      # ~440 字，零标记
    revised = ("他推开门。屋里没人。桌上摆着一只怀表。\n" * 60) + "他感到一阵寒意。\n" * 3
    r = guard.guard_revision(original, revised, "扩写", min_chars=900)
    assert r["ok"] is True and r["text"].strip() == revised.strip()

    # 密度破绝对红线（每千字 8 个）时仍然要拦
    dirty = ("他推开门。屋里没人。桌上摆着一只怀表。\n" * 60) + "他感到不安。\n" * 40
    r2 = guard.guard_revision(original, dirty, "扩写", min_chars=900)
    assert r2["ok"] is False and r2["text"] == original
