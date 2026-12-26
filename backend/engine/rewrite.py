# -*- coding: utf-8 -*-
"""定向重写（targeted rewrite）

房子化的第五层：不要"整章重来"。

整章重写的问题：贵、慢、会把本来对的地方改坏、还会让字数失控。
这里只做一件事：指纹没达标时，找出"问题最集中的那 1–3 段"，
让模型只重写那几段（明确要求不改事实、不改人物、不改对话内容），
再原位拼回去。
"""
import re

from engine import llm, style_profile, output_contract as _oc

MAX_PARAS = 3

PROMPT = """你是文字修理工。下面给你一段小说正文，和一条具体的修改要求。
只改文字写法，不许改任何事实、人物、地点、对话内容、情节顺序。
输出只输出改写后的这一段正文，不要解释、不要标题、不要引号包裹。

【修改要求】{hint}

【这一段原文】
{para}
"""


def _split(draft: str) -> list:
    return [p for p in re.split(r"\n+", draft or "")]


def _join(paras: list) -> str:
    return "\n\n".join(p.strip() for p in paras if p.strip())


def _cliche_count(p: str) -> int:
    return sum(p.count(w) for w in style_profile.CLICHE)


def _inner_count(p: str) -> int:
    return sum(p.count(w) for w in style_profile.INNER)


def _long_sent_count(p: str) -> int:
    return sum(1 for s in style_profile._sentences(p) if len(s) > 25)


def _short_sent_count(p: str) -> int:
    return sum(1 for s in style_profile._sentences(p) if len(s) <= 8)


def pick_paragraphs(draft: str, fails: list, limit: int = MAX_PARAS) -> list:
    """按未达标项挑出问题段落，返回 [(index, 段落, 修改要求)]
    方向很重要：对话太少要"加对话"，对话太多要"把对话改成动作"，别一律往一个方向改。"""
    paras = _split(draft)
    fmap = {f.get("key"): f for f in fails if f.get("key")}
    plan = []  # [(hint, keyfunc, n)]

    f = fmap.get("long_ratio") or fmap.get("sent_avg")
    if f:
        plan.append((f.get("hint") or "把超长句拆开",
                     lambda p: _long_sent_count(p) * 100 + len(p), 1))
    f = fmap.get("cliche_per_k")
    if f:
        plan.append((f.get("hint"), lambda p: _cliche_count(p) * 100 + len(p), 1))
    f = fmap.get("inner_per_k")
    if f:
        plan.append((f.get("hint"), lambda p: _inner_count(p) * 100 + len(p), 1))

    f = fmap.get("para_avg")
    if f:
        too_long = (f.get("actual") or 0) > (f.get("target") or 0)
        if too_long:
            plan.append((f.get("hint"), lambda p: len(p), 2))
        else:
            plan.append((f.get("hint") + "；把相邻的短段合成一段，不要改成一句",
                         lambda p: -len(p), 2))

    f = fmap.get("dialog_ratio")
    if f:
        too_little = (f.get("actual") or 0) < (f.get("target") or 0)
        if too_little:
            plan.append((f.get("hint") + "；改成两个人当面对话，信息一个字不能少，不许加新情节",
                         lambda p: -p.count("“") * 100 - len(p), 2))
        else:
            plan.append((f.get("hint") + "；把这一段里的一部分台词改成动作和神态，信息不能删",
                         lambda p: p.count("“") * 100 + len(p), 2))

    f = fmap.get("short_ratio")
    if f:
        too_many = (f.get("actual") or 0) > (f.get("target") or 0)
        if too_many:
            plan.append((f.get("hint") + "；把这段里连续的短句并成一两句带动作的长句",
                         lambda p: _short_sent_count(p) * 100 + len(p), 1))
        else:
            plan.append((f.get("hint"), lambda p: len(p), 1))

    f = fmap.get("simile_per_k")
    if f:
        plan.append((f.get("hint"), lambda p: p.count("像") * 100 + len(p), 1))

    chosen, used = [], set()
    for hint, keyfunc, n in plan:
        if not hint or len(chosen) >= limit:
            continue
        ranked = sorted(range(len(paras)), key=lambda i: keyfunc(paras[i]), reverse=True)
        taken = 0
        for i in ranked:
            if len(chosen) >= limit or taken >= n:
                break
            if i in used or len(paras[i].strip()) < 25:
                continue
            chosen.append((i, paras[i].strip(), hint))
            used.add(i)
            taken += 1
    return chosen


