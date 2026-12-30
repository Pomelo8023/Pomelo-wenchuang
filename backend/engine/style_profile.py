# -*- coding: utf-8 -*-
"""风格指纹（style profile）

房子化的第一层：把"这本书的味道"变成一组可测量的数字。

- build()：从成品里打分最高的若干章统计出目标值，存 story/state/style.json
- prompt_block()：写作前把数字当硬约束喂给模型（模型换了，数字不变）
- measure()：量一篇草稿
- score()：草稿达标度打分，并给出"该改哪一类"的定向建议

它不判断"好不好看"，只判断"像不像这本书"。
好不好看交给 39 维审计和判官。
"""
import json
import re
import sqlite3
from pathlib import Path

from config import get_project_db, get_project_dir
import diagnostics as _diag

# 口癖词：最容易被模型当成"文学性"的填充词
CLICHE = [
    "缓缓", "淡淡", "微微", "轻轻", "瞬间", "仿佛", "似乎", "不由得", "竟然",
    "顿时", "猛地", "冷笑", "嘴角勾起", "嘴角微微上扬", "瞳孔骤缩", "瞳孔微缩",
    "眼底闪过", "空气凝固", "倒吸一口凉气", "脸色一变", "心中一凛",
]
INNER = ["心中", "心里", "意识到", "想到", "感觉", "暗自", "思绪", "念头", "记忆里"]
SIMILE = ["像", "如同", "仿佛", "似的"]

# 风格目标的绝对合理区间：指纹是从书里已经写出来的章节统计出来的，
# 如果第一章的稿子本身有毛病（例如换了个爱写长段的模型，段均 180 字、短句占比 1.5%），
# 照原生数字喂给下一章等于把毛病锁死成标准。这里给所有模型统一兜底：
# 段落均长最多 110、短句占比至少 10%（与成品验收"均段≤110、最长≤380"口径一致）。
_TARGET_LIMITS = {
    "sent_avg": (8.0, 26.0),
    "short_ratio": (0.10, 0.45),
    "long_ratio": (0.0, 0.45),
    "para_avg": (30.0, 110.0),
    "dialog_ratio": (0.12, 0.55),
    "cliche_per_k": (0.0, 8.0),
    "inner_per_k": (0.0, 4.0),
    "simile_per_k": (0.0, 4.0),
}


def sane_target(t: dict) -> dict:
    """把风格目标夹进合理区间（不改文件，只在提示词/打分时用）。"""
    out = dict(t or {})
    for k, (lo, hi) in _TARGET_LIMITS.items():
        if k in out:
            try:
                v = float(out[k])
            except (TypeError, ValueError):
                continue
            out[k] = round(max(lo, min(hi, v)), 3)
    return out


def _path(project: str) -> Path:
    d = Path(get_project_dir(project)) / "story" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d / "style.json"


def _sentences(text: str) -> list:
    parts = re.split(r"(?<=[。！？…])", text or "")
    return [p.strip() for p in parts if len(p.strip()) >= 2]


def measure(text: str) -> dict:
    """量一段正文，返回原始指标"""
    text = text or ""
    n = max(1, len(re.sub(r"\s", "", text)))  # 只数可见字，断段加的空行不算字
    sents = _sentences(text)
    if not sents:
        return {"chars": len(re.sub(r"\s", "", text)), "sents": 0, "sent_avg": 0.0,
                "short_ratio": 0.0, "long_ratio": 0.0, "para_avg": 0.0, "para_max": 0,
                "dialog_ratio": 0.0, "dialog_para_ratio": 0.0, "cliche_per_k": 0.0,
                "inner_per_k": 0.0, "simile_per_k": 0.0}
    L = [len(s) for s in sents] or [0]
    paras = [p for p in text.split("\n") if p.strip()]
    PL = [len(p) for p in paras] or [0]
    npar = max(1, len(paras))
    dialog_paras = [p for p in paras if "“" in p or p.strip().startswith(("\"", "「"))]
    # 只数引号里的字，别把整段叙述算成对话
    quoted = re.findall(r"“([^”]{0,400})”|「([^」]{0,400})」|\"([^\"]{0,400})\"", text)
    dialogue_chars = sum(len(a or b or c) for a, b, c in quoted)
    cliche = sum(text.count(w) for w in CLICHE)
    inner = sum(text.count(w) for w in INNER)
    simile = sum(text.count(w) for w in SIMILE)
    return {
        "chars": len(re.sub(r"\s", "", text)),
        "sents": len(sents),
        "sent_avg": round(sum(L) / len(L), 1),
        "short_ratio": round(sum(1 for x in L if x <= 8) / len(L), 3),
        "long_ratio": round(sum(1 for x in L if x > 25) / len(L), 3),
        "para_avg": round(sum(PL) / len(PL), 1),
        "para_max": max(PL),
        "dialog_ratio": round(dialogue_chars / n, 3),
        "dialog_para_ratio": round(len(dialog_paras) / npar, 3),
        "cliche_per_k": round(cliche / n * 1000, 2),
        "inner_per_k": round(inner / n * 1000, 2),
        "simile_per_k": round(simile / n * 1000, 2),
    }


