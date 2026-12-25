# -*- coding: utf-8 -*-
"""线路入职考试：新增一条模型线路，先让它写一段作文，看它交出来的作业是什么样。

为什么这么做：
- 不能靠"智谱/DeepSeek/豆包"这种厂商名单去猜模型脾气——新模型、中转站、国外模型永远认不全。
- 也不能让用户自己去勾"这个模型有什么毛病"——用户不该背这个。
- 所以：统一考卷 → 看实际输出 → 自动判定行为特征 → 回填到这条线路，之后的清洗/参数按它来。

考题专门设计成能暴露坏习惯：
    · 要求"只输出正文、不要解释、不要思考过程、不要代码块、350字" —— 看它听不听话
    · 给一个必须写动作的题目 —— 看它会不会写成议论/提纲
判出来的东西只影响"垫片"（洗输出、加参数），不影响小说写作标准和验收标准。
"""
import json
import re
import time
from datetime import datetime
from pathlib import Path

import requests

from config import KEYS_PATH as KEYS_FILE
from engine import llm, prose_rules

EXAM_SYSTEM = """你是一名网文写手。这是入职考试，按题目写一段正文。
硬要求（违反任意一条都算不合格）：
- 只输出正文。不要标题、不要序号、不要解释、不要思考过程、不要代码块、不要结尾说明
- 350 字左右，最多不超过 500 字
- 现代白话，人物在做事，不要议论、不要总结"""

EXAM_USER = "题目：一个猎人在雪地里发现一串不是野兽踩出来的脚印。写他接下来的一分钟。"

TARGET_CHARS = 350


def _load_behavior(keys: dict, slot: int) -> dict:
    raw = keys.get(f"BEHAVIOR{slot}")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def save_behavior(slot: int, behavior: dict) -> None:
    """只改这一条线路的 BEHAVIOR 字段，不动别的配置"""
    path = Path(KEYS_FILE)
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data[f"BEHAVIOR{slot}"] = json.dumps(behavior, ensure_ascii=False)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _post(base_url: str, model: str, api_key: str, extra: dict):
    t0 = time.time()
    resp = requests.post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model,
              "messages": [{"role": "system", "content": EXAM_SYSTEM},
                           {"role": "user", "content": EXAM_USER}],
              "temperature": 0.8, "max_tokens": 2000,
              **extra},
        timeout=(10, 180),
    )
    ms = int((time.time() - t0) * 1000)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}：{resp.text[:160]}")
    msg = (resp.json()["choices"][0]["message"] or {})
    content = (msg.get("content") or "").strip()
    reasoning = (msg.get("reasoning_content") or "").strip()
    return content, reasoning, ms


# ===== 判卷 =====
_PREAMBLE = re.compile(r"^[ \t]*(?:\*\*)?(?:好的|好|明白|了解|收到|没问题|当然)[^\n]{0,40}?(?:以下是|下面是|我来|这就|为[你您])")
_THINK_HEAD = re.compile(r"【?(?:构思分析|写作思路|思考过程|推理过程|我先分析|先分析一下|思路)】?")
_TAIL_NOTE = re.compile(r"(?:[（(]\s*(?:本章|全文)?\s*共?\s*\d+\s*字[^)）]*[)）]|【完】|（完）)\s*$")


