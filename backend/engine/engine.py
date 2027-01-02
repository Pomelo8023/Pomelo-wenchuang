# -*- coding: utf-8 -*-
"""灵云文创 · 确定性 Engine 主循环（V3 核心）"""
"""事实层确定，语义层自主：Engine + Route 派发 Worker"""
import time
import json as _json
import re
import difflib
from database import crud
from config import get_project_db, get_project_dir
from engine import context, writer, director
from engine.route import route
from engine.truth import TruthFile
from engine import compactor, postprocess, voice, beats
from engine import style_profile, paragraph_lib, beatlib, rewrite as targeted
from engine.llm import chat
from engine import llm as _llm
from engine import guard as revise_guard
from engine import acceptance
from engine import motif_guard
from engine import length_guard
from engine import story_bible as _sb_mod
from engine.character_consistency import CharacterConsistency
import diagnostics as _diag
from engine.prose_clean import _era_cleaner, _mechanical_dedupe, _try_fix_duplicates, _DUP_PREFIXES
from engine.progress_state import ProgressTracker, _completion_plan
from engine.text_utils import safe_str
from engine import chapter_pipeline as _pipe
from engine import draft_store as _drafts
import hashlib


def _try_fix_duplicates_once(state: dict, project_name, draft, problems, canon, plan, chapter, emit):
    """同一份草稿只允许调用一次模型做重复段定向修复；修不掉后后续阶段不再重复烧 Token。"""
    try:
        sig = hashlib.sha1((draft or "").encode("utf-8", "ignore")).hexdigest()
    except Exception:
        sig = ""
    seen = state.setdefault("_dup_fix_seen", set())
    if sig and sig in seen:
        return draft, False
    if sig:
        seen.add(sig)
    return _try_fix_duplicates(project_name, draft, problems, canon, plan, chapter, emit)

_log_write_warned = False
# 每章完整草稿（含写手首稿、写手判废重写、审稿重写、落库前返修）累计上限：
# 防止“重试循环叠加”导致一章生成 8–10 稿、token 失控；到上限按现状进下一道闸门，不空转。
MAX_DRAFTS_PER_CHAPTER = 4

# 当前正在生成的章节账本（按项目名登记），给 /progress 提供生成中的真实 token 用量，
# 避免界面在整章写完前只能看到上一章数据。章末落库后由调用方按 token_usage 是否已有该章去重。
_ACTIVE_TOKEN_TRACKERS: dict = {}


def active_token_usage(project_name: str):
    ent = _ACTIVE_TOKEN_TRACKERS.get(project_name)
    if not ent:
        return None
    tr = ent.get("tracker")
    if tr is None:
        return None
    try:
        snap = tr.snapshot()
    except Exception:
        return None
    return {
        "chapter": ent.get("chapter"),
        "input_tokens": snap.get("input_tokens", 0),
        "output_tokens": snap.get("output_tokens", 0),
        "total_tokens": snap.get("total_tokens", 0),
        "cached_tokens": snap.get("cached_tokens", 0),
        "cache_write_tokens": snap.get("cache_write_tokens", 0),
        "calls": snap.get("calls", 0),
        "estimated_calls": snap.get("estimated_calls", 0),
        "by_stage": snap.get("by_stage") or {},
        "by_provider": snap.get("by_provider") or {},
        "budget": snap.get("budget") or {},
    }


_TOK_NUM = ("input_tokens", "output_tokens", "total_tokens", "calls", "estimated_calls",
            "cached_tokens", "cache_write_tokens", "real_calls")
_TOK_GROUPS = ("by_role", "by_model", "by_stage", "by_provider")


def _tok_delta(snap, prev):
    """同一 tracker 多次落账只写新增部分；新 tracker（重试/续跑）则把上一次已花费的额度累加进来。"""
    prev = prev or {}
    out = {k: max(0, int(snap.get(k) or 0) - int(prev.get(k) or 0)) for k in _TOK_NUM}
    for g in _TOK_GROUPS:
        d = {}
        fields = ["calls", "input_tokens", "output_tokens", "total_tokens"]
        if g == "by_provider":
            fields += ["cached_tokens", "cache_write_tokens"]
        for k, v in (snap.get(g) or {}).items():
            pv = (prev.get(g) or {}).get(k) or {}
            item = {f: max(0, int((v or {}).get(f) or 0) - int(pv.get(f) or 0))
                    for f in fields}
            if any(item.get(f) for f in ("calls", "input_tokens", "output_tokens", "total_tokens")):
                d[k] = item
        out[g] = d
    return out


def _tok_merge_detail(base, delta, snap):
    merged = dict(base or {})
    for g in _TOK_GROUPS:
        dg = {k: dict(v) for k, v in (merged.get(g) or {}).items() if isinstance(v, dict)}
        fields = ["calls", "input_tokens", "output_tokens", "total_tokens"]
        if g == "by_provider":
            fields += ["cached_tokens", "cache_write_tokens"]
        for k, v in (delta.get(g) or {}).items():
            base_item = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            if g == "by_provider":
                base_item.update({"cached_tokens": 0, "cache_write_tokens": 0})
            cur = dg.setdefault(k, base_item)
            for f in fields:
                cur[f] = int(cur.get(f) or 0) + int(v.get(f) or 0)
        merged[g] = dg
    for k in _TOK_NUM:
        merged[k] = int(base.get(k) or 0) + int(delta.get(k) or 0)
    merged["budget"] = snap.get("budget") or {}
    return merged


def _save_token_usage(db_path, chapter, tracker):
    """把本章真实 token 用量写入 token_usage（单独连接，不干扰引擎正在进行的原子事务）。

    同一章因预算保护/暂停重试时，每次都是新 tracker；这里按“已有行 + 本次新增”累加，
    避免后一次尝试 INSERT OR REPLACE 把前一次已经真实消耗的 token 覆盖掉。
    """
    if tracker is None:
        return None
    try:
        snap = tracker.snapshot() if hasattr(tracker, "snapshot") else dict(tracker)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return None
    try:
        import sqlite3 as _sq3
        _c = _sq3.connect(str(db_path), timeout=30)
        try:
            _prev_saved = getattr(tracker, "_pm_saved_snapshot", None)
            _delta = _tok_delta(snap, _prev_saved)
            _row = _c.execute(
                "SELECT input_tokens,output_tokens,total_tokens,calls,estimated_calls,detail_json "
                "FROM token_usage WHERE chapter=?", (int(chapter),)).fetchone()
            if _row:
                _base = {"input_tokens": int(_row[0] or 0), "output_tokens": int(_row[1] or 0),
                         "total_tokens": int(_row[2] or 0), "calls": int(_row[3] or 0),
                         "estimated_calls": int(_row[4] or 0)}
                try:
                    _base_detail = _json.loads(_row[5] or "{}")
                except Exception:
                    _base_detail = {}
                _base_detail.update(_base)
            else:
                _base = {k: 0 for k in _TOK_NUM}
                _base_detail = {}
            _merged = _tok_merge_detail(_base_detail, _delta, snap)
            _c.execute(
                "INSERT OR REPLACE INTO token_usage"
                "(chapter,input_tokens,output_tokens,total_tokens,calls,estimated_calls,detail_json) "
                "VALUES(?,?,?,?,?,?,?)",
                (int(chapter), int(_merged.get("input_tokens", 0)), int(_merged.get("output_tokens", 0)),
                 int(_merged.get("total_tokens", 0)), int(_merged.get("calls", 0)),
                 int(_merged.get("estimated_calls", 0)),
                 _json.dumps(_merged, ensure_ascii=False)))
            _c.commit()
            try:
                setattr(tracker, "_pm_saved_snapshot", snap)
            except Exception:
                pass
        finally:
            _c.close()
    except Exception as _exc:
        _diag.swallow(__name__, _exc, "保存 token_usage 失败")
    return snap


def word_range(canon) -> tuple:
    """旧名保留：返回"合格带"（words_per ±10%，按非空白字数）。
    字数四档的口径统一在 length_guard：
      length_guard.target_of(canon)  → 目标带 ±5%（写给写手的要求）
      length_guard.range_of(canon)   → 合格带 ±10%（验收/审计认可）
      length_guard.reject_of(canon)  → 容差带 ±15%（放行不返工的上界）
      length_guard.rewrite_of(canon) → 必重写线 ±75%（容差带之外、必重写线之内先让护栏改，出线才直接判废重写）"""
    return length_guard.range_of(canon)




def _cast_names(canon, beat):
    """取本书必须保留的人名：主角 + 本章节拍涉及人物"""
    names = [str((canon or {}).get("protagonist_name") or "").strip()]
    for x in ((beat or {}).get("characters") or []):
        if isinstance(x, str):
            names.append(x.strip())
    return [n for n in dict.fromkeys(names) if n and len(n) <= 6]




def _banned_hit_terms(project_name: str, draft: str, canon: dict) -> tuple:
    """确定性找出正文实际命中的禁写词/口癖词（不依赖后处理 LLM 抄名单）。
    返回 (hits, voice_counts)；口癖只有出现 ≥3 次才算超标，与旧逻辑一致。"""
    hits = []
    raw = str((canon or {}).get("forbidden_words") or "")
    for w in re.split(r"[,，、;；\n]+", raw):
        w = w.strip()
        if w and w in (draft or "") and w not in hits:
            hits.append(w)
    v_all = []
    try:
        from engine import voice as _voice
        v_all = _voice.check_banned(project_name, draft)
        for w, c in v_all:
            if c >= 3 and w and w in (draft or "") and w not in hits:
                hits.append(w)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return hits, v_all


def _clerk_review(conn, chapter: int, draft: str, canon: dict, plan: dict | None,
                  prev_text: str = "", prev_note: str = "") -> dict:
    """合并场记（状态账本 + 连贯性）+ 前文无来源物件扫描；一次模型调用。"""
    from engine import scene_clerk as _clerk_mod
    from engine import state_ledger as _sl
    res = _clerk_mod.check_chapter(draft, canon, plan, prev_text=prev_text, prev_note=prev_note)
    res = res if isinstance(res, dict) else {}
    new_props = []
    try:
        props = ((res.get("ledger") or {}).get("props") or [])
        if props and int(chapter or 1) > 1:
            canon_core = {k: (canon or {}).get(k) for k in
                          ("title", "intro", "outline", "chapter_outline", "must_include",
                           "story_bible", "phases")
                          if (canon or {}).get(k) not in (None, "", [], {})}
            known_parts = [_json.dumps(canon_core, ensure_ascii=False)]
            try:
                for row in conn.execute("SELECT content FROM chapters WHERE chapter < ?",
                                        (int(chapter),)).fetchall():
                    known_parts.append(row[0] or "")
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
            new_props = _sl.find_new_props(props, "\n".join(known_parts))
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    res["new_props"] = new_props
    return res


def _prose_guard_apply(draft: str, canon: dict, plan: dict | None, emit=None, chapter: int = 0) -> tuple:
    """文风确定性护栏（机械修整 + 体检），不调模型。返回 (draft, prose_report)。"""
    try:
        from engine import prose_guard as _pg
        fix = _pg.apply(draft, canon=canon, max_chars=120, plan=plan)
        if fix.get("text") and fix["text"] != draft:
            draft = fix["text"]
            if emit:
                emit({"type": "step", "chapter": chapter,
                      "msg": f"文风护栏：已机械修整（错字 {len(fix.get('typos') or [])} 处、"
                             f"长段拆分 {fix.get('paragraphs_split') or 0} 处、"
                             f"机器腔 {len(fix.get('meta') or [])} 处）"})
        report = _pg.audit(draft, canon=canon)
        return draft, report
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return draft, {}


def _snapshot_db(db_path, target):
    """用 SQLite 在线备份接口复制整库。

    WAL 模式下直接 copy2 只拷主文件，最近提交还躺在 -wal 里，拷出来是旧库/坏库。
    backup() 走的是 SQLite 自己的快照机制，能拿到一致性的完整副本。
    """
    import sqlite3
    src = sqlite3.connect(str(db_path), timeout=30)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()