def build(project: str, top_n: int = 8) -> dict:
    """从成品的高分章里统计目标值 + 正常波动区间（按章统计，不是按全书平均）"""
    db = Path(get_project_db(project))
    rows = []
    if db.exists():
        try:
            conn = sqlite3.connect(str(db))
            cur = conn.execute(
                "SELECT chapter, content, review_score FROM chapters "
                "WHERE content IS NOT NULL AND length(content) > 300 "
                "ORDER BY COALESCE(review_score, 0) DESC, chapter DESC"
            )
            rows = cur.fetchall()
            conn.close()
        except Exception:
            rows = []
    if not rows:
        return {"ok": False, "error": "没有可统计的成品章节"}

    picked = rows[:max(3, top_n)]
    text = "\n".join(r[1] for r in picked)
    m = measure(text)
    scores = [r[2] for r in picked if r[2] is not None]
    per_ch = [measure(r[1]) for r in rows if r[1]]

    import statistics as _st
    target, bounds = {}, {}
    keys = ["sent_avg", "short_ratio", "long_ratio", "para_avg", "dialog_ratio",
            "cliche_per_k", "inner_per_k", "simile_per_k"]
    for k in keys:
        target[k] = m[k]
        vals = [d[k] for d in per_ch if isinstance(d.get(k), (int, float))]
        if len(vals) < 3:
            continue
        # 区间语义：这本书自己 80% 的章落在哪（10%–90% 分位），再给一点余量
        sv = sorted(vals)

        def _q(p):
            i = min(len(sv) - 1, max(0, int(round(p * (len(sv) - 1)))))
            return sv[i]
        # 5%–95%：既排除离群章，又不把合法的长段/多对话章节判死
        lo, hi = _q(0.05), _q(0.95)
        if k == "long_ratio":
            # 上限别写成 0.6 这种形同虚设的数：按本书自身的 p90 收紧
            bounds[k] = [0.0, round(min(0.5, max(hi * 1.3 + 0.02, m[k] * 1.6 + 0.02)), 3)]
        elif k in ("cliche_per_k", "inner_per_k", "simile_per_k"):
            bounds[k] = [0.0, round(max(hi * 1.15 + 0.1, m[k] * 1.4), 3)]
        elif k in ("short_ratio", "dialog_ratio"):
            bounds[k] = [round(max(0.0, lo - 0.04), 3), round(min(0.95, hi + 0.06), 3)]
        elif k == "para_avg":
            # 段长给 10% 余量：成品里的长段章节不该被机械切碎
            bounds[k] = [round(max(1.0, lo - 3.0), 1), round(hi * 1.15 + 4.0, 1)]
        else:
            bounds[k] = [round(max(1.0, lo - 2.5), 1), round(hi + 3.0, 1)]
        # 同 sane_target：段落均长的正常区间上限不得突破 110 字
        if k == "para_avg" and bounds[k][1] > 110.0:
            bounds[k] = [min(bounds[k][0], 110.0), 110.0]
    target = sane_target(target)

    data = {
        "enabled": True,
        "built_from": {"chapters": [r[0] for r in picked], "chars": m["chars"],
                       "avg_score": round(sum(scores) / len(scores), 2) if scores else None},
        "target": target,
        "bounds": bounds,
        "raw": m,
        "budget": load(project).get("budget") or [],
        "at": __import__("time").strftime("%Y-%m-%d %H:%M"),
    }
    _path(project).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, **data}


