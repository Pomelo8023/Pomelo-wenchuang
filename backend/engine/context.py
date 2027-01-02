# -*- coding: utf-8 -*-
"""灵云文创 · 上下文打包（四层记忆：L1 任务单 / L2 近10章 / L3 本卷主线 / L4 canon + 关键词检索）

结构性约定：
- 写作提示词前两块为【上一章交接便条·硬约束】和【本章任务单】，其余背景一律降级为"参考"；
- canon 里的结构型字段（outline / volume_outline / phases / chapter_outline）可能是 str / list / dict，
  统一经由 _as_text / chapter_hint 归一，不再把 Python repr 直接塞进提示词；
- 近5章回顾读 chapters.summary，近期时间线读 events，两者各管一层，不再重复整段剧情；
- 感情线（relationships.lover）和世界观扩展（world_extensions）按近期/相关度挑选后进入提示；
- 整个 brief 有总字数预算，超预算的低优先级块直接不拼。
"""
import sqlite3
import re
import diagnostics as _diag

BRIEF_BUDGET = 4400  # 整个写作上下文的总字数上限（任务单 + 背景）


def search_relevant(conn: sqlite3.Connection, keyword: str, limit: int = 3,
                    before_chapter: int | None = None) -> list:
    """中文二元组 FTS5 全文检索（BM25 排序），失败时回退 LIKE。

    before_chapter 用于“写第 N 章/重写第 N 章”时只看第 N 章之前的正文，
    避免把后续章节的内容检索出来造成剧透。
    """
    keyword = str(keyword or "").strip()
    if len(keyword) < 2:
        return []
    if before_chapter is not None:
        upper = int(before_chapter)
    else:
        max_ch = conn.execute("SELECT MAX(chapter) m FROM chapters").fetchone()["m"] or 0
        upper = int(max_ch) + 1
    # 1) 中文二元组 FTS + BM25（数值越小越相关）
    try:
        from database.chinese_fts import bigram_match_query
        q = bigram_match_query(keyword)
        if q:
            rows = conn.execute("""
                SELECT chapter, bm25(chapters_fts_bg) AS score
                FROM chapters_fts_bg
                WHERE chapters_fts_bg MATCH ? AND chapter < ?
                ORDER BY score ASC, chapter DESC
                LIMIT ?
            """, (q, upper, limit)).fetchall()
            results = []
            for r in rows:
                orig = conn.execute("SELECT title, content FROM chapters WHERE chapter=?",
                                    (r["chapter"],)).fetchone()
                if not orig:
                    continue
                content = orig["content"] or ""
                idx = content.find(keyword)
                if idx < 0:
                    # 查询词含标点/空格时，改用第一个二元片段定位摘要
                    frag = keyword[:2]
                    idx = content.find(frag)
                snippet = content[max(0, idx - 50):idx + 150] if idx >= 0 else content[:100]
                results.append({"chapter": r["chapter"], "title": orig["title"], "snippet": snippet})
            if results:
                return results
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 2) 回退 LIKE（短词/旧库/索引缺失）
    rows = conn.execute("""
        SELECT chapter, title, content FROM chapters
        WHERE chapter < ? AND content LIKE ?
        ORDER BY chapter DESC LIMIT ?
    """, (upper, f"%{keyword}%", limit)).fetchall()
    results = []
    for r in rows:
        content = r["content"]
        idx = content.find(keyword)
        snippet = content[max(0, idx - 50):idx + 150] if idx >= 0 else content[:100]
        results.append({"chapter": r["chapter"], "title": r["title"], "snippet": snippet})
    return results

def _clip(s, n: int) -> str:
    s = str(s or "").strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


