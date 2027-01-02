# -*- coding: utf-8 -*-
"""黄金集回归（golden set）

房子化的第四层：让房子能自己判断"这次改动是变好还是变坏"。

做法：从成品里挑几章当"考题"，把当时的任务书冻结下来。
以后每次改 prompt / 换模型，跑一遍同一批考题，看两项分数：
  - 风格指纹达标度（像不像这本书）
  - 39 维审计分（写得对不对）
两项都不掉，才允许上线。否则就是"越改越差"。
"""
import json
import sqlite3
import time
from pathlib import Path

from config import get_project_db, get_project_dir
from engine import context, writer, style_profile, auditor, llm, voice, paragraph_lib, rewrite, acceptance
from engine import beats as beat_mod
import diagnostics as _diag


def _path(project: str) -> Path:
    d = Path(get_project_dir(project)) / "story" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d / "golden.json"


def load(project: str) -> dict:
    p = _path(project)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return {"items": [], "runs": []}


def build(project: str, n: int = 4) -> dict:
    """从成品里挑高分章，冻结它们的任务书"""
    db = Path(get_project_db(project))
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    proj_dir = Path(get_project_dir(project))
    items = []
    try:
        try:
            progress = dict(conn.execute("SELECT * FROM progress LIMIT 1").fetchone() or {})
        except Exception:
            progress = {}
        total = int(progress.get("total_chapters") or 100)
        rows = conn.execute(
            "SELECT chapter, content, review_score, commit_json FROM chapters "
            "WHERE content IS NOT NULL AND length(content) > 800 "
            "ORDER BY COALESCE(review_score,0) DESC, chapter DESC LIMIT ?", (max(1, n),)
        ).fetchall()
        for r in rows:
            beat = {}
            try:
                from database import crud as _crud
                cj = _crud.loads_obj(r["commit_json"])
                beat = cj.get("beat") or {}
            except Exception:
                beat = {}
            try:
                brief = context.build_task_brief(conn, r["chapter"], total, beat=beat, proj_dir=proj_dir)
            except Exception:
                brief = ""
            if not brief:
                continue
            ref_style = style_profile.score(project, r["content"] or "")
            items.append({
                "chapter": r["chapter"],
                "words": len(r["content"] or ""),
                "ref_score": r["review_score"],
                "ref_style": ref_style.get("score"),
                "beat": beat,
                "brief": brief,
            })
    finally:
        conn.close()

    data = {"items": items, "runs": load(project).get("runs", [])[-10:],
            "at": time.strftime("%Y-%m-%d %H:%M")}
    _path(project).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": bool(items), "items": len(items), "at": data["at"]}


def run(project: str, limit: int = 3, words: int = 0) -> dict:
    """跑一遍黄金集；每个模型槽位各写一遍"""
    data = load(project)
    items = data.get("items") or []
    if not items:
        build(project)
        data = load(project)
        items = data.get("items") or []
    if not items:
        return {"ok": False, "error": "黄金集为空，成品章节不足"}

    slots = llm.available_slots() or [{"slot": 0, "model": "default"}]
    rows = []
    for it in items[:max(1, limit)]:
        for s in slots:
            wc = int(words or it.get("words") or 2000)
            t0 = time.time()
            row = {"chapter": it["chapter"], "slot": s.get("slot"), "model": s.get("model"),
                   "ref_score": it.get("ref_score"), "ref_style": it.get("ref_style"),
                   "score": None, "style": None, "words": 0, "secs": 0, "error": ""}
            try:
                _beat = it.get("beat") or {}
                # 和主链路同样的注入块，否则考出来的分跟线上不是一回事
                _vblock = (voice.prompt_block(project) + "\n" + style_profile.prompt_block(project)).strip()
                _bblock = (beat_mod.prompt_block(_beat) + "\n" + paragraph_lib.prompt_block(project, _beat)).strip()
                text = writer.write_chapter(
                    it["brief"], words_per=wc, words_min=str(int(wc * 0.9)),
                    words_max=str(int(wc * 1.15)), chapter=it["chapter"],
                    voice_block=_vblock, beats_block=_bblock,
                    slot=s.get("slot") or 0, role="writer",
                )
                # 线上定稿会做机械规整，考题也要做，才可比
                text = rewrite.normalize(project, text or "").get("draft") or (text or "")
                row["raw_words"] = len(text or "")
                row["score"] = (auditor.run_audit(text or "", "", it["brief"], project=project) or {}).get("score")
                row["style"] = style_profile.score(project, text or "").get("score")
                row["words"] = len(text or "")
            except Exception as e:
                row["error"] = str(e)[:160]
            row["secs"] = round(time.time() - t0, 1)
            rows.append(row)

    def _avg(key):
        vals = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
        return round(sum(vals) / len(vals), 1) if vals else None

    result = {"at": time.strftime("%Y-%m-%d %H:%M"), "rows": rows,
              "avg_score": _avg("score"), "avg_style": _avg("style")}
    data = load(project)
    data.setdefault("runs", []).append(result)
    data["runs"] = data["runs"][-10:]
    _path(project).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **result}


