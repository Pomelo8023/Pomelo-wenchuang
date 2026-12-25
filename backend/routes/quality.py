# -*- coding: utf-8 -*-
"""设定圣经 / 整书体检 / 成品验收 / 句式体检

从 main.py 拆出（原第 2847–2984 行）。
共享对象（Pydantic 模型、路径与查库小工具）统一从 main 借；
main.py 在本文件之后才 include_router，且这些符号定义都更早，不构成循环导入。
"""
from fastapi import APIRouter

from main import (
    BaseModel,
    BibleApplyReq,
    BibleExtractReq,
    HTTPException,
    PROJECTS_DIR,
    _chapter_pairs,
    asyncio,
    crud,
    get_project_db,
    safe_project_name,
)

router = APIRouter()


@router.get("/api/projects/{name}/bible")
async def get_bible(name: str):
    from engine import canon_db
    safe = safe_project_name(name)
    b = canon_db.load(safe)
    b = await asyncio.to_thread(canon_db.hydrate_from_db, safe, b)
    rows = await asyncio.to_thread(_chapter_pairs, safe)
    mts = await asyncio.to_thread(canon_db.mentions, rows, b) if rows else []
    return {"summary": canon_db.summarize(b), "bible": b, "mentions": mts}


@router.post("/api/projects/{name}/bible/extract")
async def extract_bible(name: str, req: BibleExtractReq):
    """从指定章节抽取设定增量，先返回清单等用户确认"""
    from engine import canon_db
    safe = safe_project_name(name)
    conn = crud.get_conn(get_project_db(safe))
    row = crud.get_chapter(conn, req.chapter)
    conn.close()
    if not row:
        raise HTTPException(404, "章节不存在")
    b = canon_db.load(safe)
    b = await asyncio.to_thread(canon_db.hydrate_from_db, safe, b)
    delta = await asyncio.to_thread(canon_db.extract_delta, safe, req.chapter, row.get("content") or "", b)
    if not delta:
        return {"ok": False, "error": "模型没有返回可用设定", "summary": canon_db.summarize(b)}
    return {"ok": True, "chapter": req.chapter, "delta": delta,
            "pending": canon_db.pending_items(delta),
            "summary": canon_db.summarize(b)}


@router.post("/api/projects/{name}/bible/apply")
async def apply_bible(name: str, req: BibleApplyReq):
    """把用户勾选的条目并进设定库"""
    from engine import canon_db
    safe = safe_project_name(name)
    b = canon_db.load(safe)
    delta = canon_db.filter_delta(req.delta or {}, req.accept or [])
    stats = canon_db.merge(b, req.chapter, delta)
    canon_db.save(safe, b)
    b = await asyncio.to_thread(canon_db.hydrate_from_db, safe, b)
    return {"ok": True, "stats": stats, "summary": canon_db.summarize(b)}


# ===== 全书深扫 =====
class SweepReq(BaseModel):
    start: int = 0
    end: int = 0


@router.get("/api/projects/{name}/booksweep")
async def get_booksweep(name: str):
    from engine import booksweep
    return {"ok": True, "data": booksweep.saved(safe_project_name(name))}


@router.post("/api/projects/{name}/booksweep")
async def run_booksweep(name: str, req: SweepReq):
    """全稿深扫：代码级检查 + 跨章矛盾扫描"""
    from engine import booksweep
    safe = safe_project_name(name)
    return await asyncio.to_thread(booksweep.run, safe, req.start, req.end)

@router.get("/api/projects/{name}/ledger")
async def get_ledger(name: str):
    """伏笔台账"""
    from engine import booksweep
    return await asyncio.to_thread(booksweep.ledger, safe_project_name(name))


@router.get("/api/projects/{name}/blueprint")
async def get_blueprint(name: str):
    """图纸体检：书名/主角/世界观/大纲是否够开写（纯检查，不花额度）"""
    from engine import blueprint
    safe = safe_project_name(name)
    p = PROJECTS_DIR / safe / "story" / "state" / "canon.json"
    if not p.exists():
        raise HTTPException(404, "项目不存在")
    import json as _json3
    canon = _json3.loads(p.read_text(encoding="utf-8"))
    res = blueprint.check(canon)
    res["title"] = canon.get("title") or ""
    res["chapters"] = canon.get("chapters") or 0
    return res


@router.get("/api/projects/{name}/acceptance")
async def get_book_acceptance(name: str):
    """全书成品体检（纯统计，不花模型）：多少章过读者线、最常挂哪几项"""
    from engine import acceptance
    safe = safe_project_name(name)
    conn = crud.get_conn(get_project_db(safe))
    rows = conn.execute("SELECT chapter, content FROM chapters ORDER BY chapter").fetchall()
    conn.close()
    results = []
    detail = []
    for r in rows:
        res = await asyncio.to_thread(acceptance.check, r["content"] or "")
        results.append(res)
        detail.append({"chapter": r["chapter"], "score": res["score"], "total": res["total"],
                       "pass": res["pass"],
                       "fails": [d["label"] for d in res["dims"] if not d["ok"]]})
    return {"summary": acceptance.summarize(results), "chapters": detail}


@router.get("/api/projects/{name}/acceptance/{chapter}")
async def get_chapter_acceptance(name: str, chapter: int, model: int = 0):
    """单章成品体检；model=1 时额外让模型当读者打一次分（会消耗一次调用）"""
    from engine import acceptance
    safe = safe_project_name(name)
    conn = crud.get_conn(get_project_db(safe))
    row = crud.get_chapter(conn, chapter)
    conn.close()
    if not row:
        raise HTTPException(404, "章节不存在")
    text = row.get("content") or ""
    res = await asyncio.to_thread(acceptance.check, text)
    if model:
        m = await asyncio.to_thread(acceptance.llm_check, text, row.get("summary") or "", chapter)
        res = acceptance.merge(res, m)
    res["chapter"] = chapter
    res["fix_prompt"] = acceptance.repair_prompt(res)
    return res


@router.get("/api/projects/{name}/chapters/{chapter}/style")
async def get_chapter_style(name: str, chapter: int):
    """句式体检（纯统计，不花模型）"""
    from engine import style_scan
    safe = safe_project_name(name)
    conn = crud.get_conn(get_project_db(safe))
    row = crud.get_chapter(conn, chapter)
    conn.close()
    if not row:
        raise HTTPException(404, "章节不存在")
    res = await asyncio.to_thread(style_scan.scan, row.get("content") or "")
    res["chapter"] = chapter
    return res
