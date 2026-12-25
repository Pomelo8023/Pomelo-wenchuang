# -*- coding: utf-8 -*-
"""章节任务单（Chapter Plan）——每章开写前必须存在的唯一契约。

设计目的（结构性）：
- 把"这一章要写什么"从一大堆上下文里提炼成一张固定格式的卡片，先产出、再落盘；
- 写手只按这张卡片写，落库前按同一张卡片验收；
- 卡片不合格（模型没按要求产出）就报错停线，不许拿一句"推进剧情"糊弄过去。

存放位置：<project>/story/state/chapter_plans.json，一章一份。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

PLAN_FILE = "chapter_plans.json"
_JUNK = ("", "null", "none", "无", "unknown", "未知")


class PlanError(ValueError):
    """任务单缺失或不合格：调用方必须停止本章，不许绕过。"""


def _path(proj_dir) -> Path:
    return Path(proj_dir) / "story" / "state" / PLAN_FILE


def _clean_list(v, limit: int = 6) -> list:
    if isinstance(v, str):
        raw = v.replace("；", "\n").replace(";", "\n").split("\n")
    elif isinstance(v, (list, tuple)):
        raw = list(v)
    else:
        return []
    out = []
    for x in raw:
        s = str(x or "").strip().strip("-•·*、 ").strip()
        if s.lower() in _JUNK:
            continue
        if s not in out:
            out.append(s)
    return out[:limit]


def load_all(proj_dir) -> dict:
    p = _path(proj_dir)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_plan(proj_dir, chapter: int) -> dict | None:
    return load_all(proj_dir).get(str(int(chapter)))


def save_plan(proj_dir, chapter: int, plan: dict) -> dict:
    data = load_all(proj_dir)
    data[str(int(chapter))] = plan
    p = _path(proj_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return plan


def normalize(raw: dict, chapter: int, words_min: int = 1800, words_max: int = 2200) -> dict:
    """把导演的 beat 输出收敛成固定 schema。缺的关键字段不补造——留给 validate 拦。"""
    raw = raw or {}
    plan = dict(raw)
    plan["chapter"] = int(chapter)
    plan["goal"] = str(raw.get("goal") or "").strip()
    # must_happen 是硬要求；导演旧字段 must_cover_nodes 可作为同一语义的别名
    plan["must_happen"] = _clean_list(raw.get("must_happen")) or _clean_list(raw.get("must_cover_nodes"))
    plan["must_not"] = _clean_list(raw.get("must_not"))
    plan["ends_at"] = str(raw.get("ends_at") or "").strip()
    plan["characters"] = _clean_list(raw.get("characters"))
    try:
        plan["word_target"] = [int(words_min), int(words_max)]
    except (TypeError, ValueError):
        plan["word_target"] = [1800, 2200]
    # 下游 beats.coverage 仍然读 must_cover_nodes，保持一致
    plan["must_cover_nodes"] = list(plan["must_happen"])
    for k in ("hook_to_resolve", "hook_to_plant", "hook_resolve_summary"):
        v = plan.get(k)
        if isinstance(v, str) and v.strip().lower() in _JUNK:
            plan[k] = None
    return plan


def validate(plan: dict) -> list:
    """返回问题列表；空列表才算合格任务单。"""
    problems = []
    if not isinstance(plan, dict):
        return ["任务单不是对象"]
    goal = str(plan.get("goal") or "").strip()
    if not goal:
        problems.append("缺少本章目标 goal")
    elif goal in ("推进剧情", "未知", "无"):
        problems.append(f"本章目标只有占位词『{goal}』")
    mh = _clean_list(plan.get("must_happen"))
    if len(mh) < 2:
        problems.append(f"必须发生的节点 must_happen 只有 {len(mh)} 条（至少 2 条）")
    if not str(plan.get("ends_at") or "").strip():
        problems.append("缺少章末落点 ends_at（本章最后停在哪）")
    if not _clean_list(plan.get("characters")):
        problems.append("没有出场人物 characters")
    return problems


def ensure_plan(proj_dir, chapter: int, beat: dict | None, words_min: int = 1800,
                words_max: int = 2200, force: bool = False) -> dict:
    """有合格任务单就复用；没有就把 beat 收敛后校验、落盘；不合格抛 PlanError。
    force=True：同一章被闸门连续拒收后要换成简化任务单，必须覆盖旧任务单。"""
    old = get_plan(proj_dir, chapter)
    # status=failed：上一轮多次没过质检停在/放弃这张任务单，续跑时必须重新规划，不许继续复用坏任务单
    if old and not validate(old) and not force and str(old.get("status") or "") != "failed":
        return old
    plan = normalize(beat or {}, chapter, words_min, words_max)
    problems = validate(plan)
    if problems:
        raise PlanError("；".join(problems))
    plan["status"] = "planned"
    plan["created"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_plan(proj_dir, chapter, plan)
    return plan


def mark_status(proj_dir, chapter: int, status: str) -> None:
    plan = get_plan(proj_dir, chapter)
    if not plan:
        return
    plan["status"] = status
    try:
        save_plan(proj_dir, chapter, plan)
    except Exception:
        pass


def brief_block(plan: dict) -> str:
    """任务单在写作提示词里的固定展示（置顶用）。"""
    if not plan:
        return ""
    lo, hi = (plan.get("word_target") or [0, 0])[:2]
    lines = ["【本章任务单·只按这个写（最高优先级）】"]
    if plan.get("goal"):
        lines.append(f"本章目标：{plan['goal']}")
    mh = _clean_list(plan.get("must_happen"), 8)
    if mh:
        lines.append("必须发生（按顺序，一条不许少）：")
        for i, x in enumerate(mh, 1):
            lines.append(f"  {i}. {x}")
    mn = _clean_list(plan.get("must_not"), 6)
    if mn:
        lines.append("本章禁止（一件都不许出现）：")
        for x in mn:
            lines.append(f"  - {x}")
    if plan.get("ends_at"):
        lines.append(f"章末停在哪：{plan['ends_at']}")
    chs = _clean_list(plan.get("characters"), 8)
    if chs:
        lines.append("出场人物（只有这些，不许加人）：" + "、".join(chs))
    if lo and hi:
        lines.append(f"字数目标：{lo}-{hi} 字（这是目标值，尽量写在这个范围里；略多略少都可以，别偏离太多）")
    return "\n".join(lines)