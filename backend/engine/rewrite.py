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


def add_dialogue_scene(project: str, draft: str, *, canon: dict | None = None,
                       max_add_chars: int = 320, forbidden_words: str = "") -> dict:
    """对话占比过低时，只在原文中插入一小段对话戏，不改写/不删除原文任何段落。

    这是“局部补对话”，不是整章重写：模型只能返回插入位置和新段落，原有段落由代码原样保留并拼回。
    返回 {"ok","changed","draft","added_chars","ratio_before","ratio_after","log","reason"}。
    """
    draft = draft or ""
    if not draft.strip():
        return {"ok": False, "changed": False, "draft": draft, "reason": "正文为空"}
    max_add_chars = max(0, min(int(max_add_chars or 0), 420))
    if max_add_chars < 90:
        return {"ok": True, "changed": False, "draft": draft, "reason": "字数余量不足 90 字，跳过补对话"}
    paras = _split(draft)
    nonempty_idx = [i for i, p in enumerate(paras) if p.strip()]
    if not nonempty_idx:
        return {"ok": False, "changed": False, "draft": draft, "reason": "没有可插入的段落"}
    before = style_profile.measure(draft)
    ratio_before = float(before.get("dialog_ratio") or 0)
    canon = canon if isinstance(canon, dict) else {}
    listing = []
    for i in nonempty_idx:
        listing.append(f"[{i}] {paras[i].strip()[:240]}")
    prompt = f"""你是网络小说编辑。下面这章对话戏明显偏少。请在完全保留原文的前提下，在合适位置【插入】一小段两人对话戏；不改写、不删除原文任何段落。

【硬要求】
- 只输出插入的新段落，不要重写原文；
- after_para 表示插在编号为几的段落之后（编号从 0 开始，取上面列出的编号之一）；插在第一段前填 -1；
- 新内容 2–4 段，总字数 150–{max_add_chars} 字，至少 3 个来言去语回合；
- 用对话推进当前场景的冲突、交易或信息透露；只能使用正文中已出现的人物、地点、物件和称谓，不许新增人物、设定，拿不准的家具/器皿/道具用泛指（桌面、柜子、门边、口袋），禁止新造具体物件名，不许改写已发生事件；
- 不许用引号只写规则、标语或拟声词充数，不要旁白总结；
- 对话戏要有完整的来言去语和收束，最后落回人物动作或处境，不要留下没人接的话头；
- 插入不能造成前后矛盾，不能提前泄露后文答案。

【正文（段落编号｜原文）】
{chr(10).join(listing)[:5000]}

只输出 JSON：{{"after_para": 12, "paras": ["“……”", "“……”"]}}
不要解释。"""
    try:
        raw = llm.chat(messages=[{"role": "user", "content": prompt}],
                       temperature=0.75, max_tokens=900, role="reviewer", stage="dialogue_patch")
    except Exception as e:
        return {"ok": False, "changed": False, "draft": draft, "reason": "调用失败：" + str(e)[:80]}
    data = _oc.extract_json(raw) or {}
    if not isinstance(data, dict):
        return {"ok": False, "changed": False, "draft": draft, "reason": "模型没有返回 JSON"}
    try:
        after = int(data.get("after_para"))
    except Exception:
        return {"ok": False, "changed": False, "draft": draft, "reason": "after_para 无效"}
    if after != -1 and after not in nonempty_idx:
        return {"ok": False, "changed": False, "draft": draft, "reason": "after_para 不在段落编号内"}
    raw_new = data.get("paras")
    if isinstance(raw_new, str):
        raw_new = [raw_new]
    if not isinstance(raw_new, list):
        return {"ok": False, "changed": False, "draft": draft, "reason": "没有返回新段落"}
    new_paras = []
    for x in raw_new[:5]:
        t = str(x or "").strip().strip("\"")
        if t:
            new_paras.append(t)
    if not new_paras:
        return {"ok": False, "changed": False, "draft": draft, "reason": "新段落为空"}
    total_new = sum(len(x) for x in new_paras)
    if total_new < 60 or total_new > max_add_chars + 60:
        return {"ok": False, "changed": False, "draft": draft,
                "reason": f"新增字数不合要求（{total_new} 字，预算 {max_add_chars} 字）"}
    joined_new = "".join(new_paras)
    if joined_new.count("“") < 2 or joined_new.count("”") < 2:
        return {"ok": False, "changed": False, "draft": draft, "reason": "新内容对话引号太少，不算对话戏"}
    existing = set(p.strip() for p in paras if p.strip())
    if any(p in existing for p in new_paras):
        return {"ok": False, "changed": False, "draft": draft, "reason": "新段落与原文重复"}
    forbidden = [w.strip() for w in str(forbidden_words or "").split(",") if w.strip()]
    if any(w in joined_new for w in forbidden):
        return {"ok": False, "changed": False, "draft": draft, "reason": "新内容命中禁写词"}
    insert_at = 0 if after == -1 else after + 1
    new_draft = _join(paras[:insert_at] + new_paras + paras[insert_at:])
    after_m = style_profile.measure(new_draft)
    ratio_after = float(after_m.get("dialog_ratio") or 0)
    if ratio_after <= ratio_before + 0.01:
        return {"ok": False, "changed": False, "draft": draft,
                "reason": f"补完后对话占比未明显提升（{ratio_before*100:.1f}%→{ratio_after*100:.1f}%）"}
    return {"ok": True, "changed": True, "draft": new_draft,
            "added_chars": total_new, "ratio_before": round(ratio_before, 4),
            "ratio_after": round(ratio_after, 4), "after_para": after,
            "log": [{"after_para": after, "added_paras": len(new_paras), "added_chars": total_new}]}


def normalize(project: str, text: str, passes: int = 2) -> dict:
    """只做“保底排版”的机械规整，不再按平均句长/短句占比硬切。

    实测旧版为了追 33 字段均和短句占比，把完整叙述切成一地碎句（平均句长 17 字），
    读起来像分镜提纲。现在只处理真正影响阅读的极端情况：
    - 单句超过 70 字：在逗号处断开；
    - 单段超过 330 字：按句号拆成两段以上。
    正常段落和正常句子一个字不动。"""
    from engine import style_profile
    cur = text or ""
    log = []
    for _ in range(max(1, passes)):
        m = style_profile.measure(cur)
        changed = 0
        if (m.get("para_max") or 0) > 330:
            r = reflow(cur, 110.0)
            if r.get("changed"):
                cur = r["draft"]
                changed += 1
                log.append("断超长段")
        # 长句阈值放到 70 字：正常 20–40 字的句子不切，避免碎句化
        sents = style_profile._sentences(cur)
        if any(len(x) > 70 for x in sents):
            r2 = split_long(cur, 70, max_split=20)
            if r2.get("changed"):
                cur = r2["draft"]
                changed += 1
                log.append("断超长句")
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
