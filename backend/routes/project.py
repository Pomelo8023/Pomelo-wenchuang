# -*- coding: utf-8 -*-
"""项目只读查询路由（从 main.py 拆出）"""
import os
import re
import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from config import get_project_db, get_project_dir, PROJECTS_DIR, safe_project_name
from database import crud
from database.chapter_files import save_chapter_both

router = APIRouter(prefix="/api/projects", tags=["project"])


def _safe_title(title: str) -> str:
    """章节标题只保留安全字符，避免写文件时越界"""
    t = (title or "").replace("\r", " ").replace("\n", " ").strip()
    t = re.sub(r'[\\/:*?"<>|]', "", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    return (t or "未命名")[:40]


# ===== 章节 =====
@router.get("/{name}/chapters")
async def list_chapters(name: str):
    pname = safe_project_name(name)
    # 优先从数据库读章节，包括 review_score
    try:
        with crud.db_session(get_project_db(name)) as conn:
            rows = conn.execute("SELECT chapter as num, title, word_count, review_score FROM chapters ORDER BY chapter").fetchall()
        return {"chapters": [dict(row) for row in rows]}
    except Exception:
        pass
    
    # 降级：从文件系统读
    proj_dir = str(get_project_dir(pname))
    chapters_dir = os.path.join(proj_dir, "正文")
    chapters = []
    if os.path.exists(chapters_dir):
        files = [f for f in os.listdir(chapters_dir) if f.endswith('.md')]
        for f in files:
            m = re.match(r'第(\d+)章\s*(.*)', f.replace('.md', ''))
            if m:
                ch_num = int(m.group(1))
                title = m.group(2).strip() or f.replace('.md', '')
                chapters.append({"num": ch_num, "title": title, "review_score": 5})
        chapters.sort(key=lambda x: x["num"])
    return {"chapters": chapters}


@router.get("/{name}/chapters/{ch}")
async def get_chapter(name: str, ch: int):
    with crud.db_session(get_project_db(name)) as conn:
        c = crud.get_chapter(conn, ch)
    return c or {}


class ChapterUpdate(BaseModel):
    title: str = ""
    content: str = ""


@router.put("/{name}/chapters/{ch}")
async def update_chapter(name: str, ch: int, req: ChapterUpdate):
    pname = safe_project_name(name)
    conn = crud.get_conn(get_project_db(pname))
    try:
        old = crud.get_chapter(conn, ch)
    finally:
        conn.close()
    if not old:
        raise HTTPException(404, "章节不存在")
    title = req.title or old.get("title", "")
    content = req.content if req.content != "" else old.get("content", "")
    r = save_chapter_both(pname, ch, title, content, with_header=True)
    resp = {"status": "saved", "db": r["db"]}
    if r.get("warning"):
        resp["warning"] = r["warning"]
    return resp


@router.post("/{name}/chapters/{ch}/fix-length")
def fix_chapter_length(name: str, ch: int, req: dict = None):
    """把某一章补/删到设定字数区间（补是"接着往下写"，不重写全章）。

    用普通 def：内部要同步调用模型，放线程池执行，不能卡住整个后端事件循环。
    """
    import json as _json
    from engine import length_guard
    from engine.llm import chat as _chat

    conn = crud.get_conn(get_project_db(name))
    old = crud.get_chapter(conn, ch)
    if not old:
        conn.close()
        raise HTTPException(404, "章节不存在")
    content = old.get("content", "") or ""
    conn.close()

    canon = {}
    cpath = get_project_dir(name) / "story" / "state" / "canon.json"
    try:
        if cpath.exists():
            canon = _json.loads(cpath.read_text(encoding="utf-8"))
    except Exception:
        canon = {}

    lo, hi = length_guard.range_of(canon)
    body = req or {}
    if body.get("words_min"):
        lo = int(body["words_min"])
    if body.get("words_max"):
        hi = int(body["words_max"])

    before = length_guard.count(content)
    if lo <= before <= hi:
        return {"status": "ok", "before": before, "after": before, "changed": False,
                "msg": f"已在 {lo}–{hi} 字区间内，不用动"}

    res = length_guard.fix(content, lo, hi, _chat, chapter=ch, passes=2)
    # 续写有可能又把"场景N"之类的指令写出来，落库前再净化一次
    from engine.text_sanitize import sanitize as _sanitize
    from engine import prose_rules as _prose
    _san = _sanitize(res["text"])
    if _san["changed"]:
        res["text"] = _san["text"]
        res["after"] = length_guard.count(res["text"])
        res["log"].append(f"清除格式/批注残留 {len(_san['dropped'])} 行")
    if res["after"] == before:
        return {"status": "nochange", "before": before, "after": before,
                "log": res["log"], "msg": "模型没补出字数，稍后再试"}

    saved = save_chapter_both(safe_project_name(name), ch, old.get("title", ""), res["text"], with_header=True)
    resp = {"status": "ok", "before": before, "after": res["after"],
            "fixed": res["fixed"], "range": [lo, hi], "log": res["log"],
            "prose": _prose.audit(res["text"])}
    if saved.get("warning"):
        resp["warning"] = saved["warning"]
    return resp


@router.get("/{name}/emotion-arc")
async def get_emotion_arc(name: str):
    """情绪/节奏曲线：优先读 truth 里模型给的弧线，没有就用章节真实数据兜底。"""
    from engine.truth import TruthFile
    truth = TruthFile(get_project_dir(name))
    arc = truth.get_emotional_arc()
    if arc:
        return {"arc": arc, "source": "truth"}
    try:
        with crud.db_session(get_project_db(name)) as conn:
            rows = conn.execute(
                "SELECT chapter, word_count, review_score FROM chapters ORDER BY chapter ASC"
            ).fetchall()
        series = [{"chapter": r["chapter"],
                   "score": r["review_score"] if r["review_score"] is not None else 5,
                   "words": r["word_count"] or 0} for r in rows]
        return {"arc": series, "source": "chapters"}
    except Exception as e:
        return {"arc": [], "error": str(e)[:100]}


# ===== 人物 =====
@router.get("/{name}/characters")
async def list_characters(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        return crud.list_characters(conn)


@router.get("/{name}/characters/{cid}")
async def get_character(name: str, cid: str):
    with crud.db_session(get_project_db(name)) as conn:
        c = crud.get_character(conn, cid)
        changes = crud.list_state_changes(conn, entity_id=cid)
    return {**(c or {}), "state_changes": changes}


@router.put("/{name}/characters/{cid}")
async def update_character(name: str, cid: str, data: dict):
    pname = safe_project_name(name)
    conn = crud.get_conn(get_project_db(pname))
    try:
        # 只允许更新这些字段（白名单，杜绝 SQL 列名注入）
        allowed_fields = ["name", "role_type", "realm", "personality", "state", "notes", "archetype", "last_chapter"]
        updates = {k: v for k, v in data.items() if k in allowed_fields}
        if not updates:
            return {"ok": True}
        old_row = conn.execute("SELECT * FROM entities WHERE id = ?", (cid,)).fetchone()
        if not old_row:
            raise HTTPException(404, "人物不存在")
        old_dict = dict(old_row)
        old_name = old_dict.get("name", "")

        set_clause = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE entities SET {set_clause} WHERE id = ?", list(updates.values()) + [cid])

        # 改名同步：外键统一归到 cid；事件/伏笔摘要先掩码含旧名的其他人物全名再替换，避免子串误伤
        new_name = (updates.get("name") or "").strip() if isinstance(updates.get("name"), str) else updates.get("name")
        if new_name and old_name and old_name != new_name:
            conn.execute("UPDATE relationships SET entity1_id = ? WHERE entity1_id IN (?, ?)", (cid, cid, old_name))
            conn.execute("UPDATE relationships SET entity2_id = ? WHERE entity2_id IN (?, ?)", (cid, cid, old_name))
            if len(old_name) >= 2:
                # 真实表：events.summary 与 foreshadow_contracts.plant_summary/resolve_summary
                # （原先写的 timeline / foreshadows.characters 在 schema 中根本不存在，一改名必报错）
                all_names = [r[0] for r in conn.execute("SELECT name FROM entities WHERE name IS NOT NULL").fetchall()]
                longer = sorted({n for n in all_names if n and n != old_name and old_name in n}, key=len, reverse=True)
                for table, col in (("events", "summary"), ("foreshadow_contracts", "plant_summary"),
                                   ("foreshadow_contracts", "resolve_summary")):
                    rows = conn.execute(f"SELECT rowid, {col} FROM {table} WHERE {col} LIKE ?", (f"%{old_name}%",)).fetchall()
                    for r in rows:
                        txt = r[1] or ""
                        masked, saved = txt, []
                        for ln in longer:
                            if ln in masked:
                                ph = f"\x00{len(saved)}\x00"
                                masked = masked.replace(ln, ph)
                                saved.append((ph, ln))
                        new_txt = masked.replace(old_name, new_name)
                        for ph, orig in saved:
                            new_txt = new_txt.replace(ph, orig)
                        if new_txt != txt:
                            conn.execute(f"UPDATE {table} SET {col} = ? WHERE rowid = ?", (new_txt, r[0]))

        for k, new_v in updates.items():
            old_v = old_dict.get(k, "")
            if str(old_v) != str(new_v):
                conn.execute(
                    "INSERT INTO edit_history (table_name, record_id, field_name, old_value, new_value) VALUES (?, ?, ?, ?, ?)",
                    ("entities", cid, k, str(old_v), str(new_v))
                )
        conn.commit()
        return {"ok": True}
    except HTTPException:
        conn.rollback()
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(500, f"更新人物失败：{str(e)[:120]}")
    finally:
        conn.close()


@router.get("/{name}/edit-history")
async def get_edit_history(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        rows = conn.execute("SELECT * FROM edit_history ORDER BY edited_at DESC LIMIT 50").fetchall()
    return {"history": [dict(r) for r in rows]}


@router.get("/{name}/all-relationships")
async def get_all_relationships(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        rows = conn.execute("SELECT entity1_id as entity1, entity2_id as entity2, relation_type, strength FROM relationships").fetchall()
    return {"relationships": [dict(r) for r in rows]}


# ===== 伏笔手动管理 =====

@router.post("/{name}/foreshadow")
async def add_foreshadow(name: str, data: dict):
    """手动加伏笔"""
    with crud.db_session(get_project_db(name)) as conn:
        conn.execute(
            "INSERT INTO foreshadow_contracts (plant_chapter, plant_summary, type, strength, lifecycle, status) VALUES (?, ?, ?, ?, ?, 'active')",
            (
                data.get("plant_chapter", 1),
                data.get("plant_summary", ""),
                data.get("type", "plot"),
                data.get("strength", "medium"),
                data.get("lifecycle", "near-term")
            )
        )
        conn.commit()
    return {"ok": True}


@router.put("/{name}/foreshadow/{fid}/resolve")
async def resolve_foreshadow(name: str, fid: int, data: dict):
    """手动回收伏笔"""
    with crud.db_session(get_project_db(name)) as conn:
        conn.execute(
            "UPDATE foreshadow_contracts SET status = 'resolved', resolve_chapter = ?, resolve_summary = ? WHERE id = ?",
            (data.get("resolve_chapter", 1), data.get("resolve_summary", ""), fid)
        )
        conn.commit()
    return {"ok": True}


# ===== 关系 =====
@router.get("/{name}/relationships")
async def list_relationships(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        return crud.list_relationships(conn)


# ===== 状态变化 =====
@router.get("/{name}/state-changes")
async def list_state_changes(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        return crud.list_state_changes(conn)[:50]


# ===== 伏笔 =====
@router.get("/{name}/foreshadows")
async def list_foreshadows(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        return crud.list_all_foreshadows(conn)


# ===== 事件 =====
@router.get("/{name}/events")
async def list_events(name: str):
    with crud.db_session(get_project_db(name)) as conn:
        return crud.list_events(conn)


# ===== 日志 =====
@router.get("/{name}/logs")
async def list_logs(name: str, limit: int = 50):
    with crud.db_session(get_project_db(name)) as conn:
        return crud.list_logs(conn, limit=max(1, min(limit, 500)))


# ===== 设定 =====
def _get_canon_path(name: str):
    pname = safe_project_name(name)
    return PROJECTS_DIR / pname / "story" / "state" / "canon.json"


@router.get("/{name}/settings")
async def get_settings(name: str):
    canon_path = _get_canon_path(name)
    result = {}
    if canon_path.exists():
        canon = json.loads(canon_path.read_text(encoding="utf-8"))
        # 兼容历史数据：有的旧书只有 protagonist，没有 protagonist_name；页面的
        # “主角名”输入框只认 protagonist_name，这里统一补齐，避免页面显示为空、
        # 保存一次又把后端主角名冲掉。
        _pn = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
        canon["protagonist_name"] = _pn
        canon["protagonist"] = _pn
        if isinstance(canon.get("outline"), dict):
            phases = canon["outline"].get("phases", [])
            outline_text = ""
            for i, p in enumerate(phases):
                outline_text += f"第{i+1}阶段（{p.get('chapters','')}）：{p.get('summary','')}\n"
            canon["outline"] = outline_text.strip()
        # 这些字段在 canon 里可能是结构化列表（AI 一键生成/旧版数据），直接丢给 textarea
        # 会显示成 [object Object]。返回前统一转成人能读的文本，保存时仍保留原结构。
        if isinstance(canon.get("phases"), list):
            _phase_lines = []
            for i, p in enumerate(canon["phases"]):
                if isinstance(p, dict):
                    _phase_lines.append(f"第{i+1}阶段（{p.get('chapters','')}）：{p.get('summary','')}")
                elif p:
                    _phase_lines.append(str(p))
            canon["phases"] = "\n".join(_phase_lines)
        # 历史版本把“卷级大纲”dict 误写进 chapter_outline，这里兼容迁移，避免前端按字符串 split 崩掉
        if isinstance(canon.get("chapter_outline"), dict):
            _co_legacy = canon["chapter_outline"]
            if isinstance(_co_legacy.get("volumes"), list) and not canon.get("volume_outline"):
                canon["volume_outline"] = _co_legacy["volumes"]
            canon["chapter_outline"] = _co_legacy.get("chapters") or _co_legacy.get("phases") or []
        if isinstance(canon.get("chapter_outline"), list):
            _co_lines = []
            for e in canon["chapter_outline"]:
                if isinstance(e, dict):
                    _head = str(e.get("chapters") or e.get("chapter_range") or "").strip()
                    _body = str(e.get("summary") or e.get("title") or "").strip()
                    _co_lines.append((_head + "：" + _body).strip("：") if (_head or _body) else "")
                elif e:
                    _co_lines.append(str(e))
            canon["chapter_outline"] = "\n".join(x for x in _co_lines if x)
        if isinstance(canon.get("volume_outline"), (list, dict)):
            _vo = canon["volume_outline"]
            if isinstance(_vo, dict):
                _vo = _vo.get("volumes") or []
            _vo_lines = []
            if isinstance(_vo, list):
                for v in _vo:
                    if isinstance(v, dict):
                        _name = v.get("name") or v.get("title") or v.get("volume") or ""
                        _rg = v.get("chapters") or v.get("range") or ""
                        _desc = v.get("conflict") or v.get("summary") or ""
                        _vo_lines.append("；".join(x for x in [str(_rg), str(_name), str(_desc)] if x))
                    elif v:
                        _vo_lines.append(str(v))
            canon["volume_outline"] = "\n".join(_vo_lines)
        # 自动补 volume_outline 字段；兼容 null/异常类型，保证前端拿到的始终是可 split 的字符串
        if not isinstance(canon.get("volume_outline"), str):
            canon["volume_outline"] = ""
        result = canon
    
    # 从数据库读主观视角
    try:
        with crud.db_session(get_project_db(name)) as conn:
            pv_rows = conn.execute("""
                SELECT chapter, saw, heard, thoughts, feelings, new_knowledge
                FROM protagonist_views
                ORDER BY chapter ASC
            """).fetchall()
            result["protagonist_view_history"] = [dict(row) for row in pv_rows]
    except Exception:
        result["protagonist_view_history"] = []
    
    # 从数据库读世界观扩展
    try:
        with crud.db_session(get_project_db(name)) as conn:
            we_rows = conn.execute("SELECT ext_type, name, description, first_chapter FROM world_extensions").fetchall()
        world_ext = {"locations": [], "factions": [], "races": [], "items": []}
        for row in we_rows:
            ext_type = row["ext_type"]
            if ext_type in world_ext:
                world_ext[ext_type].append(row["name"])
        result["world_extension"] = world_ext
    except Exception:
        result["world_extension"] = {}

    # 总章数只有一个数：以 progress.total_chapters 为准（历史上真正生效的就是它），
    # 老设定里的 min/max 只作兜底，前端只填这一个框。
    fixed = 0
    try:
        with crud.db_session(get_project_db(name)) as conn:
            fixed = int(crud.get_progress(conn).get("total_chapters") or 0)
    except Exception:
        fixed = 0
    if not fixed:
        try:
            fixed = int(str(result.get("total_ch_max") or result.get("total_ch_min") or 0).strip() or 0)
        except (TypeError, ValueError):
            fixed = 0
    result["total_chapters_fixed"] = fixed or 100

    # 每章字数也归一成一个数
    words_fixed = 0
    for k in ("words_per", "words_max", "words_min"):
        try:
            words_fixed = int(str(result.get(k) or 0).strip() or 0)
        except (TypeError, ValueError):
            words_fixed = 0
        if words_fixed:
            break
    result["words_fixed"] = words_fixed or 2000

    # 参考小说元信息：设定页用来显示上传状态 / 章节数 / 当前参考方式
    try:
        from engine import reference_novel as _refnovel
        result["reference"] = _refnovel.describe(PROJECTS_DIR / safe_project_name(name), result)
    except Exception:
        result["reference"] = {"exists": False, "mode": "", "modes": {}}

    return result


@router.get("/{name}/timeline")
async def get_timeline(name: str):
    pname = safe_project_name(name)
    timeline_path = PROJECTS_DIR / pname / "story" / "state" / "timeline.json"
    if timeline_path.exists():
        return json.loads(timeline_path.read_text(encoding="utf-8"))
    return []
