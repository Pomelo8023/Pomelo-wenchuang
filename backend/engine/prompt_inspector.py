# -*- coding: utf-8 -*-
"""提示词 / Token 检查器：开写前预览这一章将发给写手的完整 messages 与分段预算。

关键原则：不调用任何模型、不改正文/设定/数据库，只复用引擎真实的上下文与提示词装配函数，
保证预览出来的 system / user 就是写手真正会收到的那一份（角色排演除外，会单独标注）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from database import crud
from database import chinese_fts  # noqa: F401  (确保检索模块已加载，和实际写作一致)


def _est_tokens(text) -> int:
    """与 llm._estimate_tokens 同一口径：中文约 1.5 字/token。"""
    s = str(text or "")
    if not s:
        return 0
    return max(1, int(round(len(s) / 1.5)))


def _read_json(path: Path, default):
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data
    except Exception:
        pass
    return default


def _split_blocks(text: str) -> list:
    """按【标题】和空行把任务单拆成可读的块，用于逐块估算 token。"""
    text = str(text or "").strip()
    if not text:
        return []
    chunks = re.split(r"\n\s*\n", text)
    merged = []
    for c in chunks:
        c = c.strip()
        if not c:
            continue
        # 同一块内如果以【标题】开头就是一块；否则并入上一块，避免把长段拆碎
        if c.startswith("【") or not merged:
            merged.append(c)
        else:
            merged[-1] = merged[-1] + "\n\n" + c
    out = []
    for c in merged:
        m = re.match(r"^【([^】]{1,32})】", c)
        name = m.group(1) if m else "开头说明"
        out.append({"name": name, "chars": len(c), "tokens": _est_tokens(c),
                    "preview": c[:96].replace("\n", " ")})
    return out


def _default_chapter(conn, total: int) -> int:
    """找下一章要写的：1..total 里第一处缺正文的章；全书齐全时返回 total+1 前的最后一章。"""
    total = max(1, int(total or 1))
    try:
        rows = conn.execute(
            "SELECT chapter FROM chapters WHERE chapter BETWEEN 1 AND ? AND TRIM(COALESCE(content,'')) <> ''",
            (total,)).fetchall()
        have = {int(r[0]) for r in rows}
    except Exception:
        have = set()
    for i in range(1, total + 1):
        if i not in have:
            return i
    return total


def _project_voice(proj_dir: Path) -> dict:
    """从项目自己的 story/state/voice.json 读取文风锚；无文件时按引擎默认值展示。"""
    from engine import voice as _voice
    data = dict(_voice._empty())
    raw = _read_json(proj_dir / "story" / "state" / "voice.json", None)
    if isinstance(raw, dict):
        for k in ("enabled", "note", "samples", "banned"):
            if k in raw:
                data[k] = raw[k]
    return data


def _voice_block(data: dict) -> str:
    if not data.get("enabled", True):
        return ""
    parts = ["【文风锚·这是你自己的书，必须贴着这个语感写，不要用你的默认文风】"]
    if data.get("note"):
        parts.append("文风要求：" + str(data["note"]))
    samples = [s for s in data.get("samples") or [] if str(s).strip()]
    if samples:
        block = "\n---\n".join(str(s) for s in samples[:3])
        parts.append("下面三段是从你写得最好的章节里摘的原文，句子长度、断句方式、对话口味要向它靠：\n"
                     + block[:1400])
    banned = [w for w in data.get("banned") or [] if str(w).strip()]
    if banned:
        parts.append("本章绝对禁止出现的词（出现即算失败，同义变体也不行）：" + "、".join(str(w) for w in banned[:40]))
    return "\n".join(parts)


def inspect(proj_dir, chapter: int = 0) -> dict:
    from engine import context, plan_store, writer, voice as _voice
    from engine import style_profile, era_guard, length_guard
    from engine.settings import get_toggles

    proj_dir = Path(proj_dir)
    project_name = proj_dir.name
    db = proj_dir / "story.db"
    if not db.exists():
        raise ValueError("项目不存在或缺少 story.db")
    canon = _read_json(proj_dir / "story" / "state" / "canon.json", {})
    if not isinstance(canon, dict):
        canon = {}
    toggles = get_toggles(canon)

    conn = crud.get_conn(db)
    try:
        try:
            pr = crud.get_progress(conn) or {}
        except Exception:
            pr = {}
        total = int(pr.get("total_chapters") or canon.get("total_chapters") or 100)
        if total <= 0:
            total = 100
        try:
            chapter = int(chapter or 0)
        except (TypeError, ValueError):
            chapter = 0
        if chapter <= 0:
            chapter = _default_chapter(conn, total)
        if chapter > 5000:
            raise ValueError("章号过大（1–5000）")

        plan = plan_store.get_plan(proj_dir, chapter)
        beat = plan or {}
        brief = context.build_task_brief(conn, chapter, total, beat=beat,
                                         proj_dir=proj_dir, plan=plan)
        if canon.get("user_feedback"):
            brief += f"\n\n【用户最新反馈·必须参考】\n{canon.get('user_feedback')}"

        scenes = []
        if plan and toggles.get("scenes", True):
            scenes = plan.get("scenes") or []
        if scenes and isinstance(scenes, (list, tuple)):
            goals = []
            for i, sc in enumerate(scenes[:6], 1):
                if isinstance(sc, dict) and str(sc.get("goal") or "").strip():
                    goals.append(f"{i}. {sc.get('goal')}")
            if goals:
                brief += ("\n\n【场景走向·仅作节奏参考，不必逐场照搬、不要写场景标题】\n" + "\n".join(goals))

        # system prompt：与引擎真实装配顺序一致（文风锚 → 风格指纹 → 时代约束）
        voice_cache = ""
        warnings = []
        if toggles.get("voice_anchor", True):
            vdata = _project_voice(proj_dir)
            vb = _voice_block(vdata)
            if vb:
                voice_cache = vb
                if not vdata.get("samples"):
                    warnings.append("文风锚还没有抽样：实际开写时会先自动从高分章节里摘 2 段原文当范文，预览里暂未包含。")
        if toggles.get("style_guard", True):
            try:
                # 预览不触发「自动建风格指纹」的写盘：已有目标才拼入；没建只提示，实际开写时会自动统计。
                _spdata = style_profile.load(project_name) or {}
                if _spdata.get("target"):
                    sp = style_profile.prompt_block(project_name)
                    if sp:
                        voice_cache = (voice_cache + "\n\n" + sp) if voice_cache else sp
                elif _spdata.get("enabled", True):
                    warnings.append("风格指纹还没建立：实际开写时会先按已写章节统计，预览里暂未包含这一段。")
            except Exception:
                pass
        try:
            era_block = era_guard.constraints_block(canon)
            if era_block:
                voice_cache = (voice_cache + "\n\n" + era_block) if voice_cache else era_block
        except Exception:
            pass

        vdata = _project_voice(proj_dir)
        soft_banned = "、".join(str(w) for w in (vdata.get("banned") or []) if str(w).strip())
        tlo_w, thi_w = length_guard.target_of(canon)
        style = canon.get("style", "自动")
        sys_prompt = writer._clean_chapter_sys_prompt(
            style, voice_cache, canon.get("forbidden_words", "") or "",
            soft_banned, canon.get("must_include", "") or "", tlo_w, thi_w, chapter)
        max_tokens = int(thi_w * 1.75) + 220
    finally:
        conn.close()

    user_tokens = _est_tokens(brief)
    sys_tokens = _est_tokens(sys_prompt)
    total_tokens = sys_tokens + user_tokens
    blocks = _split_blocks(brief)

    if not plan:
        warnings.append(f"第{chapter}章还没有章纲/任务单：开写时导演会先生成，本轮实际提示词会多出任务单块。")
    if toggles.get("roleplay", False):
        warnings.append("已开启「角色排演」：实际写作前会额外调用一次模型生成语气参考（额外消耗 token），预览未包含。")
    if total_tokens > 9000:
        warnings.append(f"本轮输入约 {total_tokens} token，上下文偏长；可考虑精简设定或关闭不必要的上下文开关，降低费用与跑题风险。")
    if not canon:
        warnings.append("还没读到 canon.json 设定文件：预览里的题材/人物/世界观可能不完整。")

    provider = "openai"
    slot_no = 1
    try:
        from engine import llm as _llm
        from engine import cache_aware as _cache_aware
        keys = crud.load_keys() or {}
        roles = _llm.load_roles() or {}
        try:
            slot_no = int(roles.get("writer") or 1)
        except (TypeError, ValueError):
            slot_no = 1
        provider = _llm.normalize_provider(keys.get(f"PROVIDER{slot_no}") or keys.get("PROVIDER1"))
        model = str(keys.get(f"MODEL{slot_no}") or keys.get("MODEL1") or "")
        cache_plan = _cache_aware.plan_messages(
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": brief}],
            provider=provider,
        )
    except Exception:
        model = ""
        cache_plan = {
            "provider": provider, "mode": "none",
            "static_prefix": {"chars": len(sys_prompt), "tokens": sys_tokens},
            "dynamic_tail": {"chars": len(brief), "tokens": user_tokens},
            "cacheable_tokens_est": 0, "min_tokens_hint": 1024,
            "eligible": False, "note": "未能读取缓存配置，仅显示估算分块。",
        }

    return {
        "project": project_name,
        "chapter": chapter,
        "total_chapters": total,
        "model": model,
        "provider": provider,
        "has_plan": bool(plan),
        "estimated": True,
        "token_note": "按中文约 1.5 字/token 估算；实际以模型接口返回的 usage 为准",
        "tokens": {
            "system": sys_tokens,
            "user": user_tokens,
            "total": total_tokens,
            "max_output": int(max_tokens),
        },
        "chars": {"system": len(sys_prompt), "user": len(brief), "brief_budget_cap": 6000},
        "system": sys_prompt,
        "user": brief,
        "blocks": blocks,
        "cache": cache_plan,
        "warnings": warnings,
    }
