# -*- coding: utf-8 -*-
"""第 4 章：角色认知账本 + 章节分支 What-if。

验收底线：
- 认知账本按“章时点”过滤，本章开始前只看到此前已知；手动条目保留、自动条目随章重写幂等；
- 认知账本注入上下文时不挤掉既有前情，且不超过总预算；
- 分支生成/删除只作用于 story/branches 与 edit_history，主线正文、设定、备份逐字节不动。
"""
import hashlib
import json
import sqlite3

import config
from fastapi.testclient import TestClient
from engine import branch_store, context, mock_llm, truth_diff, truth_store as ts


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
        ],
        "facts": ["上海牌手表被锁进工作台抽屉"],
        "new_foreshadows": [{"summary": "抽屉钥匙的去向", "quote": "钥匙放进上衣口袋"}],
        "resolved_foreshadows": [],
    }


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_knowledge_ledger_timeline_budget_and_idempotency(tmp_path):
    proj = tmp_path / "kn-book"
    proj.mkdir()
    ts.stage_chapter(proj, 1, "游丝", DRAFT, _pp(), summary=_pp()["summary"],
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    assert ts.commit_staged(proj, chapter=1) is True
    truth = ts.load(proj)
    kn = truth.get("knowledge") or []
    assert len(kn) >= 2
    assert any(k["character"] == "林川" and k["chapter"] == 1 and k["quote"] in DRAFT for k in kn)
    assert all(k["source"] == "chapter" for k in kn)

    # 第 1 章写作时还没人“已经知道”第 1 章才发现的事；第 2 章起才注入
    b1 = ts.context_block(proj, 1, max_chars=1400)
    assert "认知·林川" not in b1
    b2 = ts.context_block(proj, 2, max_chars=1400)
    assert "角色认知边界" in b2 and "认知·林川" in b2 and "认知·沈月" in b2
    # 严格预算：加上认知块之后，任何章节都不突破 max_chars
    for ch in (1, 2, 3):
        for cap in (400, 620, 900, 1400):
            assert len(ts.context_block(proj, ch, max_chars=cap)) <= cap

    # 手动补充：不填章号时默认挂在最新已写章（下一章才可见）
    manual = ts.add_knowledge(proj, "沈月", "知道林川把表锁进了抽屉")
    assert manual["source"] == "manual" and manual["chapter"] == 1
    b2 = ts.context_block(proj, 2, max_chars=1600)
    assert "知道林川把表锁进了抽屉" in b2
    assert "知道林川把表锁进了抽屉" not in ts.context_block(proj, 1, max_chars=1600)
    # 按角色筛选
    only = ts.knowledge_as_of(ts.load(proj), 2)
    assert any(k["character"] == "沈月" and k["fact"] == "知道林川把表锁进了抽屉" for k in only)

    # 重写第 1 章：自动条目按本章替换（不重复堆积），手动条目必须保留
    draft2 = "林川把表交给沈月，说抽屉里的是假表。沈月把表锁进柜台抽屉。"
    pp2 = {"summary": "林川交表", "characters": [
        {"name": "林川", "state_change": "把表交给沈月", "quote": "林川把表交给沈月"},
    ], "events": [], "facts": [], "new_foreshadows": [], "resolved_foreshadows": []}
    ts.stage_chapter(proj, 1, "游丝", draft2, pp2, summary="林川交表")
    ts.commit_staged(proj, chapter=1)
    truth2 = ts.load(proj)
    auto = [k for k in truth2["knowledge"] if k["source"] != "manual"]
    assert len([k for k in auto if k["character"] == "林川"]) == 1
    assert auto[0]["fact"].startswith("把表交给沈月")
    assert any(k["source"] == "manual" and k["fact"] == "知道林川把表锁进了抽屉" for k in truth2["knowledge"])

    # 删除
    assert ts.remove_knowledge(proj, manual["id"]) is True
    assert ts.remove_knowledge(proj, manual["id"]) is False
    try:
        ts.add_knowledge(proj, "", "x")
        assert False
    except ValueError:
        pass
    try:
        ts.add_knowledge(proj, "林川", "  ")
        assert False
    except ValueError:
        pass


def test_truth_diff_reports_knowledge(tmp_path):
    proj = tmp_path / "kn-diff"
    proj.mkdir()
    ts.stage_chapter(proj, 1, "游丝", DRAFT, _pp(), summary="摘要",
                     story_delta={"new_facts": ["上海牌手表被锁进抽屉"]})
    assert ts.commit_staged(proj, chapter=1) is True
    rec = truth_diff.load_latest(proj)
    assert rec["counts"]["knowledge"] >= 2
    assert any(i["type"] == "knowledge" and "认知·林川" in i["title"] for i in rec["items"])


def test_branch_generation_never_touches_mainline(tmp_path):
    res = mock_llm.run_mock_chain(root=tmp_path, name="branch-book")
    assert res["ok"], res
    pdir = __import__("pathlib").Path(res["root"])
    truth_file = pdir / "story" / "state" / "truth.json"
    truth_before = _sha(truth_file)
    md_files = sorted((pdir / "正文").glob("*.md"))
    md_before = {p.name: _sha(p) for p in md_files}
    db = pdir / "story.db"
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        row_before = dict(conn.execute("SELECT chapter,title,content,word_count FROM chapters WHERE chapter=1").fetchone())
    finally:
        conn.close()
    backups_before = sorted(str(p.relative_to(pdir)) for p in (pdir / "备份").rglob("*")) if (pdir / "备份").exists() else []

    with mock_llm.MockLLM():
        branch = branch_store.generate_branch(pdir, 1, "如果林砚没有拿到旧账本，而是把账本留在桌上")
    assert branch["id"].startswith("br_1_") and branch["chapter"] == 1
    assert branch["words"] > 500 and "林砚" in branch["content"]
    assert branch["base_hash"] and branch["acceptance"] and "pass" in branch["acceptance"]
    bf = pdir / "story" / "branches" / "ch0001" / (branch["id"] + ".json")
    assert bf.exists()

    # 主线逐字节不变
    assert _sha(truth_file) == truth_before
    assert {p.name: _sha(p) for p in (pdir / "正文").glob("*.md")} == md_before
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        row_after = dict(conn.execute("SELECT chapter,title,content,word_count FROM chapters WHERE chapter=1").fetchone())
        logs = conn.execute("SELECT table_name,record_id,field_name FROM edit_history WHERE table_name='chapter_branch'").fetchall()
    finally:
        conn.close()
    assert row_after == row_before
    assert ("chapter_branch", branch["id"], "created") in [tuple(x) for x in logs]
    # 备份目录也没被分支写动
    backups_after = sorted(str(p.relative_to(pdir)) for p in (pdir / "备份").rglob("*")) if (pdir / "备份").exists() else []
    assert backups_after == backups_before

    listed = branch_store.list_branches(pdir, 1)
    assert len(listed) == 1 and listed[0]["id"] == branch["id"] and "content" not in listed[0]
    assert listed[0]["outdated"] is False
    assert len(branch_store.list_branches(pdir, 2)) == 0
    assert len(branch_store.list_branches(pdir, 0)) == 1
    detail = branch_store.get_branch_with_mainline(pdir, branch["id"])
    assert detail["mainline"]["content"] == row_before["content"]
    assert detail["branch"]["content"] == branch["content"]

    # 空假设 / 不存在的章：失败且不留文件
    for args in ((pdir, 1, "   "), (pdir, 999, "如果换一个结局")):
        before_files = sorted(str(p) for p in (pdir / "story" / "branches").rglob("*.json"))
        try:
            branch_store.generate_branch(*args)
            assert False, "应当报错"
        except ValueError:
            pass
        assert sorted(str(p) for p in (pdir / "story" / "branches").rglob("*.json")) == before_files

    # 删除：只删分支文件和记一条删除日志
    assert branch_store.delete_branch(pdir, branch["id"]) is True
    assert not bf.exists()
    assert branch_store.delete_branch(pdir, branch["id"]) is False
    assert branch_store.get_branch(pdir, branch["id"]) is None
    conn = sqlite3.connect(str(db))
    try:
        logs2 = [tuple(x) for x in conn.execute("SELECT record_id,field_name FROM edit_history WHERE table_name='chapter_branch'").fetchall()]
    finally:
        conn.close()
    assert (branch["id"], "deleted") in logs2
    assert _sha(truth_file) == truth_before


def test_knowledge_and_branch_api(tmp_path):
    # 注：conftest 已把 config.PROJECTS_DIR / main.PROJECTS_DIR / canon_db.PROJECTS_DIR 指到 tmp_path
    res = mock_llm.run_mock_chain(root=tmp_path, name="api-book")
    assert res["ok"], res
    pdir = tmp_path / "api-book"
    truth_file = pdir / "story" / "state" / "truth.json"
    truth_before = _sha(truth_file)

    import main
    client = TestClient(main.app)
    base = "/api/projects/api-book"

    r = client.get(base + "/knowledge")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] >= 1 and "林砚" in data["characters"]
    assert any(g["character"] == "林砚" and g["items"] for g in data["grouped"])

    r = client.post(base + "/knowledge", json={"character": "周贺", "fact": "知道林砚在查旧账本"})
    assert r.status_code == 200, r.text
    entry = r.json()["entry"]
    assert entry["source"] == "manual" and entry["chapter"] == 1
    r = client.post(base + "/knowledge", json={"character": "", "fact": "x"})
    assert r.status_code == 400
    r = client.post(base + "/knowledge", json={"character": "周贺", "fact": " "})
    assert r.status_code == 400

    r = client.get(base + "/knowledge", params={"before_chapter": 2, "character": "周贺"})
    assert r.status_code == 200 and r.json()["total"] == 1
    r = client.get(base + "/knowledge", params={"before_chapter": 1, "character": "周贺"})
    assert r.status_code == 200 and r.json()["total"] == 0
    r = client.delete(base + "/knowledge/" + entry["id"])
    assert r.status_code == 200
    r = client.delete(base + "/knowledge/" + entry["id"])
    assert r.status_code == 404
    truth_before = _sha(truth_file)  # 手动增删确认可用；下面分支开始前重新取基准，分支不能再动 truth

    # 分支参数校验
    r = client.post(base + "/branches", json={"chapter": 1, "instruction": "  "})
    assert r.status_code == 400
    r = client.post(base + "/branches", json={"chapter": 999, "instruction": "如果换个结局"})
    assert r.status_code == 400
    assert client.get(base + "/branches").status_code == 200

    with mock_llm.MockLLM():
        r = client.post(base + "/branches", json={"chapter": 1, "instruction": "如果林砚没拿到旧账本"})
    assert r.status_code == 200, r.text
    branch = r.json()["branch"]
    assert branch["id"].startswith("br_1_")

    r = client.get(base + "/branches", params={"chapter": 1})
    assert r.status_code == 200 and len(r.json()["branches"]) == 1
    r = client.get(base + "/branches/" + branch["id"])
    assert r.status_code == 200
    d = r.json()
    assert d["branch"]["content"] == branch["content"] and d["mainline"]["chapter"] == 1
    assert d["mainline"]["content"] != branch["content"] or d["mainline"]["content"]
    assert client.get(base + "/branches/br_999999_nope").status_code == 404

    r = client.delete(base + "/branches/" + branch["id"])
    assert r.status_code == 200
    assert client.get(base + "/branches/" + branch["id"]).status_code == 404
    assert client.delete(base + "/branches/" + branch["id"]).status_code == 404
    assert _sha(truth_file) == truth_before
