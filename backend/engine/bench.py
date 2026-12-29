# -*- coding: utf-8 -*-
"""评测台（bench）

同一个任务书、同一套闸门，让每个模型各写一章，然后拿同一把尺子打分。
目的不是评出"最强模型"，而是让"这个模型能不能用"变成数字，
而不是靠感觉。换模型之后跑一次，就知道是换汤还是换药。
"""
import json
import time
from pathlib import Path

from config import get_project_db, get_project_dir
from database import crud
from engine import context, writer, voice, auditor, llm

import sqlite3
import diagnostics as _diag


def _state(project: str) -> Path:
    d = Path(get_project_dir(project)) / "story" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d / "bench.json"


def latest(project: str) -> dict:
    p = _state(project)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return {"rows": [], "chapter": 0}


def run(project: str, chapter: int = 0, words: int = 1000) -> dict:
    conn = sqlite3.connect(str(get_project_db(project)))
    proj_dir = Path(get_project_dir(project))
    try:
        progress = crud.get_progress(conn) or {}
        total = int(progress.get("total_chapters") or 100)
        ch = int(chapter or (progress.get("current_chapter") or 0) + 1)
        brief = context.build_task_brief(conn, ch, total, beat={}, proj_dir=proj_dir)
    finally:
        conn.close()

    vblock = voice.prompt_block(project)
    rows = []
    for s in llm.available_slots():
        t0 = time.time()
        row = {"slot": s.get("slot"), "model": s.get("model"), "score": None,
               "words": 0, "secs": 0, "excerpt": "", "error": ""}
        try:
            text = writer.write_chapter(
                brief, words_per=words, words_min=str(words),
                words_max=str(words + 300), chapter=ch,
                voice_block=vblock, slot=s.get("slot") or 0,
                role="writer",
            )
            detail = auditor.run_audit(text or "", "", brief, project=project)
            row.update({
                "score": detail.get("score"),
                "words": len(text or ""),
                "secs": round(time.time() - t0, 1),
                "excerpt": (text or "")[:500],
            })
        except Exception as e:
            row["error"] = str(e)[:160]
            row["secs"] = round(time.time() - t0, 1)
        rows.append(row)

    result = {"chapter": ch, "words": words, "at": time.strftime("%Y-%m-%d %H:%M"),
              "rows": rows}
    _state(project).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
