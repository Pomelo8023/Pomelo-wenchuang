# -*- coding: utf-8 -*-
"""进度状态唯一出口与收尾裁决模块。

规则：
1. 循环中途的特定终态（用户暂停、设定冲突 error、质量熔断 blocked、连续失败 stopped、
   单章完成 single_chapter_done）统一登记进 ProgressTracker.terminal 并立即落库，
   保证即使中途 return 也不会让前端一直卡在 running。
2. 收尾只调用 ProgressTracker.finalize(plan) 一次；它通过纯函数 resolve_terminal
   决定最终 status/current_step/last_error，禁止把特定终态（如 blocked/质量熔断原因）
   静默覆盖成泛化的 incomplete 或空泛缺章报错。
"""
from database import crud

TERMINAL_STATUSES = ("completed", "stopped", "paused", "failed", "error", "blocked")


def _completion_plan(have_set, total_chapters, start_chapter=1, end_chapter=0,
                     current_chapter=0, abort_book=False, progress_status="", user_stopped=False):
    """纯函数：按“本次实际指定范围”给出收尾判定。
    修复指定 end_chapter=1 只写一章时，落库成功后又被全书缺章检查覆盖成 incomplete 的假报错。"""
    total = int(total_chapters or 0)
    end = int(end_chapter or 0)
    have = {int(x) for x in have_set}
    if 0 < end < total:
        lo = max(1, int(start_chapter or 1))
        rng = list(range(lo, end + 1))
        miss = [i for i in rng if i not in have]
        if miss or abort_book:
            miss_txt = "、".join(str(x) for x in miss[:8])
            msg = (f"本次指定范围（第{lo}–{end}章）未完成：第{miss_txt}章未落库"
                   if miss else f"本次指定范围（第{lo}–{end}章）已中止")
            return {"kind": "incomplete", "progress_status": "stopped",
                    "current_step": "incomplete", "message": msg}
        return {"kind": "partial_completed", "progress_status": "completed", "current_step": "done",
                "message": f"本次指定范围（第{lo}–{end}章）已全部生成落库，可继续生成后续章节或手动导出"}
    miss = [i for i in range(1, total + 1) if i not in have]
    all_done = (not miss) and int(current_chapter or 0) >= total
    if all_done:
        return {"kind": "all_completed", "progress_status": "completed", "current_step": "done", "message": ""}
    if abort_book or miss:
        miss_txt = "、".join(str(x) for x in miss[:8])
        msg = (f"生成未完成：已落库 {len(have)}/{total} 章，缺第{miss_txt}章；"
               f"未导出残本，补写缺失章后再导出")
        return {"kind": "incomplete", "progress_status": "stopped",
                "current_step": "incomplete", "message": msg}
    st = (progress_status or "").lower()
    if st in ("writing", "running", "generating", "queued", "pending", "paused") and not user_stopped:
        if len(have) >= total:
            return {"kind": "all_completed", "progress_status": "completed", "current_step": "done", "message": ""}
        if not end:
            msg = f"生成结束：已落库 {len(have)}/{total} 章，缺失章节可在章节列表单独重写补回"
            return {"kind": "done_with_gaps", "progress_status": "stopped",
                    "current_step": "done_with_gaps", "message": msg}
    return {"kind": "noop"}


def _plan_to_fields(plan: dict) -> dict:
    kind = plan.get("kind", "")
    last_error = plan.get("message", "") if kind in ("incomplete", "done_with_gaps") else ""
    return {"progress_status": plan.get("progress_status", "stopped"),
            "current_step": plan.get("current_step", "done"),
            "last_error": last_error, "kind": kind}


def _recorded_to_fields(rec: dict) -> dict:
    return {"progress_status": rec.get("status") or "stopped",
            "current_step": rec.get("current_step") or "stopped",
            "last_error": rec.get("last_error") or "",
            "kind": "recorded_terminal"}


def resolve_terminal(recorded: dict | None, plan: dict) -> dict:
    """纯函数：决定一轮生成最终的唯一终态（返回 status/step/last_error）。"""
    if not recorded:
        return _plan_to_fields(plan)
    rec_step = recorded.get("current_step") or ""
    rec_status = recorded.get("status") or ""
    if rec_step == "single_chapter_done":
        if plan.get("kind") == "partial_completed":
            return _plan_to_fields(plan)
        return _recorded_to_fields(recorded)
    if rec_status == "paused":
        return _recorded_to_fields(recorded)
    if rec_status in ("error", "blocked"):
        return _recorded_to_fields(recorded)
    if rec_status == "stopped" and (recorded.get("last_error") or "").strip():
        # 保留“连续3章提交失败”等具体原因，不被泛化的缺章文案覆盖
        return _recorded_to_fields(recorded)
    return _plan_to_fields(plan)


class ProgressTracker:
    """进度写入唯一出口：区分心跳更新与终态写入，并保证终态只由 resolve_terminal 裁决。"""

    def __init__(self, conn, crud_module=None):
        self.conn = conn
        self.crud = crud_module or crud
        self.terminal: dict | None = None

    def heartbeat(self, **fields):
        if fields.get("status") in TERMINAL_STATUSES:
            raise ValueError(f"终态 status={fields.get('status')} 必须走 terminal()/finalize() 出口")
        return self.crud.update_progress(self.conn, **fields)

    def terminal_write(self, **fields):
        st = fields.get("status")
        if st in TERMINAL_STATUSES or st:
            self.terminal = {
                "status": st,
                "current_step": fields.get("current_step"),
                "last_error": fields.get("last_error") or "",
            }
        return self.crud.update_progress(self.conn, **fields)

    def finalize(self, plan: dict) -> dict:
        final = resolve_terminal(self.terminal, plan)
        self.crud.update_progress(
            self.conn,
            status=final["progress_status"],
            current_step=final["current_step"],
            last_error=final["last_error"],
        )
        out = dict(final)
        out["message"] = final["last_error"] if final["last_error"] else plan.get("message", "")
        return out
