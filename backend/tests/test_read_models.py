# -*- coding: utf-8 -*-
"""读模型回归：设定集补全、关系表按人名/ID 双路 JOIN

两个都是"数据明明在库里，页面却是空的"的坑：
- bible.json 只在手动抽取时写，引擎跑出来的实体/世界扩展/伏笔没进设定集
- relationships.entity1_id 存的是人名，entities.id 是 char_xxx，内连接直接空
"""
import sqlite3
import pytest

from config import get_project_db


def _mk(tmp_path, monkeypatch, name="rm-book"):
    import config
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    from database import crud
    db = get_project_db(name)
    db.parent.mkdir(parents=True, exist_ok=True)
    crud.init_db(db)
    conn = crud.get_conn(db)
    return db, conn


def test_hydrate_fills_from_db(tmp_path, monkeypatch):
    from engine import canon_db
    db, conn = _mk(tmp_path, monkeypatch)
    conn.execute(
        "INSERT INTO entities (id,name,aliases,role_type,realm,state,first_chapter,last_chapter) "
        "VALUES ('char_沈砚','沈砚','[\"阿砚\"]','protagonist','炼气','受伤',1,9)"
    )
    conn.execute(
        "INSERT INTO world_extensions (ext_type,name,description,first_chapter) VALUES ('locations','码头','夜',3)"
    )
    conn.execute(
        "INSERT INTO world_extensions (ext_type,name,description,first_chapter) VALUES ('items','铜钥匙','',4)"
    )
    conn.execute(
        "INSERT INTO foreshadow_contracts (plant_chapter,plant_summary,type,status) VALUES (5,'钥匙能开哪扇门','悬念','active')"
    )
    conn.execute("INSERT INTO events (chapter,event_type,summary) VALUES (5,'plot','沈砚拿到钥匙')")
    conn.commit()

    b = canon_db.load("rm-book")
    assert len(b["chars"]) <= 1          # bible.json 为空时最多只有迁移来的主角
    b = canon_db.hydrate_from_db("rm-book", b)
    s = canon_db.summarize(b)
    assert s["chars"] == 1 and b["chars"][0]["aliases"] == ["阿砚"]
    assert s["places"] == 1 and s["items"] == 1
    assert s["hooks_total"] == 1 and s["hooks_open"] == 1
    assert s["timeline"] == 1
    conn.close()


def test_absorb_pp_is_idempotent(tmp_path, monkeypatch):
    """章节提交后设定集自动归档：重复跑同一章不能长出重复条目"""
    from engine import canon_db
    _mk(tmp_path, monkeypatch, "rm-absorb")
    pp = {
        "characters": [{"name": "沈砚", "state_change": "签下契约", "archetype": "warrior"}],
        "world_extension": {"locations": ["码头"], "items": ["铜钥匙"]},
        "events": [{"type": "dialogue", "summary": "两人在码头谈判"}],
        "new_foreshadows": [{"summary": "纸上的幽灵通道", "type": "悬念"}],
    }
    s1 = canon_db.absorb_pp("rm-absorb", 1, pp)
    s2 = canon_db.absorb_pp("rm-absorb", 1, pp)
    assert s1["chars"] == 1 and s1["places"] == 1 and s1["hooks"] == 1
    assert s2["chars"] == 0 and s2["places"] == 0 and s2["hooks"] == 0 and s2["timeline"] == 0
    b = canon_db.load("rm-absorb")
    assert len(b["chars"]) == 1 and len(b["places"]) == 1 and len(b["hooks"]) == 1
    assert b["chars"][0]["progressions"][-1]["note"] == "签下契约"
    assert b["updated"] == 1


def test_list_relationships_joins_by_name(tmp_path, monkeypatch):
    from database import crud
    db, conn = _mk(tmp_path, monkeypatch, "rm-rel")
    conn.execute("INSERT INTO entities (id,name) VALUES ('char_沈砚','沈砚')")
    conn.execute("INSERT INTO entities (id,name) VALUES ('char_老K','老K')")
    conn.execute(
        "INSERT INTO relationships (entity1_id,entity2_id,relation_type,strength,first_chapter,last_chapter) "
        "VALUES ('沈砚','老K','enemy',30,1,2)"
    )
    conn.commit()
    rels = crud.list_relationships(conn)
    assert len(rels) == 1
    assert rels[0]["entity1_name"] == "沈砚" and rels[0]["entity2_name"] == "老K"
    conn.close()
