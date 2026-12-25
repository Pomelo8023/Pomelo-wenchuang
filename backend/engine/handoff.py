# -*- coding: utf-8 -*-
"""章末交接便条：短命微观状态的单一交接点。

不新建长期账本：每章定稿后，从本章章末落点、状态账本里的关键物件归属/离场人物、
以及正文最后画面，拼出一张 100–200 字的便条，存进该章已有的 commit_json。
下一章写稿时置顶注入；写完后跨章核对只看这张便条。
旧章节没有便条、或正文被人工改过导致 hash 不符时，返回空串，调用方回退到原来的
“上一章结尾原文”逻辑，不阻塞旧项目。
"""
from __future__ import annotations

import hashlib
import json
import re

from engine.text_utils import norm_text as _norm


def text_hash(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


def _clip(s, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    if len(s) <= n:
        return s
    return s[:max(1, n - 1)].rstrip() + "…"


def _final_holders(ledger: dict) -> list:
    """按状态账本事件顺序推最终物件归属（只取 1–3 件关键物件）。"""
    if not isinstance(ledger, dict):
        return []
    holders = {}
    for ev in ledger.get("prop_events") or []:
        if not isinstance(ev, dict):
            continue
        prop = str(ev.get("prop") or "").strip()
        if not prop:
            continue
        action = str(ev.get("action") or "").lower()
        if action in ("transfer", "give", "hand", "handover"):
            to = str(ev.get("to") or "").strip()
            if to:
                holders[prop] = to
        elif action in ("hold", "has", "keep", "keeps"):
            person = str(ev.get("person") or ev.get("holder") or ev.get("to") or "").strip()
            if person:
                holders[prop] = person
    return [f"{p}→{h}" for p, h in list(holders.items())[:3]]


def _final_exited(ledger: dict) -> list:
    """按状态账本事件顺序推最终已离场且未回来的人（最多 3 个）。"""
    if not isinstance(ledger, dict):
        return []
    present = {}
    for ev in ledger.get("presence_events") or []:
        if not isinstance(ev, dict):
            continue
        person = str(ev.get("person") or "").strip()
        action = str(ev.get("action") or "").lower()
        if not person:
            continue
        if action in ("exit", "leave", "leaves"):
            present[person] = False
        elif action in ("enter", "return", "returns", "appear"):
            present[person] = True
    return [p for p, ok in present.items() if ok is False][:3]


def build_note(chapter, text: str, canon: dict | None = None, plan: dict | None = None,
               ledger: dict | None = None) -> str:
    """生成 100–200 字左右的章末交接便条（确定性拼装，不额外调模型）。

    以正文实际最后画面为准；任务单的 ends_at 只有在正文真的停在那里时才写入，
    避免写手多写了一段后，便条还拿旧落点把下一章拖回更早的画面。
    """
    plan = plan or {}
    paras = [p.strip() for p in re.split(r"\n+", text or "") if p.strip()]
    tail_src = " ".join(paras[-2:]) if len(paras) >= 2 else (paras[-1] if paras else "")
    tail = _clip(tail_src, 78)
    ends_at = _clip(plan.get("ends_at") or "", 60)
    ends_key = _norm(ends_at)
    tail_norm = _norm(text or "")[-500:]
    ends_matches_tail = bool(ends_key) and len(ends_key) >= 6 and ends_key[:16] in tail_norm
    holders = "、".join(_final_holders(ledger or {}))
    exited = "、".join(_final_exited(ledger or {}))

    bits = [f"第{int(chapter or 0)}章交接便条："]
    if ends_at and ends_matches_tail:
        bits.append(f"章末落点：{ends_at}。")
    if holders:
        bits.append(f"关键物件：{holders}。")
    if exited:
        bits.append(f"已离场：{exited}。")
    if tail:
        bits.append(f"最后画面（以正文为准）：{tail}。")
    bits.append("下一章开头必须接住这些状态，物件不能凭空换手或消失，已离场人物不能无交代又出现。")
    return "".join(bits).strip()[:280]


def make_record(chapter, text: str, canon: dict | None = None, plan: dict | None = None,
                ledger: dict | None = None) -> dict:
    """生成存进 chapters.commit_json["handoff"] 的记录。"""
    return {
        "note": build_note(chapter, text, canon=canon, plan=plan, ledger=ledger),
        "src_hash": text_hash(text),
        "chapter": int(chapter or 0),
    }


def note_from_record(raw, current_text: str | None = None) -> str:
    """从章节 commit_json 取便条；commit_json 解析失败返回空串。
    若传了 current_text 且与录入时的 src_hash 不一致，说明正文后来被改过，便条作废。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return ""
        try:
            data = json.loads(raw)
        except Exception:
            return ""
    elif isinstance(raw, dict):
        data = raw
    else:
        return ""
    if not isinstance(data, dict):
        return ""
    rec = data.get("handoff")
    if isinstance(rec, str):
        note = rec.strip()
    elif isinstance(rec, dict):
        note = str(rec.get("note") or "").strip()
        if note and current_text is not None:
            h = str(rec.get("src_hash") or "")
            if h and h != text_hash(current_text):
                return ""
    else:
        return ""
    return note[:400]