def load(project: str) -> dict:
    p = _path(project)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return {"enabled": True, "target": {}, "built_from": {}}


def ensure(project: str) -> dict:
    data = load(project)
    if data.get("target"):
        return data
    if build(project).get("ok"):
        data = load(project)
    return data


def prompt_block(project: str, max_chars: int = 900) -> str:
    """写作前的数值硬约束。这是全房子最"抗换模型"的一段。"""
    data = ensure(project)
    if not data.get("enabled") or not data.get("target"):
        return ""
    t = sane_target(data["target"])
    para_max = max(60, min(int(t["para_avg"] * 3), 330))
    p_lo = max(12, t["para_avg"] - 8)
    p_hi = min(110, t["para_avg"] + 8)
    lines = [
        "【风格指纹·硬指标·必须按数字写，不按你的习惯写】",
        f"1. 平均句长 {max(8, t['sent_avg'] - 2):.0f}–{t['sent_avg'] + 2:.0f} 字；中位句长约 {t['sent_avg']:.0f} 字；不要连写三句一样长。",
        f"2. 8 字以内短句只作节奏点缀（参考占比 {max(5, t['short_ratio'] * 100 - 6):.0f}%–{t['short_ratio'] * 100 + 8:.0f}%），不要为凑占比把完整叙述切碎。",
        f"3. 25 字以上的长句不超过 {max(8, t['long_ratio'] * 100 + 4):.0f}%，超了就拆成两句。",
        f"4. 段落平均 {p_lo:.0f}–{p_hi:.0f} 字（上限 110 字），单段不要超过 {para_max} 字。",
        f"5. 对话要占全篇 {max(12, t['dialog_ratio'] * 100 - 7):.0f}%–{t['dialog_ratio'] * 100 + 7:.0f}% 的字数；按 2000 字算，全章至少 {max(8, int(max(12, t['dialog_ratio'] * 100 - 7) / 100 * 2000 / 22))} 句、不要超过 {max(12, int((t['dialog_ratio'] * 100 + 7) / 100 * 2000 / 22))} 句，用对话推进冲突和信息，不许整章只有叙述、也不许整章聊天。",
        f"6. 口癖词（缓缓/淡淡/微微/仿佛/似乎/竟然/顿时/猛地…）每千字不超过 {max(0.6, t['cliche_per_k'] * 1.5 + 0.3):.1f} 次。",
        f"7. 心理词（心中/意识到/感觉/暗自…）每千字不超过 {max(0.3, t['inner_per_k'] * 1.6 + 0.2):.1f} 次，情绪用动作和物件写。",
        f"8. 比喻词（像/如同/仿佛）每千字不超过 {max(1.0, t['simile_per_k'] * 1.5 + 0.3):.1f} 次。",
        "写完先自查这 8 条，超标的句子当场改掉，再交稿。",
    ]
    base = "\n".join(lines)
    # 承上预算必须完整带上，不能被总长截断（以前和基础 8 条拼在一起截 900 字，预算有可能被切掉）
    _bb = budget_block(project)
    if _bb:
        room = max(200, max_chars - len(_bb))
        return base[:room] + "\n" + _bb
    return base[:max_chars]