def _as_text(v, limit: int = 400) -> str:
    """把 canon 里的结构型字段（str / list / dict）统一成一段可读文本，绝不输出 Python repr。"""
    if not v:
        return ""
    if isinstance(v, str):
        return _clip(v, limit)
    if isinstance(v, dict):
        inner = None
        for k in ("volumes", "phases", "chapters", "items", "list"):
            if isinstance(v.get(k), list):
                inner = v[k]
                break
        if inner is None:
            inner = [v]
        v = inner
    if isinstance(v, (list, tuple)):
        out = []
        for it in list(v)[:12]:
            if isinstance(it, dict):
                name = it.get("name") or it.get("title") or it.get("volume") or ""
                rng = it.get("chapters") or it.get("range") or it.get("chapter_range") or ""
                desc = it.get("summary") or it.get("desc") or it.get("content") or ""
                line = f"{name}（{rng}）：{desc}" if (name or rng) else str(desc)
                out.append(str(line).strip("：: "))
            else:
                out.append(str(it).strip())
        return _clip("；".join(x for x in out if x), limit)
    return _clip(str(v), limit)


def _parse_range(rng):
    m = re.search(r"(\d+)\s*[-~—–]\s*(\d+)", str(rng or ""))
    if not m:
        return None
    try:
        return int(m.group(1)), int(m.group(2))
    except ValueError:
        return None


def _phase_items(canon: dict) -> list:
    """收集所有可能是"阶段/卷"的列表：outline.phases / canon.phases / volume_outline"""
    items = []
    outline = canon.get("outline")
    if isinstance(outline, dict) and isinstance(outline.get("phases"), list):
        items.extend(outline["phases"])
    for key in ("phases", "volume_outline"):
        v = canon.get(key)
        if isinstance(v, list):
            items.extend(v)
        elif isinstance(v, dict):
            for k in ("volumes", "phases"):
                if isinstance(v.get(k), list):
                    items.extend(v[k])
    return [it for it in items if isinstance(it, dict)]


def _current_phase(canon: dict, chapter: int):
    for p in _phase_items(canon):
        rng = _parse_range(p.get("chapters") or p.get("range") or p.get("chapter_range"))
        if rng and rng[0] <= chapter <= rng[1]:
            return p, rng
    return None, None


def chapter_hint(canon: dict, chapter: int) -> str:
    """从 chapter_outline（str / list / dict 都认）里取本章那一行，取不到返回空串。"""
    co = (canon or {}).get("chapter_outline")
    lines = []
    if isinstance(co, str):
        lines = [l.strip() for l in co.splitlines() if l.strip()]
    elif isinstance(co, list):
        for it in co:
            if isinstance(it, dict):
                n = it.get("chapter") or it.get("no")
                if str(n) == str(chapter):
                    return _clip("；".join(str(x) for x in [it.get("title"), it.get("summary") or it.get("goal")] if x), 120)
                if it.get("text"):
                    lines.append(str(it["text"]).strip())
            else:
                lines.append(str(it).strip())
    elif isinstance(co, dict):
        for key in ("chapters", "list", "items"):
            if isinstance(co.get(key), list):
                return chapter_hint({"chapter_outline": co[key]}, chapter)
        if co.get(str(chapter)):
            return _clip(co.get(str(chapter)), 120)
    for l in lines:
        if re.match(rf"^第\s*0*{int(chapter)}\s*章", l):
            return l
    return ""


def _recent_timeline_block(conn: sqlite3.Connection, chapter: int, lookback: int = 8) -> str:
    """把最近几章 events 里的事件压缩成一份时间线，不把整章剧情再倒一遍。"""
    if chapter <= 1:
        return ""
    try:
        rows = conn.execute("""
            SELECT chapter, event_type, summary, importance
            FROM events
            WHERE chapter < ? AND chapter >= ?
            ORDER BY chapter DESC, importance DESC, id DESC
            LIMIT 10
        """, (chapter, max(1, chapter - lookback))).fetchall()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return ""
    if not rows:
        return ""
    rows = sorted(rows, key=lambda r: (r["chapter"], -(r["importance"] or 0)))
    lines, seen = [], set()
    for r in rows:
        sm = _clip(r["summary"] or "", 46)
        if not sm or sm in seen:
            continue
        seen.add(sm)
        typ = _clip(r["event_type"] or "", 6)
        lines.append(f"  第{r['chapter']}章" + (f"·{typ}" if typ else "") + f"：{sm}")
        if len(lines) >= 5:
            break
    if not lines:
        return ""
    return "【近期时间线（已发生，别写回去）】\n" + "\n".join(lines)