_OPENQ = "“‘「『"
_CLOSEQ = "”’」』"


def _depth_map(s: str) -> list:
    """每个位置的引号深度（0 = 在引号外面）"""
    depth, out = 0, []
    for ch in s:
        if ch in _OPENQ:
            depth += 1
        elif ch in _CLOSEQ:
            depth = max(0, depth - 1)
        out.append(depth)
    return out


def _pieces(p: str) -> list:
    """按句末标点切片，但绝不在引号里面下刀（对话句整体保留）"""
    out, buf, depth, n = [], "", 0, len(p)
    for i, ch in enumerate(p):
        buf += ch
        if ch in _OPENQ:
            depth += 1
        elif ch in _CLOSEQ:
            depth = max(0, depth - 1)
            if depth == 0:
                out.append(buf); buf = ""
        elif ch in "。！？…" and depth == 0:
            nxt = p[i + 1] if i + 1 < n else ""
            if nxt in _CLOSEQ:   # 等闭引号一起收尾
                continue
            out.append(buf); buf = ""
    if buf.strip():
        out.append(buf)
    return [x for x in out if x.strip()]


def split_long(draft: str, cap: int = 30, max_split: int = 80) -> dict:
    """机械断句：把超长句在逗号处切成两句（逗号改句号），一个字不改、不加内容。
    引号里的句子不动，避免把台词切碎。"""
    text = draft or ""
    out, changed = [], 0
    for s in _pieces(text):
        if len(s) <= cap or changed >= max_split:
            out.append(s)
            continue
        buf, guard = s, 0
        while len(buf) > cap and guard < 1:
            guard += 1
            dm = _depth_map(buf)
            marks = [i for i, ch in enumerate(buf) if ch == "，" and dm[i] == 0]
            if not marks:
                for w in ("；", "：", "然后", "但是", "可是", "所以", "而且", "于是", "接着"):
                    j = buf.find(w, 1)
                    while j > 0:
                        if dm[j] == 0:
                            marks.append(j)
                            break
                        j = buf.find(w, j + 1)
            if not marks:
                break
            cut = min(marks, key=lambda i: abs(i - cap * 0.9))
            buf = buf[:cut] + "。" + buf[cut + 1:]
            changed += 1
        out.append(buf)
    return {"ok": True, "changed": changed, "draft": "".join(out)}


def reflow(draft: str, target_avg: float = 33, cap_ratio: float = 1.35) -> dict:
    """机械断段：不改一个字，只把过长的段落按句号切开（引号内的对话不切）。"""
    cap = max(46, int(target_avg * cap_ratio))
    out, changed = [], 0
    for p in _split(draft):
        p = p.strip()
        if not p:
            continue
        if len(p) <= cap:
            out.append(p)
            continue
        pieces = _pieces(p)
        if len(pieces) <= 1:
            out.append(p)
            continue
        buf = ""
        for s in pieces:
            if buf and len(buf) + len(s) > cap:
                out.append(buf)
                buf = s
            else:
                buf += s
        if buf:
            out.append(buf)
        changed += 1
    return {"ok": True, "changed": changed, "draft": _join(out)}