def run_mock(project: str, limit: int = 1, words: int = 0) -> dict:
    """离线 Mock 黄金集回归：不联网、不依赖 API Key，用固定样章重走黄金题。

    指标只看确定性项：样章字数、成品验收是否通过及通过分项数；结果写入同一份 golden.json 的 runs，
    带 mode=mock 标记，方便后续改 prompt/规则时对比有没有退化。
    """
    data = load(project)
    items = data.get("items") or []
    if not items:
        build(project)
        data = load(project)
        items = data.get("items") or []
    if not items:
        return {"ok": False, "error": "黄金集为空，成品章节不足"}

    from engine.mock_llm import MockLLM
    rows = []
    calls = 0
    t0 = time.time()
    with MockLLM() as mock:
        for it in items[:max(1, int(limit))]:
            wc = int(words or it.get("words") or 2000)
            lo, hi = int(wc * 0.9), int(wc * 1.15)
            row = {"chapter": it["chapter"], "ref_score": it.get("ref_score"),
                   "ref_style": it.get("ref_style"), "words": 0,
                   "acceptance_pass": False, "acceptance_score": 0, "acceptance_total": 0,
                   "fails": [], "error": ""}
            try:
                _beat = it.get("beat") or {}
                _vblock = (voice.prompt_block(project) + "\n" + style_profile.prompt_block(project)).strip()
                _bblock = (beat_mod.prompt_block(_beat) + "\n" + paragraph_lib.prompt_block(project, _beat)).strip()
                text = writer.write_chapter(
                    it["brief"], words_per=wc, words_min=str(lo), words_max=str(hi),
                    chapter=it["chapter"], voice_block=_vblock, beats_block=_bblock,
                    slot=1, role="writer",
                )
                text = rewrite.normalize(project, text or "").get("draft") or (text or "")
                acc = acceptance.check(text, lo, hi)
                row.update({
                    "words": len(text or ""),
                    "acceptance_pass": bool(acc.get("pass")),
                    "acceptance_score": int(acc.get("score") or 0),
                    "acceptance_total": int(acc.get("total") or 0),
                    "fails": [str(d.get("label") or d.get("key")) for d in (acc.get("dims") or []) if not d.get("ok")],
                })
            except Exception as e:
                row["error"] = str(e)[:160]
            rows.append(row)
        calls = len(mock.calls)

    passed = [r for r in rows if r["acceptance_pass"] and not r["error"]]
    result = {
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "mode": "mock",
        "rows": rows,
        "mock_calls": calls,
        "avg_acceptance": round(sum((r["acceptance_score"] / max(1, r["acceptance_total"])) for r in rows) / max(1, len(rows)) * 100, 1) if rows else None,
        "passed": len(passed),
        "total": len(rows),
        "secs": round(time.time() - t0, 2),
    }
    data = load(project)
    data.setdefault("runs", []).append(result)
    data["runs"] = data["runs"][-10:]
    _path(project).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": bool(rows) and len(passed) == len(rows), **result}