def _romance_block(conn: sqlite3.Connection, chapter: int) -> str:
    """感情线：只取页面同口径的 lover 关系，按最近更新排，最多 4 对。"""
    try:
        rows = conn.execute("""
            SELECT COALESCE(e1.name, r.entity1_id) AS n1,
                   COALESCE(e2.name, r.entity2_id) AS n2,
                   r.strength, r.last_chapter
            FROM relationships r
            LEFT JOIN entities e1 ON e1.id = r.entity1_id OR e1.name = r.entity1_id
            LEFT JOIN entities e2 ON e2.id = r.entity2_id OR e2.name = r.entity2_id
            WHERE r.relation_type = 'lover' AND COALESCE(r.last_chapter, 0) < ?
            ORDER BY r.last_chapter DESC, ABS(COALESCE(r.strength, 0)) DESC
            LIMIT 4
        """, (chapter,)).fetchall()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return ""
    lines, seen = [], set()
    for r in rows:
        a = str(r["n1"] or "").strip()
        b = str(r["n2"] or "").strip()
        if not a or not b:
            continue
        # 过滤抽取模型误填的占位 ID / 纯数字（如 char_protagonist↔3）
        if a.startswith("char_") or b.startswith("char_") or a.isdigit() or b.isdigit():
            continue
        key = tuple(sorted((a, b)))
        if key in seen:
            continue
        seen.add(key)
        val = int(r["strength"] or 0)
        lines.append(f"  {a}↔{b}：好感{val:+d}（第{r['last_chapter']}章更新）")
        if len(lines) >= 4:
            break
    if not lines:
        return ""
    return "【感情线（已确立关系，别写崩）】\n" + "\n".join(lines)


def _world_extensions_block(conn: sqlite3.Connection, chapter: int, focus_text: str) -> str:
    """世界观扩展：优先挑任务单/上一章刚点过名的地点、势力、种族、物品。"""
    try:
        rows = conn.execute("""
            SELECT ext_type, name, first_chapter
            FROM world_extensions
            WHERE first_chapter < ?
            ORDER BY first_chapter DESC, id DESC
            LIMIT 80
        """, (chapter,)).fetchall()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return ""
    if not rows:
        return ""
    focus = focus_text or ""
    picked, seen = [], set()
    rest = []
    for r in rows:
        nm = str(r["name"] or "").strip()
        et = str(r["ext_type"] or "").strip()
        if not nm or (et, nm) in seen:
            continue
        seen.add((et, nm))
        item = (et, nm)
        if len(nm) >= 2 and nm in focus:
            picked.append(item)
        else:
            rest.append(item)
    # 相关的排前面；不足 10 个时用最近出现的补齐
    if not picked:
        picked = rest[:8]
    else:
        picked = (picked + rest)[:10]
    if not picked:
        return ""
    labels = {"locations": "地点", "factions": "势力", "races": "种族/生物", "items": "物品"}
    groups = {}
    for et, nm in picked:
        groups.setdefault(labels.get(et, et or "其他"), []).append(nm)
    lines = ["【世界观·已出现元素（沿用旧名，别改设定）】"]
    for key in ("地点", "势力", "种族/生物", "物品"):
        if groups.get(key):
            lines.append(f"  {key}：{'、'.join(groups[key])}")
    return "\n".join(lines) if len(lines) > 1 else ""