def repair_issue(project: str, draft: str, issue: str, limit: int = 2) -> dict:
    """评审/批评者给了一条具体意见：只挑问题最集中的 1–limit 段做局部改写，不整章重来。
    模型自己判断改哪几段、直接给改写后的整段；校验长度比例（0.6–1.5 倍）防丢内容/写飞。
    返回 {"ok","changed","draft","log"}；无法靠局部改解决时 changed=0、原稿不动。"""
    issue = (issue or "").strip()
    if not draft or not issue:
        return {"ok": True, "changed": 0, "draft": draft, "log": []}
    paras = _split(draft)
    listing = [f"[{i}] {p.strip()[:400]}" for i, p in enumerate(paras) if p.strip()]
    prompt = f"""你是小说编辑，只做局部文字修改。下面是一章正文的段落清单（编号｜正文），以及一条评审意见。

【评审意见】
{issue[:400]}

【段落清单】
{chr(10).join(listing[:60])}

要求：
- 只挑出问题最集中的 1–{limit} 个段落来改，其余段落不要动；
- 每段只能基于原文局部修改：不许改事实、人物名、地点、时间、对话信息、剧情顺序；不许加新情节/新人物/新设定；
- 改写后每段长度控制在原文的 0.7–1.4 倍；
- 如果问题是重复段落/多余段落（例如角色已经离场又重复出现），允许删除 1 段：该段返回 {{"index":该段编号,"new":"","delete":true}}；删完必须保证前后连贯，不许删关键剧情/关键物件交接；
- 如果这条意见无法靠改 1–{limit} 段解决（例如结构问题、需要新增场景），返回空数组。
只输出 JSON：{{"paras":[{{"index":段落编号,"new":"改写后的整段正文"}}]}}
不要解释。"""
    try:
        raw = llm.chat(messages=[{"role": "user", "content": prompt}],
                      temperature=0.4, max_tokens=2200, role="reviewer")
    except Exception as e:
        return {"ok": False, "changed": 0, "draft": draft, "log": [{"error": str(e)[:80]}]}
    data = _oc.extract_json(raw) or {}
    items = data.get("paras") if isinstance(data, dict) else None
    log, changed = [], 0
    for it in (items or [])[:limit]:
        if not isinstance(it, dict):
            continue
        try:
            idx = int(it.get("index"))
        except Exception:
            continue
        _raw_new = str(it.get("new") or "").strip().strip("“”\"")
        _del = (it.get("delete") is True or str(it.get("delete", "")).lower() in ("true", "1")
                or _raw_new in ("删除", "删", "[删除]"))
        newp = "" if _del else _raw_new
        if idx < 0 or idx >= len(paras):
            log.append({"index": idx, "skipped": "编号越界"})
            continue
        oldp = paras[idx].strip()
        if not oldp or newp == oldp:
            continue
        if newp and (len(newp) < len(oldp) * 0.6 or len(newp) > len(oldp) * 1.5):
            log.append({"index": idx, "skipped": "长度异常", "before": len(oldp), "after": len(newp)})
            continue
        paras[idx] = newp
        changed += 1
        log.append({"index": idx, "before": len(oldp), "after": len(newp)})
    return {"ok": True, "changed": changed, "draft": _join(paras) if changed else draft, "log": log}


