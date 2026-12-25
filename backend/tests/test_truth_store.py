# -*- coding: utf-8 -*-
"""单一事实源 truth_store：证据核验、pending 暂存、提交/回滚原子性。"""
import json
from engine import truth_store as ts


DRAFT = ("林川从工具盒里抽出螺丝刀，旋开表后盖。他拿起放大镜，看见游丝缠在擒纵叉之间。"
         "沈月指着柜台上的上海牌手表，说抽屉里的表被人动过。林川把表锁进抽屉，钥匙放进上衣口袋。")


def _pp():
    return {
        "summary": "林川拆表发现游丝缠住，沈月仍怀疑表被调包，林川把表锁进抽屉。",
        "characters": [
            {"name": "林川", "state_change": "把表锁进抽屉，钥匙放进口袋。",
             "quote": "林川把表锁进抽屉，钥匙放进上衣口袋。"},
            {"name": "沈月", "state_change": "怀疑表被调包。",
             "quote": "沈月指着柜台上的上海牌手表，说抽屉里的表被人动过。"},
        ],
        "events": [
            {"type": "discovery", "summary": "林川拆开表后盖，发现游丝缠住。",
             "quote": "他拿起放大镜，看见游丝缠在擒纵叉之间。"},
            {"type": "fake", "summary": "这段正文里根本没有，必须被丢弃。",
             "quote": "正文里不存在的一句假证据"},
        ],
        "facts": [
            "上海牌手表被锁进工作台抽屉",
            "林川拥有一辆摩托车",  # 正文没有，应丢弃
        ],
        "new_foreshadows": [
            {"summary": "抽屉钥匙的去向", "quote": "钥匙放进上衣口袋"},
        ],
        "resolved_foreshadows": [],
    }


def test_stage_commit_atomic_and_evidence_checked(tmp_path):
    pp = _pp()
    # 把 facts 模拟成 story_bible delta 的格式
    pp_for_store = dict(pp)
    delta = {"new_facts": pp["facts"]}
    res = ts.stage_chapter(tmp_path, 1, "游丝", DRAFT, pp_for_store, summary=pp["summary"],
                           handoff={"note": "章末便条", "src_hash": "x"}, story_delta=delta)
    assert res["ok"] and res["counts"]["facts"] == 1
    assert res["counts"]["dropped"] >= 2
    state_dir = tmp_path / "story" / "state"
    assert (state_dir / "truth.pending.json").exists()
    assert not (state_dir / "truth.json").exists()  # 还没提交，不能有正式 truth

    assert ts.commit_staged(tmp_path) is True
    assert (state_dir / "truth.json").exists()
    assert not (state_dir / "truth.pending.json").exists()

    truth = ts.load(tmp_path)
    assert len(truth["chapters"]) == 1
    assert truth["characters"]["林川"]["quote"] in DRAFT
    assert all(f["quote"] in DRAFT for f in truth["facts"])
    assert [e["quote"] for e in truth["timeline"]] == ["他拿起放大镜，看见游丝缠在擒纵叉之间。"]
    # 无原文证据的假事件/假事实不能进 truth
    assert all("不存在" not in f["text"] for f in truth["facts"])
    assert all("摩托车" not in f["text"] for f in truth["facts"])