def build_task_brief(conn: sqlite3.Connection, chapter: int, total: int, beat: dict = None,
                     proj_dir=None, plan: dict = None) -> str:
    from database import crud
    from engine.genres import get_genre_rules

    meta = crud.get_meta(conn) or {}
    chars = crud.list_characters(conn) or []
    active = crud.list_active_foreshadows(conn) or []
    beat = beat or {}

    canon = {}
    if proj_dir:
        try:
            from engine.truth import TruthFile
            canon = TruthFile(proj_dir).get_canon() or {}
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    if plan is None and proj_dir:
        try:
            from engine import plan_store
            plan = plan_store.get_plan(proj_dir, chapter)
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    genre = canon.get("genre") or meta.get("genre") or "都市重生智斗"
    if not genre or genre == "自动":
        genre = "都市重生智斗"
    genre_rules = get_genre_rules(genre) or ""

    # ---------- L2 记忆 ----------
    is_complex = any(k in (beat.get("conflict", "") + beat.get("goal", "")) for k in ["复杂", "多线", "转折", "揭示", "真相"])
    recent_limit = 7 if is_complex else 5
    older_limit = 12 if is_complex else 10
    tail_limit = 450 if is_complex else 350

    recent5 = conn.execute(f"""
        SELECT chapter, title, summary FROM chapters
        WHERE chapter < ? AND summary != ''
        ORDER BY chapter DESC LIMIT {recent_limit}
    """, (chapter,)).fetchall()
    older = conn.execute(f"""
        SELECT chapter, title, summary FROM chapters
        WHERE chapter < ? AND summary != ''
        ORDER BY chapter DESC LIMIT {older_limit} OFFSET {recent_limit}
    """, (chapter,)).fetchall()
    try:
        prev = conn.execute("SELECT content, commit_json FROM chapters WHERE chapter=?", (chapter - 1,)).fetchone()
    except Exception:
        prev = conn.execute("SELECT content, '' AS commit_json FROM chapters WHERE chapter=?", (chapter - 1,)).fetchone()
    prev_content = prev["content"] if prev else ""
    tail = prev_content[-tail_limit:] if prev_content else ""
    handoff_note = ""
    try:
        if prev:
            from engine import handoff as _handoff
            handoff_note = _handoff.note_from_record(prev["commit_json"], prev_content)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    protagonist = next((c for c in chars if c.get("role_type") == "protagonist"), None)
    if protagonist is None:
        _pn = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
        if _pn:
            protagonist = next((c for c in chars if str(c.get("name") or "").strip() == _pn), None)

    memory_focus = " ".join(x for x in [
        handoff_note or "", tail or "",
        str((plan or {}).get("goal") or ""), str((plan or {}).get("conflict") or ""),
        str((plan or {}).get("ends_at") or ""),
        " ".join(str(x) for x in ((plan or {}).get("characters") or []) if isinstance(x, str)),
        str(beat.get("goal") or ""), str(beat.get("conflict") or ""),
        str(beat.get("hook_to_plant") or ""), str(beat.get("hook_resolve_summary") or ""),
    ] if x)

    volume_no = (chapter - 1) // 30 + 1
    volume_ch = (chapter - 1) % 30 + 1

    # ---------- 单一事实源前情块（有 truth.json 时，动态状态只认这一块）----------
    _truth_block = ""
    try:
        from engine import truth_store as _ts
        _truth_block = _ts.context_block(proj_dir, chapter, max_chars=620, focus=memory_focus)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    # ---------- 参考小说锚点（改写原文 / 接着原文续写时由写作阶段注入）----------
    ref_block = ""
    if proj_dir:
        try:
            from engine import reference_novel as _refn
            ref_block = _refn.chapter_brief(proj_dir, canon, chapter, total)
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    # 参考锚点是硬要求，单独给它预算，不能被长设定挤掉
    budget = BRIEF_BUDGET + (len(ref_block) + 64 if ref_block else 0)

    # ---------- 组装（顺序 = 优先级；超预算的低优先级块直接不拼）----------
    parts = []

    def add(block: str):
        if not block:
            return
        if parts and sum(len(p) for p in parts) + len(block) > budget:
            return
        parts.append(block)

    # 0) 上一章交接便条（放在最前面：只接住这一张，不翻前几章全文）
    if handoff_note:
        add("【上一章交接便条·硬约束（本章开头先接住）】\n" + handoff_note)

    # 1) 书名（不用"第N章 / 共N章"这种斜杠格式，避免被模型照抄成正文第一行）
    add(f"【书名】《{meta.get('title') or canon.get('title') or '未命名'}》｜当前写第{chapter}章（全书共{total}章，第{volume_no}卷·本卷第{volume_ch}章）")

    # 2) 本章任务单（置顶，最高优先级）
    if plan:
        try:
            from engine import plan_store
            add(plan_store.brief_block(plan))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    else:
        add("【本章任务单】\n（未提供任务单）只按下面的大纲与人物状态推进，不许自造新主线。")
    add("【收尾硬约束】必须停在任务单【章末落点】指定的画面；主冲突一解决、结果一落定就收尾，"
        "不许再写新场景、新人物、新交易或新目标，哪怕多写一段也不行。")

    # 3) 题材铁律
    add(_clip(genre_rules, 320) + "\n【题材铁律】严格按上述题材写，不要混入其他题材元素。")

    # 3.5) 参考小说硬锚点：改写时是本章底稿，续写时是第一章的原书结尾
    if ref_block:
        add(ref_block)

    # 4) 设定速览（合并原先散落的 7 个碎块）
    # 只放写作当下需要的静态设定；简介/短期目标/全书大纲会提前泄露后面章节的反转，
    # 实测写手看到“第二卷拆表看刻字”就把第1章该留的悬念一口气写完了，故不再进 brief。
    _kv = [
        ("卖点", canon.get("tags")),
        ("人设", canon.get("character_tag")),
        ("金手指", canon.get("gold_finger")),
        ("力量体系", canon.get("power_system")),
    ]
    _kv_lines = [f"  {k}：{_clip(v, 70)}" for k, v in _kv if v]
    if _kv_lines:
        add("【设定速览】\n" + "\n".join(_kv_lines[:7]))

    # 5) 世界观（只留当前用得上的部分）
    ws = canon.get("world_setting")
    if ws:
        add("【世界观】" + _as_text(ws, 350))
    add(_world_extensions_block(conn, chapter, memory_focus))

    # 6) 当前阶段（从 phases / outline.phases / volume_outline 里找命中的那一个）
    _ph, _rng = _current_phase(canon, chapter)
    if _ph:
        _nm = str(_ph.get("name") or _ph.get("title") or "").strip()
        if not _nm and _ph.get("volume"):
            _nm = f"第{_ph.get('volume')}卷"
        _sm = _clip(_ph.get("summary") or _ph.get("desc") or _ph.get("conflict") or "", 160)
        _head = f"当前阶段·{_nm}（{_rng[0]}-{_rng[1]}章）" if _nm else f"当前阶段（{_rng[0]}-{_rng[1]}章）"
        add(f"【{_head}】{_sm}")
    outline = canon.get("outline")
    if not _ph and isinstance(outline, str) and outline.strip():
        # 没有分阶段大纲时才用全书大纲兜底；有当前阶段就不重复喂全本剧透
        add("【全书大纲·节选】" + _clip(outline, 160))
    elif isinstance(outline, dict) and outline.get("events"):
        _evs = []
        for ev in outline.get("events", [])[:12]:
            if not isinstance(ev, dict):
                continue
            _r = _parse_range(ev.get("chapter_range"))
            if _r and _r[0] <= chapter <= _r[1]:
                _evs.append(f"  · [{ev.get('type','主线')}] {ev.get('title','')}：{_clip(ev.get('summary',''), 60)}")
        if _evs:
            add("【本章核心事件】\n" + "\n".join(_evs[:3]))

    # 7) 人物当前状态
    char_lines = []
    if protagonist:
        char_lines.append(
            f"主角：{protagonist['name']}，境界：{protagonist.get('realm') or '未定'}，"
            f"状态：{protagonist.get('state') or '未知'}，性格：{protagonist.get('personality') or '未定'}")
    role_order = {"main": 0, "support": 1, "npc": 2}
    _prot_id = protagonist.get("id") if protagonist else None
    _prot_name = protagonist.get("name") if protagonist else None
    others = [
        c for c in chars
        if c.get("name") and c.get("id") != _prot_id and c.get("name") != _prot_name
        and c.get("role_type") != "protagonist"
    ]
    others_sorted = sorted(others, key=lambda c: (role_order.get(c.get("role_type", "npc"), 2), -c.get("last_chapter", 0)))
    # 任务单里点名的人物优先展示
    plan_names = " ".join(plan.get("characters") or []) if plan else ""
    if plan_names:
        others_sorted.sort(key=lambda c: 0 if c["name"] in plan_names else 1)
    for c in others_sorted[:10]:
        char_lines.append(f"配角：{c['name']}（{c.get('role_type','')}·{_clip(c.get('state','') or '', 24)}）")
    if not char_lines:
        if canon.get("protagonist_name"):
            char_lines.append(f"主角：{canon['protagonist_name']}")
        if canon.get("villain"):
            char_lines.append(f"反派：{canon['villain']}")
    if not _truth_block:
        add("【人物当前状态】\n" + ("\n".join(char_lines) if char_lines
                                  else "（暂无人物记录：人物姓名一律照本书设定，禁止自造主角）"))
        add(_romance_block(conn, chapter))

    # 8) 前情回顾：有已核验前情块时，近章摘要/旧时间线/旧人物/旧伏笔一律不再重复塞；
    #    更早的章节仍保留一行式回顾，供长篇连续性参考。
    if recent5 and not _truth_block:
        lines = ["【近5章回顾（已发生的事，不要重写一遍）】"]
        for r in reversed(list(recent5)):
            lines.append(f"  第{r['chapter']}章《{r['title'] or ''}》：{_clip(r['summary'], 90)}")
        add("\n".join(lines))
    if older and not _truth_block:
        lines = ["【更早回顾】"]
        for r in reversed(list(older)):
            lines.append(f"  第{r['chapter']}章：{_clip(r['summary'], 32)}")
        add("\n".join(lines))
    if _truth_block:
        add(_truth_block)
        # 12.5) 历史回扣素材：有 truth 前情块时，旧正文只用于“呼应/回收”，明确禁止覆盖当前状态。
        # 仅从任务单/交接便条的线索里检索，并且只检索当前章之前的正文，避免剧透与噪声。
        if beat or handoff_note:
            cb_terms = []
            for k in [beat.get("goal", ""), beat.get("conflict", ""),
                      beat.get("hook_to_resolve", ""), beat.get("hook_resolve_summary", ""),
                      (plan or {}).get("ends_at", "")]:
                cb_terms.extend(re.findall(r"[\u4e00-\u9fa5]{2,4}", k or ""))
            for n in (plan.get("characters") if plan else beat.get("characters")) or []:
                if isinstance(n, str) and n:
                    cb_terms.append(n)
            seen_cb, cb_lines = set(), []
            for term in cb_terms[:6]:
                if term in seen_cb:
                    continue
                seen_cb.add(term)
                for hit in search_relevant(conn, term, limit=2, before_chapter=chapter):
                    line = f"  第{hit['chapter']}章「{term}」：…{_clip(hit['snippet'], 72)}…"
                    if line not in cb_lines:
                        cb_lines.append(line)
                    if len(cb_lines) >= 3:
                        break
                if len(cb_lines) >= 3:
                    break
            if cb_lines:
                add("【历史回扣素材（仅用于呼应前文；与已核验前情冲突时，以前情为准）】\n" + "\n".join(cb_lines))
    else:
        add(_recent_timeline_block(conn, chapter))

    # 9) 未回收伏笔（有 truth 块时已包含待回收伏笔，不再从旧库重复取）
    if active and not _truth_block:
        strength_order = {"high": 0, "medium": 1, "low": 2}
        active_sorted = sorted(active, key=lambda f: strength_order.get(f.get("strength", "medium"), 1))
        limit = 8
        lines = [f"【未回收伏笔（{len(active)}个，本章至少推进一个）】"]
        for f in active_sorted[:limit]:
            lines.append(f"  [#{f['id']}] [{f.get('strength','medium')}] 第{f['plant_chapter']}章埋：{_clip(f['plant_summary'], 50)}")
        add("\n".join(lines))

    # 10) 上章结尾：有交接便条时不再重复贴整段原文，避免写手照着上一章尾巴复读
    if tail and not handoff_note:
        add(f"【上章结尾（只接住，不要重复）】\n...{tail[:240]}")

    # 11) 主角主观视角（最近 3 章）：有 truth 已核验前情时不再叠一层旧主观视角
    if not _truth_block:
        try:
            pv_rows = conn.execute("""
                SELECT chapter, saw, heard, thoughts, feelings
                FROM protagonist_views WHERE chapter < ? ORDER BY chapter DESC LIMIT 3
            """, (chapter,)).fetchall()
            if pv_rows:
                lines = ["【主角视角·最近3章】"]
                for r in reversed(list(pv_rows)):
                    bit = "；".join(x for x in [
                        f"见：{_clip(r['saw'], 36)}" if r["saw"] else "",
                        f"闻：{_clip(r['heard'], 36)}" if r["heard"] else "",
                        f"想：{_clip(r['thoughts'], 36)}" if r["thoughts"] else "",
                        f"感：{_clip(r['feelings'], 36)}" if r["feelings"] else "",
                    ] if x)
                    if bit:
                        lines.append(f"  第{r['chapter']}章 {bit}")
                add("\n".join(lines))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    # 12) 历史相关片段：有 truth 已核验前情时不再贴旧正文片段。
    # 实测发现旧片段会把人物拉回上一章状态（第2章已修好表，第3章又照着旧片段重修一遍）。
    if beat and not _truth_block:
        terms = []
        for k in [beat.get("goal", ""), beat.get("conflict", ""), (plan or {}).get("ends_at", "")]:
            terms.extend(re.findall(r"[\u4e00-\u9fa5]{2,4}", k or ""))
        for n in (plan.get("characters") if plan else beat.get("characters")) or []:
            if isinstance(n, str) and n:
                terms.append(n)
        seen, rel_lines = set(), []
        for term in terms[:6]:
            if term in seen:
                continue
            seen.add(term)
            for hit in search_relevant(conn, term, limit=3, before_chapter=chapter):
                rel_lines.append(f"  第{hit['chapter']}章提到「{term}」：…{_clip(hit['snippet'], 80)}…")
        if rel_lines:
            add("【相关历史片段（保持一致）】\n" + "\n".join(rel_lines[:4]))

    # 13) 写法提醒（精简版：完整规则已在系统提示词里）
    try:
        from engine import length_guard as _lgc
        _wlo, _whi = _lgc.range_of(canon)            # 合格带 ±10%
        _wt_lo, _wt_hi = _lgc.target_of(canon)        # 目标带 ±5%
    except Exception:
        _wlo = int(canon.get("words_min") or canon.get("words_per") or 2000)
        _whi = int(canon.get("words_max") or canon.get("words_per") or 3000)
        if _whi < _wlo:
            _wlo, _whi = _whi, _wlo
        _wt_lo, _wt_hi = _wlo, _whi
    add(f"""【写法（细则见系统提示词）】
- 主角不知道的事不能写；读者知道而主角不知道的，才是信息差
- 章末停在任务单"章末停在哪"那句话上
- 本章字数目标 {_wt_lo}-{_wt_hi} 字（落在 {_wlo}-{_whi} 字内都算合格）""")

    out = "\n\n".join(parts)
    cap = int(budget * 1.35)
    return out if len(out) <= cap else out[:cap]