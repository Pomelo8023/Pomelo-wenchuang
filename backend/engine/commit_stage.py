# -*- coding: utf-8 -*-
"""章节入库阶段（从 engine/engine.py 的 run_engine 内联块抽离并收敛）。

统一收纳：伏笔新埋/回收、感情线、世界观扩展、主角视角、人物 upsert、时间线事件、
人物状态变化与故事圣经增量。所有函数显式传参、不依赖外层闭包，可独立做单测。
事务约定：仍在调用方的整章原子事务内执行——伏笔/感情线/人物失败向外抛异常由调用方整章回滚；
世界观扩展/主角视角/事件/状态变化/故事圣经维持原有“仅告警不阻断整章”的容错语义。
"""
from database import crud
from engine.text_utils import safe_str
import diagnostics as _diag

__all__ = [
    "run_foreshadow_stage",
    "persist_foreshadows",
    "persist_romance",
    "persist_world_extension",
    "persist_protagonist_view",
    "persist_characters",
    "persist_auxiliary_records",
]


def _overlap_3gram(a: str, b: str) -> bool:
    a, b = a or "", b or ""
    if not a or not b:
        return False
    grams_a = {a[i:i + 3] for i in range(len(a) - 2)}
    return any(g in b for g in grams_a)


def persist_foreshadows(conn, *, project_name: str, chapter: int, pp: dict, beat: dict,
                        truth, pending_truth: list, emit) -> tuple:
    """伏笔新埋与回收（含导演悬念兜底合并）；返回 (新埋条数, 回收条数)。"""
    emit({"type": "step", "chapter": chapter, "msg": "开始伏笔入库..."})
    try:
        b = beat or {}
        plant = safe_str(b.get("hook_to_plant") or "")
        if plant:
            existing_new = pp.get("new_foreshadows", []) or []
            already = [safe_str(fs.get("summary", "")) for fs in existing_new if isinstance(fs, dict)]
            if not any((plant[:10] in s) or (s[:10] in plant) for s in already if s):
                existing_new.append({"summary": plant, "type": "悬念", "strength": "medium"})
                pp["new_foreshadows"] = existing_new
        resolve = safe_str(b.get("hook_resolve_summary") or "")
        if resolve:
            existing_res = pp.get("resolved_foreshadows", []) or []
            already_r = [s for s in existing_res if isinstance(s, str)]
            if not any((resolve[:10] in s) or (s[:10] in resolve) for s in already_r if s):
                existing_res.append(resolve)
                pp["resolved_foreshadows"] = existing_res
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    n_new = 0
    n_resolved = 0
    for fs in pp.get("new_foreshadows", []) or []:
        if not isinstance(fs, dict):
            fs = {"summary": fs}
        raw_summary = fs.get("summary") or ""
        summary = (str(raw_summary.get("内容") or raw_summary.get("content") or "")
                   if isinstance(raw_summary, dict) else str(raw_summary)).strip()
        if not summary:
            continue
        try:
            from engine.vectorstore import is_duplicate, add_to_dedup
            if is_duplicate(project_name, summary, "foreshadow"):
                continue
            add_to_dedup(project_name, summary, "foreshadow")
        except Exception:
            pass
        n_new += 1
        crud.add_foreshadow(conn, {
            "plant_chapter": chapter, "plant_summary": summary,
            "type": fs.get("type", "悬念"), "strength": fs.get("strength", "medium"),
        })
        hid = f"hook_{chapter}_{abs(hash(summary)) % 100000}"
        pending_truth.append(("add", hid, {
            "plant_chapter": chapter, "summary": summary, "type": fs.get("type", "悬念"),
        }))

    resolved_list = pp.get("resolved_foreshadows", []) or []
    if resolved_list:
        active_rows = crud.list_active_foreshadows(conn)
        for r_summary in resolved_list:
            r_summary = safe_str(r_summary or "")
            if not r_summary:
                continue
            matched = None
            for row in active_rows:
                if _overlap_3gram(row["plant_summary"], r_summary):
                    matched = row
                    break
            if matched:
                crud.resolve_foreshadow(conn, matched["id"], chapter, r_summary)
                n_resolved += 1
            for hid, h in truth.get_active_hooks().items():
                if _overlap_3gram(h.get("summary", ""), r_summary):
                    pending_truth.append(("resolve", hid, chapter, r_summary))
                    n_resolved += 1
                    break
    if n_new or n_resolved:
        emit({"type": "step", "chapter": chapter, "msg": f"伏笔落地：新埋 {n_new} 条、回收 {n_resolved} 条"})
    return n_new, n_resolved


