# -*- coding: utf-8 -*-
"""缓存感知：前缀分层、缓存命中率与费用估算（纯本地计算，不联网、不调用模型）。

事实口径：
- OpenAI 兼容通道：prompt_tokens_details.cached_tokens / prompt_cache_hit_tokens；
- Anthropic：usage.cache_read_input_tokens（缓存读）与 cache_creation_input_tokens（缓存写）；
- Gemini：usageMetadata.cachedContentTokenCount（隐式前缀缓存读）；
- 费用估算必须由作者在 API 配置里填写「元 / 百万 token」单价；没填只展示 token 与命中率，
  不编造任何厂商价格。Anthropic 5 分钟缓存写入按输入价 1.25 倍估算（可在界面说明里看到）。
"""
from __future__ import annotations

MIN_CACHE_TOKENS_HINT = 1024
CACHE_WRITE_MULTIPLIER = 1.25


def _est_tokens(text) -> int:
    s = str(text or "")
    if not s:
        return 0
    return max(1, int(round(len(s) / 1.5)))


def _content_text(content) -> str:
    if isinstance(content, list):
        return "".join(str(x.get("text") or "") if isinstance(x, dict) else str(x or "") for x in content)
    return str(content or "")


def plan_messages(messages, provider: str = "openai") -> dict:
    """把一次请求拆成「静态前缀层（system：写法规则/书级风格）」与「动态尾部层（任务单/上下文）」。

    这不是改提示词，只是把已有的消息结构翻译成缓存视角，用于：
    - 提示词检查器里提示可缓存前缀有多少 token、是否达到常见最小缓存门槛；
    - 告诉界面该 Provider 的缓存方式（显式断点 / 自动前缀 / 不支持）。
    """
    p = str(provider or "openai").strip().lower()
    system_parts, tail_parts = [], []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        text = _content_text(m.get("content"))
        if str(m.get("role") or "user").lower() in ("system", "developer"):
            system_parts.append(text)
        else:
            tail_parts.append(text)
    static_text = "\n\n".join(system_parts)
    dynamic_text = "\n\n".join(tail_parts)
    static_tokens, dynamic_tokens = _est_tokens(static_text), _est_tokens(dynamic_text)
    if p == "anthropic":
        mode = "explicit_breakpoint"
        note = "Anthropic 原生接口：在 system 末尾放 cache_control 断点，命中的缓存读 token 计价约为普通输入的一成；写入有溢价。"
    elif p in ("openai", "gemini"):
        mode = "automatic_prefix"
        note = ("自动前缀缓存：服务端按 messages 前缀命中；system（写法规则/书级风格）稳定放在最前面，"
                "任务单/上下文作为动态尾部放后面。")
    elif p == "ollama":
        mode = "none"
        note = "Ollama 本地接口不提供提示词缓存计费字段；仍按「静态规则在前、任务单在后」组织，便于本地 KV 复用。"
    else:
        mode = "none"
        note = "该通道不提供缓存计费信息。"
    eligible = bool(p in ("openai", "anthropic", "gemini") and static_tokens >= MIN_CACHE_TOKENS_HINT)
    if p in ("openai", "anthropic", "gemini"):
        if static_tokens >= MIN_CACHE_TOKENS_HINT:
            note += f" 当前静态前缀约 {static_tokens} token，已达常见最小缓存门槛（约 {MIN_CACHE_TOKENS_HINT} token）。"
        else:
            note += f" 当前静态前缀约 {static_tokens} token，低于常见最小缓存门槛（约 {MIN_CACHE_TOKENS_HINT} token），可能不会命中缓存；可开启文风锚/风格指纹让前缀更稳定、更长。"
    return {
        "provider": p,
        "mode": mode,
        "static_prefix": {"chars": len(static_text), "tokens": static_tokens},
        "dynamic_tail": {"chars": len(dynamic_text), "tokens": dynamic_tokens},
        "cacheable_tokens_est": static_tokens if p in ("openai", "anthropic", "gemini") else 0,
        "min_tokens_hint": MIN_CACHE_TOKENS_HINT,
        "eligible": eligible,
        "note": note,
    }


