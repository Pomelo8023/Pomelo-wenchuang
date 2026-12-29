# -*- coding: utf-8 -*-
"""正文纯文本清理函数：时代词机械净化、重复段/句机械去重与局部去重修复。

从 engine/engine.py 拆出，纯函数、无运行态闭包，便于独立测试与复用。
"""
import re
import difflib
from engine import rewrite as targeted
from engine import length_guard
import diagnostics as _diag

_DUP_PREFIXES = ("段落复读：", "剧情重复：", "句子重复：")


def _era_cleaner(canon):
    """改稿校验前的确定性净化：把模型改稿时顺手写进去的时代违和词
    （如 1977 年稿里的“手机/芯片”）按替换表机械改掉，再交给 final_gate 校验；
    不再因为一个可机械替换的词把整份改稿判废、回头整章重写。"""
    def _clean(text: str) -> str:
        try:
            from engine import era_guard as _eg
            fixed_text, _fixed = _eg.autofix(text or "", canon or {})
            try:
                fixed_text = targeted.fix_name_typos(fixed_text, canon or {}, None)
                fixed_text = targeted.fix_punct(fixed_text)
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
            return fixed_text
        except Exception:
            return text
    return _clean


def _mechanical_dedupe(draft: str) -> str:
    """机械去重兜底：模型改稿失败时，直接删掉近重复的段/句（保留第一次出现）。
    阈值与 final_gate 同口径（覆盖度 0.42 / 句相似 0.62），保证去重后能过同一套闸门。"""
    from engine import final_gate as _fg
    paras = [p.strip() for p in re.split(r"\n+", draft or "") if p.strip()]
    if len(paras) < 2:
        return draft or ""

    out_paras, kept_para_cn, seen_sents = [], [], []
    for p in paras:
        np = _fg._cn(p)
        if not np:
            continue
        dup_para = False
        for k in kept_para_cn:
            if len(np) >= _fg.NEAR_DUP_MIN_CN and len(k) >= _fg.NEAR_DUP_MIN_CN:
                if np == k or max(_fg._cover(np, k), _fg._cover(k, np)) >= _fg.NEAR_DUP_RATIO - 0.02:
                    dup_para = True
                    break
        if dup_para:
            continue
        sents = [s.strip() for s in re.split(r"(?<=[。！？!?…])\s*", p) if s.strip()]
        keep_sents = []
        for s in sents:
            ns = _fg._cn(s)
            dup_s = False
            if len(ns) >= _fg.SENT_DUP_MIN_CN:
                for prev in seen_sents:
                    if len(prev) < _fg.SENT_DUP_MIN_CN:
                        continue
                    if min(len(ns), len(prev)) / max(len(ns), len(prev)) < 0.55:
                        continue
                    if ns == prev or difflib.SequenceMatcher(None, ns, prev, autojunk=False).ratio() >= _fg.SENT_DUP_RATIO - 0.02:
                        dup_s = True
                        break
            if dup_s:
                continue
            keep_sents.append(s)
            if len(ns) >= 8:
                seen_sents.append(ns)
        if not keep_sents:
            continue
        merged = "".join(keep_sents).strip()
        if len(_fg._cn(merged)) < 6:
            continue
        out_paras.append(merged)
        kept_para_cn.append(_fg._cn(merged))
    # 结尾复述/总结段：直接剥掉最后一段，再检查新的结尾（最多剥 3 段，至少留 4 段）
    for _ in range(3):
        if len(out_paras) > 4 and _fg._ending_recap(out_paras)[0]:
            out_paras.pop()
        else:
            break
    return "\n".join(out_paras).strip() or (draft or "")


def _try_fix_duplicates(project_name, draft, problems, canon, plan, chapter, emit):
    """重复句/重复段是可局部修复的问题：先让编辑定向删改 1–2 段；模型修不掉时
    走机械去重兜底（删近重复段/句）。改好就不整章重写。返回 (draft, fixed)。"""
    from engine import final_gate as _fg

    def _check_ok(nd: str):
        if not nd or nd == draft:
            return None
        nd = targeted.fix_punct(targeted.fix_name_typos(nd, canon or {}, None))
        if length_guard.count(nd) < length_guard.count(draft) * 0.75:
            return None
        g = _fg.check(nd, 0, 0, canon=canon, plan=plan)
        if any(str(p).startswith(_DUP_PREFIXES) for p in (g.get("problems") or [])):
            return None
        if len(g.get("problems") or []) > len(problems):
            return None
        return nd

    try:
        issue = "本章存在重复写了两遍的句子或段落，请删掉/合并后写的那一处，保持上下文连贯：" + "；".join(problems[:3])
        r = targeted.repair_issue(project_name, draft, issue, limit=2)
        nd = _check_ok((r.get("draft") or "").strip()) if (r.get("ok") and r.get("changed")) else None
        if nd:
            emit({"type": "step", "chapter": chapter,
                  "msg": f"重复句/段已定向修复（改 {r.get('changed')} 段），不整章重写"})
            return nd, True
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    try:
        md = _mechanical_dedupe(draft)
        nd2 = _check_ok(md)
        if nd2:
            emit({"type": "step", "chapter": chapter,
                  "msg": f"重复句/段已机械去重（{length_guard.count(draft)}→{length_guard.count(nd2)} 字），不整章重写"})
            return nd2, True
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return draft, False