def run_engine(project_name: str, total_chapters: int, on_event=None, stop_event=None, start_chapter: int = 1, end_chapter: int = 0, skip_existing: bool = False,
               force_replan: bool = False, rewrite_note: str = ""):
    """
    确定性 Engine 主循环：
    - 每轮从 Store 读事实
    - 按 Route 决策表派发 Worker
    - 崩溃恢复 = 读 store 续跑
    - stop_event: threading.Event，set() 后主循环在章间退出
    """
    def emit(evt):
        evt["ts"] = time.strftime("%H:%M:%S")
        
        # writing 类型的日志不存到数据库，只实时推送
        if evt.get("type") != "writing":
            try:
                # 把事件信息拼成 message
                msg = evt.get("msg", "")
                if not msg:
                    # 如果没有 msg，就把其他字段拼起来
                    parts = []
                    if evt.get("type"):
                        parts.append(f"[{evt['type']}]")
                    if evt.get("chars"):
                        parts.append(f"已写 {evt['chars']} 字")
                    msg = " ".join(parts)
                conn.execute("""
                    INSERT INTO logs (chapter, stage, message)
                    VALUES (?, ?, ?)
                """, (
                    evt.get("chapter", 0),
                    evt.get("type", "step"),
                    msg
                ))
                # 日志按最近 2000 条保留（以前是 50 条：一章 80+ 条事件写到一半就把开头删光了）
                conn.execute("""
                    DELETE FROM logs WHERE id NOT IN (
                        SELECT id FROM logs ORDER BY id DESC LIMIT 2000
                    )
                """)
                conn.commit()
            except Exception as e:
                global _log_write_warned
                if not _log_write_warned:
                    _log_write_warned = True
                    print(f"[engine] 日志写入失败（后续不再重复提示）: {e}", flush=True)
        
        if on_event:
            try:
                on_event(evt)
            except Exception as _exc:
                _diag.swallow(__name__, _exc, "事件回调失败（不影响写作）")

    def stopped() -> bool:
        return stop_event is not None and stop_event.is_set()

    db_path = get_project_db(project_name)
    proj_dir = get_project_dir(project_name)
    truth = TruthFile(proj_dir)
    char_consistency = CharacterConsistency(str(proj_dir))

    crud.init_db(db_path)
    conn = crud.get_conn(db_path)
    _prog = ProgressTracker(conn)
    try:
        from database.tx import ensure_atomic_api
        ensure_atomic_api(conn)  # 老连接也能用 begin_atomic/end_atomic
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    progress = crud.get_progress(conn)
    # 强制更新total_chapters和words_per
    crud.update_progress(conn, total_chapters=total_chapters)

    start_ch = start_chapter  # 强制从指定章开始，不读progress
    print(f"[ENGINE] start_ch={start_ch}, total_chapters={total_chapters}")
    crud.update_progress(conn, status="running", current_step="start", last_error="")
    emit({"type": "status", "msg": f"Engine 启动：{project_name}，目标 {total_chapters} 章"})
    
    # 连续失败计数器：连续 3 章都失败就自动停止
    consecutive_failures = 0
    # 质量熔断：连续 2 章审计分 < 5 就停线
    quality_streak = 0
    # 文风锚缓存（整轮只读一次文件）；指纹和写作预算每章都要重读，不能跟着缓存
    voice_base = None

    # 加载 Canon
    canon = truth.get_canon()
    from engine.settings import get_toggles
    toggles = get_toggles(canon)
    if not canon:
        meta = crud.get_meta(conn)
        canon = {
            "title": meta.get("title", ""),
            "genre": meta.get("genre", "都市重生智斗"),
            "protagonist": meta.get("protagonist_name", ""),
            "world": meta.get("world_setting", ""),
            "outline": meta.get("outline", ""),
            "power_system": meta.get("power_system", ""),
            "gold_finger": meta.get("gold_finger", ""),
            "villain": meta.get("villain", ""),
        }
        truth.set_canon(canon)

    # 主循环：每章走一遍 Route
    try:
        abort_book = False
        _last_tok_chapter = 0
        for chapter in range(start_ch, total_chapters + 1):
            print(f"[ENGINE] 进入第{chapter}章循环")
            # 单章重写模式：只跑到 end_chapter，绝不顺手续写后面已有的章节
            if end_chapter and chapter > end_chapter:
                _prog.terminal_write(status="paused", current_step="single_chapter_done",
                                     last_error=f"第{end_chapter}章重写完成，单章模式已停止")
                emit({"type": "status", "msg": f"第{end_chapter}章重写完成，已停止（单章模式）"})
                break
            if stopped():
                _prog.terminal_write(status="paused", current_step="stopped",
                                  last_error=f"已按你的暂停停下（第{chapter}章未写完，可点继续）")
                emit({"type": "warning", "msg": f"收到停止信号，已在第{chapter}章前暂停"})
                break

            # 自动续写/补缺章：已有正文的章节原样保留，跳过不重写，避免从缺章开始补时覆盖后面的已写章
            if skip_existing and not end_chapter:
                try:
                    _done_row = conn.execute(
                        "SELECT content FROM chapters WHERE chapter=?", (chapter,)
                    ).fetchone()
                    if _done_row and str(_done_row["content"] or "").strip():
                        emit({"type": "step", "chapter": chapter,
                              "msg": f"第{chapter}章已有正文，保留原文，自动跳到下一处缺章"})
                        continue
                except Exception as _exc:
                    _diag.swallow(__name__, _exc, "检查已有章节失败")

            # 先把上一章累计的真实 token 用量落库（包括失败/暂停退出路径），再为本章开新账本
            try:
                if _last_tok_chapter and _llm.current_token_tracker() is not None:
                    _save_token_usage(db_path, _last_tok_chapter, _llm.current_token_tracker())
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
            _tok_tracker = _llm.start_token_tracking(
                max_calls=_llm.DEFAULT_CHAPTER_CALL_BUDGET,
                max_tokens=_llm.DEFAULT_CHAPTER_TOKEN_BUDGET)
            _last_tok_chapter = chapter
            _ACTIVE_TOKEN_TRACKERS[project_name] = {"chapter": chapter, "tracker": _tok_tracker}

            t0 = time.time()
            retry_count = 0
            score = None  # 每章清空：跳过/失败的章节不能沿用上一章的审计分

            # 每章重读 canon/开关（用户在设置页改开关后下一章立即生效）
            try:
                canon = truth.get_canon()
                toggles = get_toggles(canon)
            except Exception as _exc:
                _diag.swallow(__name__, _exc)

            # 设定自洽闸门（自动化）：能推导的直接修好再写，涉及创作意图的才停下问人
            try:
                from engine import canon_consistency as _cc, rulebook as _rb, incidents as _inc
                _stats = _inc.stats(proj_dir)
                _raw = _cc.check(canon)
                _ccr = _rb.annotate(_raw, _stats, _raw.get("era_kind"))
                _dec = _rb.decide(_ccr["errors"] + _ccr["warnings"], _stats)
                if _dec["must_ask"]:
                    for _f in _dec["must_ask"]:
                        _inc.log(proj_dir, _f["code"], _f["msg"], "blocked", chapter)
                    _reason = "；".join(f["msg"] for f in _dec["must_ask"][:2])
                    emit({"type": "error", "chapter": chapter,
                          "msg": "设定需要人拍板，已停止：" + _reason})
                    _prog.terminal_write(status="error", current_step="canon_conflict",
                                         last_error="设定需要人拍板：" + _reason)
                    return
                if _dec["auto_fix"]:
                    _fx = _cc.repair(canon)
                    if _fx["changes"]:
                        canon = _fx["canon"]
                        for _ch in _fx["changes"]:
                            _inc.log(proj_dir, "AUTO_FIX",
                                     f"{_ch['field']}: {_ch['before']} → {_ch['after']}", "fixed", chapter)
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"设定已自动修正 {len(_fx['changes'])} 项：" +
                                     "；".join(f"{c['field']}" for c in _fx["changes"][:3])})
                        # 修完必须落盘：否则下一章又读回旧设定，重复修 + 台账刷屏
                        try:
                            truth.set_canon(canon)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc, "canon auto_fix 落盘失败")
                if _dec["warnings"]:
                    emit({"type": "warning", "chapter": chapter,
                          "msg": "设定提醒：" + "；".join(w["msg"] for w in _dec["warnings"][:2])})
            except Exception as _e:
                print(f"[CANON GATE/engine] skipped: {type(_e).__name__}: {_e}", flush=True)

            # ===== 状态：为当前章构建 =====
            state = {
                "is_completed": False,
                "has_arc_plan": False,  # 每章都要单独出 beat，否则导演/节拍/场景全部空转
                "has_current_draft": False,
                "is_reviewed": False,
                "review_passed": False,
                "retry_count": retry_count,
                "is_committed": False,
                "draft_generations": 0,  # 本章累计完整草稿数（全章重写预算，防 token 失控）
                "token_tracker": _tok_tracker,
            }

            emit({"type": "step", "chapter": chapter, "msg": f"第{chapter}章 Engine 启动"})
            print(f"[ENGINE] 第{chapter}章启动, has_arc_plan={state['has_arc_plan']}, has_draft={state['has_current_draft']}")

            # 上一章交接便条：不只写作时看，任务单规划/简化/自洽审查也必须看，
            # 否则导演会照大纲把上一章已经完成的交易重新规划一遍，写手照着任务单就必然穿帮。
            _prev_handoff = ""
            try:
                if chapter > 1:
                    _pc_ho = conn.execute(
                        "SELECT content, commit_json FROM chapters WHERE chapter=?", (chapter - 1,)
                    ).fetchone()
                    if _pc_ho:
                        from engine import handoff as _ho_plan
                        _prev_handoff = _ho_plan.note_from_record(_pc_ho["commit_json"], _pc_ho["content"])
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
                _prev_handoff = ""

            # 第一次启动时先生成全书大纲
            if chapter == 1 and not canon.get("outline"):
                emit({"type": "step", "chapter": chapter, "msg": "正在生成全书大纲（大框架）..."})
                outline = director.generate_outline(total_chapters, canon)
                canon["outline"] = outline
                truth.set_canon(canon)
                emit({"type": "step", "chapter": chapter, "msg": f"全书大纲已生成：{len(outline.get('phases',[]))}个阶段、{len(outline.get('events',[]))}个核心事件"})

            # ===== 章内断点：上次暂停/进程退出前写手已完成的工作稿，任务单一致就直接复用 =====
            _wd_force = bool(force_replan and (not end_chapter or chapter == start_chapter))
            if not _wd_force:
                try:
                    from engine import plan_store as _psW
                    _wd_plan = _psW.get_plan(proj_dir, chapter)
                    if _wd_plan and not _psW.validate(_wd_plan) and str(_wd_plan.get("status") or "") != "failed":
                        _wd_txt = _drafts.load_working(proj_dir, chapter, _wd_plan)
                        if _wd_txt:
                            state["draft"] = _wd_txt
                            state["has_current_draft"] = True
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"发现上次未提交的工作稿（{len(_wd_txt)} 字），直接进入审稿/落库，不重新写作"})
                except Exception as _exc_wd:
                    _diag.swallow(__name__, _exc_wd)
                    _wd_txt = None

            # ===== Route 决策循环 =====
            while not state["is_completed"] and not state["is_committed"]:
                # 每步都检查暂停
                if stopped():
                    _prog.terminal_write(status="paused", current_step="stopped",
                                  last_error=f"已按你的暂停停下（第{chapter}章未写完，可点继续）")
                    emit({"type": "warning", "msg": f"收到停止信号，已在第{chapter}章中间暂停"})
                    return
                # 保险：上一轮若有未收尾的原子段，这里回滚掉，避免脏写被顺手提交
                try:
                    if getattr(conn, "in_atomic", False):
                        conn.end_atomic(False)
                        emit({"type": "warning", "chapter": chapter, "msg": "上一轮原子段未收尾，已回滚"})
                except Exception as _exc:
                    _diag.swallow(__name__, _exc)
                action = route(state)
                action_cn = {
                    "plan_arc": "正在生成本章大纲...",
                    "write_chapter": "正在写入本章内容...",
                    "review_chapter": "正在审核本章...",
                    "fix_issues": "正在修复问题...",
                    "commit_chapter": "正在保存本章..."
                }.get(action, action)
                emit({"type": "step", "chapter": chapter, "msg": action_cn})
                # 只打关键状态，不再把完整 draft/plan/contract 全量刷进日志（单章日志曾涨到数 MB）
                print(f"[ENGINE] 第{chapter}章 action={action}, "
                      f"draft={bool(state.get('has_current_draft'))} retry={state.get('retry_count', 0)} "
                      f"gens={state.get('draft_generations', 0)} rejects={state.get('gate_rejects', 0)}",
                      flush=True)

                if action == "plan_arc":
                    import time as _time
                    t0 = _time.time()
                    crud.update_progress(conn, current_chapter=chapter, current_step="director")
                    emit({"type": "step", "chapter": chapter, "msg": "正在读取当前活跃伏笔..."})
                    active_hooks = truth.get_active_hooks()
                    emit({"type": "step", "chapter": chapter, "msg": "正在生成情感曲线..."})
                    arc = truth.get_emotional_arc()
                    emit({"type": "step", "chapter": chapter, "msg": "正在生成本章大纲（beat）..."})
                    # 已落盘且合格的任务单直接复用（续跑/暂停恢复）；重写模式强制重建任务单，避免“重写只换措辞”
                    _force_this_plan = bool(force_replan and (not end_chapter or chapter == start_chapter))
                    _wmin_p, _wmax_p = length_guard.target_of(canon)
                    _reuse_plan = None
                    try:
                        if not _force_this_plan:
                            from engine import plan_store as _psR
                            _op = _psR.get_plan(proj_dir, chapter)
                            if _op and not _psR.validate(_op) and str(_op.get("status") or "") != "failed":
                                # 字数目标以当前设定为准：用户中途改过每章字数时，旧任务单里的目标不能继续写进提示词
                                try:
                                    if list(_op.get("word_target") or []) != [_wmin_p, _wmax_p]:
                                        _op["word_target"] = [_wmin_p, _wmax_p]
                                        _psR.save_plan(proj_dir, chapter, _op)
                                except Exception as _exc_wt:
                                    _diag.swallow(__name__, _exc_wt)
                                _reuse_plan = _op
                        else:
                            emit({"type": "step", "chapter": chapter,
                                  "msg": "重写模式：强制重新规划本章任务单（不复用旧任务单）"})
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)
                    if _reuse_plan is not None:
                        beat = _reuse_plan
                        emit({"type": "step", "chapter": chapter, "msg": "已有合格任务单，直接复用（跳过重新生成大纲）"})
                    else:
                        _hint = ""
                        try:
                            _hint = context.chapter_hint(canon, chapter)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        _rewrite_fix = ""
                        if _force_this_plan:
                            _rewrite_fix = (
                                "这是用户要求的本章重写：必须换一种推进方式/冲突设计，不能照搬旧版本情节和台词。"
                                "仍然遵守设定、人物与全书连续性，章末落点必须与本章节拍一致。"
                            )
                            _note = str(rewrite_note or "").strip()[:300]
                            if _note:
                                _rewrite_fix += f"用户重写要求：{_note}。"
                        beat = director.generate_chapter_beat(chapter, total_chapters, canon, active_hooks, arc,
                                                              scenes_enabled=toggles.get("scenes", True),
                                                              chapter_hint=_hint, fix_note=_rewrite_fix,
                                                              prev_handoff=_prev_handoff)
                        if toggles.get("beat_lib", True):
                            try:
                                beatlib.normalize(beat)
                                _bi = beat.get("beat_issues") or []
                                # 硬伤才重规划（一次）：没有物证/揭示拍、爽点没对应节拍、节拍不足
                                _hard = [i for i in _bi if ("缺少物证" in i or "爽点类型" in i or "节拍不足" in i)]
                                if _hard:
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": "节拍不合格，正按问题重规划一次…"})
                                    _b2 = director.generate_chapter_beat(
                                        chapter, total_chapters, canon, active_hooks, arc,
                                        scenes_enabled=toggles.get("scenes", True),
                                        fix_note="；".join(_hard) + "。重写时必须让节拍表覆盖到位。" + ((" " + _rewrite_fix) if _force_this_plan else ""),
                                        prev_handoff=_prev_handoff)
                                    beatlib.normalize(_b2)
                                    if len(_b2.get("must_cover_nodes") or []) >= len(beat.get("must_cover_nodes") or []) and not _b2.get("beat_issues"):
                                        beat = _b2
                                    else:
                                        beat["beat_issues"] = [i for i in _hard if i not in (_b2.get("beat_issues") or [])] or _hard
                                if beat.get("beat_issues"):
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "节拍检查：" + "；".join(beat["beat_issues"][:3])})
                            except Exception as _e:
                                emit({"type": "warning", "chapter": chapter, "msg": f"节拍检查异常：{str(_e)[:50]}"})
                    # ===== 任务单自洽审查（写前）：任务单自己打架，写手怎么写都过不了闸 =====
                    try:
                        # 自检优先复用规划同一次调用产出的 self_check；只有旧任务单/漏输出时才退回独立 judge
                        _au = director.plan_self_check(beat, prev_handoff=_prev_handoff)
                        if not _au.get("ok") and _au.get("issues"):
                            _au_msg = "；".join(_au["issues"][:3])
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"任务单自相矛盾（{_au_msg[:70]}），按问题重新规划一次…"})
                            _b_fix = director.generate_chapter_beat(
                                chapter, total_chapters, canon, active_hooks, arc,
                                scenes_enabled=toggles.get("scenes", True),
                                fix_note="上一版任务单自相矛盾，必须全部改掉：" + _au_msg +
                                         "。硬要求：必发生节点最后拿到东西的人必须和章末落点里拿着东西的人是同一个人；"
                                         "必发生里出现的人物都写进 characters；must_not 不许否定必发生；同一件事只做一次；"
                                         "必须接住上一章交接便条，不能退回更早的画面重写。" + ((" " + _rewrite_fix) if _force_this_plan else ""),
                                prev_handoff=_prev_handoff)
                            try:
                                if toggles.get("beat_lib", True):
                                    beatlib.normalize(_b_fix)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _au2 = director.plan_self_check(_b_fix, prev_handoff=_prev_handoff)
                            if _au2.get("ok") or len(_au2.get("issues") or []) < len(_au.get("issues") or []):
                                beat = _b_fix
                                emit({"type": "step", "chapter": chapter,
                                      "msg": "任务单已按自洽问题重规划并修正"})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "重规划后任务单仍有自相矛盾，先沿用较完整的一版继续"})
                    except Exception as _e_au:
                        emit({"type": "warning", "chapter": chapter, "msg": f"任务单自洽审查异常：{str(_e_au)[:50]}"})
                    state["has_arc_plan"] = True
                    state["beat"] = beat
                    t1 = _time.time()
                    emit({"type": "step", "chapter": chapter, "msg": f"本章大纲生成完成！耗时{t1-t0:.1f}秒"})

                    # ===== 本章任务单：开写前必须存在且合格，不合格就不开写 =====
                    from engine import plan_store as _ps
                    # 任务单里的"字数目标"用目标带(±5%)，给写手一个窄目标，成品自然落在合格带(±10%)里
                    _wmin_p, _wmax_p = length_guard.target_of(canon)
                    try:
                        _plan = _ps.ensure_plan(proj_dir, chapter, beat, _wmin_p, _wmax_p,
                                                force=_force_this_plan)
                    except Exception as _pe:
                        # 任务单不合格/生成异常：先按问题重新规划一次，不再一次不合格就把整本停掉
                        _pe_msg = str(_pe)[:160]
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"第{chapter}章任务单不合格（{_pe_msg}），按问题重新规划一次…"})
                        _plan = None
                        try:
                            _b3 = director.generate_chapter_beat(
                                chapter, total_chapters, canon, active_hooks, arc,
                                scenes_enabled=toggles.get("scenes", True),
                                chapter_hint=_hint,
                                prev_handoff=_prev_handoff,
                                fix_note=f"上一版任务单不合格：{_pe_msg}。必须写出：本章目标 goal、至少 2 条 must_happen、章末落点 ends_at、出场人物 characters。")
                            try:
                                if toggles.get("beat_lib", True):
                                    beatlib.normalize(_b3)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _plan = _ps.ensure_plan(proj_dir, chapter, _b3, _wmin_p, _wmax_p,
                                                    force=_force_this_plan)
                            beat = _b3
                        except Exception as _pe2:
                            _msg = f"第{chapter}章任务单两次都不合格，跳过本章：{str(_pe2)[:140]}"
                            emit({"type": "error", "chapter": chapter, "msg": _msg})
                            try:
                                from engine import incidents as _inc_pl
                                _inc_pl.log(proj_dir, "CHAPTER_SKIPPED", _msg, "warn", chapter)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            state["is_committed"] = True
                            consecutive_failures += 1
                            if consecutive_failures >= 3:
                                emit({"type": "error", "chapter": chapter,
                                      "msg": "连续 3 章任务单不合格，停止生成，请检查设定/模型"})
                                state["is_completed"] = True
                                try:
                                    _prog.terminal_write(status="stopped", last_error=_msg[:300])
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                            break
                    state["plan"] = _plan
                    state["beat"] = _plan
                    beat = _plan
                    state["prev_handoff"] = _prev_handoff
                    # 本章唯一合同：写手提示、局部修复、总检、落库闸门共用这一份（不再各自拼任务单）
                    state["contract"] = _pipe.ChapterContract.from_plan(
                        _plan, chapter=chapter, canon=canon, prev_handoff=_prev_handoff)
                    emit({"type": "step", "chapter": chapter,
                          "msg": f"本章任务单已就绪：{str(_plan.get('goal',''))[:28]}（必发生{len(_plan.get('must_happen') or [])}条）"})
                    scenes = beat.get("scenes") or []
                    if not toggles.get("scenes", True):
                        scenes = []
                    if scenes:
                        emit({"type": "step", "chapter": chapter, "msg": f"场景拆解完成：本章拆为 {len(scenes)} 个场景"})

                elif action == "write_chapter":
                    import time as _time
                    t0 = _time.time()
                    emit({"type": "step", "chapter": chapter, "msg": "正在构建写作上下文..."})
                    print(f"[ENGINE] 第{chapter}章 进入write_chapter")
                    crud.update_progress(conn, current_step="writer", retry_count=state["retry_count"])
                    # 兜底：无论从哪条路进来的（续跑/重试），没有合格任务单就不许开写
                    if not state.get("plan"):
                        from engine import plan_store as _ps2
                        _wm0, _wm1 = length_guard.target_of(canon)
                        try:
                            state["plan"] = _ps2.ensure_plan(proj_dir, chapter, state.get("beat") or {}, _wm0, _wm1)
                            state["beat"] = state["plan"]
                        except Exception as _pe3:
                            _msg2 = f"第{chapter}章没有合格的任务单，跳过本章：{str(_pe3)[:120]}"
                            emit({"type": "error", "chapter": chapter, "msg": _msg2})
                            try:
                                from engine import incidents as _inc_pm
                                _inc_pm.log(proj_dir, "CHAPTER_SKIPPED", _msg2, "warn", chapter)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            state["is_committed"] = True
                            consecutive_failures += 1
                            if consecutive_failures >= 3:
                                state["is_completed"] = True
                                try:
                                    _prog.terminal_write(status="stopped", last_error=_msg2[:300])
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                            break
                    brief = context.build_task_brief(conn, chapter, total_chapters,
                                                     beat=state.get("beat", {}), proj_dir=proj_dir,
                                                     plan=state.get("plan"))
                    # 上一轮被闸门打回的原因（审稿/落库/写稿自检），写进这一稿的提示词里让它改
                    try:
                        _fb = str(state.get("gate_feedback") or "").strip()
                        if _fb:
                            brief = brief + "\n\n【闸门打回原因·这一稿必须修正】\n" + _fb[:600]
                            state["gate_feedback"] = ""
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)
                    # RAG/事件追踪：从 brief 里统计命中情况
                    try:
                        if "【相关历史片段" in brief:
                            seg = brief.split("【相关历史片段", 1)[1].split("\n\n", 1)[0]
                            n_rag = seg.count("第") 
                            emit({"type": "step", "chapter": chapter, "msg": f"RAG检索：命中 {n_rag} 条相关历史片段"})
                        if "【本章核心事件" in brief:
                            seg = brief.split("【本章核心事件", 1)[1].split("\n\n", 1)[0]
                            n_ev = seg.count("·")
                            emit({"type": "step", "chapter": chapter, "msg": f"事件级大纲：本章命中 {n_ev} 个核心事件"})
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)
                    # 任务单已置顶在 brief 里（context.build_task_brief），这里不再追加"写前合同"
                    # 主角视角也在 brief 的【主角视角·最近3章】里，不再重复注入
                    
                    # 注入用户反馈（从AI对话里保存的修改建议）
                    try:
                        canon_path = proj_dir / "story" / "state" / "canon.json"
                        if canon_path.exists():
                            canon = _json.loads(canon_path.read_text(encoding="utf-8"))
                            user_feedback = canon.get("user_feedback", "")
                            if user_feedback:
                                brief += f"\n\n【用户最新反馈·必须参考】\n{user_feedback}"
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)

                    # 角色扮演排演（Character Simulation）：对话密集场景先演后写。
                    # 同一章被落库闸门打回重写时沿用上次排演结果，不再每次重写都重复花 ~5k token。
                    roleplay_text = state.get("_roleplay_text") or ""
                    if not roleplay_text and toggles.get("roleplay", True):
                        try:
                            emit({"type": "step", "chapter": chapter, "msg": "正在排演本章对话（角色扮演）..."})
                            from engine import roleplay as _rp_mod
                            roleplay_text = _rp_mod.roleplay_for_chapter(state.get("beat", {}).get("scenes", []), canon)
                            state["_roleplay_text"] = roleplay_text
                            if roleplay_text:
                                # 语气参考由 writer.write_chapter 限量注入（最多 320 字），不再塞进 brief
                                import re as _re
                                n_scenes = len(_re.findall(r"【场景\d+", roleplay_text))
                                n_lines = sum(1 for l in roleplay_text.split("\n") if "：" in l or ":" in l)
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"角色扮演排演完成：{n_scenes} 场对话、共 {n_lines} 轮（仅作语气参考）"})
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                    
                    # 口癖词（AI 套话）直接提前写进写作提示：逐场景写用的是精简提示，不含 voice_block，
                    # 以前写的时候不提、写完了检测到 ≥2 次再整章重写——源头不教、事后返工，本末倒置。
                    _soft_banned = ""
                    try:
                        _vdata = voice.load(project_name)
                        _soft_banned = "、".join(str(w) for w in (_vdata.get("banned") or []) if str(w).strip())
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)

                    draft = ""
                    write_ok = False
                    # 写手最多调用 2 次仅用于 API 异常重试；草稿一旦生成，绝不因字数/自检问题判废整章重写。
                    for attempt in range(2):
                        try:
                            char_count = [0]
                            def _on_delta(d):
                                if stopped():
                                    raise InterruptedError("用户暂停")
                                char_count[0] += len(d)
                                if char_count[0] % 200 < 10:
                                    emit({"type": "writing", "chapter": chapter, "chars": char_count[0]})
                            if voice_base is None:
                                voice_base = voice.prompt_block(project_name) if toggles.get("voice_anchor", True) else ""
                            voice_cache = voice_base
                            if toggles.get("style_guard", True):
                                try:
                                    _sp = style_profile.prompt_block(project_name)
                                    if _sp:
                                        voice_cache = (voice_cache + "\n\n" + _sp) if voice_cache else _sp
                                except Exception as _e:
                                    emit({"type": "warning", "chapter": chapter, "msg": f"风格指纹未生效：{str(_e)[:50]}"})
                            _beats_block = beats.prompt_block(state.get("beat", {})) if toggles.get("beats_guide", True) else ""
                            # 时代/世界观硬约束：模型可以换，这条规则不换（1977 年不许出现芯片/U盘）
                            try:
                                from engine import era_guard as _eg
                                _era_block = _eg.constraints_block(canon)
                                if _era_block:
                                    voice_cache = (voice_cache + "\n\n" + _era_block) if voice_cache else _era_block
                            except Exception as _e:
                                emit({"type": "warning", "chapter": chapter, "msg": f"时代约束未注入：{str(_e)[:50]}"})
                            if toggles.get("para_lib", True):
                                try:
                                    _pb = paragraph_lib.prompt_block(project_name, state.get("beat", {}))
                                    if _pb:
                                        _beats_block = (_beats_block + "\n\n" + _pb) if _beats_block else _pb
                                except Exception as _e:
                                    emit({"type": "warning", "chapter": chapter, "msg": f"段落库未生效：{str(_e)[:50]}"})
                            # 写给写手的要求是"目标带"(words_per ±5%)：模型自然会写飘一点，最后落在"合格带"(±10%)里
                            _tlo_w, _thi_w = length_guard.target_of(canon)
                            state["draft_generations"] = state.get("draft_generations", 0) + 1
                            draft = writer.write_chapter(brief, on_delta=_on_delta, words_per=canon.get("words_per", 2200), words_min=_tlo_w, words_max=_thi_w, chapter=chapter, stop_check=stopped, scenes=state.get("beat", {}).get("scenes"), roleplay_text=roleplay_text, style=canon.get("style", "自动"), must_include=canon.get("must_include", ""), forbidden_words=canon.get("forbidden_words", ""), voice_block=voice_cache, beats_block=_beats_block, soft_banned=_soft_banned)
                            # 确定性修主角名串字（如 李响→李亮亮出），不靠模型、不重复重写
                            try:
                                draft = targeted.fix_name_typos(draft, canon, state.get("beat"))
                                draft = targeted.fix_punct(draft)
                            except Exception as _e_nt:
                                _diag.swallow(__name__, _e_nt)
                            # ===== 代码层收尾裁切：主冲突结果落定后又加新场景/新人物，直接裁回落到点 =====
                            try:
                                from engine import ending_guard as _endg
                                _rlo_e, _ = length_guard.reject_of(canon)
                                _ec = _endg.clamp_overrun(
                                    draft, state.get("plan") or state.get("beat"), min_chars=_rlo_e)
                                if _ec.get("trimmed"):
                                    draft = _ec["text"]
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": f"收尾裁切：删掉结尾加戏 {_ec['trimmed']} 段"
                                                 f"（停在原第{_ec['cut_after']}段）"})
                                    try:
                                        from engine import incidents as _inc_cut
                                        _inc_cut.log(proj_dir, "ENDING_TRIM",
                                                     f"删掉结尾加戏 {_ec['trimmed']} 段：{_ec.get('reason', '')[:120]}",
                                                     "fixed", chapter)
                                    except Exception as _exc:
                                        _diag.swallow(__name__, _exc)
                            except Exception as _e_endg:
                                _diag.swallow(__name__, _e_endg, "收尾裁切异常")
                            # ===== 写稿自检（只改不重写）=====
                            # 硬规则：草稿一旦生成，绝不因为字数偏长/偏短或结构自检问题判废整章重写。
                            #   合格带 ±10% 内 → 直接过；
                            #   超出合格带 → 让字数护栏做局部删句/局部扩写；
                            #   护栏改后即使仍略偏长/偏短，也保留改后稿并记警告，交给落库局部修复；
                            #   结构问题（重复、串台等）记警告，交落库局部修复；修不动则由闸门停止本章，
                            #   不再自动另写一整章（保留作者已写内容，省 token、不丢好稿）。
                            _chk = {"ok": True, "problems": []}
                            _wlo_w, _whi_w = length_guard.range_of(canon)
                            _rlo_w, _rhi_w = length_guard.reject_of(canon)
                            try:
                                from engine import final_gate as _fgw
                                _chk = _fgw.check(draft, 0, 0, canon=canon, plan=state.get("plan"))
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _n_w = length_guard.count(draft)
                            if not _chk["ok"]:
                                _probs0 = list(_chk.get("problems") or [])
                                if any(str(p).startswith(_DUP_PREFIXES) for p in _probs0):
                                    _draft2, _fixed_dup = _try_fix_duplicates_once(
                                        state, project_name, draft, _probs0, canon, state.get("plan"), chapter, emit)
                                    if _fixed_dup:
                                        draft = _draft2
                                        _n_w = length_guard.count(draft)
                                        _chk = _fgw.check(draft, 0, 0, canon=canon, plan=state.get("plan"))
                            if not _chk["ok"]:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "写稿自检发现问题（" + "；".join(_chk["problems"][:2])[:120]
                                             + "），不整章重写，交落库局部修复/闸门处理"})
                            _fix_lo_g, _fix_hi_g = int(_rlo_w * 0.945), int(_rhi_w * 1.03)
                            if not (_fix_lo_g <= _n_w <= _fix_hi_g):
                                emit({"type": "processing", "chapter": chapter,
                                      "msg": f"第{attempt + 1}稿字数 {_n_w} 超出容差带（{_rlo_w}–{_rhi_w}），先做局部改稿（只改不整章重写）"})
                                try:
                                    # 记录这版稿已经跑过字数护栏：落库阶段若正文一字未改，不再重复调用护栏。
                                    state["_length_fix_attempted_draft"] = draft
                                    _lgw = length_guard.fix(
                                        draft, _wlo_w, _whi_w,
                                        chat=lambda **kw: chat(**kw),
                                        chapter=chapter, emit=emit, stop=stopped,
                                        context=brief,
                                        validate=lambda t: _fgw.check(t, 0, 0, canon=canon, plan=state.get("plan")),
                                        clean=_era_cleaner(canon),
                                    )
                                    _fix_txt = (_lgw.get("text") or "").strip()
                                    _fix_n = length_guard.count(_fix_txt)
                                    _fix_chk = _fgw.check(_fix_txt, 0, 0, canon=canon, plan=state.get("plan")) if _fix_txt else {"ok": False, "problems": ["护栏无输出"]}

                                    def _dist_to_band(_n):
                                        return max(0, _wlo_w - _n, _n - _whi_w)

                                    if _fix_txt and _fix_chk["ok"] and _fix_n and _dist_to_band(_fix_n) < _dist_to_band(_n_w):
                                        _changed = _fix_txt != draft
                                        if _changed:
                                            draft = _fix_txt
                                            _n_w = _fix_n
                                            _chk = _fix_chk
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"护栏局部改稿：字数从 {_lgw.get('before', _n_w)} 改到 {_n_w}（只改不整章重写）"})
                                        if not (_fix_lo_g <= _n_w <= _fix_hi_g):
                                            emit({"type": "warning", "chapter": chapter,
                                                  "msg": f"护栏改后仍为 {_n_w} 字（目标 {_wlo_w}–{_whi_w}），保留改后稿并记警告，不整章重写"})
                                        # 写稿阶段已改过这一版，落库阶段不重复调用字数护栏，省一轮模型调用
                                        state["_length_fix_attempted_draft"] = draft
                                    else:
                                        _why_fix = "；".join((_fix_chk.get("problems") or [])[:2])
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"护栏未能把字数改到目标区间（当前 {_n_w} 字，目标 {_wlo_w}–{_whi_w}）"
                                                     + (f"：{_why_fix[:60]}" if _why_fix else "")
                                                     + "；保留原稿并记警告，不整章重写"})
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"护栏局部改稿异常（{str(_exc)[:60]}），保留原稿，不整章重写"})
                            write_ok = True
                            emit({"type": "step", "chapter": chapter, "msg": f"写入完成（{length_guard.count(draft)} 字）"})
                            break
                        except InterruptedError:
                            raise
                        except Exception as e:
                            emit({"type": "error", "chapter": chapter, "msg": f"写作失败：{str(e)[:100]}"})
                            import traceback
                            traceback.print_exc()
                    if not write_ok:
                        consecutive_failures += 1
                        emit({"type": "error", "chapter": chapter, "msg": f"写作2次均失败，跳过本章（连续失败 {consecutive_failures}/3）"})
                        # 跳章必须留永久痕迹：logs 只留最近 50 条，失败原因会被后面的日志冲掉，
                        # incidents 是追加写文件，不会丢。否则用户只看到章节缺号，不知道为什么。
                        try:
                            from engine import incidents as _inc_skip
                            _inc_skip.log(proj_dir, "CHAPTER_SKIPPED",
                                          f"第{chapter}章写作2次均失败，已跳过（正文缺这一章）",
                                          "warn", chapter)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc, "跳章记录失败")
                        state["is_committed"] = True
                        if consecutive_failures >= 3:
                            emit({"type": "error", "chapter": chapter, "msg": "连续3章都失败了，自动停止！"})
                            _prog.terminal_write(status="stopped")
                            conn.close()
                            return
                        continue
                    consecutive_failures = 0  # 成功了就重置计数器
                    
                    state["has_current_draft"] = True
                    state["draft"] = draft
                    try:
                        _drafts.save_working(proj_dir, chapter, draft, state.get("plan"), source="writer")
                    except Exception as _exc_wd2:
                        _diag.swallow(__name__, _exc_wd2)
                    print(f"[ENGINE] 第{chapter}章 write_chapter完成, draft长度={len(draft)}")

                elif action == "review_chapter":
                    state["is_reviewed"] = True
                    issues = []
                    if toggles.get("gate_review", True):
                        try:
                            from engine import gates
                            # 字数不在这里触发重写：审稿闸门只看内容硬伤，字数交给落库前的字数护栏"能改就改"
                            _raw = gates.precommit_check(state["draft"], state.get("beat", {}), words_min=0, words_max=0)
                            issues = [i for i in _raw if i.startswith("发现占位符")]
                            # 落库闸门提前到审稿：复读段 / 剧本化 / 标记泄漏，先给一次重写机会
                            # （字数检查传 0/0 关掉：超出容差带的字数由 commit_chapter 的字数护栏先改）
                            try:
                                from engine import final_gate as _fg0
                                _g0 = _fg0.check(state["draft"], 0, 0, canon=canon, plan=state.get("plan"))
                                _gp0 = list(_g0.get("problems") or [])
                                if any(str(p).startswith(_DUP_PREFIXES) for p in _gp0):
                                    _draft_r, _fixed_dup0 = _try_fix_duplicates_once(
                                        state, project_name, state["draft"], _gp0, canon, state.get("plan"), chapter, emit)
                                    if _fixed_dup0:
                                        state["draft"] = _draft_r
                                        _gp0 = []
                                # 审稿阶段不再因为体裁/文本硬伤整章重写：落库阶段已有“一次性局部修复 + 唯一闸门”，
                                # 在这里重写会把同一问题修两遍（实测第2章 2228 字好稿被审稿打回重写，多烧 3 次场景调用）。
                                # 这里只提示；真修不掉由落库闸门带反馈重写。
                                if _gp0:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "审稿发现待落库阶段修复/复核：" + "；".join(str(x) for x in _gp0[:2])[:120]})
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _cov = beats.summary(beats.coverage(state.get("beat", {}), state["draft"], canon))
                            if _cov["total"] and _cov["done"] * 2 < _cov["total"]:
                                # 覆盖不足只提示不重写：整章重写往往还是落实不了，交给审计封顶
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"节拍落实 {_cov['done']}/{_cov['total']}，偏少（不重写，记入封顶）"})
                        except Exception as e:
                            issues = []
                            emit({"type": "warning", "chapter": chapter, "msg": f"审稿闸门异常：{str(e)[:60]}"})

                    # ===== 风格指纹校验 + 定向重写（只改问题段，不整章重来）=====
                    if toggles.get("style_guard", True):
                        try:
                            _sr = style_profile.score(project_name, state["draft"])
                            if _sr.get("score") is not None:
                                # 机械规整：断句 / 断段，零成本、零风险，先做再说
                                _nz = targeted.normalize(project_name, state["draft"])
                                if _nz.get("log"):
                                    state["draft"] = _nz["draft"]
                                    _sr = style_profile.score(project_name, state["draft"])
                                    print(f"[STYLE] 机械规整 {'/'.join(_nz['log'])}，指纹 → {_sr.get('score')}")
                                state["style_report"] = _sr
                                print(f"[STYLE] 第{chapter}章 指纹 {_sr['score']} 未达标 {[f['label'] for f in _sr['fails']]}")
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"风格指纹 {_sr['score']}/100" + (f"，未达标 {len(_sr['fails'])} 项" if _sr["fails"] else "，达标")})
                                if _sr["fails"] and not targeted.worth_rewriting(_sr["fails"]):
                                    # 局部改 3 段扭不回来：不烧 token，记成下一章预算
                                    try:
                                        style_profile.add_budget(project_name, chapter, _sr["fails"])
                                    except Exception as _exc:
                                        _diag.swallow(__name__, _exc)
                                    _bad = "、".join(f["label"] for f in _sr["fails"][:3])
                                    print(f"[STYLE] 结构性偏差（{_bad}），转下一章预算")
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"风格结构性偏差（{_bad}）：局部改不动，已记入下一章写作预算"})
                                # 风格不达标不再在这里单独多次调模型：写稿阶段先把问题记下来，
