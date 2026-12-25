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
from engine import guard as revise_guard
from engine import acceptance
from engine import motif_guard
from engine import length_guard
from engine import story_bible as _sb_mod
from engine.character_consistency import CharacterConsistency
import diagnostics as _diag
from engine.prose_clean import _era_cleaner, _mechanical_dedupe, _try_fix_duplicates
from engine.progress_state import ProgressTracker, _completion_plan
from engine.text_utils import safe_str

_log_write_warned = False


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




def run_engine(project_name: str, total_chapters: int, on_event=None, stop_event=None, start_chapter: int = 1, end_chapter: int = 0):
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
                print(f"[ENGINE] 第{chapter}章 action={action}, state={state}")

                if action == "plan_arc":
                    import time as _time
                    t0 = _time.time()
                    crud.update_progress(conn, current_chapter=chapter, current_step="director")
                    emit({"type": "step", "chapter": chapter, "msg": "正在读取当前活跃伏笔..."})
                    active_hooks = truth.get_active_hooks()
                    emit({"type": "step", "chapter": chapter, "msg": "正在生成情感曲线..."})
                    arc = truth.get_emotional_arc()
                    emit({"type": "step", "chapter": chapter, "msg": "正在生成本章大纲（beat）..."})
                    # 已落盘且合格的任务单直接复用：重跑/续跑不再重新规划（省 2–4 分钟，也避免两次规划结果不一致）
                    _reuse_plan = None
                    try:
                        from engine import plan_store as _psR
                        _op = _psR.get_plan(proj_dir, chapter)
                        if _op and not _psR.validate(_op) and str(_op.get("status") or "") != "failed":
                            _reuse_plan = _op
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
                        beat = director.generate_chapter_beat(chapter, total_chapters, canon, active_hooks, arc,
                                                              scenes_enabled=toggles.get("scenes", True),
                                                              chapter_hint=_hint,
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
                                        fix_note="；".join(_hard) + "。重写时必须让节拍表覆盖到位。",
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
                        _au = director.audit_beat_consistency(beat, prev_handoff=_prev_handoff)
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
                                         "必须接住上一章交接便条，不能退回更早的画面重写。",
                                prev_handoff=_prev_handoff)
                            try:
                                if toggles.get("beat_lib", True):
                                    beatlib.normalize(_b_fix)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _au2 = director.audit_beat_consistency(_b_fix, prev_handoff=_prev_handoff)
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
                        _plan = _ps.ensure_plan(proj_dir, chapter, beat, _wmin_p, _wmax_p)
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
                            _plan = _ps.ensure_plan(proj_dir, chapter, _b3, _wmin_p, _wmax_p)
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

                    # 角色扮演排演（Character Simulation）：对话密集场景先演后写
                    roleplay_text = ""
                    if toggles.get("roleplay", True):
                        try:
                            emit({"type": "step", "chapter": chapter, "msg": "正在排演本章对话（角色扮演）..."})
                            from engine.roleplay import roleplay_for_chapter
                            roleplay_text = roleplay_for_chapter(state.get("beat", {}).get("scenes", []), canon)
                            if roleplay_text:
                                # 语气参考由 writer.py 的 rp_block 限量注入（最多 500 字），不再塞进 brief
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
                    for attempt in range(3):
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
                            # ===== 写稿自检（结构性）：主角缺席/世界观串台/复读 = 当场判废重试。
                            # 字数四级处理（能改就改，改不了才重写）：
                            #   合格带 ±10% 内 → 直接过；
                            #   容差带 ±10%~±15% → 放行，记提示；
                            #   修改带 ±15%~±75% → 先走字数护栏改（精简/续写），改进容差带就收下，不整章重来；
                            #   必重写线 ±75% 以外 → 直接判废重写（砍/补太多会伤筋动骨）。
                            #   护栏改完仍出线 → 再重写。 =====
                            _chk = {"ok": True, "problems": []}
                            _wlo_w, _whi_w = length_guard.range_of(canon)
                            _rlo_w, _rhi_w = length_guard.reject_of(canon)
                            _rwlo_w, _rwhi_w = length_guard.rewrite_of(canon)
                            try:
                                from engine import final_gate as _fgw
                                _chk = _fgw.check(draft, 0, 0, canon=canon, plan=state.get("plan"))
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            _n_w = length_guard.count(draft)
                            _need_rewrite = False
                            if not _chk["ok"]:
                                _probs0 = list(_chk.get("problems") or [])
                                if any(str(p).startswith(_DUP_PREFIXES) for p in _probs0):
                                    _draft2, _fixed_dup = _try_fix_duplicates(
                                        project_name, draft, _probs0, canon, state.get("plan"), chapter, emit)
                                    if _fixed_dup:
                                        draft = _draft2
                                        _n_w = length_guard.count(draft)
                                        _chk = _fgw.check(draft, 0, 0, canon=canon, plan=state.get("plan"))
                            if not _chk["ok"]:
                                _why = "；".join(_chk["problems"][:3])
                                _need_rewrite = True
                            elif _n_w < _rwlo_w or _n_w > _rwhi_w:
                                _why = f"字数严重跑偏：{_n_w} 字，超出必重写线 {_rwlo_w}–{_rwhi_w}（目标 {_wlo_w}–{_whi_w}）"
                                _need_rewrite = True
                            elif _n_w < _rlo_w or _n_w > _rhi_w:
                                # 能改就改：先让字数护栏改（精简/续写），不整章重来
                                emit({"type": "processing", "chapter": chapter,
                                      "msg": f"第{attempt + 1}稿字数 {_n_w} 超出容差带（{_rlo_w}–{_rhi_w}），先让护栏改一次，不整章重写"})
                                _why = ""
                                try:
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
                                    # 护栏改完落在容差带内就收；差一点点（3% 以内，如精简后 2308 vs 2300）也算改成了，
                                    # 不为了几十个字把整稿判废重写（改优先，重写最后）。
                                    _fix_lo_g, _fix_hi_g = int(_rlo_w * 0.97), int(_rhi_w * 1.03)
                                    if _fix_txt and _fix_txt != draft and _fix_chk["ok"] and _fix_lo_g <= _fix_n <= _fix_hi_g:
                                        draft = _fix_txt
                                        _n_w = _fix_n
                                        _chk = _fix_chk
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"护栏改稿成功：字数改到 {_n_w}（容差带 {_rlo_w}–{_rhi_w} 内），不用重写"})
                                    else:
                                        _why = f"护栏没把字数改回可接受区间（改后 {_fix_n} 字，可接受 {_rlo_w}–{_rhi_w}）"
                                        if not _fix_chk["ok"]:
                                            _why += "：" + "；".join(_fix_chk["problems"][:2])
                                        _need_rewrite = True
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                                    _why = f"护栏改稿异常：{str(_exc)[:60]}"
                                    _need_rewrite = True
                            if _need_rewrite:
                                if attempt < 2:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"第{attempt + 1}稿草稿不合格（{_why[:100]}），判废重写"})
                                    brief = brief + f"\n\n【上一稿被打回的问题（这一稿必须修正）】\n{_why}\n（上一稿 {_n_w} 字，字数要落在 {_wlo_w}–{_whi_w} 字，不许提前收尾，也不许写超）"
                                    continue
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"3 稿草稿都没过写稿自检（{_why[:80]}），按最后一稿进审核，由审核/落库闸门兜底"})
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
                        emit({"type": "error", "chapter": chapter, "msg": f"写作3次均失败，跳过本章（连续失败 {consecutive_failures}/3）"})
                        # 跳章必须留永久痕迹：logs 只留最近 50 条，失败原因会被后面的日志冲掉，
                        # incidents 是追加写文件，不会丢。否则用户只看到章节缺号，不知道为什么。
                        try:
                            from engine import incidents as _inc_skip
                            _inc_skip.log(proj_dir, "CHAPTER_SKIPPED",
                                          f"第{chapter}章写作3次均失败，已跳过（正文缺这一章）",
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
                                    _draft_r, _fixed_dup0 = _try_fix_duplicates(
                                        project_name, state["draft"], _gp0, canon, state.get("plan"), chapter, emit)
                                    if _fixed_dup0:
                                        state["draft"] = _draft_r
                                        _gp0 = []
                                issues.extend(_gp0)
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
                                elif _sr["fails"] and toggles.get("targeted_rewrite", True) and (
                                        _sr["score"] < 78 or any(
                                            f.get("key") == "dialog_ratio" and (f.get("actual") or 0) - (f.get("target") or 0) > 0.12
                                            for f in _sr["fails"])):
                                    _rw = targeted.apply(state["draft"], _sr["fails"])
                                    if _rw.get("changed"):
                                        # 模型改完常常又把句子写长，这里再机械收一遍
                                        _nz = targeted.normalize(project_name, _rw["draft"])
                                        _gw = revise_guard.guard_revision(
                                            state["draft"], _nz.get("draft") or _rw["draft"], "定向重写")
                                        state["draft"] = _gw["text"]
                                        if not _gw["ok"]:
                                            emit({"type": "warning", "chapter": chapter, "msg": _gw["reason"]})
                                        _sr2 = style_profile.score(project_name, state["draft"])
                                        _sr2["rewritten"] = _rw.get("changed", 0)
                                        state["style_report"] = _sr2
                                        print(f"[STYLE] 定向重写 {_rw['changed']} 段：{_sr['score']} → {_sr2.get('score')}")
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"定向重写 {_rw['changed']} 段：指纹 {_sr['score']} → {_sr2.get('score')}"})
                                    _left = (state.get("style_report") or {}).get("fails") or []
                                    if _left and not targeted.worth_rewriting(_left):
                                        try:
                                            style_profile.add_budget(project_name, chapter, _left)
                                        except Exception as _exc:
                                            _diag.swallow(__name__, _exc)
                        except Exception as _e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"指纹校验异常：{str(_e)[:60]}"})

                    # ===== 离题硬约束：主角整章没出现，判废进闸门重写一次 =====
                    try:
                        _pn0 = (canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
                        if _pn0 and _pn0 not in state["draft"]:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"正文没出现主角「{_pn0}」，判废重写"})
                            issues.append(f"正文没出现主角「{_pn0}」")
                            try:
                                from engine import incidents as _inc0
                                _inc0.log(proj_dir, "OFFTOPIC", f"主角「{_pn0}」未出现", "redo", chapter)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                    except Exception as _e:
                        print(f"[OFFTOPIC GATE] skipped: {type(_e).__name__}: {_e}", flush=True)

                    # ===== 时代/世界观硬约束：命中就进闸门重写（不是只告警）=====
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

                    if issues and state.get("retry_count", 0) < 1:
                        state["retry_count"] = state.get("retry_count", 0) + 1
                        state["gate_feedback"] = "；".join(str(x) for x in issues[:5])
                        state["has_current_draft"] = False
                        state["is_reviewed"] = False  # 新草稿必须重新审，否则会无限重写
                        state["review_passed"] = False
                        emit({"type": "warning", "chapter": chapter,
                              "msg": f"闸门未过，重写一次：{'；'.join(issues[:3])}"})
                    else:
                        if issues:
                            state.setdefault("gate_issues", []).extend(issues)
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"闸门仍有问题但不再重写：{'；'.join(issues[:3])}"})
                        # 重写完还犯：按替换表机械改掉，宁可措辞糙也不留穿帮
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

                    # 任务单 brief 提前构建：字数护栏的扩写/续写也必须带着它，否则改稿模型不知道自己在改哪本书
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
                    # 容差带之外（无论是否超出必重写线±75%，这里已是落库前最后一道）都先"改"（精简/扩写/续写），
                    # 改不成才靠落库闸门/重写兜底。能改就改，改不了才重写。
                    # 结构性约束：显式指定 role；必须带任务单 context；每个改稿结果都过 final_gate 校验。
                    try:
                        _vis_now = length_guard.count(state["draft"])
                        if _vis_now < rmin_words or _vis_now > rmax_words:
                            from engine import final_gate as _fg_lg
                            _rw_lo, _rw_hi = length_guard.rewrite_of(canon)
                            _over_line = _vis_now < _rw_lo or _vis_now > _rw_hi
                            emit({"type": "processing", "chapter": chapter,
                                  "msg": f"字数超出容差带（{_vis_now} 字，可接受 {rmin_words}–{rmax_words}）"
                                         + ("，且超出必重写线，先做最后一次护栏校正" if _over_line else "，开始校正")})
                            _lg = length_guard.fix(
                                state["draft"], min_words, max_words,
                                chat=lambda **kw: chat(**kw),
                                chapter=chapter, emit=emit, stop=stopped,
                                context=brief,
                                validate=lambda t: _fg_lg.check(t, 0, 0, canon=canon, plan=state.get("plan")),
                                clean=_era_cleaner(canon),
                            )
                            if _lg["text"]:
                                state["draft"] = _lg["text"]
                            for _rj in (_lg.get("rejected") or []):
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

                    # 检查是否暂停
                    if stopped():
                        raise InterruptedError("用户暂停")
                    
                    # 字数范围（与上面扩写/精简口径一致）
                    words_min_int = min_words
                    words_max_int = max_words
                    try:
                        emit({"type": "step", "chapter": chapter, "msg": "正在进行后处理（审稿+提取+审计+标题）..."})
                        pp = postprocess.postprocess_chapter(state["draft"], brief, state.get("beat", {}), rmin_words, rmax_words, stop_check=stopped, forbidden_words=canon.get("forbidden_words", ""), must_include=canon.get("must_include", ""))
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"后处理失败: {e}"})
                        pp = {"title": f"第{chapter}章", "characters": [], "events": [], "new_foreshadows": [], "overall_score": 5}

                    # ===== 检查有没有违反禁止词汇（最多自动重写3次） =====
                    violations = pp.get("violations", [])
                    # 文风锚的禁用词（口癖）只抓出现 3 次以上的。
                    # 能改就改：先做定向段改（只改含该词的 1–3 段），改完仍超标才走整章重写。
                    # 以前一口癖超标就直接整章重写——"瞬间"这种正常中文词也能让整章白写一遍。
                    try:
                        _v_all = voice.check_banned(project_name, state["draft"])
                        _v_hits = [w for w, c in _v_all if c >= 3][:3]
                        if _v_hits:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"口癖超标：{'、'.join(_v_hits)}，先做定向段改（不整章重写）"})
                            try:
                                from engine import rewrite as _rw_soft
                                _vs = _rw_soft.soften_banned(project_name, state["draft"], _v_hits)
                                _vs_n = length_guard.count((_vs or {}).get("draft") or "")
                                if _vs.get("changed") and rmin_words <= _vs_n <= rmax_words:
                                    state["draft"] = _vs["draft"]
                                    _v_all2 = voice.check_banned(project_name, state["draft"])
                                    _v_all = _v_all2   # 日志/提示都以改后的计数为准
                                    _v_hits = [w for w, c in _v_all2 if c >= 3][:3]
                                    _tail2 = "、".join(f"{w}×{c}" for w, c in _v_all2[:4]) or "已清零"
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": f"口癖定向修改 {_vs['changed']} 段，当前：{_tail2}"})
                                elif _vs.get("changed"):
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"口癖定向修改未采用（改后 {_vs_n} 字掉出可接受区间 {rmin_words}-{rmax_words}），保留原稿"})
                            except Exception as _exc_soft:
                                _diag.swallow(__name__, _exc_soft)
                        for _w in _v_hits:
                            if _w not in violations:
                                violations.append(_w)
                        if _v_hits:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"定向改后仍超标：{'、'.join(_v_hits)}，改为整章重写"})
                        elif _v_all:
                            _tail = "、".join(f"{w}×{c}" for w, c in _v_all[:4])
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"口癖提示（未达阈值，仅记录）：{_tail}"})
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)
                    max_rewrites = 3
                    rewrite_round = 0
                    while violations and rewrite_round < max_rewrites:
                        rewrite_round += 1
                        emit({"type": "warning", "chapter": chapter, "msg": f"出现禁止词汇：{', '.join(violations)}，正在第{rewrite_round}次重写..."})
                        try:
                            _orig = state["draft"]
                            _keep = _cast_names(canon, state.get("beat"))
                            _rev = writer.rewrite_chapter(
                                _orig,
                                f"本章出现了禁止词汇：{', '.join(violations)}。请彻底删掉这些词汇及相关内容，不要让它们再次出现，重写本章！",
                                brief=brief,
                                words_min=words_min_int, words_max=words_max_int,
                            )
                            # 重写字数跑偏（超出拒收带 ±15%）直接丢弃，保留原稿
                            _rl = length_guard.count(_rev)
                            if _rl > rmax_words or _rl < rmin_words:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"重写后字数跑偏（{_rl} 字，可接受 {rmin_words}-{rmax_words}），本次重写已丢弃"})
                                _rev = _orig
                            _gw = revise_guard.guard_revision(_orig, _rev, "重写", must_keep=_keep)
                            if _gw["ok"]:
                                state["draft"] = _gw["text"]
                            else:
                                # 禁用词是硬合规，优先于 AI 味：确实清掉了就收
                                _still = [w for w in violations if w in (_rev or "")]
                                _lost = [n for n in _keep if n in _orig and n not in (_rev or "")]
                                if (_rev or "").strip() and not _still and not _lost:
                                    from engine.deslop import deslop as _ds
                                    state["draft"] = _ds(_rev)
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"{_gw['reason']}；但禁用词已清除，按合规优先保留重写版"})
                                else:
                                    state["draft"] = _orig
                                    emit({"type": "warning", "chapter": chapter, "msg": _gw["reason"]})
                            # 重新后处理并再次检查
                            pp = postprocess.postprocess_chapter(
                                state["draft"], brief, state.get("beat", {}),
                                rmin_words, rmax_words, stop_check=stopped,
                                forbidden_words=canon.get("forbidden_words", "")
                            )
                            violations = pp.get("violations", [])
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"第{rewrite_round}次重写失败: {e}"})
                            violations = []  # 避免死循环，放行进入后续流程
                    # 3次重写后仍未清除：明确记录警告，不继续阻塞
                    if violations:
                        emit({"type": "warning", "chapter": chapter, "msg": f"已重写{max_rewrites}次仍残留禁止词汇：{', '.join(violations)}，请手动检查本章！"})

                    # 重写会整章重生成，字数会再次跑偏，这里补一次长度校正。
                    # 结构性约束：不再自己另写一套 chat 调用（以前自带 prompt/不带任务单/不带校验，
                    # 文字长度口径也跟全书不一致），统一走 length_guard（带任务单 context + final_gate 校验）。
                    _v2 = length_guard.count(state["draft"])
                    if _v2 > rmax_words or _v2 < rmin_words:
                        try:
                            from engine import final_gate as _fg_lg2
                            emit({"type": "processing", "chapter": chapter,
                                  "msg": f"重写后字数超出可接受区间（{_v2} 字，可接受 {rmin_words}–{rmax_words}），走统一字数护栏校正一次"})
                            _lg2 = length_guard.fix(
                                state["draft"], words_min_int, words_max_int,
                                chat=lambda **kw: chat(**kw),
                                chapter=chapter, emit=emit, stop=stopped,
                                passes=2, context=brief,
                                validate=lambda t: _fg_lg2.check(t, 0, 0, canon=canon, plan=state.get("plan")),
                                clean=_era_cleaner(canon),
                            )
                            if _lg2["text"]:
                                state["draft"] = _lg2["text"]
                            for _rj in (_lg2.get("rejected") or []):
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"重写后的精简被丢弃、保留重写原稿：{str(_rj)[:80]}"})
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"精简失败：{str(e)[:60]}"})

                    # 注意：这里原来是"硬兜底截断"（超过 1.15 倍直接切句号），
                    # 它会把章节结尾硬生生砍掉——已删除。字数仍超标就交给下面的落库闸门拒收，不许带病落库。

                    # ===== CRITICS：多批评者深审（能改就改：先定向改 1–2 段；结构/逻辑问题再做一次责编整章精修）=====
                    # 放在节拍/成品验收之前：改动会反映到后面的验收与审计封顶里。
                    _did_line_edit = False
                    if toggles.get("critics", True):
                        try:
                            emit({"type": "step", "chapter": chapter, "msg": "正在多批评者深审（读者/编辑/逻辑三视角）..."})
                            from engine.critics import collective_review
                            c = collective_review(state["draft"], state.get("beat", {}), brief)
                            c_top = c.get("top_issues") or []
                            if c.get("verdict") == "revise" and c_top:
                                c_issues = "; ".join(str(x) for x in c_top[:2])
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"多批评者指出问题：{c_issues[:160]}，先做定向段改（只改 1–2 段，不整章重写）"})
                                _orig_c = state["draft"]
                                _cr = None
                                _c_adopted = False
                                try:
                                    _cr = targeted.repair_issue(project_name, _orig_c, c_issues)
                                except Exception as _e_c:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"批评者定向修改异常：{str(_e_c)[:60]}"})
                                if _cr and _cr.get("changed"):
                                    _new_c = _cr["draft"]
                                    _n_old, _n_new = length_guard.count(_orig_c), length_guard.count(_new_c)
                                    from engine import final_gate as _fg_c
                                    _gw_c = revise_guard.guard_revision(_orig_c, _new_c, "批评者定向修改",
                                                                        must_keep=_cast_names(canon, state.get("beat")))
                                    _gz_c = _fg_c.check(_new_c, 0, 0, canon=canon, plan=state.get("plan"))
                                    _len_c = abs(_n_new - _n_old) <= max(160, int(_n_old * 0.12))
                                    # 定向改完字数必须仍在可接受区间：改短几十字掉出下限的话，
                                    # 后面落库闸门会拒收并触发整章重写——那还不如保留原稿（改优先，重写最后）
                                    _band_c = rmin_words <= _n_new <= rmax_words
                                    if _gw_c["ok"] and _gz_c["ok"] and _len_c and _band_c:
                                        state["draft"] = _gw_c["text"]
                                        _c_adopted = True
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"批评者意见已定向修改 {_cr['changed']} 段（字数 {_n_old}→{_n_new}）"})
                                    else:
                                        _why_c = ("定向修改后字数掉出可接受区间" if not _band_c else
                                                  "字数变化过大" if not _len_c else
                                                  (_gw_c.get("reason") or "；".join(_gz_c.get("problems", [])[:2]) or "校验未过"))
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"批评者定向修改未采用（{str(_why_c)[:80]}），保留原稿"})
                                else:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "批评者意见靠改 1–2 段解决不了，改用责编整章精修"})

                                # 结构/逻辑/连续性/重复问题：改 1–2 段修不好，做一次"责编精修"（只修问题，保剧情厚度），
                                # 精修稿必须过守门 + 闸门 + 复审，比原稿问题更少才收。
                                _structural_words = ("逻辑", "重复", "两遍", "矛盾", "时间线", "称谓", "名字",
                                                     "称呼", "场景", "硬跳", "收场", "消失", "凭空", "复述", "总结", "前后",
                                                     "节点", "必发生", "开篇", "开头", "缺失", "人物", "路人", "归属")
                                _need_edit = (not _c_adopted) or any(w in c_issues for w in _structural_words)
                                if _need_edit and toggles.get("line_editor", True):
                                    try:
                                        _orig_le = state["draft"]
                                        _le_parts = [str(x) for x in (c_top[:2] + (c.get("logic_issues") or [])[:2]) if str(x).strip()]
                                        _le_issues = "；".join(dict.fromkeys(_le_parts)) or c_issues
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": "正在做责编精修（只修重复/逻辑/称谓/场景衔接，不动主线）..."})
                                        _le = writer.line_edit_chapter(
                                            _orig_le, _le_issues, brief=brief,
                                            words_min=words_min_int, words_max=words_max_int,
                                            beat=state.get("beat"))
                                        _le_n = length_guard.count(_le or "")
                                        from engine import final_gate as _fg_le
                                        _gw_le = revise_guard.guard_revision(
                                            _orig_le, _le, "责编精修",
                                            must_keep=_cast_names(canon, state.get("beat")))
                                        _gz_le = _fg_le.check(_le, 0, 0, canon=canon, plan=state.get("plan"))
                                        _le_band = rmin_words <= _le_n <= rmax_words
                                        _le_change = abs(_le_n - length_guard.count(_orig_le)) <= max(280, int(length_guard.count(_orig_le) * 0.22))
                                        if _gw_le["ok"] and _gz_le["ok"] and _le_band and _le_change:
                                            _c2 = collective_review(_le, state.get("beat", {}), brief)
                                            _c2_top = _c2.get("top_issues") or []
                                            _c2_better = (_c2.get("verdict") != "revise") or (not _c2_top) or (len(_c2_top) < len(c_top))
                                            if _c2_better:
                                                state["draft"] = _gw_le["text"]
                                                _did_line_edit = True
                                                emit({"type": "step", "chapter": chapter,
                                                      "msg": f"责编精修已采用（字数 {length_guard.count(_orig_le)}→{_le_n}，复审问题减少）"})
                                            else:
                                                emit({"type": "warning", "chapter": chapter,
                                                      "msg": f"责编精修复审后问题仍没减少（{len(_c2_top)} 条），保留精修前原稿"})
                                        else:
                                            _why_le = ("精修后字数掉出可接受区间" if not _le_band else
                                                       "精修改动过大" if not _le_change else
                                                       (_gw_le.get("reason") or "；".join(_gz_le.get("problems", [])[:2]) or "校验未过"))
                                            emit({"type": "warning", "chapter": chapter,
                                                  "msg": f"责编精修未采用（{str(_why_le)[:80]}），保留原稿"})
                                    except Exception as _e_le:
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"责编精修异常：{str(_e_le)[:60]}"})
                            else:
                                emit({"type": "step", "chapter": chapter, "msg": "多批评者深审通过！"})
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"多批评者深审失败: {e}"})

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

                    # ===== 去套话/句式复读：AI 套话或固定短语超次数 → 只改问题段（能改就改，不整章重写）=====
                    try:
                        if toggles.get("targeted_rewrite", True):
                            _phs = acceptance.repeated_phrases(state["draft"], limit=4)
                            if _phs:
                                _pcount = dict(acceptance.phrase_counts(state["draft"]))
                                _ptxt = "、".join(f"{w}×{_pcount.get(w, 1)}" for w in _phs)
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"套话/句式复读超标（{_ptxt}），先做定向段改（不整章重写）"})
                                _sp_orig = state["draft"]
                                _sp = targeted.soften_phrases(project_name, _sp_orig, _phs, limit=3)
                                _sp_n = length_guard.count((_sp or {}).get("draft") or "")
                                if _sp.get("changed") and rmin_words <= _sp_n <= rmax_words:
                                    _gw_sp = revise_guard.guard_revision(_sp_orig, _sp["draft"], "套话定向修改",
                                                                        must_keep=_cast_names(canon, state.get("beat")))
                                    if _gw_sp.get("ok"):
                                        state["draft"] = _gw_sp["text"]
                                        _left_ph = acceptance.repeated_phrases(state["draft"], limit=3)
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"套话定向修改 {_sp['changed']} 段（{_ptxt}）" +
                                                     ("；仍剩：" + "、".join(_left_ph) if _left_ph else "；已清零")})
                                    else:
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"套话定向修改未采用（{_gw_sp.get('reason') or '校验未过'}），保留原稿"})
                                elif _sp.get("changed"):
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": f"套话定向修改未采用（改后 {_sp_n} 字掉出可接受区间 {rmin_words}-{rmax_words}），保留原稿"})
                                else:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "套话/句式复读靠局部段改没改下来，交给后面的验收返修兜底"})
                    except Exception as _e_ph:
                        emit({"type": "warning", "chapter": chapter, "msg": f"套话定向修改异常：{str(_e_ph)[:60]}"})

                    # ===== 成品验收：从"读者会不会往下读"倒推 =====
                    # 代码项先算（不花 token），挂了才做一次定向返修；模型当读者另算一趟。
                    acc = None
                    try:
                        acc = acceptance.check(state["draft"], rmin_words, rmax_words)
                        emit({"type": "step", "chapter": chapter,
                              "msg": f"成品验收（代码项）{acc['score']}/{acc['total']}"})
                        if not acc["pass"] and acc["fixes"]:
                            _bad = [d["label"] for d in acc["dims"] if not d["ok"]][:5]
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "成品感不足：" + "；".join(_bad) + "，正在针对性返修一次"})
                            _orig_a = state["draft"]
                            _rev_a = writer.rewrite_chapter(_orig_a, acceptance.repair_prompt(acc), brief=brief,
                                            words_min=words_min_int, words_max=words_max_int)
                            _rla = length_guard.count(_rev_a)
                            if _rla > rmax_words or _rla < rmin_words:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"返修后字数跑偏（{_rla} 字，可接受 {rmin_words}-{rmax_words}），本次返修已丢弃"})
                                _rev_a = _orig_a
                            _gw_a = revise_guard.guard_revision(
                                _orig_a, _rev_a, "定向返修",
                                must_keep=_cast_names(canon, state.get("beat")))
                            if _gw_a["ok"]:
                                _acc2 = acceptance.check(_gw_a["text"], rmin_words, rmax_words)
                                if _acc2["score"] > acc["score"]:
                                    state["draft"] = _gw_a["text"]
                                    acc = _acc2
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": f"返修有效，验收 {acc['score']}/{acc['total']}"})
                                else:
                                    emit({"type": "warning", "chapter": chapter, "msg": "返修没有变好，保留原稿"})
                            else:
                                emit({"type": "warning", "chapter": chapter, "msg": f"返修被驳回：{_gw_a['reason']}"})
                        if toggles.get("reader_review", True):
                            _beat = state.get("beat") or {}
                            _br = str(_beat.get("summary") or _beat.get("conflict") or "")[:300]
                            _m = acceptance.llm_check(state["draft"], _br, chapter)
                            if _m:
                                acc = acceptance.merge(acc, _m)
                                emit({"type": "step", "chapter": chapter,
                                      "msg": f"读者打分 {acc['score']}/{acc['total']}" +
                                             (f"，最出戏：{acc['model_note'][:30]}" if acc.get("model_note") else "")})
                                # 读者指出结构/逻辑/连续性/文笔问题（低于 5.5）：先记入下一章写前约束，再做一次"责编整章精修"。
                                # 实测靠改 1–2 段永远空转（验证本11 三章全失败），所以改走整章精修（只修问题、不动主线）+ 重新读者打分，
                                # 新稿真正变好才收；每章最多精修一次（批评者那段已经精修过就不再重复）。
                                # 读者模型只记录观察 + 触发可选的定向精修；不再因为“冲突没在本章收场”这类
                                # 适合连载悬念的判定反复整章重写（同行把 LLM 审稿当 observation，不当硬闸门）。
                                _crit_keys = ("scene_flow", "coherence", "prose", "continuity")
                                _sf = [d for d in acc["dims"]
                                       if d["key"] in _crit_keys and not d["ok"]]
                                if _sf:
                                    _s_issue = "；".join(f"{d['label']}（{d['value']}分）" for d in _sf)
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
                                    if toggles.get("line_editor", True) and not _did_line_edit:
                                        _s_orig = state["draft"]
                                        _s_issue2 = _s_issue
                                        if acc.get("model_note"):
                                            _s_issue2 += "；读者挑刺：" + str(acc["model_note"])[:160]
                                        if acc.get("worst_quote"):
                                            _s_issue2 += "；最出戏原句：" + str(acc["worst_quote"])[:60]
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"读者项未过（{_s_issue[:80]}），做一次责编整章精修；改不好就把问题写进下一章预算"})
                                        _s_cand = ""
                                        try:
                                            _s_le = writer.line_edit_chapter(
                                                _s_orig, _s_issue2, brief=brief,
                                                words_min=words_min_int, words_max=words_max_int,
                                                beat=state.get("beat"))
                                            _s_n = length_guard.count(_s_le or "")
                                            from engine import final_gate as _fg_s
                                            _gw_s = revise_guard.guard_revision(
                                                _s_orig, _s_le, "读者结构精修",
                                                must_keep=_cast_names(canon, state.get("beat")))
                                            _gz_s = _fg_s.check(_s_le, 0, 0, canon=canon, plan=state.get("plan"))
                                            _s_band = rmin_words <= _s_n <= rmax_words
                                            _s_change = abs(_s_n - length_guard.count(_s_orig)) <= max(280, int(length_guard.count(_s_orig) * 0.22))
                                            if _gw_s.get("ok") and _gz_s.get("ok") and _s_band and _s_change:
                                                _s_cand = _gw_s["text"]
                                            else:
                                                _why_s = ("精修后字数掉出可接受区间" if not _s_band else
                                                          "精修改动过大" if not _s_change else
                                                          (_gw_s.get("reason") or "；".join(_gz_s.get("problems", [])[:2]) or "校验未过"))
                                                emit({"type": "warning", "chapter": chapter,
                                                      "msg": f"读者结构精修未采用（{str(_why_s)[:90]}），保留原稿；问题已记入下一章预算"})
                                        except Exception as _e_sle:
                                            emit({"type": "warning", "chapter": chapter,
                                                  "msg": f"读者结构精修异常：{str(_e_sle)[:60]}；保留原稿"})
                                        if _s_cand:
                                            _sm = acceptance.llm_check(_s_cand, _br, chapter)
                                            if _sm:
                                                _s_acc = acceptance.merge(
                                                    acceptance.check(_s_cand, rmin_words, rmax_words), _sm)
                                                def _low(dims):
                                                    n = 0
                                                    for d in dims or []:
                                                        if d.get("key") in _crit_keys:
                                                            try:
                                                                if float(d.get("value") or 0) < 5.0:
                                                                    n += 1
                                                            except (TypeError, ValueError):
                                                                pass
                                                    return n
                                                _old_low, _new_low = _low(acc.get("dims")), _low(_s_acc.get("dims"))
                                                _score_better = (_s_acc["score"] > acc["score"] or
                                                                 (_s_acc["pass"] and not acc["pass"]) or _new_low < _old_low)
                                                # 精修稿分数变高还不够：必须重新过一遍带任务单约束的批评者深审，
                                                # 防止"分变高了但把必发生节点/开篇删了、或多出名单外角色"（验证本13 第1章实测）。
                                                _sc2_ok = True
                                                _sc2_top = []
                                                try:
                                                    from engine.critics import collective_review as _cr_s
                                                    _sc2 = _cr_s(_s_cand, state.get("beat", {}), brief)
                                                    _sc2_top = _sc2.get("top_issues") or []
                                                    if _sc2.get("verdict") == "revise" and _sc2_top:
                                                        _sc2_ok = False
                                                except Exception as _e_sc2:
                                                    _diag.swallow(__name__, _e_sc2)
                                                if _score_better and _sc2_ok:
                                                    state["draft"] = _s_cand
                                                    _did_line_edit = True
                                                    acc = _s_acc
                                                    emit({"type": "step", "chapter": chapter,
                                                          "msg": f"读者结构精修有效，验收 {acc['score']}/{acc['total']}，最差项低分 {_old_low}→{_new_low}"})
                                                elif _score_better and not _sc2_ok:
                                                    emit({"type": "warning", "chapter": chapter,
                                                          "msg": f"读者结构精修分数变高（{acc['score']}→{_s_acc['score']}），但深审仍报硬伤（{str(_sc2_top[0])[:60]}），保留原稿；问题已记入下一章预算"})
                                                else:
                                                    emit({"type": "warning", "chapter": chapter,
                                                          "msg": f"读者结构精修没有变好（验收 {acc['score']}→{_s_acc['score']}），保留原稿；问题已记入下一章预算"})
                                            else:
                                                emit({"type": "warning", "chapter": chapter,
                                                      "msg": "读者结构精修复审没跑出结果，保留原稿；问题已记入下一章预算"})
                                    else:
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": "读者项未过：本轮已经精修过一次，不再重复改；问题已记入下一章结构预算（写前约束）"})
                        if not acc["pass"]:
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"成品验收未过（{acc['score']}/{acc['total']}）：" +
                                         "；".join(d["label"] for d in acc["dims"] if not d["ok"])[:120]})
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"成品验收异常：{str(e)[:80]}"})

                    title = safe_str(pp.get("title") or f"第{chapter}章").strip('"').strip("'")
                    # 定稿前再机械规整一次（精简/扩写会把段落和句子又拉长，这一步兜住）
                    try:
                        _nz2 = targeted.normalize(project_name, state["draft"])
                        if _nz2.get("log"):
                            state["draft"] = _nz2["draft"]
                        _final_style = style_profile.score(project_name, state["draft"])
                        _fm = (_final_style or {}).get("measured") or {}
                        print(f"[STYLE] 定稿指纹 {(_final_style or {}).get('score')} 段均{_fm.get('para_avg')} 句均{_fm.get('sent_avg')}")
                    except Exception:
                        _final_style = state.get("style_report")
                    # ===== 文风确定性护栏（不靠 LLM 裁判，先机械修整 + 体检，超标才做一次局部修复）=====
                    _prose_report = None
                    try:
                        from engine import prose_guard as _pg
                        _pg_fix = _pg.apply(state["draft"], canon=canon, max_chars=120, plan=state.get("plan"))
                        if _pg_fix.get("text") and _pg_fix["text"] != state["draft"]:
                            state["draft"] = _pg_fix["text"]
                            pp["draft"] = state["draft"]
                            emit({"type": "step", "chapter": chapter,
                                  "msg": f"文风护栏：已机械修整（错字 {len(_pg_fix.get('typos') or [])} 处、长段拆分 {_pg_fix.get('paragraphs_split') or 0} 处、机器腔 {len(_pg_fix.get('meta') or [])} 处）"})
                        _prose_report = _pg.audit(state["draft"], canon=canon)
                        if _prose_report.get("issues") and toggles.get("prose_repair", True):
                            _pr_orig = state["draft"]
                            _pr_score_old = _prose_report.get("score", 100)
                            _pr_issues = _pg.issue_text(_prose_report)
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": f"文风体检 {_pr_score_old} 分：{_pr_issues[:90]}，先做一次局部修复"})
                            _pr = targeted.repair_issue(project_name, _pr_orig, _pr_issues)
                            if _pr and _pr.get("changed"):
                                _pr_new = (_pr.get("draft") or "")
                                _pr_fix = _pg.apply(_pr_new, canon=canon, max_chars=120, plan=state.get("plan"))
                                _pr_new = _pr_fix.get("text") or _pr_new
                                _pr_gw = revise_guard.guard_revision(
                                    _pr_orig, _pr_new, "文风局部修复",
                                    must_keep=_cast_names(canon, state.get("beat")))
                                _pr_n = length_guard.count(_pr_new)
                                _pr_audit = _pg.audit(_pr_new, canon=canon)
                                if (_pr_gw.get("ok") and rmin_words <= _pr_n <= rmax_words
                                        and _pr_audit.get("score", 0) > _pr_score_old):
                                    state["draft"] = _pr_gw["text"]
                                    pp["draft"] = state["draft"]
                                    _prose_report = _pr_audit
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": f"文风局部修复已采用，体检分 {_pr_score_old}→{_pr_audit.get('score')}"})
                                else:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "文风局部修复未采用，保留原稿"})
                            if _prose_report.get("issues"):
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "文风提示（不拒收）：" + _pg.issue_text(_prose_report)[:100]})
                    except Exception as _exc_pg:
                        _diag.swallow(__name__, _exc_pg)

                    # ===== 任务单命中定向修复：禁写/穿帮物件或必写元素缺失，只改命中段，最多一次 =====
                    _term_fix_report = None
                    try:
                        import re as _re_tf
                        _core_terms = [w.strip() for w in
                                       _re_tf.split(r"[,，、;；\n]+", str(canon.get("must_include") or "")) if w.strip()]
                        _banned_raw = []
                        for _src in ((pp.get("forbidden_check") or {}).get("found") or [],
                                     (pp.get("editor_advisories") or {}).get("forbidden_found") or [],
                                     [w.strip() for w in _re_tf.split(r"[,，、;；\n]+", str(canon.get("forbidden_words") or "")) if w.strip()]):
                            if isinstance(_src, str):
                                _src = [_src]
                            _banned_raw.extend(str(x).strip() for x in _src if str(x).strip())
                        _banned_hits = [w for w in dict.fromkeys(_banned_raw) if w in state["draft"]]
                        _must_missing = [w for w in _core_terms if w not in state["draft"]]
                        if (_banned_hits or _must_missing) and toggles.get("targeted_term_repair", True):
                            _tf_issues = []
                            if _banned_hits:
                                _tf_issues.append("出现禁写/穿帮物件：" + "、".join(_banned_hits))
                            if _must_missing:
                                _tf_issues.append("缺少必写核心元素：" + "、".join(_must_missing))
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "任务单命中（" + "；".join(_tf_issues)[:80] + "），先做一次只改命中段的局部修复"})
                            _tf_before = state["draft"]
                            _tf = targeted.repair_hits(project_name, _tf_before, banned_terms=_banned_hits,
                                                       missing_terms=_must_missing, core_terms=_core_terms, limit=2)
                            if _tf and _tf.get("changed"):
                                _tf_after = _tf.get("draft") or ""
                                _tf_gw = revise_guard.guard_revision(
                                    _tf_before, _tf_after, "任务单命中局部修复",
                                    must_keep=_cast_names(canon, state.get("beat")))
                                _tf_n = length_guard.count(_tf_after)
                                _still_banned = [w for w in _banned_hits if w in _tf_after]
                                _still_missing = [w for w in _must_missing if w not in _tf_after]
                                if (_tf_gw.get("ok") and rmin_words <= _tf_n <= rmax_words
                                        and not _still_banned and not _still_missing):
                                    state["draft"] = _tf_gw["text"]
                                    pp["draft"] = state["draft"]
                                    if (pp.get("forbidden_check") or {}).get("found"):
                                        pp["forbidden_check"]["found"] = [
                                            w for w in pp["forbidden_check"]["found"] if w in state["draft"]]
                                    _term_fix_report = {"banned_fixed": _banned_hits,
                                                        "missing_fixed": _must_missing,
                                                        "changed": _tf.get("changed")}
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": "任务单命中局部修复已采用（改 %s 段）" % _tf.get("changed")})
                                else:
                                    _why_tf = []
                                    if not _tf_gw.get("ok"):
                                        _why_tf.append("守卫未过" + str(_tf_gw.get("reason") or "")[:30])
                                    if _still_banned:
                                        _why_tf.append("仍含禁写词")
                                    if _still_missing:
                                        _why_tf.append("仍缺" + "、".join(_still_missing[:2]))
                                    if not (_tf_gw.get("ok") and not _still_banned and not _still_missing):
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": "任务单局部修复未采用（" + "；".join(_why_tf) + "），保留原稿"})
                                    elif not (rmin_words <= _tf_n <= rmax_words):
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": "任务单局部修复后字数跑偏，保留原稿"})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "任务单局部修复没有产出可改段落，保留原稿"})
                    except Exception as _exc_tf:
                        _diag.swallow(__name__, _exc_tf)

                    # ===== 状态核对前置：账本只跑一次，先查“凭空新增关键物件 / 高置信归属矛盾”，能局部修就先修 =====
                    _sled_pre = None
                    _new_prop_fix_report = None
                    _state_fix_report = None
                    _cres_pre = None
                    _prev_note_pre = ""
                    _continuity_fix_report = None
                    try:
                        from engine import state_ledger as _sl_pre
                        _sled_pre = _sl_pre.check_chapter(state["draft"], canon, state.get("plan"))
                        _sled_props = ((_sled_pre.get("ledger") or {}).get("props") or [])
                        # 已知范围：作者设定里跟剧情物件有关的字段（不含 world_setting 这类泛时代背景，
                        # 也不含 planner 生成的本章任务单——任务单自己也可能编出“粮票”这种新物件）
                        # + 此前所有章节正文；只有这些才是“已经交代过”的来源
                        _canon_core = {k: canon.get(k) for k in
                                       ("title", "intro", "outline", "chapter_outline", "must_include",
                                        "story_bible", "phases")
                                       if canon.get(k) not in (None, "", [], {})}
                        _known_parts = [_json.dumps(_canon_core, ensure_ascii=False)]
                        try:
                            for _prow_k in conn.execute("SELECT content FROM chapters WHERE chapter < ?",
                                                        (int(chapter),)).fetchall():
                                _known_parts.append(_prow_k[0] or "")
                        except Exception as _exc_pk:
                            _diag.swallow(__name__, _exc_pk)
                        _known_text = "\n".join(_known_parts)
                        _new_props = _sl_pre.find_new_props(_sled_props, _known_text) if int(chapter or 1) > 1 else []
                        if _new_props and toggles.get("targeted_state_repair", True):
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "发现前文没有交代来源的关键物件：" + "、".join(_new_props[:3]) + "，先做一次只改命中段的局部修复"})
                            _np_before = state["draft"]
                            _np = targeted.repair_new_props(project_name, _np_before, _new_props, limit=6)
                            if _np and _np.get("changed"):
                                _np_after = _np.get("draft") or ""
                                _np_gw = revise_guard.guard_revision(
                                    _np_before, _np_after, "凭空物件局部修复",
                                    must_keep=_cast_names(canon, state.get("beat")))
                                _np_n = length_guard.count(_np_after)
                                _np_left = [p for p in _new_props if p in _np_after]
                                if (_np_gw.get("ok") and rmin_words <= _np_n <= rmax_words and not _np_left):
                                    state["draft"] = _np_gw["text"]
                                    pp["draft"] = state["draft"]
                                    _new_prop_fix_report = {"removed": _new_props, "changed": _np.get("changed")}
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": "凭空物件局部修复已采用（已消除：" + "、".join(_new_props) + "）"})
                                else:
                                    _why_np = []
                                    if not _np_gw.get("ok"):
                                        _why_np.append("守卫未过")
                                    if _np_left:
                                        _why_np.append("仍含" + "、".join(_np_left[:2]))
                                    if not (rmin_words <= _np_n <= rmax_words):
                                        _why_np.append("字数跑偏")
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "凭空物件局部修复未采用（" + "；".join(_why_np) + "），保留原稿"})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "凭空物件局部修复没有产出可改段落，保留原稿"})
                        _sled_problems = list(_sled_pre.get("problems") or [])
                        # 归属矛盾/转手矛盾都先尝试局部修复；修复后重跑账本，矛盾数必须真的下降才采用。
                        _hard_state = [p for p in _sled_problems
                                       if ("转手矛盾" in p or "归属矛盾" in p)]
                        if _hard_state and toggles.get("targeted_state_repair", True):
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "状态账本发现高置信归属矛盾，先做一次只改矛盾段的局部修复：" + _hard_state[0][:60]})
                            _st_before = state["draft"]
                            _st_issue = ("状态账本发现以下硬矛盾（物件归属前后打架）：" + "；".join(_hard_state[:2]) +
                                         "。请只改矛盾所在段落，让物件归属前后一致（补一句交接/放回/递给的动作，"
                                         "或把持有者改回当前持有人）；不许改剧情走向、人物名、对话意思，不许新增物件。")
                            _st = targeted.repair_issue(project_name, _st_before, _st_issue, limit=2)
                            if _st and _st.get("changed"):
                                _st_after = _st.get("draft") or ""
                                _st_gw = revise_guard.guard_revision(
                                    _st_before, _st_after, "状态归属矛盾局部修复",
                                    must_keep=_cast_names(canon, state.get("beat")))
                                _st_n = length_guard.count(_st_after)
                                _sled_after = _sl_pre.check_chapter(_st_after, canon, state.get("plan"))
                                _after_probs = _sled_after.get("problems") or []
                                if (_st_gw.get("ok") and rmin_words <= _st_n <= rmax_words
                                        and (_sled_after.get("ledger") or {})
                                        and len(_after_probs) < len(_sled_problems)):
                                    state["draft"] = _st_gw["text"]
                                    pp["draft"] = state["draft"]
                                    _sled_pre = _sled_after
                                    _state_fix_report = {"fixed": _hard_state, "changed": _st.get("changed")}
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": "状态归属矛盾局部修复已采用（矛盾 %d→%d）" % (
                                              len(_sled_problems), len(_after_probs))})
                                else:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "状态归属矛盾局部修复未采用（矛盾未减少或守卫未过），保留原稿"})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "状态归属矛盾局部修复没有产出可改段落，保留原稿"})
                    except Exception as _exc_pre:
                        _diag.swallow(__name__, _exc_pre)

                    # ===== 连贯性前置：时间线/跨章衔接硬伤先做一次只改矛盾段的局部修复（只修有原文证据的“跨章衔接/时间线”类）=====
                    try:
                        from engine import continuity_guard as _cg_pre
                        from engine import handoff as _ho_pre
                        _prev_txt0, _prev_note0 = "", ""
                        if int(chapter or 1) > 1:
                            try:
                                _prow0 = conn.execute(
                                    "SELECT content, commit_json FROM chapters WHERE chapter=?",
                                    (int(chapter) - 1,)).fetchone()
                                if _prow0:
                                    _prev_txt0 = _prow0[0] or ""
                                    _prev_note0 = _ho_pre.note_from_record(_prow0[1], _prev_txt0)
                            except Exception as _exc_pc0:
                                _diag.swallow(__name__, _exc_pc0)
                        _cres_pre = _cg_pre.check_all(state["draft"], canon, state.get("plan"),
                                                      prev_text=_prev_txt0, prev_note=_prev_note0)
                        _prev_note_pre = _prev_note0
                        _cprobs = list(_cres_pre.get("problems") or [])
                        _repairable = [p for p in _cprobs
                                       if ("跨章衔接矛盾" in p or "时间线矛盾" in p)]
                        if _repairable and toggles.get("targeted_continuity_repair", True):
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "连贯性校验发现硬伤，先做一次只改矛盾段的局部修复：" + _repairable[0][:60]})
                            _ct_before = state["draft"]
                            _ct_issue = ("连贯性校验发现以下与前文/上一章交接对不上的硬伤：" + "；".join(_repairable[:3]) +
                                         "。请只改出现矛盾的那 1–2 段：把后文的状态、物件、人物反应改回与前文一致"
                                         "（例如上一章已修好并收起的表，不能再写成刚发现断成两截；上一章已收尾的场景不能凭空跳走）；"
                                         "不许改人物名、事件结果、对话意思、情节顺序；不许新增人物或物件；"
                                         "要改就写成正常人物在场/正常动作的完整句子，不要用“无人出现/只有声音/声音走路”这类残缺句绕过；只输出被改的段落。")
                            _ct = targeted.repair_issue(project_name, _ct_before, _ct_issue, limit=2)
                            if _ct and _ct.get("changed"):
                                _ct_after = _ct.get("draft") or ""
                                _ct_gw = revise_guard.guard_revision(
                                    _ct_before, _ct_after, "跨章衔接局部修复",
                                    must_keep=_cast_names(canon, state.get("beat")))
                                _ct_n = length_guard.count(_ct_after)
                                _cres_after = _cg_pre.check_all(_ct_after, canon, state.get("plan"),
                                                                prev_text=_prev_txt0, prev_note=_prev_note0)
                                _after_rep = [p for p in (_cres_after.get("problems") or [])
                                              if ("跨章衔接矛盾" in p or "时间线矛盾" in p)]
                                if (_ct_gw.get("ok") and rmin_words <= _ct_n <= rmax_words
                                        and len(_after_rep) < len(_repairable)):
                                    state["draft"] = _ct_gw["text"]
                                    pp["draft"] = state["draft"]
                                    _cres_pre = _cres_after
                                    _continuity_fix_report = {"fixed": _repairable,
                                                              "changed": _ct.get("changed")}
                                    emit({"type": "step", "chapter": chapter,
                                          "msg": "跨章衔接局部修复已采用（硬伤 %d→%d）" % (
                                              len(_repairable), len(_after_rep))})
                                else:
                                    emit({"type": "warning", "chapter": chapter,
                                          "msg": "跨章衔接局部修复未采用（硬伤未减少或守卫未过），保留原稿"})
                            else:
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "跨章衔接局部修复没有产出可改段落，保留原稿"})
                    except Exception as _exc_cpre:
                        _diag.swallow(__name__, _exc_cpre)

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
                        # ===== 落库前硬闸门：复读段 / 剧本化 / 标记泄漏 / 字数跑偏 / 主角缺席 / 人物/世界观串台 =====
                        # 命中：回滚当前事务、本章不落库；自动重写本章（最多两次），仍被拒才跳过本章
                        from engine import final_gate as _fgz
                        _gz = _fgz.check(state["draft"], rmin_words, rmax_words, canon=canon, plan=state.get("plan"))
                        # LLM 侧的后处理硬伤（39 维体检、必写节点/禁写内容核对）只作为观察记录，
                        # 不再与代码硬闸门叠加成多票否决；确定性问题仍由 final_gate/state_ledger/continuity_guard 拦截。
                        _pp_missing = (pp.get("must_cover_check") or {}).get("missing") or []
                        _pp_forbidden = (pp.get("forbidden_check") or {}).get("found") or []
                        if _pp_missing or _pp_forbidden or pp.get("audit39"):
                            data["editor_advisories"] = {
                                "missing_nodes": _pp_missing[:4],
                                "forbidden_found": _pp_forbidden[:4],
                                "audit39_score": (pp.get("audit39") or {}).get("score"),
                                "audit39_fails": (pp.get("audit39") or {}).get("fail_count"),
                            }
                        # 轻量状态账本：关键物件归属 / 人物离场后又在场（硬矛盾，一票拒收）
                        _sled_ledger = {}
                        try:
                            from engine import state_ledger as _sl
                            # 前置阶段已跑过一次账本（并可能做过局部修复），这里直接复用，不再重复调模型
                            _sled = _sled_pre if isinstance(_sled_pre, dict) and _sled_pre.get("ledger") is not None \
                                else _sl.check_chapter(state["draft"], canon, state.get("plan"))
                            _sled_ledger = _sled.get("ledger") or {}
                            data["state_ledger"] = {"problems": _sled.get("problems") or [],
                                                    "props": _sled_ledger.get("props") or [],
                                                    "new_props": locals().get("_new_props") or [],
                                                    "new_prop_fix": _new_prop_fix_report,
                                                    "state_fix": _state_fix_report}
                            if not _sled.get("ok"):
                                # 账本由小模型抽取，误报高（修表铺里沈月递表、林川拿着修本属正常），
                                # 只记观察，不当硬闸门拒收整章；真正矛盾交给人工/责编修订。
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "状态账本提示（不拒收，已记入章节观察）：" + "；".join(str(x) for x in (_sled.get("problems") or [])[:2])})
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 连贯性硬伤：时间词打架 / 无过渡硬跳场 / 跨章关键物件凭空多出（有原文证据才拒收）
                        try:
                            from engine import continuity_guard as _cg
                            from engine import handoff as _ho_cg
                            if isinstance(_cres_pre, dict):
                                _cres = _cres_pre
                                _prev_note = _prev_note_pre
                            else:
                                _prev_txt = ""
                                _prev_note = ""
                                if int(chapter or 1) > 1:
                                    try:
                                        _prow = conn.execute(
                                            "SELECT content, commit_json FROM chapters WHERE chapter=?",
                                            (int(chapter) - 1,)).fetchone()
                                        if _prow:
                                            _prev_txt = _prow[0] or ""
                                            _prev_note = _ho_cg.note_from_record(_prow[1], _prev_txt)
                                    except Exception as _exc_pc:
                                        _diag.swallow(__name__, _exc_pc)
                                _cres = _cg.check_all(state["draft"], canon, state.get("plan"),
                                                      prev_text=_prev_txt, prev_note=_prev_note)
                            data["continuity_guard"] = {"problems": _cres.get("problems") or [],
                                                        "used_handoff": bool(_prev_note),
                                                        "fix": _continuity_fix_report}
                            if not _cres.get("ok"):
                                # 场景/时间/物件衔接同样依赖小模型逐段标注，误报会逼出更差的整章重写；
                                # 只作为观察记录提示，不再一票拒收。
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": "连贯性提示（不拒收，已记入章节观察）：" + "；".join(str(x) for x in (_cres.get("problems") or [])[:2])})
                        except Exception as _exc:
                            _diag.swallow(__name__, _exc)
                        # 读者模型的结构分只作为观察记录，不再一票否决落库：
                        # 硬矛盾交给代码层的 state_ledger / continuity_guard；读者挑刺留给下一章预算或人工修。
                        _sp_bad = _fgz.structure_problems(acc)
                        if _sp_bad:
                            _why_txt = "；".join(_sp_bad)
                            data["reader_advisories"] = _sp_bad
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "读者提示（不拒收，已记入章节观察）：" + _why_txt[:120]})
                        if _gz.get("warnings"):
                            emit({"type": "warning", "chapter": chapter,
                                  "msg": "提示（不拒收）：" + "；".join(str(w) for w in _gz["warnings"][:2])})
                        if not _gz["ok"]:
                            _rej = "；".join(_gz["problems"])
                            try:
                                if getattr(conn, "in_atomic", False):
                                    conn.end_atomic(False)
                                if "_bible_backup" in locals():
                                    canon["story_bible"] = _bible_backup
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            if state.get("gate_rejects", 0) < 2:
                                state["gate_rejects"] = state.get("gate_rejects", 0) + 1
                                state["has_current_draft"] = False
                                state["is_reviewed"] = False
                                state["review_passed"] = False
                                state["retry_count"] = 0
                                state["gate_feedback"] = _rej
                                # 连续两次被拒：最后一次机会不再硬重写同一张重任务单，
                                # 自动把它压简单（2个必发生节点/最多3人/单一物件），降低模型写乱概率。
                                if state.get("gate_rejects") == 2 and not state.get("plan_simplified"):
                                    try:
                                        from engine import plan_store as _psS
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": "本章连续两次被闸门拒收，最后一次机会：先把任务单压简单（2个必发生节点、最多3人）再重写"})
                                        _simp = director.simplify_beat(chapter, state.get("beat") or {}, canon, _rej,
                                                       prev_handoff=_prev_handoff)
                                        try:
                                            if toggles.get("beat_lib", True):
                                                beatlib.normalize(_simp)
                                        except Exception as _exc:
                                            _diag.swallow(__name__, _exc)
                                        try:
                                            _aud_s = director.audit_beat_consistency(_simp, prev_handoff=_prev_handoff)
                                            if not _aud_s.get("ok"):
                                                _smsg = "；".join(_aud_s.get("issues", [])[:3])
                                                emit({"type": "warning", "chapter": chapter,
                                                      "msg": "压缩后的任务单仍有冲突，按冲突再压一次：" + _smsg[:90]})
                                                _simp2 = director.simplify_beat(
                                                    chapter, _simp, canon,
                                                    _rej + "；上一版简化任务单仍有矛盾：" + _smsg,
                                                    prev_handoff=_prev_handoff)
                                                try:
                                                    if toggles.get("beat_lib", True):
                                                        beatlib.normalize(_simp2)
                                                except Exception as _exc:
                                                    _diag.swallow(__name__, _exc)
                                                _aud2 = director.audit_beat_consistency(_simp2, prev_handoff=_prev_handoff)
                                                if _aud2.get("ok") or len(_aud2.get("issues") or []) <= len(_aud_s.get("issues") or []):
                                                    _simp = _simp2
                                                    _aud_s = _aud2
                                        except Exception as _exc:
                                            _diag.swallow(__name__, _exc)
                                        # 兜底：简化单还有归属矛盾，就把章末落点钉死在"主角拿到结果"上，绝不让"谁拿着券"打架
                                        if not _aud_s.get("ok", True):
                                            _mh_s = [str(x).strip() for x in (_simp.get("must_happen") or []) if str(x).strip()]
                                            if _mh_s:
                                                _simp["ends_at"] = f"停在这一结果刚发生的画面上：{_mh_s[-1]}"
                                                if isinstance(_simp.get("scenes"), list) and _simp["scenes"]:
                                                    _simp["scenes"][-1]["transition"] = _mh_s[-1]
                                                emit({"type": "step", "chapter": chapter,
                                                      "msg": "简化任务单仍有冲突，已把章末落点钉在“主角拿到结果”上"})
                                        _ws0, _ws1 = length_guard.target_of(canon)
                                        state["plan"] = _psS.ensure_plan(proj_dir, chapter, _simp, _ws0, _ws1, force=True)
                                        state["beat"] = state["plan"]
                                        state["plan_simplified"] = True
                                        _ms = state["beat"].get("must_happen") or []
                                        emit({"type": "step", "chapter": chapter,
                                              "msg": f"任务单已压缩为 {len(_ms)} 个必发生节点、{len(state['beat'].get('characters') or [])} 位出场人物"})
                                    except Exception as _e_simp:
                                        emit({"type": "warning", "chapter": chapter,
                                              "msg": f"压缩任务单失败，仍按原任务单重写：{str(_e_simp)[:60]}"})
                                emit({"type": "warning", "chapter": chapter,
                                      "msg": f"落库闸门拒收（第{state['gate_rejects']}次），已回滚；自动重写本章：{_rej[:120]}"})
                                try:
                                    from engine import incidents as _inc_gz
                                    _inc_gz.log(proj_dir, "GATE_REJECT", _rej[:200], "redo", chapter)
                                except Exception as _exc:
                                    _diag.swallow(__name__, _exc)
                                continue
                            # 三次仍被拒：不再跳过本章硬写后面（第1章缺了，第2章就会引用不存在的剧情，
                            # 整本变成断头书；旧逻辑还会把只有1章的残本标成“全书完成”并导出）。
                            # 结构口径：这一章不落库、立刻停在当前章，等补写/换模型/调设定后继续。
                            try:
                                from engine import incidents as _inc_gz2
                                _inc_gz2.log(proj_dir, "GATE_REJECT_FINAL", _rej[:200], "abort", chapter)
                            except Exception as _exc:
                                _diag.swallow(__name__, _exc)
                            emit({"type": "error", "chapter": chapter,
                                  "msg": f"落库闸门三次未过，本章不保存（已回滚）；已停止在第{chapter}章，不跳过、不导出残本：{_rej[:120]}"})
                            state["is_committed"] = True
                            abort_book = True
                            consecutive_failures += 1
                            try:
                                _prog.terminal_write(
                                    conn, status="stopped", current_step="chapter_failed",
                                    last_error=f"第{chapter}章三次未过质检，停在当前章（未落库）：{_rej[:140]}")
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
                        crud.save_chapter(conn, chapter, title, state["draft"], summary=_chapter_summary, commit_json=_json.dumps(data, ensure_ascii=False), review_score=review_score)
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
                        if _ts_commit.commit_staged(proj_dir):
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

                    # 4) 备份：每章留一份"最新"快照，每 10 章另存一份归档
                    try:
                        backup_dir = proj_dir / "备份"
                        backup_dir.mkdir(exist_ok=True)
                        _snapshot_db(db_path, backup_dir / "story_latest.db")
                        if chapter % 10 == 0:
                            backup_path = backup_dir / f"story_第{chapter}章备份.db"
                            _snapshot_db(db_path, backup_path)
                            emit({"type": "step", "chapter": chapter, "msg": f"自动备份完成：{backup_path.name}"})
                    except Exception as e:
                        emit({"type": "warning", "chapter": chapter, "msg": f"自动备份失败: {e}"})

                    # 5) 向量索引（可选）
                    if toggles.get("vector_rag", False):
                        try:
                            from engine.vectorstore import add_chapter
                            add_chapter(project_name, chapter, title, state["draft"])
                            emit({"type": "step", "chapter": chapter, "msg": "本章已入向量索引（语义记忆）"})
                        except Exception as e:
                            emit({"type": "warning", "chapter": chapter, "msg": f"向量索引写入失败: {str(e)[:80]}"})

                    # 估算token用量（中文大概1.5个字一个token）
                    input_tokens = int(len(brief) / 1.5)
                    output_tokens = int(len(state['draft']) / 1.5)
                    total_tokens = input_tokens + output_tokens
                    emit({"type": "done", "chapter": chapter, "msg": f"《{title}》完成！共{len(state['draft'])}字！耗时{latency/1000:.1f}秒！Token用量：输入{input_tokens} + 输出{output_tokens} = {total_tokens}！"})
                    
                    state["is_committed"] = True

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

    except InterruptedError:
        # 用户暂停是正常操作，不是崩溃：回滚未提交的整章，状态记成 paused
        try:
            if getattr(conn, "in_atomic", False):
                conn.end_atomic(False)
            if "_bible_backup" in locals():
                canon["story_bible"] = _bible_backup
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
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        _prog.terminal_write(status="failed", current_step=f"error: {str(e)[:100]}",
                             last_error=f"{type(e).__name__}: {str(e)[:300]}")
        emit({"type": "error", "msg": f"引擎崩溃: {str(e)[:200]}"})

    conn.close()