def rollback_romance_chapter(conn, chapter: int) -> int:
    """回滚某章在感情线上加过的 delta（重写旧章前调用，幂等）。返回回滚的记录数。"""
    try:
        rows = conn.execute(
            "SELECT relationship_id, delta FROM relationship_changes WHERE chapter = ?",
            (int(chapter),),
        ).fetchall()
    except Exception:
        return 0
    if not rows:
        return 0
    affected = set()
    for r in rows:
        rid = int(r["relationship_id"] or 0)
        delta = int(r["delta"] or 0)
        affected.add(rid)
        if rid and delta:
            conn.execute("UPDATE relationships SET strength = strength - ? WHERE id = ?", (delta, rid))
    conn.execute("DELETE FROM relationship_changes WHERE chapter = ?", (int(chapter),))
    for rid in affected:
        left = conn.execute(
            "SELECT COUNT(*) c, MAX(chapter) mc FROM relationship_changes WHERE relationship_id = ?",
            (rid,),
        ).fetchone()
        if left and int(left["c"] or 0) > 0:
            conn.execute("UPDATE relationships SET last_chapter = ? WHERE id = ?", (left["mc"], rid))
        else:
            rel = conn.execute(
                "SELECT first_chapter FROM relationships WHERE id = ?", (rid,)
            ).fetchone()
            if rel and int(rel["first_chapter"] or 0) == int(chapter):
                conn.execute("DELETE FROM relationships WHERE id = ?", (rid,))
            elif rel:
                conn.execute(
                    "UPDATE relationships SET last_chapter = COALESCE(first_chapter, last_chapter) WHERE id = ?",
                    (rid,),
                )
    conn.commit()
    return len(rows)


def persist_romance(conn, *, chapter: int, pp: dict, emit) -> int:
    """感情线写入：统一用真实 entities.id 作为关系外键，姓名顺序归一防反向重复。

    每笔变化按章记到 relationship_changes；重写同一章时先回滚旧 delta 再记新 delta，
    避免“重写一次好感度就多累加一次”。
    """
    emit({"type": "step", "chapter": chapter, "msg": "开始处理感情线..."})
    try:
        rb_n = rollback_romance_chapter(conn, chapter)
        if rb_n:
            emit({"type": "step", "chapter": chapter, "msg": f"已回滚本章旧感情线变化 {rb_n} 条"})
    except Exception as _e_rb:
        emit({"type": "warning", "chapter": chapter, "msg": f"感情线旧变化回滚失败：{str(_e_rb)[:60]}"})
    romance_changes = pp.get("romance_changes", []) or []
    if romance_changes:
        for rc in romance_changes:
            e1 = str(rc.get("entity1") or "").strip()
            e2 = str(rc.get("entity2") or "").strip()
            try:
                delta = int(rc.get("strength_delta", 0) or 0)
            except (TypeError, ValueError):
                delta = 0
            if not e1 or not e2:
                continue
            if e1.startswith("char_") or e2.startswith("char_") or e1.isdigit() or e2.isdigit():
                continue
            if e1 > e2:
                e1, e2 = e2, e1
            cid1 = crud.upsert_character(conn, {"name": e1, "entity_type": "character"})
            cid2 = crud.upsert_character(conn, {"name": e2, "entity_type": "character"})
            existing = conn.execute(
                "SELECT * FROM relationships WHERE entity1_id = ? AND entity2_id = ? AND relation_type = 'lover'",
                (cid1, cid2),
            ).fetchone()
            if existing:
                relation_id = int(existing["id"])
                new_strength = existing["strength"] + delta
                conn.execute(
                    "UPDATE relationships SET strength = ?, last_chapter = ? WHERE id = ?",
                    (new_strength, chapter, relation_id),
                )
            else:
                relation_id = crud.add_relationship(conn, e1, e2, "lover", delta, chapter)
            if delta:
                conn.execute(
                    "INSERT INTO relationship_changes (chapter, relationship_id, delta) VALUES (?, ?, ?)",
                    (int(chapter), int(relation_id), int(delta)),
                )
        conn.commit()
        emit({"type": "step", "chapter": chapter, "msg": f"感情线更新：{len(romance_changes)} 条变化"})
    return len(romance_changes)


