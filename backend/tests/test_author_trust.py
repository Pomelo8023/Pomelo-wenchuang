# -*- coding: utf-8 -*-
"""第 2 章 作者信任包：提示词检查器、设定变更回执、一键备份恢复。"""
import json

import config
from fastapi.testclient import TestClient
from database import crud
from engine import backup_store, prompt_inspector, truth_diff, truth_store as ts


def _client():
    import main
    return TestClient(main.app), main


def _make_book(c, name, title="信任包测试书"):
    r = c.post("/api/projects", json={"name": name, "title": title})
    assert r.status_code == 200, r.text
    pdir = config.PROJECTS_DIR / name
    canon_p = pdir / "story" / "state" / "canon.json"
    canon_p.parent.mkdir(parents=True, exist_ok=True)
    canon = {}
    if canon_p.exists():
        try:
            canon = json.loads(canon_p.read_text(encoding="utf-8"))
        except Exception:
            canon = {}
    canon.update({"title": title, "words_per": 2000, "words_min": 1800, "words_max": 2200,
                  "protagonist_name": "林川", "protagonist": "林川"})
    canon_p.write_text(json.dumps(canon, ensure_ascii=False, indent=2), encoding="utf-8")
    return name, pdir


def test_truth_diff_records_receipt_and_confirm(tmp_path):
    proj = tmp_path / "diff-book"
    proj.mkdir()
    d1 = "林川把上海牌手表锁进抽屉，钥匙压进上衣口袋。"
    pp1 = {
        "summary": "林川藏表",
        "characters": [{"name": "林川", "state_change": "把表锁进抽屉", "quote": "林川把上海牌手表锁进抽屉"}],
        "events": [{"type": "动作", "summary": "林川藏表", "quote": "林川把上海牌手表锁进抽屉"}],
        "new_foreshadows": [{"summary": "抽屉钥匙的去向", "quote": "钥匙压进上衣口袋"}],
        "resolved_foreshadows": [],
    }
    ts.stage_chapter(proj, 1, "第一章", d1, pp1, summary="林川藏表",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    assert ts.commit_staged(proj, chapter=1) is True
    rec = truth_diff.load_latest(proj)
    assert rec and rec["chapter"] == 1
    assert rec["counts"]["characters"] >= 1 and rec["counts"]["facts"] >= 1 and rec["counts"]["hooks"] >= 1
    titles = [i["title"] for i in rec["items"]]
    assert any("林川" in t for t in titles) and any("事实" in t or "上海牌" in t for t in titles)
    assert rec["confirmed"] is False

    # 确认回执只改回执文件，不改 truth 本身
    truth_before = (proj / "story" / "state" / "truth.json").read_text(encoding="utf-8")
    rec2 = truth_diff.confirm(proj, chapter=1, note="核对无误")
    assert rec2["confirmed"] is True and rec2["note"] == "核对无误"
    assert (proj / "story" / "state" / "truth.json").read_text(encoding="utf-8") == truth_before


def test_truth_diff_detects_changed_resolved_and_removed():
    before = ts._empty()
    before["chapters"] = [{"chapter": 1, "title": "一", "summary": "旧摘要"}]
    before["characters"] = {"林川": {"state": "门口", "quote": "林川站在门口", "chapter": 1}}
    before["facts"] = [{"chapter": 1, "text": "旧事实", "quote": "旧事实原文"}]
    before["hooks"] = [{"id": "h1_1", "summary": "钥匙", "status": "active", "plant_chapter": 1, "strength": "high"}]
    after = json.loads(json.dumps(before, ensure_ascii=False))
    after["chapters"][0]["summary"] = "新摘要"
    after["characters"]["林川"]["state"] = "坐车离开"
    after["characters"]["沈月"] = {"state": "守店", "quote": "沈月守着店", "chapter": 2}
    after["facts"] = [{"chapter": 2, "text": "新事实", "quote": "新事实原文"}]
    after["hooks"][0].update({"status": "resolved", "resolved_chapter": 2})
    after["hooks"].append({"id": "h2_2", "summary": "新伏笔", "status": "active", "plant_chapter": 2, "strength": "medium"})
    d = truth_diff.diff_truth(before, after)
    acts = {(i["type"], i["action"]) for i in d["items"]}
    assert ("chapter", "changed") in acts
    assert ("character", "changed") in acts and ("character", "added") in acts
    assert ("fact", "added") in acts and ("fact", "removed") in acts
    assert ("hook", "resolved") in acts and ("hook", "added") in acts


def test_prompt_preview_assembles_real_messages_without_llm(tmp_path, monkeypatch):
    from engine import plan_store, llm as llm_mod
    c, _main = _client()
    name, pdir = _make_book(c, "prompt-book")

    def _boom(*a, **k):
        raise AssertionError("提示词检查器绝不能调用模型")
    monkeypatch.setattr(llm_mod, "chat", _boom)
    monkeypatch.setattr(llm_mod, "chat_stream", _boom)

    db = pdir / "story.db"
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章", "林川把上海牌手表锁进抽屉，钥匙压进上衣口袋。", summary="林川藏表")
    conn.close()
    ts.stage_chapter(pdir, 1, "第一章", "林川把上海牌手表锁进抽屉，钥匙压进上衣口袋。", {
        "characters": [{"name": "林川", "state_change": "把表锁进抽屉", "quote": "林川把上海牌手表锁进抽屉"}],
        "events": [], "new_foreshadows": [], "resolved_foreshadows": [],
    }, summary="林川藏表", story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    ts.commit_staged(pdir, chapter=1)

    plan_store.save_plan(pdir, 2, {
        "chapter": 2, "goal": "林川拿钥匙去码头", "must_happen": ["林川翻抽屉找钥匙", "沈月拦住他"],
        "must_not": ["不要提前拆表"], "ends_at": "林川攥着钥匙站在码头边",
        "characters": ["林川", "沈月"], "word_target": [1800, 2200],
        "scenes": [{"goal": "翻抽屉找钥匙"}],
    })
    d = prompt_inspector.inspect(pdir, chapter=2)
    assert d["chapter"] == 2 and d["has_plan"] is True
    assert d["tokens"]["system"] > 0 and d["tokens"]["user"] > 0
    assert d["tokens"]["total"] == d["tokens"]["system"] + d["tokens"]["user"]
    assert "你是网文写手" in d["system"]
    assert "【本章任务单" in d["user"] and "林川拿钥匙去码头" in d["user"]
    assert "【已核验前情" in d["user"] and "事实·" in d["user"]
    assert any("任务单" in b["name"] for b in d["blocks"])
    assert d["estimated"] is True and "max_output" in d["tokens"]

    # 默认章号=下一章：第 1 章已有正文，下一章应是 2
    r = c.get(f"/api/projects/{name}/prompt-preview")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chapter"] == 2 and body["tokens"]["total"] > 0


def test_backup_restore_point_roundtrip_and_api(tmp_path, monkeypatch):
    from engine import truth_store as ts2
    c, _main = _client()
    name, pdir = _make_book(c, "backup-book", "备份测试书")
    db = pdir / "story.db"
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章", "第一章原文：林川藏表。", summary="藏表")
    conn.close()
    # 正文 md + 设定状态都放到备份点里
    (pdir / "正文").mkdir(exist_ok=True)
    (pdir / "正文" / "第0001章 第一章.md").write_text("# 第一章\n\n第一章原文：林川藏表。", encoding="utf-8")
    canon_p = pdir / "story" / "state" / "canon.json"
    canon = json.loads(canon_p.read_text(encoding="utf-8"))
    canon["style"] = "冷峻简洁"
    canon_p.write_text(json.dumps(canon, ensure_ascii=False, indent=2), encoding="utf-8")

    # API 创建手动备份
    r = c.post(f"/api/projects/{name}/backups/create")
    assert r.status_code == 200, r.text
    pt = r.json()["point"]
    assert pt["id"].startswith("rp:") and pt["has_state"] is True and pt["has_body"] is True
    assert pt["chapters"] == 1

    # 备份后继续写第 2 章、改设定、改正文 md
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 2, "第二章", "第二章原文：林川去码头。", summary="去码头")
    conn.close()
    canon["style"] = "热血战斗"
    canon_p.write_text(json.dumps(canon, ensure_ascii=False, indent=2), encoding="utf-8")
    (pdir / "正文" / "第0001章 第一章.md").write_text("# 第一章\n\n被改坏的正文", encoding="utf-8")

    # 列表能看到恢复点
    lr = c.get(f"/api/projects/{name}/backups")
    assert lr.status_code == 200, lr.text
    ids = [x["id"] for x in lr.json()["points"]]
    assert pt["id"] in ids

    # 不带确认必须拒绝
    bad = c.post(f"/api/projects/{name}/backups/restore", json={"point_id": pt["id"], "confirm": False})
    assert bad.status_code == 400

    ok = c.post(f"/api/projects/{name}/backups/restore", json={"point_id": pt["id"], "confirm": True})
    assert ok.status_code == 200, ok.text
    res = ok.json()
    assert res["ok"] is True and res["chapters"] == 1
    conn = crud.get_conn(db)
    chs = [r[0] for r in conn.execute("SELECT chapter FROM chapters ORDER BY chapter").fetchall()]
    conn.close()
    assert chs == [1], "恢复后第 2 章应回退掉"
    assert json.loads(canon_p.read_text(encoding="utf-8"))["style"] == "冷峻简洁"
    assert "第一章原文" in (pdir / "正文" / "第0001章 第一章.md").read_text(encoding="utf-8")
    # 恢复前自动安全副本
    safety_id = res["safety"]["id"]
    pts = backup_store.list_restore_points(pdir, config.PROJECTS_DIR)
    assert safety_id in [x["id"] for x in pts]

    # 最新进度包（db+state）也能恢复
    backup_store.write_latest_bundle(pdir, chapter=1)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 3, "第三章", "最新进度里的第三章。", summary="第三章")
    conn.close()
    latest = [x for x in backup_store.list_restore_points(pdir, config.PROJECTS_DIR) if x["id"] == "latest"]
    assert latest and latest[0]["has_state"] is True
    res2 = backup_store.restore_point(pdir, config.PROJECTS_DIR, "latest")
    assert res2["ok"] and res2["chapters"] == 1
    conn = crud.get_conn(db)
    chs = [r[0] for r in conn.execute("SELECT chapter FROM chapters ORDER BY chapter").fetchall()]
    conn.close()
    assert chs == [1]


