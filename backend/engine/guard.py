# -*- coding: utf-8 -*-
"""灵云文创 · 修订守门（AI 味不许变多）

背景：所有"重写/精简/扩写/定向改"都会让模型再生成一遍文本。实测模型的
rewrite 模式产出的 AI 痕迹比原稿更多——越修越像 AI，是很常见的情况。

做法（抄 InkOS v0.4 的判定）：
    改完重新数一遍 AI 标记，比原稿多 → 丢弃这次修改，保留原稿。
先做一次免费的去 AI 味清洗，能压回原值就收清洗版；压不回就整份丢弃。
零成本、零 LLM，只多一遍正则。
"""
import re

from engine.deslop import BAN_WORDS, ai_score, deslop

_PSY = re.compile(r"他(感到|觉得|知道|明白|意识到)|她(感到|觉得|知道|明白|意识到)")
_TAG = re.compile(r"[他她](平静地|淡淡地|冷冷地|缓缓地)说")
_REPEAT = re.compile(r"(他|她)(停|愣|顿|沉默|迟疑|怔)了一下")
_AI_WORDS = ("深吸一口气", "瞳孔微缩", "心中一凛", "不由得", "不禁", "仿佛", "似乎")


def markers(text: str) -> dict:
    """数 AI 标记。返回各项原始计数和一个加权总分。"""
    text = text or ""
    ban = sum(len(p.findall(text)) for p, _ in BAN_WORDS)
    psychology = len(_PSY.findall(text))
    tags = len(_TAG.findall(text))
    repeats = len(_REPEAT.findall(text))
    soft = sum(text.count(w) for w in _AI_WORDS)

    lines = [l.strip() for l in text.split("\n") if l.strip()]
    parallel = 0
    for i in range(len(lines) - 2):
        if len(lines[i]) == len(lines[i + 1]) == len(lines[i + 2]) and len(lines[i]) < 15:
            parallel += 1

    total = ban * 3 + psychology * 2 + tags * 2 + repeats * 4 + soft + parallel * 2
    density = round(total / max(len(text) / 1000, 1), 2)  # 每千字标记数，长短章可比
    return {
        "ban": ban, "psychology": psychology, "tags": tags,
        "repeats": repeats, "soft": soft, "parallel": parallel,
        "total": total, "density": density,
    }


def _brief(m: dict) -> str:
    return f"禁用词{m['ban']}/心理{m['psychology']}/标签{m['tags']}/重复{m['repeats']}/软词{m['soft']}（每千字{m['density']}）"


def _cleaner(after: dict, before: dict, shrinking: bool = False) -> bool:
    """新版是否不比原稿差。

    精简会缩短正文，同样的标记数在更少的字数里密度必然升高——按密度判会
    误杀合法精简，然后被迫走硬截断、把章末钩子切掉。所以缩水场景改比
    绝对条数；改写/扩写仍比密度（扩写不该稀释原有的 AI 味）。
    """
    if shrinking:
        return after.get("total", 0) <= before.get("total", 0)
    return after.get("density", 0) <= before.get("density", 0) + 0.5


def guard_revision(original: str, revised: str, label: str = "重写", min_chars: int = 0,
                   must_keep=None) -> dict:
    """判断一次修改能不能收。

    min_chars：本次修改的目的是"补到目标字数"（扩写）。此时字数达标比
    密度绝对不变更重要——实测扩写会让软词从 1 个变 4 个，密度从 0.76 涨到
    3.25，按相对值判会整份丢弃，结果章节永远停在 1319 字、被认定为"字数不足"。
    给了 min_chars 就改用绝对红线（每千字 ≤8 个标记）兜底。

    返回 {"ok": bool, "text": 采用哪一版, "reason": 说明,
          "before": 原稿标记, "after": 新版标记}
    """
    original = original or ""
    revised = (revised or "").strip()

    if not revised:
        return {"ok": False, "text": original, "reason": f"{label}返回空文本，已丢弃",
                "before": markers(original), "after": {}}

    # 模型有时只回半章——长度塌到 55% 以下直接判废，避免把书截断
    if len(original) > 200 and len(revised) < len(original) * 0.55:
        return {"ok": False, "text": original,
                "reason": f"{label}只回了 {len(revised)} 字（原 {len(original)}），疑似截断，已丢弃",
                "before": markers(original), "after": markers(revised)}

    # 人物铁律：原稿有的人物，改完不能凭空消失（整章换人 = 写飞了）
    _missing = [n for n in (must_keep or []) if n and n in original and n not in revised]
    if _missing:
        return {"ok": False, "text": original,
                "reason": f"{label}把人物写丢了（{'、'.join(_missing)}），疑似整章跑偏，已丢弃",
                "before": markers(original), "after": markers(revised)}

    before, after = markers(original), markers(revised)
    score_before = ai_score(original).get("score", 100)
    score_after = ai_score(revised).get("score", 100)
    _shrinking = len(revised) < len(original) * 0.9

    if _cleaner(after, before, _shrinking) and score_after >= score_before:
        return {"ok": True, "text": revised, "reason": "", "before": before, "after": after}

    # 压不回去就试一次免费清洗（去禁用词/公式句式/冗余副词）
    washed = deslop(revised)
    w = markers(washed)
    if _cleaner(w, before, _shrinking) and ai_score(washed).get("score", 100) >= score_before:
        return {"ok": True, "text": washed,
                "reason": f"{label}后 AI 味升高（{_brief(before)} → {_brief(after)}），已清洗回原水平",
                "before": before, "after": w}

    # 扩写补字：字数达标 + 密度不破绝对红线（每千字 8 个标记）+ AI 分不大跌 → 收
    # 否则会出现"守门为了保原稿，把章节锁死在 1319 字"的死结
    if min_chars and len(revised) >= min_chars \
            and after.get("density", 0) <= max(before.get("density", 0), 8.0) \
            and score_after >= score_before - 10:
        return {"ok": True, "text": revised,
                "reason": f"{label}后 AI 味小幅升高（{_brief(before)} → {_brief(after)}），"
                          f"但字数补齐到 {len(revised)}，按补字优先放行",
                "before": before, "after": after}

    return {"ok": False, "text": original,
            "reason": f"{label}后 AI 味变多（{_brief(before)} → {_brief(after)}），已丢弃修改、保留原稿",
            "before": before, "after": after}