def persist_world_extension(conn, *, chapter: int, pp: dict, emit) -> None:
    """世界观扩展（去重追加；异常仅告警，不触发整章回滚）。"""
    emit({"type": "step", "chapter": chapter, "msg": "开始处理世界观扩展..."})
    world_ext = pp.get("world_extension", {}) or {}
    if world_ext:
        try:
            for ext_type in ("locations", "factions", "races", "items"):
                for item_name in world_ext.get(ext_type, []):
                    if not item_name:
                        continue
                    existing = conn.execute(
                        "SELECT id FROM world_extensions WHERE ext_type = ? AND name = ?",
                        (ext_type, item_name),
                    ).fetchone()
                    if not existing:
                        conn.execute(
                            "INSERT INTO world_extensions (ext_type, name, first_chapter) VALUES (?, ?, ?)",
                            (ext_type, item_name, chapter),
                        )
            conn.commit()
            emit({"type": "step", "chapter": chapter, "msg": "世界观扩展已更新"})
        except Exception as e:
            emit({"type": "warning", "chapter": chapter, "msg": f"世界观扩展保存失败：{e}"})


def persist_protagonist_view(conn, *, chapter: int, pp: dict, emit) -> None:
    """主角视角（重写章节先删旧记录；异常仅告警不阻断整章）。"""
    pview = pp.get("protagonist_view", {}) or {}
    emit({"type": "step", "chapter": chapter, "msg": f"主角视角：{'有数据' if pview else 'AI没有返回'}"})
    if pview and (pview.get("saw") or pview.get("thoughts") or pview.get("feelings")):
        try:
            conn.execute("DELETE FROM protagonist_views WHERE chapter = ?", (chapter,))
            conn.execute(
                "INSERT INTO protagonist_views (chapter, saw, heard, thoughts, feelings, new_knowledge) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (chapter, pview.get("saw", ""), pview.get("heard", ""), pview.get("thoughts", ""),
                 pview.get("feelings", ""), pview.get("new_knowledge", "")),
            )
            conn.commit()
            emit({"type": "step", "chapter": chapter, "msg": "主角视角已记录"})
        except Exception as e:
            emit({"type": "warning", "chapter": chapter, "msg": f"主角视角保存失败：{e}"})


def run_foreshadow_stage(conn, *, project_name: str, chapter: int, pp: dict, beat: dict,
                         truth, pending_truth: list, emit) -> None:
    """编排伏笔与感情线（异常外抛整章回滚）+ 世界观扩展与主角视角（容错告警）。"""
    persist_foreshadows(conn, project_name=project_name, chapter=chapter, pp=pp, beat=beat,
                        truth=truth, pending_truth=pending_truth, emit=emit)
    persist_romance(conn, chapter=chapter, pp=pp, emit=emit)
    persist_world_extension(conn, chapter=chapter, pp=pp, emit=emit)
    persist_protagonist_view(conn, chapter=chapter, pp=pp, emit=emit)