def add_budget(project: str, chapter: int, fails: list) -> dict:
    """把本章够不到的偏差记成下一章的写作预算（只留最近 3 条）"""
    p = _path(project)
    data = load(project)
    items = data.get("budget") or []
    notes = []
    for f in fails or []:
        k = f.get("key")
        if k not in ("dialog_ratio", "para_avg", "short_ratio", "sent_avg", "scene_flow", "conflict_resolution"):
            continue
        if k in ("scene_flow", "conflict_resolution"):
            notes.append({"key": k, "label": f.get("label"), "text": f.get("text") or ""})
        else:
            notes.append({"key": k, "label": f.get("label"), "actual": f.get("actual"),
                          "target": f.get("target")})
    if notes:
        items.append({"chapter": chapter, "notes": notes})
        data["budget"] = items[-3:]
        data["target"] = data.get("target") or {}
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def add_structure_budget(project: str, chapter: int, text: str) -> dict:
    """结构项（场与场衔接 / 冲突收场）没过：不做 1–2 段空转修改，直接记成下一章写前硬约束。"""
    p = _path(project)
    data = load(project)
    items = data.get("budget") or []
    text = str(text or "").strip()
    if not text:
        return data
    items.append({"chapter": chapter, "notes": [{"key": "structure", "text": text}]})
    data["budget"] = items[-3:]
    data["target"] = data.get("target") or {}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def budget_block(project: str) -> str:
    """上一章的结构性偏差 → 这一章开写前的硬约束（目标一律先过 sane_target）"""
    data = load(project)
    items = data.get("budget") or []
    if not items:
        return ""
    last = items[-1]
    st = sane_target(data.get("target") or {})
    parts = []
    for n in last.get("notes") or []:
        if n.get("key") == "structure" and n.get("text"):
            parts.append(str(n["text"]))
            continue
        a = n.get("actual")
        key = n.get("key")
        t = st.get(key)
        if t is None:
            t = n.get("target")
        if a is None or t is None:
            continue
        try:
            a, t = float(a), float(t)
        except (TypeError, ValueError):
            continue
        if key == "para_avg":
            aim = int(min(t, 110))
            parts.append(f"上一章段落均长 {a:.0f} 字（目标 {aim} 字，上限 110 字）：这一章每段控制在 {aim} 字以内、单段不超过 {min(330, aim * 3)} 字，一段只说一件事，超过就拆段")
        elif key == "short_ratio":
            aim = max(0.10, t)
            if a < aim:
                parts.append(f"上一章短句占比 {a*100:.0f}%（目标 {aim*100:.0f}%）：这一章把 4–8 字短句占比提到 {aim*100:.0f}% 以上，动作、对峙、收尾处先拆短句")
            else:
                parts.append(f"上一章短句占比 {a*100:.0f}%（目标 {aim*100:.0f}%）：这一章把短句占比压到 {aim*100:.0f}% 左右，别通篇碎句")
        elif key == "sent_avg":
            if a > t:
                parts.append(f"上一章平均句长 {a:.0f} 字（目标 {t:.0f} 字）：这一章把句子写短，平均句长压到 {t:.0f} 字以内，超过 25 字的句子在逗号处断开")
            else:
                parts.append(f"上一章平均句长 {a:.0f} 字（目标 {t:.0f} 字）：句子偏碎，把连续短句合并成带动作的完整句，平均句长提到 {t:.0f} 字左右")
        elif key == "dialog_ratio":
            if a < t:
                parts.append(f"上一章对话占比 {a*100:.0f}%（目标 {t*100:.0f}%）：这一章把对话提到 {min(t*100+6, 60):.0f}% 左右，至少两场戏用两人对话推进")
            else:
                parts.append(f"上一章对话占比 {a*100:.0f}%（目标 {t*100:.0f}%）：这一章对话控制在 {max(8, t*100-6):.0f}% 以内，至少两场戏不许出现对话，只用动作和物件推进")
    if not parts:
        return ""
    return "【承上预算·第%s章遗留·本章硬约束】%s" % (last.get("chapter"), "；".join(parts))


