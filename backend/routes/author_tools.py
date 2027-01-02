# -*- coding: utf-8 -*-
"""作者信任包路由：提示词检查器 / 设定变更回执 / 可恢复备份。

从 main.py 拆出但不直接 from main import PROJECTS_DIR：统一走 config.PROJECTS_DIR，
这样测试隔离目录与运行时目录都取到同一个值。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import config
from config import safe_project_name
from database import crud
from engine import prompt_inspector, truth_diff, backup_store, production_report, truth_store, branch_store, plugins as plugin_engine

router = APIRouter(prefix="/api/projects", tags=["author-tools"])


class TruthConfirmBody(BaseModel):
    chapter: int = 0
    note: str = ""


class BackupRestoreBody(BaseModel):
    point_id: str = ""
    confirm: bool = False


class KnowledgeBody(BaseModel):
    character: str = ""
    fact: str = ""
    chapter: int = 0
    quote: str = ""


class BranchCreateBody(BaseModel):
    chapter: int = 1
    instruction: str = ""
    title: str = ""


def _project_dir(name: str) -> tuple[str, Path]:
    try:
        pname = safe_project_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    pdir = Path(config.PROJECTS_DIR) / pname
    if not pdir.is_dir() or not (pdir / "story.db").exists():
        raise HTTPException(404, "项目不存在，请从书架重新进入")
    return pname, pdir


def _job_running(name: str) -> bool:
    try:
        import main as _main
        job = _main.running_jobs.get(name)
        if job and job.get("thread") is not None and job["thread"].is_alive():
            return True
    except Exception:
        pass
    try:
        pdir = Path(config.PROJECTS_DIR) / name
        conn = crud.get_conn(pdir / "story.db")
        try:
            pr = crud.get_progress(conn) or {}
        finally:
            conn.close()
        return str(pr.get("status") or "").lower() in ("running", "writing", "generating", "queued", "pending")
    except Exception:
        return False


# ===== 提示词 / Token 检查器 =====
@router.get("/{name}/prompt-preview")
async def prompt_preview(name: str, chapter: int = 0):
    """只读预览第 N 章将发给写手的 system/user 消息与分段 token 估算，不调用模型、不改数据。"""
    _pname, pdir = _project_dir(name)
    try:
        return prompt_inspector.inspect(pdir, chapter=chapter)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"生成提示词预览失败：{str(e)[:120]}")


# ===== 每章生产报告 =====
@router.get("/{name}/chapters/{chapter}/report")
async def chapter_production_report(name: str, chapter: int):
    """一章写完后的只读生产报告：验收/审稿提示/Token/设定变更/备份，全部来自本地数据。"""
    pname, pdir = _project_dir(name)
    if chapter <= 0 or chapter > 100000:
        raise HTTPException(400, "章号不合法")
    try:
        rep = production_report.build(pdir, chapter)
    except Exception as e:
        raise HTTPException(500, f"生成生产报告失败：{str(e)[:120]}")
    if not rep:
        raise HTTPException(404, f"第{chapter}章还没有正文，暂时没有生产报告")
    return rep


# ===== 设定变更回执（diff 确认卡）=====
@router.get("/{name}/truth/diff")
async def truth_diff_latest(name: str):
    pname, pdir = _project_dir(name)
    rec = truth_diff.load_latest(pdir)
    awaiting = False
    progress = {}
    try:
        conn = crud.get_conn(pdir / "story.db")
        try:
            pr = crud.get_progress(conn) or {}
        finally:
            conn.close()
        progress = {k: pr.get(k) for k in ("status", "current_step", "current_chapter", "total_chapters", "last_error")}
        awaiting = str(pr.get("current_step") or "") == "awaiting_truth_confirm"
    except Exception:
        pass
    return {"diff": rec, "awaiting": awaiting, "progress": progress}


@router.post("/{name}/truth/confirm")
async def truth_confirm(name: str, body: TruthConfirmBody):
    pname, pdir = _project_dir(name)
    rec = truth_diff.load_latest(pdir)
    if not rec:
        raise HTTPException(404, "还没有可核对的设定变更回执；写完一章后会自动生成")
    rec2 = truth_diff.confirm(pdir, chapter=int(body.chapter or 0), note=body.note or "")
    progress = {}
    try:
        conn = crud.get_conn(pdir / "story.db")
        try:
            pr = crud.get_progress(conn) or {}
            progress = {k: pr.get(k) for k in ("status", "current_step", "current_chapter", "total_chapters", "last_error")}
            if (str(pr.get("current_step") or "") == "awaiting_truth_confirm"
                    and rec2 and rec2.get("confirmed")
                    and (not body.chapter or int(rec2.get("chapter") or 0) == int(body.chapter))):
                crud.update_progress(conn, status="stopped", current_step="truth_confirmed", last_error="")
                progress.update({"status": "stopped", "current_step": "truth_confirmed", "last_error": ""})
        finally:
            conn.close()
    except Exception:
        pass
    return {"ok": True, "diff": rec2, "progress": progress}


# ===== 备份与一键恢复 =====
# ===== 角色认知账本 =====
@router.get("/{name}/knowledge")
async def list_knowledge(name: str, character: str = "", before_chapter: int = 0):
    """列出角色认知条目；before_chapter>0 时只看“截至该章开始前已知”，用于对照写作时点。"""
    _pname, pdir = _project_dir(name)
    truth = truth_store.load(pdir)
    if int(before_chapter or 0) > 0:
        entries = truth_store.knowledge_as_of(truth, int(before_chapter))
    else:
        entries = []
        for k in truth.get("knowledge") or []:
            if not isinstance(k, dict):
                continue
            nm, ft = str(k.get("character") or "").strip(), str(k.get("fact") or "").strip()
            if not nm or not ft:
                continue
            entries.append({
                "id": k.get("id") or "", "character": nm, "fact": ft,
                "chapter": int(k.get("chapter") or 0),
                "quote": str(k.get("quote") or ""),
                "source": str(k.get("source") or "chapter"),
                "created_at": str(k.get("created_at") or ""),
            })
        entries.sort(key=lambda x: (-int(x.get("chapter") or 0), str(x.get("character") or ""), str(x.get("id") or "")))
    if character.strip():
        want = character.strip()
        entries = [e for e in entries if e["character"] == want]
    grouped_map: dict[str, list] = {}
    for e in entries:
        grouped_map.setdefault(e["character"], []).append(e)
    grouped = [{"character": nm, "items": items} for nm, items in
               sorted(grouped_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    return {"entries": entries, "grouped": grouped, "characters": sorted(grouped_map.keys()),
            "total": len(entries), "before_chapter": int(before_chapter or 0)}


@router.post("/{name}/knowledge")
async def add_knowledge(name: str, body: KnowledgeBody):
    _pname, pdir = _project_dir(name)
    if _job_running(name):
        raise HTTPException(409, "正在生成中，等本章结束后再改角色认知账本")
    try:
        entry = truth_store.add_knowledge(pdir, body.character, body.fact,
                                          chapter=int(body.chapter or 0), quote=body.quote or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"保存角色认知失败：{str(e)[:120]}")
    return {"ok": True, "entry": entry}


@router.delete("/{name}/knowledge/{kid}")
async def delete_knowledge(name: str, kid: str):
    _pname, pdir = _project_dir(name)
    if _job_running(name):
        raise HTTPException(409, "正在生成中，等本章结束后再删角色认知账本")
    try:
        ok = truth_store.remove_knowledge(pdir, kid)
    except Exception as e:
        raise HTTPException(500, f"删除角色认知失败：{str(e)[:120]}")
    if not ok:
        raise HTTPException(404, "这条认知记录不存在或已被删除")
    return {"ok": True}


# ===== 章节分支 What-if =====
@router.get("/{name}/branches")
async def list_branches(name: str, chapter: int = 0):
    _pname, pdir = _project_dir(name)
    return {"chapter": int(chapter or 0), "branches": branch_store.list_branches(pdir, int(chapter or 0))}


@router.post("/{name}/branches")
def create_branch(name: str, body: BranchCreateBody):
    """生成一个章节分支版本：只落故事分支目录与 edit_history，不覆盖主线正文/设定。"""
    _pname, pdir = _project_dir(name)
    if _job_running(name):
        raise HTTPException(409, "正在生成中，等本章结束后再写分支版本")
    if int(body.chapter or 0) <= 0:
        raise HTTPException(400, "章号不合法")
    instruction = str(body.instruction or "").strip()
    if not instruction:
        raise HTTPException(400, "先写清楚 What-if 假设，例如：如果林砚没有拿到账本")
    if len(instruction) > 500:
        raise HTTPException(400, "分支假设太长（最多 500 字）")
    try:
        branch = branch_store.generate_branch(pdir, int(body.chapter), instruction, title=body.title or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"生成分支版本失败：{str(e)[:160]}")
    return {"ok": True, "branch": branch}


@router.get("/{name}/branches/{branch_id}")
async def get_branch(name: str, branch_id: str):
    _pname, pdir = _project_dir(name)
    res = branch_store.get_branch_with_mainline(pdir, branch_id)
    if not res:
        raise HTTPException(404, "分支版本不存在或已删除")
    return res


@router.delete("/{name}/branches/{branch_id}")
async def delete_branch(name: str, branch_id: str):
    _pname, pdir = _project_dir(name)
    if _job_running(name):
        raise HTTPException(409, "正在生成中，等本章结束后再删除分支版本")
    try:
        ok = branch_store.delete_branch(pdir, branch_id)
    except Exception as e:
        raise HTTPException(500, f"删除分支版本失败：{str(e)[:120]}")
    if not ok:
        raise HTTPException(404, "分支版本不存在或已删除")
    return {"ok": True}


@router.get("/{name}/backups")
async def list_backups(name: str):
    _pname, pdir = _project_dir(name)
    pts = backup_store.list_restore_points(pdir, config.PROJECTS_DIR)
    return {"points": pts, "project": pdir.name}


@router.post("/{name}/backups/create")
async def create_backup(name: str):
    pname, pdir = _project_dir(name)
    if _job_running(pname):
        raise HTTPException(409, "这本书正在生成中，先暂停再创建备份")
    try:
        pt = backup_store.create_restore_point(pdir, label="手动备份", include_body=True)
        return {"ok": True, "point": pt}
    except Exception as e:
        raise HTTPException(500, f"创建备份失败：{str(e)[:120]}")


@router.post("/{name}/backups/restore")
async def restore_backup(name: str, body: BackupRestoreBody):
    pname, pdir = _project_dir(name)
    if not body.confirm:
        raise HTTPException(400, "恢复会覆盖当前正文与设定，需要先确认")
    if _job_running(pname):
        raise HTTPException(409, "这本书正在生成中，先暂停并等它停稳后再恢复备份")
    try:
        return backup_store.restore_point(pdir, config.PROJECTS_DIR, body.point_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    except Exception as e:
        raise HTTPException(500, f"恢复失败：{str(e)[:160]}")

# ===== 第 6 章：插件运行结果（只读）=====
@router.get("/{name}/plugin-results")
async def project_plugin_results(name: str, limit: int = 20, plugin_id: str = ""):
    """读取本项目中已落盘的插件结果（章节统计等），不执行插件代码、不改任何数据。"""
    _pname, pdir = _project_dir(name)
    try:
        return plugin_engine.list_results(pdir, limit=limit, plugin_id=plugin_id)
    except Exception as e:
        raise HTTPException(500, f"读取插件结果失败：{str(e)[:120]}")