def persist_characters(conn, *, chapter: int, pp: dict, canon: dict, emit) -> dict:
    """人物 upsert 入库，返回 {姓名: 真实 entities.id} 映射供 state_changes 使用。失败向外抛异常。"""
    emit({"type": "step", "chapter": chapter, "msg": "开始人物入库..."})
    char_ids = {}
    for c in pp.get("characters", []) or []:
        if not isinstance(c, dict):
            c = {"name": safe_str(c)}
        name = safe_str(c.get("name") or "")
        if not name:
            continue
        existing = crud.get_character(conn, name) or {}
        cid = crud.upsert_character(conn, {
            "id": crud.canonical_char_id(name),
            "name": name,
            "aliases": existing.get("aliases", "[]"),
            "role_type": ("protagonist" if name == str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
                          else existing.get("role_type", "support")),
            "realm": existing.get("realm", ""),
            "personality": existing.get("personality", ""),
            "abilities": existing.get("abilities", "[]"),
            "state": c.get("state_change") or existing.get("state", ""),
            "first_chapter": existing.get("first_chapter", chapter),
            "last_chapter": chapter,
            "notes": existing.get("notes", ""),
            "archetype": c.get("archetype") or existing.get("archetype", "npc"),
        })
        char_ids[name] = cid
    return char_ids


def persist_auxiliary_records(conn, *, chapter: int, pp: dict, toggles: dict, char_ids: dict,
                              canon: dict, sb_delta, emit):
    """事件 / 人物状态变化 / 故事圣经增量（保持各项独立告警容错，不抛异常阻断整章）。"""
    sb_result = None
    try:
        emit({"type": "step", "chapter": chapter, "msg": "开始时间线入库..."})
        n_events = len(pp.get("events") or [])
        for ev in (pp.get("events") or []):
            crud.add_event(conn, chapter, ev.get("type", "unknown"), ev.get("summary", ""), 5)
        if n_events > 0:
            emit({"type": "step", "chapter": chapter, "msg": f"时间线更新：{n_events} 个事件已入库"})
    except Exception as e:
        emit({"type": "warning", "chapter": chapter, "msg": f"事件入库失败: {e}"})

    if toggles.get("state_changes", True):
        try:
            n_sc = 0
            for c in pp.get("characters", []) or []:
                if not isinstance(c, dict):
                    continue
                sc = safe_str(c.get("state_change") or "")
                name = safe_str(c.get("name") or "")
                if sc and name:
                    conn.execute(
                        "INSERT INTO state_changes (entity_id, chapter, change_type, new_value) VALUES (?,?,?,?)",
                        (char_ids.get(name) or crud.canonical_char_id(name), chapter, "state", sc[:200]),
                    )
                    n_sc += 1
            conn.commit()
            if n_sc:
                emit({"type": "step", "chapter": chapter, "msg": f"人物状态记录：{n_sc} 条变化已入库"})
        except Exception as e:
            emit({"type": "warning", "chapter": chapter, "msg": f"人物状态记录失败: {str(e)[:80]}"})

    try:
        from engine import story_bible as _sb_mod
        if sb_delta and not sb_delta.get("_error"):
            sb_result = _sb_mod.apply_delta(conn, canon, chapter, sb_delta)
            if sb_result.get("facts_added") or sb_result.get("relations_added"):
                emit({"type": "step", "chapter": chapter,
                      "msg": f"故事圣经更新：新事实 {sb_result.get('facts_added', 0)} 条、关系 {sb_result.get('relations_added', 0)} 条"
                             + (f"（丢弃 {sb_result['dropped']} 项脏数据）" if sb_result.get("dropped") else "")})
            elif sb_result.get("dropped"):
                emit({"type": "step", "chapter": chapter,
                      "msg": f"故事圣经：模型提议 {sb_result['dropped']} 项不合规，已全部丢弃"})
        elif sb_delta and sb_delta.get("_error"):
            emit({"type": "warning", "chapter": chapter,
                  "msg": f"故事圣经提取异常（已跳过）: {sb_delta['_error']}"})
    except Exception as e:
        emit({"type": "warning", "chapter": chapter, "msg": f"故事圣经更新失败: {str(e)[:80]}"})

    return sb_result