def _metric_rows(target: dict, m: dict, bounds: dict = None) -> list:
    """逐项对比，返回 [(key, 中文名, 实测, 目标, 是否达标, 修复建议)]；优先用按章统计出的正常区间"""
    bounds = bounds or {}
    t = target
    rows = []
    # 平均句长
    lo_b, hi_b = bounds.get("sent_avg") or (t["sent_avg"] - max(2.0, t["sent_avg"] * 0.15),
                                           t["sent_avg"] + max(2.0, t["sent_avg"] * 0.15))
    lo_b, hi_b = min(lo_b, t["sent_avg"]), max(hi_b, t["sent_avg"])
    ok = lo_b <= m["sent_avg"] <= hi_b
    hint = ""
    if m["sent_avg"] > hi_b:
        hint = "句子偏长：把超过 25 字的长句拆开，冲突处插 4–8 字短句"
    elif m["sent_avg"] < lo_b:
        hint = "句子碎得太狠：把连续短句合并成一句带动作的长句，别通篇电报体"
    rows.append(("sent_avg", "平均句长", m["sent_avg"], t["sent_avg"], ok, hint))

    lo, hi = bounds.get("short_ratio") or (max(0.03, t["short_ratio"] - 0.09), t["short_ratio"] + 0.12)
    lo, hi = max(0.05, lo), min(0.45, hi)
    ok = lo <= m["short_ratio"] <= hi
    rows.append(("short_ratio", "短句占比", m["short_ratio"], t["short_ratio"], ok,
                 "" if ok else ("短句太少：在动作/对峙/收尾处加 4–8 字短句" if m["short_ratio"] < lo
                                else "短句太多：合并一些碎句，否则像流水账")))

    cap = (bounds.get("long_ratio") or [0, t["long_ratio"] * 1.6 + 0.04])[1]
    ok = m["long_ratio"] <= cap
    rows.append(("long_ratio", "超长句占比", m["long_ratio"], t["long_ratio"], ok,
                 "" if ok else "长句太多：每个 >25 字的句子在逗号处断成两句"))

    lo, hi = bounds.get("para_avg") or (t["para_avg"] - max(8, t["para_avg"] * 0.3),
                                        t["para_avg"] + max(8, t["para_avg"] * 0.3))
    # 段落均长只卡"太长"：绝对上限 110 字（与成品验收同口径）；段落比目标短不算毛病，
    # 只有碎到 30 字以下才提示。否则模型写得短也会被判风格不达标、还被预算催着写长段。
    hi = min(hi, 110.0)
    lo = min(lo, 30.0)
    ok = lo <= m["para_avg"] <= hi
    rows.append(("para_avg", "段落均长", m["para_avg"], t["para_avg"], ok,
                 "" if ok else ("段落太长：单段压到三行以内，一段只说一件事" if m["para_avg"] > hi
                                else "段落太碎：把同场景的碎段并成一段")))

    lo, hi = bounds.get("dialog_ratio") or (max(0.05, t["dialog_ratio"] - 0.09), t["dialog_ratio"] + 0.14)
    ok = lo <= m["dialog_ratio"] <= hi
    rows.append(("dialog_ratio", "对话占比", m["dialog_ratio"], t["dialog_ratio"], ok,
                 "" if ok else ("对话太少：把一段解释性叙述改成两人对话" if m["dialog_ratio"] < lo
                                else "对话太多：加回动作和环境，别整章聊天")))

    for key, label, name in (("cliche_per_k", "口癖密度", "口癖词"),
                             ("inner_per_k", "心理词密度", "心理词"),
                             ("simile_per_k", "比喻密度", "比喻")):
        cap = (bounds.get(key) or [0, t[key] * 1.5 + 0.4])[1]
        ok = m[key] <= cap
        rows.append((key, label, m[key], t[key], ok,
                     "" if ok else f"{name}超标：把抽象的{name}换成具体动作或物件"))
    return rows


def score(project: str, text: str) -> dict:
    """草稿达标度：0-100，并给出定向修复清单"""
    data = load(project)
    target = sane_target(data.get("target") or {})
    if not target:
        return {"ok": False, "score": None, "fails": [], "metrics": []}
    m = measure(text or "")
    rows = _metric_rows(target, m, data.get("bounds"))
    weights = {"sent_avg": 14, "short_ratio": 12, "long_ratio": 12, "para_avg": 10,
               "dialog_ratio": 16, "cliche_per_k": 14, "inner_per_k": 12, "simile_per_k": 10}
    got = 0
    total = 0
    detail = []
    for key, label, actual, tgt, ok, hint in rows:
        w = weights.get(key, 10)
        total += w
        if ok:
            got += w
        detail.append({"key": key, "label": label, "actual": actual, "target": tgt,
                       "ok": ok, "hint": hint})
    fails = [d for d in detail if not d["ok"]]
    return {
        "ok": True,
        "score": round(got / max(1, total) * 100),
        "measured": m,
        "fails": fails,
        "metrics": detail,
    }