def test_restore_legacy_db_only_rebuilds_truth(tmp_path):
    proj = tmp_path / "legacy-restore"
    proj.mkdir()
    db = proj / "story.db"
    crud.init_db(db)
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 1, "第一章", "林川把上海牌手表锁进抽屉。", summary="藏表")
    conn.close()
    bdir = proj / "备份"
    bdir.mkdir()
    backup_store._snapshot_db(db, bdir / "story_latest.db")
    # 之后又写了第 2 章
    conn = crud.get_conn(db)
    crud.save_chapter(conn, 2, "第二章", "林川去了码头。", summary="去码头")
    conn.close()
    pts = backup_store.list_restore_points(proj, tmp_path)
    leg = [p for p in pts if p["kind"] == "db"]
    assert leg and leg[0]["has_state"] is False
    res = backup_store.restore_point(proj, tmp_path, leg[0]["id"])
    assert res["ok"] and res["chapters"] == 1 and res["restored_state"] is False
    conn = crud.get_conn(db)
    chs = [r[0] for r in conn.execute("SELECT chapter FROM chapters ORDER BY chapter").fetchall()]
    conn.close()
    assert chs == [1]
    truth = ts.load(proj)
    assert len(truth.get("chapters") or []) == 1
    # 正文 md 按恢复后的库重建
    assert (proj / "正文" / "第0001章 第一章.md").exists()