def repair_batch(project: str, draft: str, plan: dict, *, forbid_terms: list | None = None,
                 max_paras: int = 6) -> dict:
    """一次性局部修复：把状态归属/跨章衔接/禁写词/套话/文风问题合并成一次模型调用。

    plan 由 chapter_pipeline.build_repair_plan() 生成：
      {"issues":[{"index":10,"instruction":"..."}], "global_notes":[...], "contract":"..."}
    只把命中的段落发给模型（有全局文风提示但无命中段时才给压缩段落清单），
    返回 {"ok","changed","draft","log","indices"}；任何一段长度异常或改写后仍含禁写词都不采用该段。
    """
    plan = plan if isinstance(plan, dict) else {}
    issues = [x for x in (plan.get("issues") or []) if isinstance(x, dict)]
    notes = [str(x) for x in (plan.get("global_notes") or []) if str(x).strip()]
    if not draft or (not issues and not notes):
        return {"ok": True, "changed": 0, "draft": draft, "log": [], "indices": []}
    paras = _split(draft)
    allowed = []
    for it in issues:
        try:
            idx = int(it.get("index"))
        except Exception:
            continue
        if 0 <= idx < len(paras) and idx not in allowed:
            allowed.append(idx)
    compact_all = False
    if not allowed:
        # 只有全局文风提示（无明确命中段）：给模型一份压缩段落清单，让它自己挑 1–3 段
        compact_all = True
        allowed = list(range(len(paras)))
    hit_listing, compact_listing = [], []
    for i in allowed[:max(24, max_paras)]:
        para = (paras[i] or "").strip()
        if not para:
            continue
        hit_listing.append(f"[{i}] {para[:1400]}")
        compact_listing.append(f"[{i}] {para[:90]}")
    issue_lines = []
    for n, it in enumerate(issues, 1):
        issue_lines.append(f"{n}. 第[{it.get('index')}]段：{str(it.get('instruction') or '')[:220]}")
    allow_text = ("只允许修改上面【问题清单】点名的段落；其他段落一个字都不要动。"
                  if not compact_all else "只允许挑 1–3 个确实有问题的段落来改，其他段落不要动。")
    prompt = f"""你是小说编辑，只做一次批量局部修改。必须把下面列出的问题一次改完，不要漏项。

【本章合同（改的时候不许违背）】
{str(plan.get("contract") or "")[:600]}

【问题清单（按段落合并）】
{chr(10).join(issue_lines) or "无明确命中段，按补充要求和文风问题自己挑 1–3 段。"}

【补充要求（能顺手处理就处理，不要另开新段）】
{chr(10).join("- " + x[:240] for x in notes[:6]) or "无"}

【待改段落（编号｜原文）】
{chr(10).join(hit_listing if not compact_all else compact_listing[:60])}

硬要求：
- {allow_text}
- 只改文字表达：不许改人物名、地点、时间、事件结果、对话信息、剧情顺序；不许新增人物/设定/情节；
- 改写后每段长度控制在原文的 0.6–1.5 倍；
- 涉及物件归属/跨章衔接时，把后文改回与前文一致，或补一句合理的交接/过渡，不要凭空新增物件；
- 涉及禁写词/口癖/套话时必须真的删掉或换掉，不要原样保留；
- 如果某段确实不需要改，不要输出它。
只输出 JSON：{{"paras":[{{"index":段落编号,"new":"改写后的整段正文"}}]}}
不要解释。"""
    try:
        raw = llm.chat(messages=[{"role": "user", "content": prompt}],
                       temperature=0.35, max_tokens=3200, role="reviewer", stage="repair")
    except Exception as e:
        return {"ok": False, "changed": 0, "draft": draft, "log": [{"error": str(e)[:80]}], "indices": []}
    data = _oc.extract_json(raw) or {}
    items = data.get("paras") if isinstance(data, dict) else None
    forbid = [w for w in dict.fromkeys(forbid_terms or []) if w]
    log, changed, used = [], 0, []
    for it in (items or [])[:max_paras]:
        if not isinstance(it, dict):
            continue
        try:
            idx = int(it.get("index"))
        except Exception:
            continue
        if idx not in allowed:
            log.append({"index": idx, "skipped": "不在允许修改的命中段内"})
            continue
        oldp = (paras[idx] or "").strip()
        newp = str(it.get("new") or "").strip().strip("“”\"")
        if not oldp or not newp or newp == oldp:
            continue
        if len(newp) < len(oldp) * 0.6 or len(newp) > len(oldp) * 1.5:
            log.append({"index": idx, "skipped": "长度异常", "before": len(oldp), "after": len(newp)})
            continue
        if forbid and any(w in newp for w in forbid):
            log.append({"index": idx, "skipped": "改写后仍含禁写词"})
            continue
        paras[idx] = newp
        changed += 1
        used.append(idx)
        log.append({"index": idx, "before": len(oldp), "after": len(newp)})
    return {"ok": True, "changed": changed, "draft": _join(paras) if changed else draft,
            "log": log, "indices": used}


