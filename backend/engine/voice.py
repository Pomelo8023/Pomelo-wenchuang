# -*- coding: utf-8 -*-
"""文风锚（voice）

模型之间最大的差别不是"会不会讲故事"，而是"默认文风"。这个模块的作用是
把"你的声音"变成一段必带的前置约束：

1. 从你自己打分最高的章节里摘 2 段原文当 few-shot
2. 一份禁用词表（默认是网文里最容易变成口癖的词，可自己加）
3. 一段可编辑的文风说明

写作时把它拼进 system prompt，任何模型进来都得先贴着这个语感写。
换模型只需要换 MODEL 配置，产出不会换一个味儿。
"""
import json
import re
import sqlite3
from pathlib import Path

from config import PROJECTS_DIR
import diagnostics as _diag

DEFAULT_BANNED = [
    "冷笑", "嘴角勾起", "嘴角微微上扬", "瞳孔骤缩", "瞳孔微缩", "眼底闪过",
    "缓缓", "淡淡", "微微", "瞬间", "仿佛", "似乎", "空气凝固", "倒吸一口凉气",
    "脸色一变", "心中一凛", "不由得", "竟然", "顿时", "猛地", "世界瞬间白",
]

DEFAULT_NOTE = (
    "句子短，动作先行，情绪靠动作和物件带出来，不写心理独白。"
    "对话有潜台词，不解释。段落不超过三行。不用排比，不用总结句。"
)


def _state_dir(project: str) -> Path:
    d = Path(PROJECTS_DIR) / project / "story" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(project: str) -> Path:
    return _state_dir(project) / "voice.json"


def _empty() -> dict:
    return {"enabled": True, "note": DEFAULT_NOTE, "samples": [], "banned": list(DEFAULT_BANNED)}


def _clean_paras(text: str, lo: int = 80, hi: int = 220) -> list:
    out = []
    for p in re.split(r"\n+", text or ""):
        p = p.strip()
        if lo <= len(p) <= hi:
            out.append(p)
    return out


def _auto_samples(project: str, limit: int = 2) -> list:
    """从 review_score 最高的章节里摘段落，作为"你自己的范文" """
    db = Path(PROJECTS_DIR) / project / "story.db"
    if not db.exists():
        return []
    try:
        conn = sqlite3.connect(str(db))
        cur = conn.cursor()
        cur.execute(
            "SELECT content FROM chapters WHERE review_score IS NOT NULL "
            "ORDER BY review_score DESC, word_count DESC LIMIT 6"
        )
        rows = [r[0] for r in cur.fetchall() if r and r[0]]
        conn.close()
    except Exception:
        return []
    samples = []
    for content in rows:
        paras = _clean_paras(content)
        if paras:
            samples.append(paras[0])
        if len(samples) >= limit:
            break
    return samples[:limit]


def load(project: str) -> dict:
    p = _path(project)
    data = _empty()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data.update({k: raw[k] for k in ("enabled", "note", "samples", "banned") if k in raw})
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return data


def save(project: str, data: dict) -> dict:
    cur = load(project)
    if "enabled" in data:
        cur["enabled"] = bool(data["enabled"])
    if isinstance(data.get("note"), str):
        cur["note"] = data["note"][:600]
    if isinstance(data.get("samples"), list):
        cur["samples"] = [str(s).strip() for s in data["samples"] if str(s).strip()][:5]
    if isinstance(data.get("banned"), str):
        cur["banned"] = [w.strip() for w in re.split(r"[、,，\s]+", data["banned"]) if w.strip()]
    elif isinstance(data.get("banned"), list):
        cur["banned"] = [str(w).strip() for w in data["banned"] if str(w).strip()]
    _path(project).write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return cur


def collect(project: str) -> dict:
    """读取；样例为空时自动从高分章节里抓两段，并按默认词表补齐禁用词"""
    data = load(project)
    changed = False
    if not data.get("samples"):
        auto = _auto_samples(project)
        if auto:
            data["samples"] = auto
            changed = True
    if not data.get("banned"):
        data["banned"] = list(DEFAULT_BANNED)
        changed = True
    if changed:
        _path(project).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def prompt_block(project: str, max_chars: int = 1400) -> str:
    """拼成写稿时必带的一段约束；关掉就返回空串"""
    data = collect(project)
    if not data.get("enabled"):
        return ""
    parts = ["【文风锚·这是你自己的书，必须贴着这个语感写，不要用你的默认文风】"]
    if data.get("note"):
        parts.append("文风要求：" + data["note"])
    samples = [s for s in data.get("samples") or [] if s]
    if samples:
        block = "\n---\n".join(samples)
        parts.append("下面三段是从你写得最好的章节里摘的原文，句子长度、断句方式、对话口味要向它靠：\n"
                     + block[:max_chars])
    banned = [w for w in data.get("banned") or [] if w]
    if banned:
        parts.append("本章绝对禁止出现的词（出现即算失败，同义变体也不行）：" + "、".join(banned[:40]))
    return "\n".join(parts)


def check_banned(project: str, text: str) -> list:
    """正文里出现了哪些禁用词，返回 [(词, 次数)]，按次数降序"""
    data = load(project)
    hits = []
    for w in data.get("banned") or []:
        c = (text or "").count(w)
        if c:
            hits.append((w, c))
    hits.sort(key=lambda x: -x[1])
    return hits