def test_truth_confirm_api_and_me_backups_lists_points(tmp_path):
    c, _main = _client()
    name, pdir = _make_book(c, "confirm-api-book", "确认接口测试")
    ts.stage_chapter(pdir, 1, "第一章", "林川把表锁进抽屉。", {
        "characters": [{"name": "林川", "state_change": "把表锁进抽屉", "quote": "林川把表锁进抽屉"}],
        "events": [], "new_foreshadows": [], "resolved_foreshadows": [],
    }, summary="藏表")
    ts.commit_staged(pdir, chapter=1)
    conn = crud.get_conn(pdir / "story.db")
    crud.update_progress(conn, status="paused", current_step="awaiting_truth_confirm",
                         last_error="等确认", current_chapter=1, total_chapters=10)
    conn.close()

    r = c.get(f"/api/projects/{name}/truth/diff")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["diff"]["chapter"] == 1 and body["awaiting"] is True

    r2 = c.post(f"/api/projects/{name}/truth/confirm", json={"chapter": 1, "note": "看过了"})
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["diff"]["confirmed"] is True
    assert b2["progress"]["status"] == "stopped" and b2["progress"]["current_step"] == "truth_confirmed"

    # 我的 → 备份恢复：按书返回恢复点
    c.post(f"/api/projects/{name}/backups/create")
    mr = c.get("/api/me/backups")
    assert mr.status_code == 200, mr.text
    mj = mr.json()
    assert "projects" in mj and any(g["project"] == name and g["points"] for g in mj["projects"])
    assert any(pt["project"] == name for pt in mj.get("points", []))