def normalize(project: str, text: str, passes: int = 2) -> dict:
    """按指纹未达标项做机械规整（断句/断段），最多跑两轮，返回新稿与过程"""
    from engine import style_profile
    cur = text or ""
    log = []
    for _ in range(max(1, passes)):
        rep = style_profile.score(project, cur)
        if not rep.get("ok"):
            break
        keys = {f.get("key") for f in (rep.get("fails") or [])}
        if not keys:
            break
        changed = 0
        # 先把超长句断开，再断段：多了句号，段落才有地方下刀
        if keys & {"sent_avg", "long_ratio"}:
            r = split_long(cur, 30)
            if r.get("changed"):
                cur = r["draft"]; changed += 1; log.append("断句")
        if "para_avg" in keys:
            rep2 = style_profile.score(project, cur)
            pf = next((f for f in rep2.get("fails", []) if f.get("key") == "para_avg"), None)
            if pf:
                r = reflow(cur, float(pf.get("target") or 33))
                if r.get("changed"):
                    cur = r["draft"]; changed += 1; log.append("断段")
                # 一整段只有一句长句时，reflow 无处下刀：先把这段的离谱长句砍开
                rep3 = style_profile.score(project, cur)
                if any(f.get("key") == "para_avg" for f in rep3.get("fails", [])):
                    r2 = split_long(cur, 48)
                    if r2.get("changed"):
                        cur = r2["draft"]; changed += 1; log.append("长句切点")
                        r3 = reflow(cur, float(pf.get("target") or 33))
                        if r3.get("changed"):
                            cur = r3["draft"]; log.append("断段2")
        if not changed:
            break
    return {"ok": True, "draft": cur, "log": log}

def worth_rewriting(fails: list) -> bool:
    """局部改 3 段能不能把指标拉回区间？
    拉不动就别烧 token、别把好段改坏——这种结构性偏差留给下一章的写作预算。"""
    for f in fails or []:
        k, a, t = f.get("key"), f.get("actual"), f.get("target")
        if a is None or t is None:
            continue
        if k == "dialog_ratio" and abs(a - t) > 0.18:
            return False
        if k == "para_avg" and abs(a - t) > 18:
            return False
        if k == "sent_avg" and abs(a - t) > 8:
            return False
        if k == "short_ratio" and abs(a - t) > 0.18:
            return False
    return True


def fix_name_typos(text: str, canon: dict = None, beat: dict = None) -> str:
    """确定性修正主角名笔误（不调模型、不改字数）。
    实测 Agnes 3.0 Flash 连续三稿把「李响」写成「李亮亮出」（响+亮出串字），
    读者/审计每次都点名却没人负责改，导致整章反复重写仍带同一个错。
    只处理两字主角名的常见串字变体；任务单人物表里真有的人名不动。"""
    if not text:
        return text
    canon = canon or {}
    pn = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
    if len(pn) != 2:
        return text
    known = {pn}
    for c in ((beat or {}).get("characters") or []):
        if isinstance(c, str) and c.strip():
            known.add(c.strip())
        elif isinstance(c, dict):
            n = str(c.get("name") or "").strip()
            if n:
                known.add(n)
    for c in (canon.get("characters") or []):
        if isinstance(c, str):
            n = c.strip()
        elif isinstance(c, dict):
            n = str(c.get("name") or "").strip()
        else:
            n = ""
        if n:
            known.add(n)
    # 只对"响"这类容易被后面的动词串错的字做定向变体表
    CONFUSABLE = {"响": ("亮", "想", "晌", "翔")}
    for ch in CONFUSABLE.get(pn[1], ()):
        bad = pn[0] + ch
        if bad in known:
            continue
        if bad in text:
            text = text.replace(bad, pn)
    return text


def fix_punct(text: str) -> str:
    """确定性修标点硬伤（不调模型、不改字数）：
    实测成品导出里出现“，，”这类重复标点，读者一眼出戏；只合并相邻重复的中文标点，
    保留省略号、破折号、叹号问号连用等正常写法。"""
    if not text:
        return text
    text = re.sub(r"，{2,}", "，", text)
    text = re.sub(r"、{2,}", "、", text)
    text = re.sub(r"；{2,}", "；", text)
    text = re.sub(r"：{2,}", "：", text)
    text = re.sub(r"。{2,}", "。", text)
    text = text.replace("。，", "。").replace("，。", "。")
    return text