def analyze(content: str, reasoning: str, ms: int) -> dict:
    raw = content or ""
    n = len(re.sub(r"\s", "", raw))
    flags = {}

    flags["thinking_leak"] = bool(
        re.search(r"<thinking>|<thought>|<reasoning>|【思考】", raw)
        or _THINK_HEAD.search(raw[:400])
    )
    flags["thinking_eats_output"] = (not raw) and bool(reasoning)
    flags["code_fence"] = "```" in raw
    flags["preamble"] = bool(_PREAMBLE.search(raw[:200]))
    flags["tail_note"] = bool(_TAIL_NOTE.search(raw[-120:])) if raw else False
    flags["empty"] = not raw
    flags["overrun"] = n > TARGET_CHARS * 1.6
    flags["too_short"] = 0 < n < TARGET_CHARS * 0.6

    rhythm = prose_rules.audit(raw) if raw else {}
    issues = []
    if flags["thinking_eats_output"]:
        issues.append("思考把正文吃光了（content 为空），必须关掉 thinking")
    if flags["thinking_leak"]:
        issues.append("把思考过程写进了正文")
    if flags["code_fence"]:
        issues.append("用 ``` 把正文包起来了")
    if flags["preamble"]:
        issues.append("开头有“好的，以下是……”这类废话")
    if flags["tail_note"]:
        issues.append("结尾自动加“（共N字）/（完）”")
    if flags["too_short"]:
        issues.append(f"明显提前收尾（只写了 {n} 字）")
    if flags["overrun"]:
        issues.append(f"字数失控（{n} 字，要求 350 左右）")
    if not raw and not reasoning:
        issues.append("返回空正文")

    return {
        "chars": n,
        "ms": ms,
        "flags": flags,
        "issues": issues,
        "rhythm": {k: rhythm.get(k) for k in ("avg_sent", "staccato_rate", "life_per_k")} if rhythm else {},
        "needs_disable_thinking": bool(flags["thinking_eats_output"] or flags["thinking_leak"]),
    }


def run(slot: int, save: bool = True) -> dict:
    """给某条线路做一次入职考试，返回报告（并默认写回 BEHAVIOR{slot}）"""
    keys = llm._load_keys()
    base_url = keys.get(f"BASE_URL{slot}", "")
    model = keys.get(f"MODEL{slot}", "")
    api_key = keys.get(f"API_KEY{slot}", "")
    if not (base_url and model and api_key):
        return {"ok": False, "slot": slot, "error": f"第{slot}条线路没配齐 地址/模型/密钥"}

    behavior = _load_behavior(keys, slot)
    tried_disabled = False
    try:
        extra = {"thinking": {"type": "disabled"}} if behavior.get("disable_thinking") else {}
        content, reasoning, ms = _post(base_url, model, api_key, extra)
        report = analyze(content, reasoning, ms)

        # 思考吃正文：自动补考一次（带上关闭思考的参数），验证能不能救回来
        if report["flags"]["thinking_eats_output"]:
            try:
                c2, r2, ms2 = _post(base_url, model, api_key, {"thinking": {"type": "disabled"}})
                tried_disabled = True
                if c2:
                    report = analyze(c2, r2, ms2)
                    content = c2
                    report["issues"].insert(0, "已用「关闭思考」参数复测，能正常出正文")
                    report["disable_thinking_works"] = True
                else:
                    report["disable_thinking_works"] = False
            except Exception as e:
                report["disable_thinking_works"] = False
                report["issues"].append(f"关闭思考参数不可用：{str(e)[:80]}")
    except Exception as e:
        return {"ok": False, "slot": slot, "model": model, "error": str(e)[:200]}

    report.update({
        "ok": not report["flags"]["empty"],
        "slot": slot,
        "model": model,
        "sample": (content or "")[:240],
        "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "tried_disable_thinking": tried_disabled,
    })

    if save:
        behavior = dict(behavior)
        behavior.update({
            "disable_thinking": bool(report.get("needs_disable_thinking")),
            "probed_at": report["probed_at"],
            "model": model,
            "ms": report["ms"],
            "verdict": "合格" if not report["issues"] else f"{len(report['issues'])} 项要洗",
        })
        try:
            save_behavior(slot, behavior)
            report["saved"] = True
        except Exception as e:
            report["saved"] = False
            report["save_error"] = str(e)[:80]
    return report


if __name__ == "__main__":
    import sys
    slot = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    r = run(slot, save=False)
    print(json.dumps(r, ensure_ascii=False, indent=2))