def test_rollback_discards_pending_and_keeps_old_truth(tmp_path):
    ts.stage_chapter(tmp_path, 1, "第一章", DRAFT, _pp(), summary="摘要",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(tmp_path)
    old = (tmp_path / "story" / "state" / "truth.json").read_text(encoding="utf-8")

    # 第二章暂存后事务失败：必须丢弃 pending，正式 truth 一个字节都不变
    ts.stage_chapter(tmp_path, 2, "第二章", DRAFT, _pp(), summary="第二章摘要")
    ts.discard_staged(tmp_path)
    assert not (tmp_path / "story" / "state" / "truth.pending.json").exists()
    assert (tmp_path / "story" / "state" / "truth.json").read_text(encoding="utf-8") == old


def test_rewrite_same_chapter_is_idempotent(tmp_path):
    ts.stage_chapter(tmp_path, 1, "旧标题", DRAFT, _pp(), summary="旧摘要",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(tmp_path)
    ts.stage_chapter(tmp_path, 1, "新标题", DRAFT, _pp(), summary="新摘要",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(tmp_path)
    truth = ts.load(tmp_path)
    assert len(truth["chapters"]) == 1
    assert truth["chapters"][0]["title"] == "新标题"
    assert len([f for f in truth["facts"] if f["chapter"] == 1]) == 1


def test_context_block_contains_verified_state(tmp_path):
    ts.stage_chapter(tmp_path, 1, "第一章", DRAFT, _pp(), summary="林川拆表发现游丝缠住。",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(tmp_path)
    block = ts.context_block(tmp_path, 2)
    assert "已核验前情" in block
    assert "林川" in block and "原文：" in block


def test_best_quote_matches_paraphrased_summary():
    # 后处理事件是模型改写过的摘要，不带队原句逐字相同，也要能挑出含关键词的支撑句
    text = ("林川从工具盒里抽出螺丝刀，旋开表后盖。他拿起放大镜，看见游丝缠在擒纵叉之间。"
            "沈月指着柜台上的上海牌手表，说抽屉里的表被人动过。")
    q = ts.best_quote(text, "林川拆开后盖，展示游丝缠绕摆轮轴心导致停摆")
    assert q and ("后盖" in q or "游丝" in q)
    q2 = ts.best_quote(text, "沈月怀疑手表被调包")
    assert q2 and ("沈月" in q2 or "调包" in q2 or "动过" in q2)
    # 完全不沾边的摘要仍应拒绝
    assert ts.best_quote(text, "火车驶过戈壁滩，驼铃在风里响") == ""


def test_project_legacy_files_are_derived_from_truth(tmp_path):
    ts.stage_chapter(tmp_path, 1, "第一章", DRAFT, _pp(), summary="林川拆表。",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(tmp_path)
    res = ts.project_legacy(tmp_path)
    state = tmp_path / "story" / "state"
    chars = json.loads((state / "characters.json").read_text(encoding="utf-8"))
    hooks = json.loads((state / "hooks.json").read_text(encoding="utf-8"))
    timeline = json.loads((state / "timeline.json").read_text(encoding="utf-8"))
    assert res["characters"] == 2 and "林川" in chars and "沈月" in chars
    assert chars["林川"]["state_changes"][0]["chapter"] == 1
    assert res["hooks"] == len(hooks) and res["timeline"] == len(timeline)
    assert timeline and timeline[0]["chapter"] == 1


def test_backfill_truth_from_old_chapters_db(tmp_path):
    import sqlite3
    proj = tmp_path / "oldbook"
    (proj / "story" / "state").mkdir(parents=True)
    db = proj / "story.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE chapters (chapter INTEGER, title TEXT, content TEXT, summary TEXT, commit_json TEXT)")
    cj = json.dumps({
        "characters": [{"name": "林川", "state_change": "把表锁进抽屉"}],
        "events": [{"type": "discovery", "summary": "林川拆表发现游丝缠住", "location": "钟表铺"}],
        "new_foreshadows": [{"summary": "桌角的旧零件清单", "type": "悬念", "strength": "medium"}],
        "resolved_foreshadows": [],
    }, ensure_ascii=False)
    con.execute("INSERT INTO chapters VALUES (?,?,?,?,?)",
                (1, "第一章", DRAFT, "林川拆表发现游丝缠住并把表锁进抽屉。", cj))
    con.commit()
    con.close()
    res = ts.backfill_truth(proj)
    assert res["ok"] and res["chapters"] == 1 and res["characters"] == 1
    state = proj / "story" / "state"
    truth = json.loads((state / "truth.json").read_text(encoding="utf-8"))
    assert truth["characters"]["林川"]["state"].startswith("把表锁")
    assert truth["character_history"] and truth["character_history"][0]["chapter"] == 1
    for name in ("characters.json", "hooks.json", "timeline.json"):
        assert (state / name).exists()
    # 再跑一次不覆盖已有 truth
    res2 = ts.backfill_truth(proj)
    assert res2.get("skipped")