# 到落库前合并总检时和其他硬伤一起走“一次性局部修复”；结构性偏差仍记下一章预算。
                                elif _sr["fails"]:
                                    try:
                                        style_profile.add_budget(project_name, chapter, _sr["fails"])
                                    except Exception as _exc:
                                        _diag.swallow(__name__, _exc)
                                    _bad = "、".join(f["label"] for f in _sr["fails"][:3])
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"风格未达标（{_bad}）：留到落库前合并局部修复一起处理"})
                        except Exception as _e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"指纹校验异常：{str(_e)[:60]}"})

                    # ===== 离题硬约束：主角整章没出现，记录问题交给落库闸门（不再整章重写）=====
                    try:
                        _pn0 = (canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
                        if _pn0 and _pn0 not in state["draft"]:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"正文没出现主角「{_pn0}」，记录问题，交落库局部修复/闸门（不整章重写）"})
                            issues.append(f"正文没出现主角「{_pn0}」")
                            try:
                                from engine import incidents as _inc0
                                _inc0.log(proj_dir, "OFFTOPIC", f"主角「{_pn0}」未出现", "redo", chapter)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                    except Exception as _e:
                        print(f"[OFFTOPIC GATE] skipped: {type(_e).__name__}: {_e}", flush=True)

                    # ===== 时代/世界观硬约束：先机械改写，仍命中则记录交给落库闸门（不再整章重写）=====
                    _era_hits = []
                    try:
                        from engine import era_guard as _eg2
                        _era_hits = _eg2.scan(state["draft"], canon)
                        if _era_hits:
                            # 能改就改：先用替换表机械改掉穿帮词，改干净了就不整章重写
                            try:
                                _af_txt, _af_fixed = _eg2.autofix(state["draft"], canon)
                                if _af_fixed:
                                    state["draft"] = _af_txt
                                    _era_hits = _eg2.scan(state["draft"], canon)
                                    _map0 = "；".join(f"{f['word']}→{f['suggest']}" for f in _af_fixed[:5])
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"世界观违和词已机械改写：{_map0}"
                                                 + ("（仍剩 " + str(len(_era_hits)) + " 处，进闸门）" if _era_hits else "（已清零，不重写）")})
                            except Exception as _e_af:
                                emit({"type": "warning", "chapter": chapter, "msg": f"时代兜底改写失败：{str(_e_af)[:50]}"})
                        if _era_hits:
                            _bad_words = "、".join(h["word"] for h in _era_hits[:5])
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"世界观违和：出现『{_bad_words}』，不符合{_eg2.era_of(canon)[1]}，进闸门"})
                            issues.append(f"世界观违和：{_bad_words}")
                    except Exception as _e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"时代校验异常：{str(_e)[:50]}"})

                    # 审稿硬伤不再整章重写：只记录问题交给落库阶段的“一次性局部修复 + 唯一闸门”。
                    if issues:
                        state.setdefault("gate_issues", []).extend(issues)
                        print(f"[REVIEW_ISSUES] 第{chapter}章 审稿发现问题（不整章重写）：{'；'.join(str(x) for x in issues[:3])[:220]}", flush=True)
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"审稿发现问题：{'；'.join(issues[:3])}；不整章重写，交落库局部修复/闸门处理"})
                    # 仍不符合时代：按替换表机械改掉，宁可措辞糙也不留穿帮
                    try:
                        from engine import era_guard as _eg3
                        _left = _eg3.scan(state["draft"], canon)
                        if _left:
                            _new_text, _fixed = _eg3.autofix(state["draft"], canon)
                            if _fixed:
                                state["draft"] = _new_text
                                _map = "；".join(f"{f['word']}→{f['suggest']}" for f in _fixed[:5])
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"仍不符合时代，已机械改写：{_map}"})
                    except Exception as _e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"时代兜底改写失败：{str(_e)[:50]}"})
                    state["review_passed"] = True

                elif action == "wait_for_arbiter":
                    emit({"type": "warning", "chapter": chapter, "msg": "审查2次未通过，跳过本章"})
                    state["is_committed"] = True

                elif action == "commit_chapter":
                    crud.update_progress(conn, current_step="postprocess")
                    
                    # 字数范围：全书唯一口径（与写稿/重写/验收同一个函数）
                    # min_words/max_words = 合格带(±10%)；rmin_words/rmax_words = 拒收带(±15%)
                    min_words, max_words = length_guard.range_of(canon)
                    rmin_words, rmax_words = length_guard.reject_of(canon)
                    words_per = length_guard.per_of(canon)

                    # 任务单 brief 提前构建：字数护栏的扩写也必须带着它，否则改稿模型不知道自己在改哪本书
                    brief = context.build_task_brief(conn, chapter, total_chapters, beat=state.get("beat", {}),
                                                     proj_dir=proj_dir, plan=state.get("plan"))

                    # 正文净化：摘掉漏出来的写作指令/大纲批注（如 **场景2·…**），再过一遍文风体检
                    try:
                        from engine.text_sanitize import sanitize as _sanitize
                        from engine import prose_rules as _pr
                        _san = _sanitize(state["draft"])
                        if _san["changed"]:
                            state["draft"] = _san["text"]
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"已清除正文里的格式/批注残留 {len(_san['dropped'])} 行"})
                        _audit = _pr.audit(state["draft"])
                        if not _audit["ok"]:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "文风体检：" + _pr.brief(_audit)})
                    except Exception as _e:
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"正文净化失败：{str(_e)[:60]}"})

                    # 字数护栏：四档口径——合格带(±10%)放行；容差带(±10%~±15%)放行不返工；
                    # 容差带之外（无论是否超出必重写线±75%，这里已是落库前最后一道）都先"改"（精简/整章扩写），
                    # 改不成才靠落库闸门/重写兜底。能改就改，改不了才重写。
                    # 结构性约束：显式指定 role；必须带任务单 context；每个改稿结果都过 final_gate 校验。
                    try:
                        _vis_now = length_guard.count(state["draft"])
                        # 与闸门同一个宽容带：下限 5.5%、上限 3% 内直接放行，不再为了 2330 vs 2300 这种
                        # 30 字差额调用 2 次整章精简（实测第6章 length_trim 白烧 1.8 万 token）。
                        _lg_lo_g, _lg_hi_g = int(rmin_words * 0.945), int(rmax_words * 1.03)
                        if _vis_now < _lg_lo_g or _vis_now > _lg_hi_g:
                            from engine import final_gate as _fg_lg
                            _rw_lo, _rw_hi = length_guard.rewrite_of(canon)
                            _over_line = _vis_now < _rw_lo or _vis_now > _rw_hi
                            emit({"type": "processing", "chapter": chapter,
                                  "msg": f"字数超出容差带（{_vis_now} 字，可接受 {rmin_words}–{rmax_words}）"
                                         + ("，超出原重写线，改为多轮局部校正（不整章重写）" if _over_line else "，开始局部校正")})
                            _lg = None
                            if state.get("_length_fix_attempted_draft") == state["draft"]:
                                # 同一版稿在写稿自检里已经跑过字数护栏且没改动，不再重复调用护栏；
                                # 仍不达标就保留原稿并记警告（不整章重写），避免同一份稿被两道关卡重复改。
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"字数仍为 {_vis_now}（写稿阶段已做过护栏校正，同一稿不重复调用），交由闸门处理"})
                            else:
                                _lg = length_guard.fix(
                                    state["draft"], min_words, max_words,
                                    chat=lambda **kw: chat(**kw),
                                    chapter=chapter, emit=emit, stop=stopped,
                                    context=brief,
                                    validate=lambda t: _fg_lg.check(t, 0, 0, canon=canon, plan=state.get("plan")),
                                    clean=_era_cleaner(canon),
                                )
                            if _lg and _lg.get("text"):
                                state["draft"] = _lg["text"]
                            for _rj in ((_lg or {}).get("rejected") or []):
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"字数护栏改稿已丢弃、保留原稿：{str(_rj)[:80]}"})
                        elif _vis_now < min_words or _vis_now > max_words:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"字数 {_vis_now} 略超出合格带（{min_words}–{max_words}），在可接受范围内，不返工"})
                        else:
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"字数 {_vis_now} 在合格带（{min_words}–{max_words}）内"})
                    except Exception as _e:
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"字数校正失败：{str(_e)[:80]}"})

                    # ===== 对话偏少：只插入一场局部对话戏（不改原文，不整章重写）=====
                    if toggles.get("style_guard", True):
                        try:
                            _dm0 = style_profile.measure(state["draft"])
                            _dr0 = float(_dm0.get("dialog_ratio") or 0)
                            if _dr0 < 0.08:
                                _add_budget = int(rmax_words - length_guard.count(state["draft"]) - 20)
                                if _add_budget >= 90:
                                    emit({"type": "processing", "chapter": chapter,
                                          "msg": f"对话占比偏低（{_dr0*100:.1f}%），尝试局部补一场对话戏（只插入，不改原文）"})
                                    _dg = targeted.add_dialogue_scene(
                                        project_name, state["draft"], canon=canon,
                                        max_add_chars=min(320, _add_budget),
                                        forbidden_words=canon.get("forbidden_words", ""))
                                    if _dg.get("changed"):
                                        state["draft"] = _dg["draft"]
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"已局部补对话（+{_dg.get('added_chars', 0)} 字，对话占比 {_dr0*100:.1f}%→{float(_dg.get('ratio_after') or 0)*100:.1f}%）"})
                                    else:
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": "局部补对话未采用：" + str(_dg.get("reason") or "未产出可用段落")[:80]})
                                else:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"对话占比偏低（{_dr0*100:.1f}%），但字数余量不足，跳过局部补对话"})
                        except Exception as _exc_dg:
                            _diag.swallow(__name__, _exc_dg)

                    # 检查是否暂停
                    if stopped():
                        raise InterruptedError("用户暂停")
                    
                    # 字数范围（与上面扩写/精简口径一致）
                    words_min_int = min_words
                    words_max_int = max_words
                    try:
                        emit({"type": "step", "chapter": chapter, "msg": "正在进行后处理（审稿+提取+审计+标题）..."})
                        pp = postprocess.postprocess_chapter(state["draft"], brief, state.get("beat", {}), rmin_words, rmax_words, stop_check=stopped, forbidden_words=canon.get("forbidden_words", ""))
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"后处理失败: {e}"})
                        pp = {"title": f"第{chapter}章", "characters": [], "events": [], "new_foreshadows": [], "overall_score": 5}

                    # 禁止词/口癖不再在这里整章重写：确定性找出命中词，留到落库前与其它硬伤合并成一次局部修复；
                    # 真修不掉再由唯一闸门拒收重写，避免“口癖一次 → 整章白写一遍”的高成本路径。
                    _pp_violation_only = bool(pp.get("violations"))
                    # ===== 节拍验收：这一章该发生的事，真的发生了吗 =====
                    cov_sum = None
                    try:
                        cov = beats.coverage(state.get("beat", {}), state["draft"], canon)
                        cov_sum = beats.summary(cov)
                        if cov_sum["total"]:
                            if cov_sum["missing"]:
                                emit({"type": "warning", "chapter": chapter, "msg": f"节拍落实 {cov_sum['done']}/{cov_sum['total']}：" + "；".join(m["note"] for m in cov_sum["missing"][:3])})
                                pp.setdefault("critical", [])
                                pp["critical"].extend(f"节拍未落实·{m['note']}" for m in cov_sum["missing"][:3])
                            else:
                                emit({"type": "step", "chapter": chapter, "msg": f"节拍全部落实（{cov_sum['total']}/{cov_sum['total']}）"})
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"节拍验收失败: {e}"})

                    # ===== 道具/意象去重：别让三章都在摔咖啡杯、敲指尖 =====
                    _motif_hint = ""
                    try:
                        _prev = [r["content"] or "" for r in conn.execute(
                            "SELECT content FROM chapters WHERE chapter < ? ORDER BY chapter DESC LIMIT 2",
                            (chapter,)).fetchall()]
                        _motif = motif_guard.scan(state["draft"], _prev)
                        if not _motif["clean"]:
                            _ws = [x["word"] for x in (_motif["props"] + _motif["body"])][:5]
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "道具/意象和前文撞了：" + "、".join(_ws) + "（下一章换掉）"})
                            pp["motif"] = _motif
                            _motif_hint = motif_guard.hint(_motif)
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"道具去重检查失败：{str(e)[:60]}"})

