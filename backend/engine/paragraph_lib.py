# -*- coding: utf-8 -*-
"""段落库（paragraph library）

房子化的第二层：模型最缺的不是"想法"，是"这一段该怎么落地"。

把成品切成功能段落并打标签：
  对峙 confront / 揭示 reveal / 交易 trade / 动作 action / 对话 dialog /
  过渡 transition / 叙述 narrate

写作时按本章节拍的类型，检索 2 段同类段落塞给模型——
它看到的是"这类场景该怎么写"，而不是"这本书大概什么调"。
"""
import hashlib
import json
import re
import sqlite3
from pathlib import Path

from config import get_project_db, get_project_dir
import diagnostics as _diag

TYPES = {
    "confront": "对峙（两个人顶着来，话里有刀）",
    "reveal": "揭示（抛出信息：名字、编号、文件、真相）",
    "trade": "交易（钱、物、人情、条件的交换）",
    "action": "动作（追、跑、抢、砸、逃）",
    "dialog": "对话（纯对话推进，短句为主）",
    "transition": "过渡（时间/地点切换，一两句带过）",
    "narrate": "叙述（背景、环境、状态，用物件写）",
}

KEYWORDS = {
    "reveal": ["原来", "真相", "密件", "名单", "编号", "名字", "写着", "才发现", "才明白", "档案"],
    "confront": ["盯着", "逼近", "退后", "威胁", "枪", "刀", "拦住", "堵住", "对峙", "咬着牙", "沉声"],
    "trade": ["块钱", "票子", "粮票", "工分", "价钱", "开价", "赊账", "账本", "记账", "买", "卖", "交换", "票据"],
    "action": ["冲进", "冲上", "跑了", "追", "躲", "拽", "甩", "踹", "砸", "撞", "扑"],
    "transition": ["第二天", "几天后", "夜里", "回到", "路上", "后来", "天亮", "入夜", "半个月"],
}


def _path(project: str) -> Path:
    d = Path(get_project_dir(project)) / "story" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d / "paralib.json"


def classify(para: str) -> str:
    p = (para or "").strip()
    if p.startswith(("“", "\"", "「")):
        return "dialog"
    for t in ("reveal", "confront", "trade", "action", "transition"):
        hits = sum(p.count(w) for w in KEYWORDS[t])
        if hits >= 2 or (hits >= 1 and len(p) < 90):
            return t
    return "narrate"


def build(project: str, per_type: int = 24, lo: int = 50, hi: int = 240) -> dict:
    """从成品切段建库；优先取高分章节"""
    db = Path(get_project_db(project))
    if not db.exists():
        return {"ok": False, "error": "story.db 不存在"}
    conn = sqlite3.connect(str(db))
    try:
        rows = conn.execute(
            "SELECT chapter, content, COALESCE(review_score,0) FROM chapters "
            "WHERE content IS NOT NULL AND length(content) > 300 "
            "ORDER BY COALESCE(review_score,0) DESC, chapter DESC"
        ).fetchall()
    finally:
        conn.close()

    pool = {k: [] for k in TYPES}
    for chapter, content, sc in rows:
        for para in re.split(r"\n+", content or ""):
            p = para.strip()
            if not (lo <= len(p) <= hi):
                continue
            t = classify(p)
            if len(pool[t]) < per_type:
                pool[t].append({"text": p, "chapter": chapter, "score": sc})

    data = {
        "enabled": True,
        "built": {k: len(v) for k, v in pool.items()},
        "types": TYPES,
        "pool": pool,
        "at": __import__("time").strftime("%Y-%m-%d %H:%M"),
    }
    _path(project).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "built": data["built"], "at": data["at"]}


def load(project: str) -> dict:
    p = _path(project)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return {"enabled": True, "pool": {}, "built": {}}


def ensure(project: str) -> dict:
    data = load(project)
    if data.get("pool") is not None and data.get("at"):
        return data  # 已经建过（哪怕某类为空），不再每章重复扫库
    if build(project).get("ok"):
        data = load(project)
    return data


def pick_types(text: str, k: int = 2) -> list:
    """按一段剧情描述，猜这章需要哪几类段落"""
    text = text or ""
    score = {}
    for t, words in KEYWORDS.items():
        score[t] = sum(text.count(w) for w in words)
    ranked = [t for t, s in sorted(score.items(), key=lambda x: -x[1]) if s > 0]
    if not ranked:
        ranked = ["confront", "reveal"]
    return ranked[:k]


def retrieve(project: str, types: list, k: int = 2, seed: str = "") -> list:
    data = ensure(project)
    pool = data.get("pool") or {}
    out = []
    for t in types:
        items = pool.get(t) or []
        if not items:
            continue
        h = int(hashlib.md5((seed + t).encode("utf-8")).hexdigest()[:8], 16)
        out.append({"type": t, "label": TYPES.get(t, t), "text": items[h % len(items)]["text"]})
        if len(out) >= k:
            break
    return out


def prompt_block(project: str, beat: dict, max_chars: int = 1300) -> str:
    """写前注入的同类段落参照"""
    data = ensure(project)
    if not data.get("enabled") or not data.get("pool"):
        return ""
    probe = " ".join(str(beat.get(k, "")) for k in ("goal", "conflict", "ending_hook"))
    probe += " " + " ".join(str(x) for x in (beat.get("must_cover_nodes") or []))
    types = pick_types(probe, 2)
    items = retrieve(project, types, k=2, seed=str(beat.get("goal", "")) + probe[:20])
    if not items:
        return ""
    parts = ["【同类段落参照·只学句式和节奏，不许抄情节、人名、地名】"]
    for i, it in enumerate(items, 1):
        parts.append(f"（{it['label']}）\n{it['text']}")
    return "\n".join(parts)[:max_chars]
