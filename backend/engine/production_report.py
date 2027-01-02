# -*- coding: utf-8 -*-
"""每章生产报告：把一章写完后的验收、审稿提示、Token、设定变更与备份汇总成只读报告。

数据全部来自本地已落库/已落盘内容，不调用模型、不改任何文件：
  chapters.commit_json（验收 / 审稿报告 / truth 写入记录）
  token_usage（本章真实或估算 token，含阶段拆分）
  story/state/truth_diff.json（设定变更回执及确认状态）
  备份/meta（最新进度包快照时间）
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import diagnostics as _diag
from engine import acceptance as _acceptance


def _obj(raw, default=None):
    if isinstance(raw, (dict, list)):
        return raw
    try:
        v = json.loads(raw or "")
        return v if isinstance(v, type(default)) else (default if default is not None else {})
    except Exception:
        return default if default is not None else {}


def _read_json(path: Path, default=None):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return default


def _word_bounds(proj_dir: Path) -> tuple[int, int]:
    canon = _read_json(proj_dir / "story" / "state" / "canon.json", {}) or {}
    try:
        wp = int(canon.get("words_per") or 2000)
    except Exception:
        wp = 2000
    try:
        lo = int(canon.get("words_min") or int(wp * 0.9))
        hi = int(canon.get("words_max") or int(wp * 1.1))
        if lo > 0 and hi >= lo:
            return lo, hi
    except Exception:
        pass
    return int(wp * 0.9), int(wp * 1.1)


def _stage_rows(detail: dict) -> tuple[list, list]:
    stages = []
    for k, v in (detail.get("by_stage") or {}).items():
        if not isinstance(v, dict):
            continue
        stages.append({
            "stage": str(k),
            "calls": int(v.get("calls") or 0),
            "total_tokens": int(v.get("total_tokens") or 0),
            "input_tokens": int(v.get("input_tokens") or 0),
            "output_tokens": int(v.get("output_tokens") or 0),
        })
    stages.sort(key=lambda x: (-x["total_tokens"], x["stage"]))
    models = []
    for k, v in (detail.get("by_model") or {}).items():
        if not isinstance(v, dict):
            continue
        models.append({
            "model": str(k),
            "calls": int(v.get("calls") or 0),
            "total_tokens": int(v.get("total_tokens") or 0),
        })
    models.sort(key=lambda x: -x["total_tokens"])
    return stages, models


def build(proj_dir, chapter: int) -> dict | None:
    """生成第 N 章生产报告；该章还没有正文时返回 None。"""
    pdir = Path(proj_dir)
    db = pdir / "story.db"
    if not db.exists():
        return None
    try:
        chapter = int(chapter)
    except Exception:
        return None
    if chapter <= 0:
        return None
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM chapters WHERE chapter=?", (chapter,)).fetchone()
        if not row:
            return None
        row = dict(row)
        try:
            tok_row = conn.execute("SELECT * FROM token_usage WHERE chapter=?", (chapter,)).fetchone()
            tok_row = dict(tok_row) if tok_row else {}
        except Exception:
            tok_row = {}
    finally:
        conn.close()

    content = str(row.get("content") or "")
    commit = _obj(row.get("commit_json"), {})
    review = commit.get("review_report") if isinstance(commit.get("review_report"), dict) else {}
    gate = review.get("gate") if isinstance(review.get("gate"), dict) else {}
    findings = review.get("findings") if isinstance(review.get("findings"), dict) else {}
    blocking = [str(x.get("message") if isinstance(x, dict) else x) for x in (review.get("blocking") or []) if x]
    gate_warnings = [str(x) for x in (review.get("warnings") or gate.get("warnings") or []) if str(x).strip()]

    # 成品验收：优先用落库时的验收快照；旧章节没有快照就按同一套确定性规则重算
    lo, hi = _word_bounds(pdir)
    acc = commit.get("acceptance") if isinstance(commit.get("acceptance"), dict) else None
    if not acc:
        try:
            acc = _acceptance.check(content, lo, hi)
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
            acc = {"pass": False, "score": 0, "total": 0, "dims": [], "hard_fail": []}
    raw_dims = acc.get("dims") if isinstance(acc.get("dims"), list) else []
    dims = [{"key": str(d.get("key") or ""), "label": str(d.get("label") or d.get("key") or ""),
             "ok": bool(d.get("ok")), "value": str(d.get("value") or "")}
            for d in raw_dims if isinstance(d, dict)]
    fails = [d for d in dims if not d["ok"]]

    tokens = {}
    if tok_row:
        detail = _obj(tok_row.get("detail_json"), {})
        stages, models = _stage_rows(detail)
        tokens = {
            "input": int(tok_row.get("input_tokens") or 0),
            "output": int(tok_row.get("output_tokens") or 0),
            "total": int(tok_row.get("total_tokens") or 0),
            "calls": int(tok_row.get("calls") or 0),
            "estimated_calls": int(tok_row.get("estimated_calls") or 0),
            "cached_tokens": int(detail.get("cached_tokens") or 0),
            "cache_write_tokens": int(detail.get("cache_write_tokens") or 0),
            "by_provider": detail.get("by_provider") if isinstance(detail.get("by_provider"), dict) else {},
            "created_at": str(tok_row.get("created_at") or ""),
            "by_stage": stages,
            "by_model": models,
        }
    else:
        tokens = {"input": 0, "output": 0, "total": 0, "calls": 0, "estimated_calls": 0,
                  "cached_tokens": 0, "cache_write_tokens": 0, "by_provider": {},
                  "created_at": "", "by_stage": [], "by_model": []}
    try:
        from engine import cache_aware as _ca
        from database import crud as _crud
        _keys = _crud.load_keys() or {}
        _cm = _ca.cache_metrics(tokens["input"], tokens["total"], tokens.get("cached_tokens", 0),
                                tokens.get("cache_write_tokens", 0), tokens["output"], _keys)
        tokens["cache"] = _cm
        tokens["cost"] = _cm.get("cost") or {}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    diff = _read_json(pdir / "story" / "state" / "truth_diff.json", None)
    if not isinstance(diff, dict) or int(diff.get("chapter") or 0) != chapter:
        diff = None
    truth_rec = commit.get("truth_record") if isinstance(commit.get("truth_record"), dict) else {}
    truth_counts = truth_rec.get("counts") if isinstance(truth_rec.get("counts"), dict) else {}
    truth_dropped = [str(x) for x in (truth_rec.get("dropped") or []) if x]

    latest_meta = _read_json(pdir / "备份" / "restore_latest" / "meta.json", None)
    latest_db = pdir / "备份" / "story_latest.db"
    backup = {
        "has_latest_bundle": bool(latest_meta),
        "latest": {k: latest_meta.get(k) for k in ("label", "chapter", "created_at")} if isinstance(latest_meta, dict) else None,
        "story_latest_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(latest_db.stat().st_mtime)) if latest_db.exists() else "",
    }

    audit39 = commit.get("audit39") if isinstance(commit.get("audit39"), dict) else {}
    style = review.get("style") if isinstance(review.get("style"), dict) else {}
    scores = {
        "review": row.get("review_score"),
        "audit": audit39.get("score") if audit39 else None,
        "audit_fail_count": audit39.get("fail_count") if audit39 else None,
        "style": style.get("score") if style else None,
        "acceptance_pass": bool(acc.get("pass")),
        "acceptance_score": acc.get("score"),
        "acceptance_total": acc.get("total"),
    }

    warnings: list[str] = []
    notes: list[str] = []
    if blocking:
        warnings.append("落库闸门曾拦截：" + "；".join(blocking[:5]))
    for w in gate_warnings[:10]:
        if w not in warnings:
            warnings.append(w)
    if fails:
        warnings.append("成品验收未过项：" + "；".join(f"{d['label']}（{d['value']}）" for d in fails[:5]))
    if truth_dropped:
        warnings.append(f"Truth 证据核验丢弃 {len(truth_dropped)} 项无原文证据内容")
    if tokens.get("estimated_calls"):
        notes.append(f"{tokens['estimated_calls']} 次调用未返回真实 usage，Token 为估算值")
    if tokens.get("calls") == 0:
        notes.append("没有记录到本章 Token 用量（旧章节或未走引擎）")
    if diff and not diff.get("confirmed"):
        notes.append("本章设定变更回执尚未确认")
    if not diff and truth_rec:
        notes.append("没有找到本章的设定变更回执文件")

    status = "blocked" if blocking else ("warn" if warnings else "ok")
    title = str(row.get("title") or "")
    return {
        "ok": True,
        "project": pdir.name,
        "chapter": chapter,
        "status": status,
        "meta": {
            "title": title,
            "words": int(row.get("word_count") or len(content)),
            "summary": str(row.get("summary") or ""),
            "created_at": str(row.get("created_at") or ""),
        },
        "scores": scores,
        "acceptance": {
            "pass": bool(acc.get("pass")),
            "score": acc.get("score"),
            "total": acc.get("total"),
            "hard_fail": list(acc.get("hard_fail") or []),
            "dims": dims,
            "fails": fails,
            "words_range": [lo, hi],
        },
        "review": {
            "ok": bool(review.get("ok", not blocking)),
            "blocking": blocking,
            "warnings": gate_warnings[:12],
            "gate_problems": list(gate.get("problems") or [])[:8],
            "banned_hits": list(findings.get("banned_hits") or [])[:8],
            "repeated_phrases": list(findings.get("repeated_phrases") or [])[:8],
            "missing_nodes": list(findings.get("missing_nodes") or [])[:8],
        },
        "tokens": tokens,
        "truth": {
            "counts": truth_counts,
            "dropped": truth_dropped[:8],
            "diff": diff,
            "confirmed": bool(diff.get("confirmed")) if diff else False,
        },
        "backup": backup,
        "warnings": warnings,
        "notes": notes,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