def _price(keys: dict, name: str) -> float:
    try:
        v = float(str((keys or {}).get(name) or 0))
        return max(0.0, v)
    except (TypeError, ValueError):
        return 0.0


def prices_from_keys(keys: dict) -> dict:
    return {
        "input": _price(keys, "PRICE_INPUT"),
        "cached_input": _price(keys, "PRICE_CACHED_INPUT"),
        "output": _price(keys, "PRICE_OUTPUT"),
        "unit": "元 / 百万 token",
    }


def compute_cost(input_tokens: int, output_tokens: int, cached_tokens: int = 0,
                 cache_write_tokens: int = 0, keys: dict | None = None) -> dict:
    """按作者填写的单价估算费用，并算出相对“全部按普通输入计费”的净节省。

    - input_tokens 口径：普通输入 + 缓存读 + 缓存写（各 Provider 适配层已统一成这个口径）；
    - 缓存写按输入价 1.25 倍估算（Anthropic 5 分钟 TTL 口径；其它 Provider 写入为 0）；
    - 没填任何单价时 configured=False，只返回 tokens，不编造金额。
    """
    def _i(v):
        try:
            return max(0, int(v or 0))
        except Exception:
            return 0
    inp, out = _i(input_tokens), _i(output_tokens)
    cached = min(_i(cached_tokens), inp)
    write = min(_i(cache_write_tokens), max(0, inp - cached))
    plain = max(0, inp - cached - write)
    prices = prices_from_keys(keys or {})
    pin, pout = prices["input"], prices["output"]
    pcached = prices["cached_input"]
    configured = bool(pin > 0 or pcached > 0 or pout > 0)
    if not configured:
        return {
            "configured": False,
            "currency": "元",
            "prices": prices,
            "input_tokens": inp, "output_tokens": out,
            "cached_tokens": cached, "cache_write_tokens": write, "plain_input_tokens": plain,
            "base_cost": None, "actual_cost": None, "saved": None, "saved_rate": None,
            "note": "在 API 配置 → 高级设置里填写「输入 / 缓存读 / 输出」单价（元/百万 token）后，这里会显示估算费用与净节省；未填时不编造价格。",
        }
    # 缓存读单价没单独填时，保守按普通输入价算，不假装有折扣
    pcached_eff = pcached if pcached > 0 else pin
    base = (inp * pin + out * pout) / 1_000_000.0
    actual = (plain * pin + cached * pcached_eff + write * pin * CACHE_WRITE_MULTIPLIER + out * pout) / 1_000_000.0
    saved = base - actual
    return {
        "configured": True,
        "currency": "元",
        "prices": prices,
        "input_tokens": inp, "output_tokens": out,
        "cached_tokens": cached, "cache_write_tokens": write, "plain_input_tokens": plain,
        "base_cost": round(base, 6),
        "actual_cost": round(actual, 6),
        "saved": round(saved, 6),
        "saved_rate": round((saved / base), 4) if base > 0 else None,
        "note": "按你填写的单价估算；Anthropic 5 分钟缓存写入按输入价 1.25 倍估算，实际账单以服务商为准。",
    }


def cache_metrics(input_tokens: int, total_tokens: int, cached_tokens: int = 0,
                  cache_write_tokens: int = 0, output_tokens: int = 0, keys: dict | None = None) -> dict:
    def _i(v):
        try:
            return max(0, int(v or 0))
        except Exception:
            return 0
    inp = _i(input_tokens)
    cached = min(_i(cached_tokens), inp)
    write = min(_i(cache_write_tokens), max(0, inp - cached))
    hit_rate = round(cached / inp, 4) if inp > 0 else 0.0
    return {
        "input_tokens": inp,
        "total_tokens": _i(total_tokens) or inp + _i(output_tokens),
        "cached_tokens": cached,
        "cache_write_tokens": write,
        "hit_rate": hit_rate,
        "hit_rate_pct": round(hit_rate * 100, 1),
        "cost": compute_cost(inp, output_tokens, cached, write, keys),
    }