# ===== 成品验收（代码项先算；不在落库前单独整章返修，统一走下面的一次性局部修复）=====
                    acc = None
                    _reader_model = {}
                    try:
                        acc = acceptance.check(state["draft"], rmin_words, rmax_words)
                        emit({"type": "step", "chapter": chapter,
                              "msg": f"成品验收（代码项）{acc['score']}/{acc['total']}"})
                        if toggles.get("reader_review", True):
                            _beat = state.get("beat") or {}
                            _br = str(_beat.get("summary") or _beat.get("conflict") or "")[:300]
                            # 优先复用后处理主调用里合并输出的 reader 字段。
                            # 后处理里的 deslop/净化可能让 _checked_draft 与 state["draft"] 差几个字，
                            # 只要后处理正常返回了 reader 就直接复用，不再为此单独补一次整章读者打分。
                            _m = {}
                            if isinstance(pp.get("reader_check"), dict):
                                _m = acceptance.reader_from_dict(pp.get("reader_check"))
                            if not _m and not _pp_violation_only:
                                _m = acceptance.llm_check(state["draft"], _br, chapter)
                            if _m:
                                _reader_model = _m
                                acc = acceptance.merge(acc, _m)
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"读者打分 {acc['score']}/{acc['total']}" +
                                             (f"，最出戏：{acc['model_note'][:30]}" if acc.get("model_note") else "")})
                                _crit_keys = ("scene_flow", "coherence", "prose", "continuity")
                                _sf = [d for d in acc["dims"]
                                       if d["key"] in _crit_keys and not d["ok"]]
                                if _sf:
                                    _s_map = {
                                        "scene_flow": "换场必须有时间/地点/动作的一两句交代，上一场结尾给下一场留由头，禁止凭空硬跳到另一处；也不要写“与此同时/另一边”式硬过渡",
                                        "conflict_resolution": "反派/对手的威胁、冲突必须有具体收场：要么当场解决，要么写清他怎么退、为什么退、留下了什么后手或代价，禁止威胁一半突然走人、一声不吭消失",
                                        "coherence": "人物行为和事件因果必须讲得通：态度转变要有铺垫，主角下结论前要写他看到的依据，不许逻辑跳跃/开天眼",
                                        "prose": "删掉重复啰嗦、同一件事换说法又说一遍、复述前文的句子，句子读顺，不要病句",
                                        "continuity": "同一个人前后称谓统一，人名不能叫错；时间、地点、物件归属和位置前后必须一致，东西不能凭空出现",
                                    }
                                    _s_note = "上一章读者问题（" + "、".join(d["label"].split("（")[0] for d in _sf) + "）：" + "；".join(
                                        _s_map.get(d["key"], d["label"]) for d in _sf)
                                    if acc.get("model_note"):
                                        _s_note += "。读者原话：" + str(acc["model_note"])[:100]
                                    try:
                                        style_profile.add_structure_budget(project_name, chapter, _s_note)
                                    except Exception as _e_sb:
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"结构预算写入失败：{str(_e_sb)[:50]}"})
                                    pp["next_chapter_hint"] = (
                                        (pp.get("next_chapter_hint") or "") + " " + _s_note).strip()
                        if not acc["pass"]:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"成品验收未过（{acc['score']}/{acc['total']}）：" +
                                         "；".join(d["label"] for d in acc["dims"] if not d["ok"])[:120]})
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"成品验收异常：{str(e)[:80]}"})

                    # 定稿前机械规整（不调模型）：精简/扩写会拉长句子和段落，这里兜住
                    try:
                        _nz2 = targeted.normalize(project_name, state["draft"])
                        if _nz2.get("log"):
                            state["draft"] = _nz2["draft"]
                        _final_style = style_profile.score(project_name, state["draft"])
                        _fm = (_final_style or {}).get("measured") or {}
                        print(f"[STYLE] 定稿指纹 {(_final_style or {}).get('score')} 段均{_fm.get('para_avg')} 句均{_fm.get('sent_avg')}")
                    except Exception:
                        _final_style = state.get("style_report")

                    # ===== 文风确定性护栏：先机械修整 + 体检，不调模型；问题并入下面同一次局部修复 =====
                    _prose_report = {}
                    state["draft"], _prose_report = _prose_guard_apply(
                        state["draft"], canon, state.get("plan"), emit, chapter)
                    pp["draft"] = state["draft"]
                    if _prose_report.get("issues"):
                        emit({"type": "warning", "chapter": chapter,
                              "msg": "文风体检（并入合并局部修复）：" + "；".join(str(x) for x in _prose_report["issues"][:3])[:100]})

                    # ===== 合并场记：状态账本 + 连贯性 + 前文无来源物件，一次模型调用 =====
                    _sled_pre = {"ok": True, "problems": [], "ledger": {}}
                    _cres_pre = {"ok": True, "problems": []}
                    _prev_note_pre = ""
                    _new_props = []
                    _clerk_res = {}
                    try:
                        _prev_txt0, _prev_note0 = "", ""
                        if int(chapter or 1) > 1:
                            _prow0 = conn.execute(
                                "SELECT content, commit_json FROM chapters WHERE chapter=?",
                                (int(chapter) - 1,)).fetchone()
                            if _prow0:
                                from engine import handoff as _ho_pre
                                _prev_txt0 = _prow0[0] or ""
                                _prev_note0 = _ho_pre.note_from_record(_prow0[1], _prev_txt0)
                        _prev_note_pre = _prev_note0
                        _clerk_res = _clerk_review(conn, chapter, state["draft"], canon, state.get("plan"),
                                                   _prev_txt0, _prev_note0)
                        _sled_pre = {"ok": not (_clerk_res.get("state_problems") or []),
                                     "problems": _clerk_res.get("state_problems") or [],
                                     "ledger": _clerk_res.get("ledger") or {}}
                        _cres_pre = {"ok": not (_clerk_res.get("continuity_problems") or []),
                                     "problems": _clerk_res.get("continuity_problems") or []}
                        _new_props = _clerk_res.get("new_props") or []
                    except Exception as _exc_clk:
                        _diag.swallow(__name__, _exc_clk)

                    # 确定性命中项（禁写词/口癖/套话），不依赖后处理 LLM 抄名单
                    _banned_hits, _v_all = _banned_hit_terms(project_name, state["draft"], canon)
                    if _banned_hits:
                        emit({"type": "warning", "chapter": chapter,
                              "msg": "实际命中禁写/口癖词：" + "、".join(_banned_hits[:4]) + "，并入合并局部修复"})
                    _repeated = []
                    try:
                        _repeated = acceptance.repeated_phrases(state["draft"], limit=5)
                    except Exception as _exc_rp:
                        _diag.swallow(__name__, _exc_rp)

                    _contract = state.get("contract") or _pipe.ChapterContract.from_plan(
                        state.get("plan"), chapter, canon, _prev_handoff)
                    state["contract"] = _contract
                    _pre_report = _pipe.build_review(
                        chapter, _contract, state["draft"], acc=acc, style=_final_style,
                        clerk=_clerk_res, prose=_prose_report, pp=pp,
                        banned_hits=_banned_hits, repeated=_repeated, final=False)

                    # ===== 一次性局部修复：状态归属/跨章衔接/禁写词/套话/文风合并成 1 次调用 =====
                    # 只发命中的段落，改完只复检：确定性指标必查；动了状态/连贯性才重跑一次场记。
                    _term_fix_report = None
                    _new_prop_fix_report = None
                    _state_fix_report = None
                    _continuity_fix_report = None
                    _repair_result = None
                    _repair_plan = {"empty": True, "issues": [], "global_notes": [], "kinds": [], "skipped": []}
                    try:
                        _repair_plan = _pipe.build_repair_plan(_pre_report, state["draft"], _contract, toggles)
                        _pre_report.repair_skipped = list(_repair_plan.get("skipped") or [])
                        if not _repair_plan.get("empty"):
                            _kinds = _repair_plan.get("kinds") or []
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "合并局部修复（一次改完）：命中 "
                                         f"{len(_repair_plan.get('issues') or [])} 段"
                                         + (f" + {len(_repair_plan.get('global_notes') or [])} 条文风提示" if _repair_plan.get("global_notes") else "")
                                         + "（" + "/".join(_kinds) + "）"})
                            _rb_orig = state["draft"]
                            _rb = targeted.repair_batch(project_name, _rb_orig, _repair_plan,
                                                       forbid_terms=_banned_hits, max_paras=6)
                            if _rb.get("changed"):
                                _rb_new = _rb.get("draft") or ""
                                _rb_new = targeted.fix_punct(_rb_new)
                                _rb_new = targeted.fix_name_typos(_rb_new, canon, state.get("beat"))
                                try:
                                    _cln = _era_cleaner(canon)
                                    if _cln:
                                        _rb_new = _cln(_rb_new) or _rb_new
                                except Exception as _exc_ec:
                                    _diag.swallow(__name__, _exc_ec)
                                _rb_new, _ = _prose_guard_apply(_rb_new, canon, state.get("plan"), None, chapter)
                                _rb_gw = revise_guard.guard_revision(
                                    _rb_orig, _rb_new, "合并局部修复",
                                    must_keep=_cast_names(canon, state.get("beat")))
                                _rb_n = length_guard.count(_rb_new)
                                _rb_left_terms = [w for w in _banned_hits if w in _rb_new]
                                _rb_ok = bool(_rb_gw.get("ok") and rmin_words <= _rb_n <= rmax_words)
                                if _rb_ok:
                                    state["draft"] = _rb_gw["text"]
                                    pp["draft"] = state["draft"]
                                    _repair_result = {"changed": _rb.get("changed", 0),
                                                      "indices": _rb.get("indices") or [],
                                                      "kinds": _kinds, "log": _rb.get("log") or []}
                                    if "continuity" in _kinds:
                                        _continuity_fix_report = {"fixed": list((_clerk_res.get("continuity_problems") or [])[:3]),
                                                                  "changed": _rb.get("changed", 0)}
                                    if "state" in _kinds:
                                        _state_fix_report = {"fixed": list((_clerk_res.get("state_problems") or [])[:3]),
                                                             "changed": _rb.get("changed", 0)}
                                    if "terms" in _kinds:
                                        _term_fix_report = {"banned_fixed": _banned_hits,
                                                            "missing_fixed": [],
                                                            "changed": _rb.get("changed", 0)}
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": f"合并局部修复已采用（改 {_rb.get('changed', 0)} 段）"
                                                 + (f"，仍含禁写词：{'、'.join(_rb_left_terms[:3])}" if _rb_left_terms else "")})

                                    # 复检 1：确定性指标 + 文风/风格/验收
                                    _final_style = style_profile.score(project_name, state["draft"])
                                    state["draft"], _prose_report = _prose_guard_apply(
                                        state["draft"], canon, state.get("plan"), None, chapter)
                                    pp["draft"] = state["draft"]
                                    _banned_hits, _v_all = _banned_hit_terms(project_name, state["draft"], canon)
                                    _repeated = acceptance.repeated_phrases(state["draft"], limit=5)
                                    try:
                                        acc = acceptance.check(state["draft"], rmin_words, rmax_words)
                                        if _reader_model:
                                            acc = acceptance.merge(acc, _reader_model)
                                    except Exception as _exc_ac2:
                                        _diag.swallow(__name__, _exc_ac2)
                                    try:
                                        cov_sum = beats.summary(beats.coverage(
                                            state.get("beat", {}), state["draft"], canon))
                                    except Exception as _exc_cv2:
                                        _diag.swallow(__name__, _exc_cv2)

                                    # 后处理因禁写词提前返回时没有标题/读者数据：修掉了就补跑一次后处理
                                    if _pp_violation_only and not _banned_hits:
                                        try:
                                            pp = postprocess.postprocess_chapter(
                                                state["draft"], brief, state.get("beat", {}),
                                                rmin_words, rmax_words, stop_check=stopped,
                                                forbidden_words=canon.get("forbidden_words", ""))
                                            _pp_violation_only = bool(pp.get("violations"))
                                            _m2 = {}
                                            if toggles.get("reader_review", True) and isinstance(pp.get("reader_check"), dict):
                                                _m2 = acceptance.reader_from_dict(pp.get("reader_check"))
                                                if _m2:
                                                    _reader_model = _m2
                                                    acc = acceptance.merge(acc, _m2)
                                        except Exception as _exc_pp2:
                                            _diag.swallow(__name__, _exc_pp2)

                                    # 复检 2：只有动了状态/连贯性才重跑场记；纯文字/禁写词改动沿用原场记结论
                                    if "continuity" in _kinds or "state" in _kinds:
                                        try:
                                            _clerk_res = _clerk_review(conn, chapter, state["draft"], canon,
                                                                       state.get("plan"), _prev_txt0, _prev_note0)
                                            _sled_pre = {"ok": not (_clerk_res.get("state_problems") or []),
                                                         "problems": _clerk_res.get("state_problems") or [],
                                                         "ledger": _clerk_res.get("ledger") or {}}
                                            _cres_pre = {"ok": not (_clerk_res.get("continuity_problems") or []),
                                                         "problems": _clerk_res.get("continuity_problems") or []}
                                            _new_props = _clerk_res.get("new_props") or []
                                        except Exception as _exc_clk2:
                                            _diag.swallow(__name__, _exc_clk2)

                                    _pre_report = _pipe.build_review(
                                        chapter, _contract, state["draft"], acc=acc, style=_final_style,
                                        clerk=_clerk_res, prose=_prose_report, pp=pp,
                                        banned_hits=_banned_hits, repeated=_repeated, final=False)
                                    _pre_report.repaired = 1
                                    _pre_report.repair_log = (_rb.get("log") or [])[-8:]
                                else:
                                    _why_rb = []
                                    if not _rb_gw.get("ok"):
                                        _why_rb.append("守卫未过：" + str(_rb_gw.get("reason") or "")[:40])
                                    if not (rmin_words <= _rb_n <= rmax_words):
                                        _why_rb.append(f"字数跑偏 {_rb_n}")
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "合并局部修复未采用（" + "；".join(_why_rb) + "），保留原稿"})
                                    _pre_report.repair_skipped.append({"kind": ",".join(_kinds), "reason": "；".join(_why_rb)})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "合并局部修复没有产出可改段落，保留原稿"})
                                _pre_report.repair_skipped.append({"kind": ",".join(_kinds), "reason": "没有产出可改段落"})
                    except Exception as _exc_rb:
                        emit({"type": "warning", "chapter": chapter, "msg": f"合并局部修复异常：{str(_exc_rb)[:80]}"})

                    title = safe_str(pp.get("title") or f"第{chapter}章").strip('"').strip("'")
                    data = {"characters": pp.get("characters", []), "events": pp.get("events", []), "new_foreshadows": pp.get("new_foreshadows", []), "audit39": pp.get("audit39"),
                            "ai_score": pp.get("ai_score"),
                            "prose_guard": _prose_report,
                            "term_fix": _term_fix_report,
                            "new_prop_fix": _new_prop_fix_report,
                            "state_fix": _state_fix_report,
                            "continuity_fix": _continuity_fix_report,
                            "style": ({"score": _final_style.get("score"), "measured": _final_style.get("measured"),
                                       "rewritten": (_final_style or {}).get("rewritten", 0) or (state.get("style_report") or {}).get("rewritten", 0),
                                       "fails": [f["label"] for f in _final_style.get("fails", [])]}
                                      if _final_style else None),
                            "beat_types": state.get("beat", {}).get("beat_types"), "acceptance": acc, "motif": pp.get("motif")}

                    # ===== 房子托底：指纹/节拍不达标时，审计分不许虚高 =====
                    _cap = None
                    try:
                        _fs = (_final_style or {}).get("score")
                        if _fs is not None and _fs < 70:
                            _cap = (f"风格指纹 {_fs} < 70", 6.5)
                        if cov_sum and cov_sum.get("total") and cov_sum.get("done", 0) * 2 < cov_sum["total"]:
                            _cap = (f"节拍落实 {cov_sum['done']}/{cov_sum['total']} 不到一半", 6.0)
                        if acc and not acc.get("pass"):
                            _cap = (f"成品验收 {acc['score']}/{acc['total']} 未过", 6.5)
                        if acc and acc.get("hard_fail"):
                            _cap = (f"成品验收硬项挂了（{'、'.join(acc['hard_fail'])}）", 6.0)
                    except Exception:
                        _cap = None
                    data["score_cap"] = {"reason": _cap[0], "cap": _cap[1]} if _cap else None
                    score = pp.get("overall_score", 5)
                    if _cap and isinstance(score, (int, float)) and score > _cap[1]:
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"审计分 {score} 被封顶到 {_cap[1]}：{_cap[0]}"})
                        score = _cap[1]
                    scores = pp.get("scores", {})
                    quant = pp.get("quantitative", {})
                    emit({"type": "step", "chapter": chapter, "msg": f"后处理完成！审计分 {score}/10！"})
                    
                    # 错误分级处理
                    # Critical：影响后续情节的重大逻辑断裂→标记+暂停
                    # High：人物性格突变、关键设定被违反→自动重写
                    # Medium：时间线混乱、次要细节错误→标记警告
                    # Low：用词问题→自动修正
                    critical_issues = pp.get("critical", [])
                    has_critical = any("矛盾" in i or "题材一致性低" in i for i in critical_issues)
                    has_high = any(
                        "高频词" in i or "AI味" in i or
                        "设定模糊" in i or "开篇" in i or
                        "对话过少" in i or "字数" in i or
                        "未覆盖必须节点" in i or "出现禁写内容" in i
                        for i in critical_issues
                    )
                    
                    # 核心维度验收门：不自动重写，只显示警告
                    core_dims = ["satisfaction", "pacing", "hook_strength", "characterization", 
                                "conflict_escalation", "ai_tone", "consistency", "show_dont_tell", "genre_consistency",
                                "emotional_investment", "structure_completeness", "dialogue_distinctiveness"]
                    genre_score = scores.get("genre_consistency", 10)
                    
                    # 检查问题，只显示警告，不自动重写
                    low_core = [k for k in core_dims if isinstance(scores.get(k), (int, float)) and scores[k] < 7]
                    quant_issues = quant.get("issues", [])
                    
                    issues_list = []
                    if low_core:
                        issues_list.append(f"核心维度低：{', '.join(low_core)}")
                    if has_critical:
                        issues_list.append("有重大问题")
                    if quant_issues:
                        issues_list.extend(quant_issues[:3])
                    
                    if score < 7 or issues_list:
                        issues_str = "; ".join(issues_list)
                        emit({"type": "warning", "chapter": chapter, "msg": f"本章审计分 {score}/10，有问题：{issues_str}。你可以在章节列表点'重写'按钮。"})
                    else:
                        emit({"type": "step", "chapter": chapter, "msg": f"审计分 {score}/10，通过！"})

                    # ===== 39 维深度体检：只对可疑章节跑，不每章都烧 =====
                    _af_cnt = 0
                    try:
                        _below = float(toggles.get("deep_audit_below", 7) or 7)
                    except (TypeError, ValueError):
                        _below = 7
                    if toggles.get("deep_audit", True) and isinstance(score, (int, float)) and score < _below:
                        try:
                            emit({"type": "step", "chapter": chapter, "msg": f"审计分 {score} 低于 {_below}，正在跑 39 维深度体检..."})
                            from engine import auditor as _aud
                            _ar = _aud.run_audit(state["draft"], "", brief, project=project_name)
                            _det = _ar.get("detail") or {}
                            if _ar.get("ok"):
                                _fails = _det.get("fails") or []
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"39 维体检 {_ar.get('score')}/10，硬伤 {len(_fails)} 项"})
                                for _f in _fails[:3]:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"[{_f.get('name','')}] {str(_f.get('note',''))[:60]}"})
                                _af_cnt = len(_fails)
                                pp["audit39"] = {"score": _ar.get("score"),
                                                 "verdict": _det.get("verdict"),
                                                 "fails": _fails[:6],
                                                 "fail_count": len(_fails)}
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"39 维体检没跑出结果：{str(_ar.get('error',''))[:60]}"})
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"39 维体检异常：{str(e)[:60]}"})
                    data["audit39"] = pp.get("audit39")

                    if pp.get("critical"):
                        emit({"type": "warning", "chapter": chapter, "msg": f"警告：{'; '.join(pp['critical'][:3])}"})
                    _next_hint = ((pp.get("next_chapter_hint") or "") + " " + _motif_hint).strip()

                    # ===== 提交：整章原子写入 =====
                    # 原则：事务里只放 SQLite 写。LLM 调用、文件写、truth JSON 落盘
                    # 一律放到事务外——否则要么占着写锁几十秒，要么回滚后文件与库不一致。
                    _sb_delta = None
                    try:
                        _sb_delta = _sb_mod.propose_delta(canon, chapter, title, state["draft"], pp, conn=conn)
                    except Exception as e:
                        _sb_delta = {"_error": str(e)[:80]}

                    # 回滚时要把内存里的 canon 也还原，否则后面的章会读到不存在的事实
                    _bible_backup = _json.loads(_json.dumps(canon.get("story_bible") or {}, ensure_ascii=False))
                    _pending_truth = []   # 事务提交成功后才落盘的 truth 文件操作
                    _tx_here = False
                    try:
                        _tx_here = conn.begin_atomic("chapter_commit")
                    except Exception:
                        _tx_here = False
                    if not _tx_here:
                        emit({"type": "warning", "chapter": chapter,
                              "msg": "原子段没能开启（连接不支持或已有未收尾事务），本次降级为普通逐条提交"})
                    try:
                        emit({"type": "processing", "chapter": chapter, "msg": "正在保存章节..."})
                        # 落库前最后一道：返修/扩写可能把批注重新带回来，这里再净化一次
                        try:
                            from engine.text_sanitize import sanitize as _san3
                            _s3 = _san3(state["draft"])
                            if _s3["changed"]:
                                state["draft"] = _s3["text"]
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"落库前再清除残留 {len(_s3['dropped'])} 行"})
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 引号顺序/缺失用确定性标点修补，保证落库正文引号成对（不靠模型重写）
                        try:
                            from engine.postprocess import balance_dialogue_quotes as _bq
                            _dq, _nq = _bq(state["draft"])
                            if _nq:
                                state["draft"] = _dq
                                pp["draft"] = _dq
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"自动补齐/纠正引号 {_nq} 处（只改标点）"})
                        except Exception as _exc_q:
                            _diag.swallow(__name__, _exc_q)
                        # ===== 落库前硬闸门：复读段 / 剧本化 / 标记泄漏 / 字数跑偏 / 主角缺席 / 人物世界观串台 / 必写节点 / 验收 =====
                        # 命中：回滚当前事务、本章不落库；已禁用整章重写，修不掉就停在本章（不自动另写一整章）
                        from engine import final_gate as _fgz
                        _pp_missing = (pp.get("must_cover_check") or {}).get("missing") or []
                        if cov_sum and cov_sum.get("total"):
                            # 节拍覆盖以修复后的正文重算结果为准（修复前记的旧缺失不能冤杀）
                            _pp_missing = [str(m.get("note") or "").strip()
                                           for m in (cov_sum.get("missing") or []) if str(m.get("note") or "").strip()]
                        _pp_forbidden = (pp.get("forbidden_check") or {}).get("found") or []
                        _gz = _fgz.check(state["draft"], rmin_words, rmax_words, canon=canon,
                                         plan=state.get("plan"), missing_nodes=_pp_missing)
                        # 重复段/重复句在落库前做最后一次定向修复/机械去重（同写稿自检共用一套），
                        # 不为了“第11段和第18段都写了铜牌字条”把整章 2300 字重写一遍。
                        _gz_dups = [p for p in (_gz.get("problems") or []) if str(p).startswith(_DUP_PREFIXES)]
                        if _gz_dups:
                            try:
                                _d_fix, _dup_fixed = _try_fix_duplicates_once(
                                    state, project_name, state["draft"], _gz.get("problems") or [],
                                    canon, state.get("plan"), chapter, emit)
                                if _dup_fixed and _d_fix:
                                    state["draft"] = _d_fix
                                    pp["draft"] = _d_fix
                                    try:
                                        cov_sum = beats.summary(beats.coverage(
                                            state.get("beat", {}), state["draft"], canon))
                                        if cov_sum and cov_sum.get("total"):
                                            _pp_missing = [str(m.get("note") or "").strip()
                                                           for m in (cov_sum.get("missing") or [])
                                                           if str(m.get("note") or "").strip()]
                                    except Exception as _exc_cv3:
                                        _diag.swallow(__name__, _exc_cv3)
                                    _gz = _fgz.check(state["draft"], rmin_words, rmax_words, canon=canon,
                                                     plan=state.get("plan"), missing_nodes=_pp_missing)
                            except Exception as _exc_dup:
                                _diag.swallow(__name__, _exc_dup)
                        # 39 维体检 / LLM 抄回的禁写项只作为观察记录；禁写合规由 final_gate 用原文实际命中词检查。
                        if _pp_missing or _pp_forbidden or pp.get("audit39"):
                            data["editor_advisories"] = {
                                "missing_nodes": _pp_missing[:4],
                                "forbidden_found": _pp_forbidden[:4],
                                "audit39_score": (pp.get("audit39") or {}).get("score"),
                                "audit39_fails": (pp.get("audit39") or {}).get("fail_count"),
                            }
                        # 状态账本：直接复用地经合并场记（修后若动过状态/连贯性已重跑），不再重复调模型
                        _sled_ledger = {}
                        try:
                            _sled = _sled_pre if isinstance(_sled_pre, dict) else {}
                            _sled_ledger = _sled.get("ledger") or {}
                            data["state_ledger"] = {"problems": _sled.get("problems") or [],
                                                    "props": _sled_ledger.get("props") or [],
                                                    "new_props": _new_props or [],
                                                    "new_prop_fix": _new_prop_fix_report,
                                                    "state_fix": _state_fix_report}
                            if not _sled.get("ok"):
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "状态账本提示：" + "；".join(str(x) for x in (_sled.get("problems") or [])[:2])})
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 连贯性硬伤：直接复用合并场记结果
                        _cres = _cres_pre if isinstance(_cres_pre, dict) else {"ok": True, "problems": []}
                        data["continuity_guard"] = {"problems": _cres.get("problems") or [],
                                                    "used_handoff": bool(_prev_note_pre),
                                                    "fix": _continuity_fix_report}
                        if not _cres.get("ok"):
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "连贯性硬伤（计入落库闸门）：" + "；".join(str(x) for x in (_cres.get("problems") or [])[:2])})

                        # ===== 唯一总闸门：只认 ReviewReport.blocking =====
                        # gate 硬伤 + 验收/结构 + 残留的真实禁写词 + 修不掉的跨章连贯性/归属矛盾 + 风格严重不及格
                        _clerk_view = {
                            "state_problems": (_sled_pre.get("problems") or []) if isinstance(_sled_pre, dict) else [],
                            "continuity_problems": (_cres_pre.get("problems") or []) if isinstance(_cres_pre, dict) else [],
                            "ledger": _sled_ledger,
                            "new_props": _new_props or [],
                        }
                        _final_report = _pipe.build_review(
                            chapter, _contract, state["draft"], gate=_gz, acc=acc, style=_final_style,
                            clerk=_clerk_view, prose=_prose_report, pp=pp,
                            banned_hits=_banned_hits, repeated=_repeated, final=True)
                        if _repair_result:
                            _final_report.repaired = 1
                            _final_report.repair_log = list((_repair_result.get("log") or []))[-8:]
                        _final_report.repair_skipped = list((_pre_report.repair_skipped or [])) if _pre_report is not None else []
                        _gate_problems = _final_report.blocking_messages()
                        _sp_bad = _final_report.findings.get("reader_structure_problems") or []
                        if _sp_bad:
                            data["reader_advisories"] = _sp_bad
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "读者结构提示（不拒收）：" + "；".join(_sp_bad)[:120]})
                        _gz["problems"] = list(_gate_problems)
                        _gz["ok"] = not _gate_problems
                        data["review_report"] = _final_report.to_dict()
                        if _final_report.warnings:
                            for _w in _final_report.warnings[:2]:
                                emit({"type": "warning", "chapter": chapter, "msg": "提示（不拒收）：" + str(_w)[:120]})
                        if not _gz["ok"]:
                            _rej = "；".join(_gz["problems"])
                            print(f"[GATE] 第{chapter}章拦下（{len(_gate_problems)}项）：{_rej[:300]}", flush=True)
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"总闸门拦下（共 {len(_gate_problems)} 项）：{_rej[:150]}"})
                            # 拒收前先把草稿留档：用户花了 Token 的正文不能凭空消失，可人工查看/修改后再重试
                            _rej_saved = {}
                            try:
                                _rej_saved = _drafts.save_rejected(
                                    proj_dir, chapter, state["draft"], _gz["problems"],
                                    title=str(pp.get("title") or ""))
                            except Exception as _exc_rd:
                                _diag.swallow(__name__, _exc_rd)
                            try:
                                _drafts.clear_working(proj_dir, chapter)
                            except Exception as _exc_wc:
                                _diag.swallow(__name__, _exc_wc)
                            try:
                                if getattr(conn, "in_atomic", False):
                                    conn.end_atomic(False)
                                if "_bible_backup" in locals():
                                    canon["story_bible"] = _bible_backup
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            # 硬规则：禁止整章重写。落库前的一次性局部修复已经跑过；修不掉就停在本章，
                            # 回滚未提交写入（不污染正文/记忆），草稿另存 story/drafts/，由用户查看/重试。
                            try:
                                from engine import incidents as _inc_gz
                                _inc_gz.log(proj_dir, "GATE_REJECT",
                                            _rej[:200] + ("；草稿：" + str(_rej_saved.get("path", "")) if _rej_saved else ""),
                                            "abort", chapter)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _saved_tip = "；草稿已留档（控制台可点「查看拒收草稿」）" if _rej_saved else ""
                            emit({"type": "error", "chapter": chapter,
                                  "msg": f"落库闸门未通过（已禁用整章重写，本章未落库、已回滚）{_saved_tip}；已停止在第{chapter}章，不跳过、不导出残本：{_rej[:140]}",
                                  "draft_path": _rej_saved.get("path", "") if _rej_saved else ""})
                            state["is_committed"] = True
                            abort_book = True
                            consecutive_failures += 1
                            try:
                                _prog.terminal_write(
                                    conn, status="stopped", current_step="chapter_failed",
                                    last_error=f"第{chapter}章未过落库闸门，停在当前章（未落库）：{_rej[:140]}")
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            try:
                                from engine import plan_store as _psF
                                _psF.mark_status(proj_dir, chapter, "failed")
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            break
                        # 出戏检测：主角名一次都没出现，基本可以判定写飞了
                        try:
                            _pn = (canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
                            if _pn and _pn not in state["draft"]:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"离题告警：正文里没出现主角「{_pn}」，这一章可能写飞了，建议重写"})
                                pp["review_score"] = min(pp.get("review_score", 7), 3)
                                # 离题章不许污染记忆：伏笔/人物/事件/故事圣经全部不写
                                pp["new_foreshadows"] = []
                                pp["resolved_foreshadows"] = []
                                pp["characters"] = []
                                pp["events"] = []
                                _sb_delta = None
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "已跳过本章的伏笔/人物/故事圣经入库，避免污染后续章节"})
                                try:
                                    from engine import incidents as _inc2
                                    _inc2.log(proj_dir, "OFFTOPIC", f"主角「{_pn}」未出现", "redo", chapter)
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 时代穿帮：上古项目正文里冒出手机/公司这类词，直接压分
                        try:
                            from engine import canon_consistency as _cc3
                            _ach = _cc3.scan_text(state["draft"], canon)
                            if _ach["count"] >= 2:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "时代穿帮：" + "、".join(f"{h['word']}×{h['n']}" for h in _ach["hits"][:4])})
                                try:
                                    from engine import incidents as _inc3
                                    _inc3.log(proj_dir, "ANACHRONISM_TEXT",
                                              "、".join(h["word"] for h in _ach["hits"][:4]), "warn", chapter)
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                                pp["review_score"] = min(pp.get("review_score", 7), 4)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        review_score = pp.get("review_score", 7)
                        if _cap and isinstance(review_score, (int, float)) and review_score > _cap[1]:
                            review_score = _cap[1]
                        # 章末交接便条：不建长期库，只写进本章 commit_json["handoff"]，下一章置顶读取
                        try:
                            from engine import handoff as _ho_save
                            data["handoff"] = _ho_save.make_record(
                                chapter, state["draft"], canon, state.get("plan"), ledger=_sled_ledger)
                        except Exception as _exc_ho:
                            _diag.swallow(__name__, _exc_ho)
                        # 本章摘要：后处理已经生成，写入 chapters.summary，供后续"近5章回顾"读取
                        _chapter_summary = safe_str(pp.get("summary") or "").strip()[:240]
                        # 单一事实源：证据核验后先写 pending，SQLite 事务提交成功后再原子替换 truth.json
                        _truth_staged = False
                        try:
                            from engine import truth_store as _tstore
                            _tres = _tstore.stage_chapter(
                                proj_dir, chapter, title, state["draft"], pp,
                                summary=_chapter_summary, handoff=data.get("handoff"),
                                story_delta=_sb_delta)
                            _truth_staged = bool(_tres.get("ok"))
                            data["truth_record"] = {"counts": _tres.get("counts"),
                                                    "dropped": _tres.get("dropped")}
                            _tc = _tres.get("counts") or {}
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"Truth 证据核验：人物{_tc.get('characters',0)} 事件{_tc.get('events',0)} "
                                         f"事实{_tc.get('facts',0)} 伏笔{_tc.get('hooks_new',0)}（丢弃无原文证据 {_tc.get('dropped',0)} 项）"})
                        except Exception as _exc_ts:
                            _diag.swallow(__name__, _exc_ts)
                        _was_existing_chapter = False
                        try:
                            _was_existing_chapter = bool(conn.execute(
                                "SELECT 1 FROM chapters WHERE chapter=?", (chapter,)).fetchone())
                        except Exception as _exc_we:
                            _diag.swallow(__name__, _exc_we)
                        crud.save_chapter(conn, chapter, title, state["draft"], summary=_chapter_summary, commit_json=_json.dumps(data, ensure_ascii=False), review_score=review_score)
                        if _was_existing_chapter:
                            # 重写旧章：先清掉同一章在旧表里的派生记录，避免新旧两套事件/伏笔/状态并存
                            try:
                                conn.execute("DELETE FROM events WHERE chapter=?", (chapter,))
                                conn.execute("DELETE FROM state_changes WHERE chapter=?", (chapter,))
                                conn.execute("DELETE FROM protagonist_views WHERE chapter=?", (chapter,))
                                conn.execute(
                                    "UPDATE foreshadow_contracts SET status='active', resolve_chapter=NULL, resolve_summary=NULL "
                                    "WHERE resolve_chapter=?", (chapter,))
                                conn.execute("DELETE FROM foreshadow_contracts WHERE plant_chapter=?", (chapter,))
                                conn.commit()
                                emit({"type": "step", "chapter": chapter,
                                      "msg": "已清理本章旧版事件/伏笔/状态记录，准备写入重写后的新版本"})
                            except Exception as _exc_cl:
                                _diag.swallow(__name__, _exc_cl)
                        emit({"type": "step", "chapter": chapter, "msg": "保存完成！"})
                        # 自动备份放到事务提交之后做（备份一份含未提交事务的库没有意义）

                    except Exception as e:
                        import traceback
                        traceback.print_exc()
                        try:
                            from engine import truth_store as _ts_discard0
                            _ts_discard0.discard_staged(proj_dir)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        emit({"type": "error", "chapter": chapter, "msg": f"保存失败: {str(e)[:200]}"})
                        raise

                    # ===== 伏笔/感情线/世界观/主角视角入库（已抽离至 engine/commit_stage.py）=====
                    rollback_chapter = False
                    _rb_reason = ""
                    try:
                        from engine import commit_stage as _cs
                        _cs.run_foreshadow_stage(
                            conn, project_name=project_name, chapter=chapter, pp=pp,
                            beat=state.get("beat", {}), truth=truth,
                            pending_truth=_pending_truth, emit=emit,
                        )
                    except Exception as e:
                        import traceback as _tb_fs
                        _rb_reason = f"伏笔入库异常: {type(e).__name__}: {str(e)[:200]}"
                        print(f"[ENGINE][ROLLBACK] 第{chapter}章 {_rb_reason}\n{_tb_fs.format_exc()}", flush=True)
                        rollback_chapter = True
                    # ===== 人物入库（失败则回滚章节）=====
                    _char_ids_this_ch = {}
                    if not rollback_chapter:
                        try:
                            from engine import commit_stage as _cs
                            _char_ids_this_ch = _cs.persist_characters(conn, chapter=chapter, pp=pp, canon=canon, emit=emit)
                        except Exception as e:
                            import traceback as _tb_ch
                            _rb_reason = f"人物入库异常: {type(e).__name__}: {str(e)[:200]}"
                            print(f"[ENGINE][ROLLBACK] 第{chapter}章 {_rb_reason}\n{_tb_ch.format_exc()}", flush=True)
                            rollback_chapter = True
                    # 回滚：整章原子段一起退掉，避免孤儿数据
                    if rollback_chapter:
                        try:
                            conn.end_atomic(False)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        try:
                            from engine import truth_store as _ts_discard1
                            _ts_discard1.discard_staged(proj_dir)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 内存里的 canon 也要还原，否则后续章节会读到已回滚的事实
                        try:
                            canon["story_bible"] = _bible_backup
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 入库失败已整章回滚：必须在 end_atomic(False) 之后再 emit/落日志，否则日志也会被事务回滚抹掉
                        try:
                            from engine import incidents as _inc_rb
                            _inc_rb.log(proj_dir, "CHAPTER_SKIPPED",
                                        f"第{chapter}章入库失败回滚：{_rb_reason or '未知原因'}", "warn", chapter)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        emit({"type": "error", "chapter": chapter,
                              "msg": f"第{chapter}章伏笔/人物入库失败（{_rb_reason or '未知原因'}），已整章回滚，跳过本章继续后面章节"})
                        state["is_committed"] = True
                        consecutive_failures += 1
                        if consecutive_failures >= 3:
                            state["is_completed"] = True
                            try:
                                _prog.terminal_write(status="stopped",
                                                    last_error=f"连续3章提交失败（第{chapter}章）")
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                        break

                    # 正文 md / 人物一致性 JSON 都在事务提交之后写（见下方“提交之后”）

                    # ===== 事件 / 状态变化 / 故事圣经入库（已抽离至 engine/commit_stage.py）=====
                    from engine import commit_stage as _cs
                    _sb_result = _cs.persist_auxiliary_records(
                        conn, chapter=chapter, pp=pp, toggles=toggles, char_ids=_char_ids_this_ch,
                        canon=canon, sb_delta=_sb_delta, emit=emit,
                    )
                    latency = int((time.time() - t0) * 1000)
                    crud.update_progress(conn, current_chapter=chapter, current_step="done")
                    # ===== 事务收尾：到这里 DB 才算真正落盘 =====
                    _committed = False
                    try:
                        _committed = conn.end_atomic(True) if _tx_here else False
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"原子提交收尾异常: {str(e)[:60]}"})

                    if _tx_here and not _committed:
                        # 原子收尾失败：本章没真正落盘。记事故、跳过本章，不拖垮整本
                        try:
                            from engine import truth_store as _ts_discard2
                            _ts_discard2.discard_staged(proj_dir)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        emit({"type": "error", "chapter": chapter,
                              "msg": f"第{chapter}章原子提交失败，本章未落盘，跳过本章继续后面章节"})
                        try:
                            from engine import incidents as _inc_tx
                            _inc_tx.log(proj_dir, "CHAPTER_SKIPPED",
                                        f"第{chapter}章原子提交失败，已跳过", "warn", chapter)
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        state["is_committed"] = True
                        consecutive_failures += 1
                        if consecutive_failures >= 3:
                            state["is_completed"] = True
                            try:
                                _prog.terminal_write(status="stopped",
                                                    last_error=f"连续3章原子提交失败（第{chapter}章）")
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                        break

                    # ===== 单一事实源：SQLite 事务成功后，pending 原子替换为正式 truth.json =====
                    try:
                        from engine import truth_store as _ts_commit
                        if _ts_commit.commit_staged(proj_dir, chapter=chapter):
                            emit({"type": "step", "chapter": chapter,
                                  "msg": "单一事实源 truth.json 已提交（正文与状态同一次收尾）"})
                            # 旧展示文件不再由引擎各处直接写：统一从 truth.json 派生
                            try:
                                _proj_res = _ts_commit.project_legacy(proj_dir)
                                emit({"type": "step", "chapter": chapter,
                                      "msg": "旧投影已从 truth.json 重建：人物 %d、时间线 %d、伏笔 %d" % (
                                          _proj_res.get("characters", 0), _proj_res.get("timeline", 0),
                                          _proj_res.get("hooks", 0))})
                            except Exception as _exc_proj:
                                _diag.swallow(__name__, _exc_proj)
                    except Exception as _exc_tsc:
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"truth.json 原子替换失败（pending 保留，可从故事圣经/正文重建）: {str(_exc_tsc)[:60]}"})

                    # 重写章落库成功：清掉工作稿；若后面已有旧版章节，提示下游可能过期
                    try:
                        _drafts.clear_working(proj_dir, chapter)
                    except Exception as _exc_wc2:
                        _diag.swallow(__name__, _exc_wc2)
                    if locals().get("_was_existing_chapter"):
                        try:
                            _later_n = int(conn.execute(
                                "SELECT COUNT(*) FROM chapters WHERE chapter > ?", (chapter,)).fetchone()[0] or 0)
                            _drafts.add_rewrite_mark(proj_dir, chapter, _later_n)
                            if _later_n > 0:
                                _rw_msg = (f"第{chapter}章已重写；后面已有 {_later_n} 章仍基于旧版本，"
                                           "建议抽检或重写受影响的后续章节")
                                emit({"type": "warning", "chapter": chapter, "msg": _rw_msg})
                                try:
                                    from engine import incidents as _inc_rw
                                    _inc_rw.log(proj_dir, "REWRITE_DOWNSTREAM", _rw_msg, "warn", chapter)
                                except Exception as _exc_rw:
                                    _diag.swallow(__name__, _exc_rw)
                        except Exception as _exc_mk:
                            _diag.swallow(__name__, _exc_mk)

                    # ===== 以下全部在提交之后：文件/truth JSON/备份，失败不影响库 =====
                    # 1) 正文 md
                    try:
                        chapters_dir = proj_dir / "正文"
                        chapters_dir.mkdir(parents=True, exist_ok=True)
                        existing_files = sorted(chapters_dir.glob(f"第{chapter:04d}章*.md")) or \
                            sorted(chapters_dir.glob(f"第{chapter}章*.md"))
                        existing_files = [p for p in existing_files if not p.name.endswith(".v1.md")]
                        if existing_files:
                            # 同章多份时取最新的一份（与 save_chapter / PUT chapters 口径一致）
                            target_file = max(existing_files, key=lambda p: p.stat().st_mtime)
                            # 覆盖前留底：重写章节时旧稿还能找回
                            try:
                                import shutil as _sh
                                _bk = proj_dir / "story" / "backup_md"
                                _bk.mkdir(parents=True, exist_ok=True)
                                _sh.copy2(target_file, _bk / f"{target_file.stem}.{time.strftime('%Y%m%d_%H%M%S')}.md")
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                        else:
                            from config import safe_filename
                            target_file = chapters_dir / f"第{chapter:04d}章 {safe_filename(title)}.md"
                        target_file.write_text(f"# {title}\n\n{state['draft']}", encoding="utf-8")
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"正文文件写入失败: {str(e)[:60]}"})

                    # 2) 旧 hooks.json 不再直接写：truth.json 提交后由 project_legacy() 统一派生
                    if _next_hint:
                        try:
                            truth.add_reflection(chapter, {"next_chapter_hint": _next_hint})
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                    # 静态设定集仍需落盘（关系/世界观备注）；其中 story_bible.facts 随后由 project_legacy 用 truth.json 覆盖，避免事实双源。
                    if _sb_result and (_sb_result.get("facts_added") or _sb_result.get("relations_added")):
                        try:
                            truth.set_canon(canon)
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"canon 落盘失败: {str(e)[:60]}"})

                    # 3) 人物一致性：只保留关系图（不来自 truth）；characters.json / timeline.json 一律由 truth 派生
                    try:
                        char_consistency.update_relations(chapter, pp.get("events", []))
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"人物一致性更新失败: {e}"})

                    # 3.5) 设定集自动归档（纯代码，不花 token）——设定不再和正文脱节
                    try:
                        from engine import canon_db as _canon_db
                        _st = _canon_db.absorb_pp(project_name, chapter, pp)
                        if any(_st.values()):
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"设定集已归档：人物+{_st['chars']} 地点+{_st['places']} "
                                         f"物品+{_st['items']} 事件+{_st['timeline']} 伏笔+{_st['hooks']}"})
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"设定集归档失败: {str(e)[:60]}"})

                    # 4) 备份：保留 story_latest.db，同时把 db + state 打成可一键恢复的完整快照；
                    #    每 10 章另存一份归档（缺 state 的旧版单库备份恢复后对不上设定，故存完整包）。
                    try:
                        from engine import backup_store as _bkstore
                        _bkres = _bkstore.make_chapter_backup(proj_dir, chapter, db_path=db_path)
                        if chapter % 10 == 0:
                            _bkpt = (_bkres or {}).get("archive") or {}
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"自动备份完成：{_bkpt.get('label') or ('第%d章快照' % chapter)}（数据库+设定）"})
                    except Exception as e:
                        # 兜底仍写一份原 story_latest.db，绝不让备份异常影响正文保存
                        try:
                            _snapshot_db(db_path, proj_dir / "备份" / "story_latest.db")
                        except Exception:
                            pass
                        emit({"type": "warning", "chapter": chapter, "msg": f"自动备份失败: {e}"})

                    # 5) 向量索引（可选）
                    if toggles.get("vector_rag", False):
                        try:
                            from engine.vectorstore import add_chapter
                            add_chapter(project_name, chapter, title, state["draft"])
                            emit({"type": "step", "chapter": chapter, "msg": "本章已入向量索引（语义记忆）"})
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"向量索引写入失败: {str(e)[:80]}"})

                    # 重写旧章后自动巡检紧邻下游章节（含重写章共最多 10 章片段），避免旧记忆与新章打架无人发现
                    if locals().get("_was_existing_chapter") and toggles.get("auto_patrol", True):
                        try:
                            _max_ch_rw = int(conn.execute(
                                "SELECT COALESCE(MAX(chapter),0) FROM chapters").fetchone()[0] or 0)
                            if _max_ch_rw > chapter:
                                _rw_to = min(_max_ch_rw, chapter + 9)
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"重写完成：自动巡检下游章节（第{chapter}-{_rw_to}章）..."})
                                from engine.patrol import patrol_range as _patrol_range
                                _rw_issues = _patrol_range(conn, chapter, _rw_to, max_chapters=10)
                                if _rw_issues:
                                    _rw_pmsg = (f"重写后下游巡检发现 {len(_rw_issues)} 处可能矛盾："
                                                + "；".join(_rw_issues[:3]))
                                    emit({"type": "warning", "chapter": chapter, "msg": _rw_pmsg[:180]})
                                    try:
                                        from engine import incidents as _inc_rwp
                                        _inc_rwp.log(proj_dir, "REWRITE_PATROL", _rw_pmsg[:200], "warn", chapter)
                                    except Exception as _exc_rwp:
                                        _diag.swallow(__name__, _exc_rwp)
                                else:
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": f"重写后下游巡检未发现明显矛盾（第{chapter}-{_rw_to}章，最多抽查10章）"})
                        except Exception as _exc_pat:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"重写后下游巡检失败：{str(_exc_pat)[:60]}"})

                    # 5.5) 本地插件：章节已落库后的只读通知（第 6 章）
                    # 插件不参与正文/设定/评分，失败只记运行状态并 emit warning，绝不影响主线。
                    try:
                        from engine import plugins as _plugins
                        _pl_runs = _plugins.fire("chapter.after_commit", {
                            "project": project_name,
                            "project_dir": str(proj_dir),
                            "chapter": chapter,
                            "title": title,
                            "text": state["draft"],
                            "summary": locals().get("_chapter_summary", ""),
                            "review_score": review_score,
                            "meta": {"word_count": len(state["draft"]), "total_chapters": int(total_chapters or 0)},
                        })
                        for _pr in _pl_runs:
                            if _pr.get("ok"):
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"插件「{_pr.get('name')}」已完成第{chapter}章分析（不影响正文）"})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"插件「{_pr.get('name')}」执行失败（已隔离，不影响写作）：{str(_pr.get('error') or '')[:80]}"})
                    except Exception as _exc_pl:
                        _diag.swallow(__name__, _exc_pl)

                    # 真实 token 用量：来自本章所有 LLM 调用的 usage 累计（无 usage 的网关才按字数估算并标注）
                    _tsnap = {}
                    try:
                        if _tok_tracker is not None:
                            _tsnap = _tok_tracker.snapshot()
                            _tok_sum = _tok_tracker.summary_text()
                            _save_token_usage(db_path, chapter, _tok_tracker)
                        else:
                            _tok_sum = "未统计"
                    except Exception as _exc_tok:
                        _diag.swallow(__name__, _exc_tok)
                        _tok_sum = "统计异常"
                    emit({"type": "done", "chapter": chapter,
                          "msg": f"《{title}》完成！共{len(state['draft'])}字！耗时{latency/1000:.1f}秒！Token用量：{_tok_sum}！",
                          "usage": _tsnap})
                    
                    state["is_committed"] = True
                    # 作者确认门（可选，默认关闭）：每章落库后停在「设定变更回执」，
                    # 作者确认无误再继续下一章；不确认就停在这里，不阻塞线程也不丢稿。
                    try:
                        if (toggles.get("truth_confirm", False) and int(end_chapter or 0) <= 0
                                and chapter < int(total_chapters or 0) and not stopped()):
                            _prog.terminal_write(
                                status="paused", current_step="awaiting_truth_confirm",
                                last_error=f"第{chapter}章已写完并落库：请先确认本章「设定变更回执」，再点继续写下一章")
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"已停在设定确认门：第{chapter}章设定变了什么已生成回执，确认后点继续写下一章"})
                            break
                    except Exception as _exc_gate:
                        _diag.swallow(__name__, _exc_gate)

                elif action == "next_chapter":
                    break

                elif action == "complete":
                    break

            # ===== 质量熔断：房子自己判断"不能再写了" =====
            try:
                if toggles.get("quality_stop", True):
                    if isinstance(score, (int, float)):
                        quality_streak = quality_streak + 1 if score < 5 else 0
                    if quality_streak >= 2:
                        _prog.terminal_write(
                            status="blocked", current_step=f"第{chapter}章质量熔断",
                            last_error=f"连续 {quality_streak} 章审计分低于 5，已停线：先查模型分工/文风锚/设定，再继续")
                        emit({"type": "error", "chapter": chapter,
                              "msg": f"连续 {quality_streak} 章审计分低于 5，已停线：先查模型分工/文风锚/设定，再继续"})
                        break
            except Exception as _exc:
                _diag.swallow(__name__, _exc)

            # 章间等待（防限流）
            delay = int(toggles.get("inter_chapter_delay", 0) or 0)
            if delay > 0 and not stopped():
                emit({"type": "step", "chapter": chapter, "msg": f"章间等待 {delay} 秒（防限流）..."})
                time.sleep(delay)

            # 弧线级深审 + 摘要压缩（每 5 章）
            if chapter % 5 == 0:
                try:
                    compactor.compact_old_summaries(conn, chapter)
                except Exception as _exc:
                    _diag.swallow(__name__, _exc)

                hooks = truth.get_active_hooks()
                if len(hooks) > 10:
                    emit({"type": "warning", "chapter": chapter, "msg": f"未回收伏笔 {len(hooks)} 个，建议加速回收"})
                overdue = [h for h in hooks.values() if chapter - h.get("plant_chapter", 0) > 15]
                if overdue:
                    emit({"type": "warning", "chapter": chapter,
                          "msg": f"{len(overdue)} 个伏笔已超期15章未回收：{[h['summary'][:20] for h in overdue[:3]]}"})
                climaxes = truth.get_climax_history()
                if climaxes and chapter - climaxes[-1]["chapter"] > 8:
                    emit({"type": "warning", "chapter": chapter, "msg": "距上次高潮超 8 章，建议安排爽点"})

            # 跨章矛盾巡检（每 patrol_interval 章）
            patrol_every = int(toggles.get("patrol_interval", 10) or 10)
            if toggles.get("auto_patrol", True) and patrol_every > 0 and chapter % patrol_every == 0:
                try:
                    emit({"type": "step", "chapter": chapter, "msg": f"正在跨章矛盾巡检（最近{min(patrol_every,15)}章）..."})
                    from engine.patrol import patrol_recent
                    issues = patrol_recent(conn, chapter, lookback=min(patrol_every, 15))
                    if issues:
                        emit({"type": "warning", "chapter": chapter, "msg": f"跨章巡检发现 {len(issues)} 处问题：{'; '.join(issues[:3])}"})
                    else:
                        emit({"type": "step", "chapter": chapter, "msg": "跨章巡检通过：最近章节无明显矛盾"})
                except Exception as e:
                    emit({"type": "warning", "chapter": chapter, "msg": f"巡检失败: {e}"})

            if abort_book:
                break

        # 收尾补记：跳过/暂停/中止/单章模式下，本章或上一章已消耗的 token 也不能漏记
        try:
            if _last_tok_chapter and _llm.current_token_tracker() is not None:
                _save_token_usage(db_path, _last_tok_chapter, _llm.current_token_tracker())
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

        final = crud.get_progress(conn)
        # 全书收尾以“实际落库的章节数”为准，不以 current_chapter 指针为准：
        # 旧逻辑只看 current_chapter>=total，跳章后只剩1章也会标 completed 并导出残本（验证本13实测）。
        try:
            _have_set = {int(r[0]) for r in conn.execute(
                "SELECT DISTINCT chapter FROM chapters WHERE chapter BETWEEN ? AND ?",
                (1, total_chapters)).fetchall()}
        except Exception:
            _have_set = set()
        _plan = _completion_plan(
            _have_set, total_chapters, start_chapter=start_chapter, end_chapter=end_chapter,
            current_chapter=final.get("current_chapter", 0), abort_book=abort_book,
            progress_status=final.get("status", ""), user_stopped=stopped(),
        )
        # 终态只经 _prog.finalize 一个出口写入：保留中途已登记的具体原因，不被泛化 incomplete 覆盖
        _fin = _prog.finalize(_plan)
        _is_all_done = (_fin["kind"] == "all_completed")
        if _is_all_done:
            # 全书完成钩子（第 6 章）：先跑插件再导出/收尾，失败同样隔离
            try:
                from engine import plugins as _plugins
                _bk_runs = _plugins.fire("book.completed", {
                    "project": project_name,
                    "project_dir": str(proj_dir),
                    "title": canon.get("title", project_name),
                    "chapters": int(total_chapters or 0),
                    "meta": {"chapter_count": len(_have_set)},
                })
                for _br in _bk_runs:
                    if _br.get("ok"):
                        emit({"type": "step", "msg": f"插件「{_br.get('name')}」已完成全书分析"})
                    else:
                        emit({"type": "warning", "msg": f"插件「{_br.get('name')}」全书钩子失败（已隔离）：{str(_br.get('error') or '')[:80]}"})
            except Exception as _exc_bpl:
                _diag.swallow(__name__, _exc_bpl)
            # 自动导出TXT（受开关控制；仅全书完整时自动导出，部分范围生成由用户手动导出）
            if toggles.get("auto_export", True):
                try:
                    from engine import exporter
                    path = exporter.export_txt(conn, proj_dir, canon.get("title", project_name))
                    emit({"type": "completed", "msg": f"全书 {total_chapters} 章已生成，已导出到 {path}"})
                except Exception as e:
                    emit({"type": "completed", "msg": f"全书 {total_chapters} 章已生成，导出失败: {e}"})
            else:
                emit({"type": "completed", "msg": f"全书 {total_chapters} 章已生成（自动导出已关闭，可手动导出）"})
        elif _fin["kind"] == "partial_completed" and _fin["progress_status"] == "completed":
            emit({"type": "completed", "msg": _plan["message"]})
        elif _fin["progress_status"] in ("stopped", "error", "blocked", "paused") and _plan["kind"] != "noop":
            if _plan["kind"] == "incomplete" and _fin["current_step"] == "incomplete":
                try:
                    from engine import incidents as _inc_inc
                    _inc_inc.log(proj_dir, "BOOK_INCOMPLETE", _fin["last_error"][:200], "warn", 0)
                except Exception:
                    pass
            emit({"type": "warning", "msg": _fin["last_error"] or _plan.get("message", "已停止")})

    except _llm.BudgetExceeded as _be:
        # 单章预算用尽：不是崩溃，也不是用户暂停；回滚未提交章、落账本、停在当前章，避免继续烧钱
        try:
            if getattr(conn, "in_atomic", False):
                conn.end_atomic(False)
            if "_bible_backup" in locals():
                canon["story_bible"] = _bible_backup
            if locals().get("_last_tok_chapter") and _llm.current_token_tracker() is not None:
                _save_token_usage(db_path, _last_tok_chapter, _llm.current_token_tracker())
        except Exception as _exc_b:
            _diag.swallow(__name__, _exc_b)
        _tok = _llm.current_token_tracker()
        _tsum = _tok.summary_text() if _tok is not None else ""
        _bmsg = (f"第{locals().get('chapter', '?')}章触发单章预算保护：{str(_be)[:120]}；"
                 f"本章未落库已回滚（{_tsum}）。请检查卡点，或调高 POMELO_CHAPTER_CALL_BUDGET / "
                 f"POMELO_CHAPTER_TOKEN_BUDGET 后点继续。")
        _prog.terminal_write(status="stopped", current_step="budget_exceeded", last_error=_bmsg[:400])
        emit({"type": "error", "chapter": locals().get("chapter"), "msg": _bmsg})

    except InterruptedError:
        # 用户暂停是正常操作，不是崩溃：回滚未提交的整章，状态记成 paused
        try:
            if getattr(conn, "in_atomic", False):
                conn.end_atomic(False)
            if "_bible_backup" in locals():
                canon["story_bible"] = _bible_backup
            if locals().get("_last_tok_chapter") and _llm.current_token_tracker() is not None:
                _save_token_usage(db_path, _last_tok_chapter, _llm.current_token_tracker())
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        _prog.terminal_write(status="paused", current_step="stopped",
                             last_error=f"已暂停（第{locals().get('chapter', '?')}章未提交，已回滚，可点继续）")
        emit({"type": "warning", "msg": "已暂停：本章未提交的修改已回滚，可在界面点继续"})

    except Exception as e:
        import traceback
        traceback.print_exc()
        # 崩在半路：把没提交的原子段整章退掉，再记失败状态
        try:
            if getattr(conn, "in_atomic", False):
                conn.end_atomic(False)
                emit({"type": "warning", "msg": "崩溃回滚：本章未完成的写入已全部撤销"})
            # canon 是内存对象，数据库回滚不会自动还原它
            if "_bible_backup" in locals():
                canon["story_bible"] = _bible_backup
            if locals().get("_last_tok_chapter") and _llm.current_token_tracker() is not None:
                _save_token_usage(db_path, _last_tok_chapter, _llm.current_token_tracker())
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        _prog.terminal_write(status="failed", current_step=f"error: {str(e)[:100]}",
                             last_error=f"{type(e).__name__}: {str(e)[:300]}")
        emit({"type": "error", "msg": f"引擎崩溃: {str(e)[:200]}"})

    conn.close()
