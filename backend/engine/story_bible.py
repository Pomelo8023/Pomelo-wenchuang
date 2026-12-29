# -*- coding: utf-8 -*-
"""灵云文创 · Story Bible（Reflector 模式）

旧写法：模型一次输出 new_facts + relations + world_note，代码 unpack 完
直接写 canon 和 relationships 表。模型重复给事实、给个空人名、给个
strength=300，都会原样进库，canon 越写越脏。

新写法分两步，模型只负责"提议"：
    1. propose_delta()  —— 只跑 LLM，返回原始 delta，不写任何东西
    2. apply_delta()    —— 纯代码：reflector 校验 → 与已有事实去重 → 落库
中间任何一步校验不过的项直接丢弃，不阻断本章提交。
"""
import json

from engine.llm import chat
from engine import reflector


def build_prompt(chapter: int, title: str, draft: str, pp: dict, canon: dict, existing_rel: list) -> str:
    bible = canon.get("story_bible") or {}
    existing_facts = (bible.get("facts") or [])[-40:]
    chars = [c.get("name", "") for c in (pp.get("characters") or []) if isinstance(c, dict) and c.get("name")]

    return f"""你是小说故事线管理员。第{chapter}章《{title}》刚写完，只提取本章【新增】的事实与关系变化。

【本章开头】
{draft[:600]}

【本章出场人物】：{', '.join(chars) if chars else '无'}

【已有事实（不要重复，也不要改写它们）】：
{'; '.join(existing_facts[-20:]) if existing_facts else '无'}

【已有关系（不要重复）】：
{'; '.join(existing_rel) if existing_rel else '无'}

只输出 JSON，字段固定，不要多写：
{{
  "new_facts": ["本章新增设定/地点/物品，一句话一条，最多5条"],
  "relations": [{{"e1":"人物A","e2":"人物B","type":"friend|enemy|family|lover|mentor","strength":-50到50整数}}],
  "world_note": "本章末世界状态一句话"
}}

规则：
- 只写这一章新出现的、以后写下去必须记住的事实；旧事实不要复述。
- 没有新事实就返回空数组。不确定的宁可不写。
- 直接输出 JSON。"""


def propose_delta(canon: dict, chapter: int, title: str, draft: str, pp: dict, conn=None) -> dict:
    """只问模型，不落库。失败返回空 delta。"""
    existing_rel = []
    if conn is not None:
        try:
            rows = conn.execute(
                "SELECT entity1_id, entity2_id, relation_type FROM relationships "
                "ORDER BY last_chapter DESC LIMIT 20"
            ).fetchall()
            existing_rel = [f"{r['entity1_id']}-{r['entity2_id']}({r['relation_type']})" for r in rows]
        except Exception:
            existing_rel = []

    prompt = build_prompt(chapter, title, draft, pp, canon, existing_rel)
    try:
        text = chat(messages=[{"role": "user", "content": prompt}],
                    temperature=0.2, max_tokens=600, fast=True, role="judge", stage="story_bible")
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return json.loads(text)
    except Exception as e:
        return {"new_facts": [], "relations": [], "world_note": "", "_error": str(e)[:80]}


def apply_delta(conn, canon: dict, chapter: int, delta: dict) -> dict:
    """纯代码落库：校验 → 去重 → 写 canon / relationships 表。"""
    clean, report = reflector.validate_delta(delta, chapter)

    bible = canon.get("story_bible") or {}
    existing = list(bible.get("facts") or [])

    added = 0
    for fact in clean["new_facts"]:
        # 与已有事实判重（片段重合即视为同一条），避免同一设定反复入库
        if any(reflector._overlap(fact, old) for old in existing[-60:]):
            continue
        existing.append(f"[第{chapter}章] {fact}")
        added += 1
    bible["facts"] = existing[-100:]
    if clean["world_note"]:
        bible["world_state"] = clean["world_note"]
    canon["story_bible"] = bible

    n_rel = 0
    for r in clean["relations"]:
        e1, e2 = r["e1"], r["e2"]
        # 归一顺序：否则"沈砚-老K"和"老K-沈砚"会存成两条，关系图里翻倍
        if e1 > e2:
            e1, e2 = e2, e1
        try:
            row = conn.execute(
                "SELECT id FROM relationships WHERE "
                "(entity1_id=? AND entity2_id=?) OR (entity1_id=? AND entity2_id=?)",
                (e1, e2, e2, e1)
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE relationships SET entity1_id=?, entity2_id=?, strength=?, relation_type=?, last_chapter=? WHERE id=?",
                    (e1, e2, r["strength"], r["type"], chapter, row["id"])
                )
            else:
                conn.execute(
                    "INSERT INTO relationships (entity1_id, entity2_id, relation_type, strength, first_chapter, last_chapter) "
                    "VALUES (?,?,?,?,?,?)",
                    (e1, e2, r["type"], r["strength"], chapter, chapter)
                )
                n_rel += 1
        except Exception:
            continue

    return {
        "facts_added": added,
        "relations_added": n_rel,
        "proposed_facts": len(clean["new_facts"]),
        "dropped": report.get("dropped", 0),
        "clamped": report.get("clamped", 0),
    }


def update_story_bible(conn, canon: dict, project_name: str, chapter: int, title: str, draft: str, pp: dict) -> dict:
    """兼容旧调用：提议 + 校验 + 落库，一步完成。"""
    delta = propose_delta(canon, chapter, title, draft, pp, conn=conn)
    if delta.get("_error"):
        return {"facts_added": 0, "relations_added": 0, "error": delta["_error"]}
    try:
        res = apply_delta(conn, canon, chapter, delta)
        conn.commit()
        return res
    except Exception as e:
        return {"facts_added": 0, "relations_added": 0, "error": str(e)[:80]}
