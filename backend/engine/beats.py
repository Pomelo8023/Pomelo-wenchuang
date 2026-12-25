# -*- coding: utf-8 -*-
"""节拍表（beats）

把"这一章要发生什么"从模型手里拿走，变成一张可以逐条验收的清单：

- 写之前：把 beat / scenes 展开成 3–5 条节拍，明确写进 prompt（按顺序落实）
- 写之后：逐条检查人物是否真的出场、关键道具/地点是否真的出现
- 没落实的节拍直接进问题清单，而不是等读者发现

这样不同模型写出来的骨架是同一副，差别只剩句子层面。
"""
import re

CJK = re.compile(r"[\u4e00-\u9fa5]{2,}")


def _txt(*vals) -> str:
    return " ".join(str(v) for v in vals if v)


def items_from_beat(beat: dict) -> list:
    """把导演给的 beat 拆成节拍清单"""
    beat = beat or {}
    scenes = beat.get("scenes") or []
    out = []
    if isinstance(scenes, list) and scenes:
        for i, s in enumerate(scenes, 1):
            if not isinstance(s, dict):
                continue
            goal = str(s.get("goal") or s.get("summary") or "").strip()
            conflict = str(s.get("conflict") or "").strip()
            chars = [str(c).strip() for c in (s.get("characters") or []) if str(c).strip()]
            loc = str(s.get("location") or "").strip()
            if not (goal or conflict or chars):
                continue
            out.append({"n": i, "goal": goal, "conflict": conflict,
                        "characters": chars, "location": loc})
    if out:
        return out
    # 没有 scenes 就用目标/冲突/章末钩子兜底成三条
    goal = str(beat.get("goal") or "").strip()
    conflict = str(beat.get("conflict") or "").strip()
    hook = str(beat.get("ending_hook") or "").strip()
    chars = [str(c).strip() for c in (beat.get("characters") or []) if str(c).strip()]
    for i, (label, text) in enumerate((("目标", goal), ("冲突", conflict), ("章末", hook)), 1):
        if text:
            out.append({"n": i, "goal": text, "conflict": "", "characters": chars if i == 1 else [],
                        "location": "", "label": label})
    return out


def prompt_block(beat: dict) -> str:
    items = items_from_beat(beat)
    if not items:
        return ""
    lines = ["【本章节拍表·必须按顺序全部落实，少一条都算没写完】"]
    for it in items:
        seg = f"{it['n']}. "
        if it.get("label"):
            seg += f"（{it['label']}）"
        seg += it.get("goal") or it.get("conflict") or ""
        if it.get("conflict") and it.get("goal"):
            seg += f"；冲突：{it['conflict']}"
        if it.get("characters"):
            seg += f"；出场：{'、'.join(it['characters'])}"
        if it.get("location"):
            seg += f"；地点：{it['location']}"
        lines.append(seg)
    lines.append("写法：每条节拍至少落成一个场景段落，不要合并、不要跳过、不要只在结尾提一句。")
    nodes = [str(n).strip() for n in (beat.get("must_cover_nodes") or []) if str(n).strip()]
    if nodes:
        lines.append("【必须写到的节点·少一个都算跑题】")
        lines.extend(f"- {n}" for n in nodes[:6])
    zones = [str(z).strip() for z in (beat.get("forbidden_zones") or []) if str(z).strip()]
    if zones:
        lines.append("【本章禁止触碰】")
        lines.extend(f"- {z}" for z in zones[:6])
    return "\n".join(lines)


def _key_terms(text: str, bible: dict) -> list:
    """从节拍文字里挑出"应该出现在正文里"的专有名词：道具、地点、规则名"""
    names = []
    for key in ("items", "places", "rules"):
        for it in (bible.get(key) or []):
            n = str(it.get("name") or "").strip() if isinstance(it, dict) else str(it).strip()
            if len(n) >= 2 and n in (text or ""):
                names.append(n)
    return names


def _char_present(name: str, draft: str) -> bool:
    """人物是否出场：别名（"恶霸（王二柱）"里的"王二柱"/"恶霸"）、全名、称谓尾三字/尾两字、前两字任一命中就算"""
    name = (name or "").strip()
    if not name:
        return True
    try:
        from engine.final_gate import _name_variants
        if any(v in draft for v in _name_variants(name)):
            return True
    except Exception:
        if name in draft:
            return True
    if name in draft:
        return True
    for n in (3, 2):
        if len(name) > n and name[-n:] in draft:
            return True
    return len(name) >= 2 and name[:2] in draft


def coverage(beat: dict, draft: str, bible: dict = None) -> list:
    """逐条验收节拍：人物必须出场，关键道具/地点至少出现一个"""
    bible = bible or {}
    draft = draft or ""
    out = []
    for it in items_from_beat(beat):
        miss_chars = [c for c in it.get("characters") or [] if len(c) >= 2 and not _char_present(c, draft)]
        terms = _key_terms(_txt(it.get("goal"), it.get("conflict")), bible)
        miss_terms = [t for t in terms if t not in draft]
        ok = not miss_chars and not (terms and len(miss_terms) == len(terms))
        note = ""
        if miss_chars:
            note = f"第{it['n']}条：{'、'.join(miss_chars)} 在本章没出场"
        elif terms and len(miss_terms) == len(terms):
            note = f"第{it['n']}条：{'、'.join(miss_terms)} 在本章没出现"
        out.append({"n": it["n"], "goal": it.get("goal") or it.get("conflict") or "",
                    "ok": ok, "note": note})
    return out


def summary(cov: list) -> dict:
    total = len(cov)
    done = len([c for c in cov if c["ok"]])
    return {"total": total, "done": done,
            "ratio": round(done / total, 2) if total else 1.0,
            "missing": [c for c in cov if not c["ok"]]}
