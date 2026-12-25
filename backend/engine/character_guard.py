# -*- coding: utf-8 -*-
"""人物归一：同一个反派不许因为"赵总/赵天霸"变成两个人。

规则只用两个信号，宁可漏合并也不乱合并：
1. 别名完全命中
2. 一方是"姓+职务"（赵总/王经理），另一方式同姓全名（赵天霸）——合并，保留全名为主名
两个都是职务称呼（王总 / 王经理）时不合并，因为无法判断。
"""
import re

TITLE_SUFFIX = ("总", "董", "经理", "老板", "主任", "局长", "厂长", "部长",
                "总监", "书记", "队长", "掌柜", "先生", "女士", "姐", "哥")


def _title_surname(name: str):
    """'赵总' -> '赵'；不是职务称呼返回 None"""
    n = (name or "").strip()
    if not (2 <= len(n) <= 5):
        return None
    for suf in TITLE_SUFFIX:
        if n.endswith(suf) and len(n) - len(suf) >= 1:
            return n[:len(n) - len(suf)]
    return None


def is_title_name(name: str) -> bool:
    return _title_surname(name) is not None


def find_match(name: str, entries):
    """在已有条目里找同一人；返回 (entry, reason) 或 (None, '')"""
    nm = (name or "").strip()
    if not nm:
        return None, ""
    for e in entries:
        if (e.get("name") or "").strip() == nm:
            return e, "同名"
        if nm in (e.get("aliases") or []):
            return e, "别名"
    # 职务 ↔ 全名
    sur = _title_surname(nm)
    for e in entries:
        en = (e.get("name") or "").strip()
        if not en:
            continue
        e_sur = _title_surname(en)
        if sur and not e_sur and en.startswith(sur):
            return e, "职务称呼"
        if e_sur and not sur and nm.startswith(e_sur):
            return e, "职务称呼"
    return None, ""


def absorb(entry: dict, name: str, chapter: int, state_change: str = "", archetype: str = "") -> dict:
    """把 name 并进 entry；若 name 是全名、entry 是职务称呼，则把主名改成全名。"""
    nm = name.strip()
    en = (entry.get("name") or "").strip()
    if is_title_name(en) and not is_title_name(nm):
        entry.setdefault("aliases", [])
        if en and en not in entry["aliases"]:
            entry["aliases"].append(en)
        entry["name"] = nm
    else:
        entry.setdefault("aliases", [])
        if nm != en and nm not in entry["aliases"]:
            entry["aliases"].append(nm)
    entry["aliases"] = entry["aliases"][-6:]
    entry["first"] = min(entry.get("first") or 9999, chapter)
    entry["last"] = max(entry.get("last") or 0, chapter)
    if state_change:
        progs = entry.setdefault("progressions", [])
        if not progs or progs[-1].get("note") != state_change[:80] or progs[-1].get("ch") != chapter:
            progs.append({"ch": chapter, "note": state_change[:80]})
        entry["progressions"] = progs[-8:]
        entry["state"] = state_change[:40]
    if archetype and entry.get("archetype") in (None, "", "npc"):
        entry["archetype"] = archetype
    return entry


def collapse(entries, chapter: int = 0):
    """对整张人物表做一次合并，返回 (新表, 合并日志)。"""
    out, logs = [], []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        nm = (e.get("name") or "").strip()
        if not nm:
            continue
        target, why = find_match(nm, out)
        if target is None:
            out.append(e)
            continue
        # 保留信息更多的那条
        if len(nm) > len((target.get("name") or "")):
            absorb(target, nm, chapter or e.get("last") or 0, e.get("state") or "", e.get("archetype") or "")
        else:
            for a in e.get("aliases") or []:
                if a not in target.setdefault("aliases", []):
                    target["aliases"].append(a)
            target["first"] = min(target.get("first") or 9999, e.get("first") or 9999)
            target["last"] = max(target.get("last") or 0, e.get("last") or 0)
        logs.append(f"{target.get('name')} ← {nm}（{why}）")
    return out, logs
