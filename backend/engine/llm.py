# -*- coding: utf-8 -*-
"""灵云文创 · LLM 客户端（Agnes 3.0 Flash 为主，多服务商容灾 + 熔断）"""
import json
import os
import contextvars
from engine import output_contract as _oc
import time
import threading
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

from config import KEYS_PATH as KEYS_FILE
import diagnostics as _diag
from engine import providers as _providers
from json_io import atomic_write_json, read_json

# 线程级连接池复用：避免每次调用都重新做 TCP/TLS 握手（每次省约 0.3–1 秒，也减少 socket 抖动）
_tls = threading.local()


def _session() -> requests.Session:
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=0)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _tls.session = s
    return s

# ===== 真实 Token 统计（按章节累计；线程隔离） =====
# 优先读取模型接口返回的 usage（真实计费 token）；极少数网关不返回 usage 时，
# 才按“中文约 1.5 字/token”估算并在结果里标记 estimated，不再用单次 brief/draft 糊弄。
_token_tracker: contextvars.ContextVar = contextvars.ContextVar("pomelo_token_tracker", default=None)

# 单章预算默认值：逐场景写作约 3 次 + 规划 1 + 排演 1 + 后处理 1 + 场记 1–2 + 局部修复 1；
# 不再允许整章重写后，正常一章约 8–11 次调用；18 次 / 10 万 Token 足够正常返修，
# 同时能在继续大量烧 Token 之前停下来，提示用户检查。可通过环境变量覆盖；0 表示不限制。
def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except Exception:
        return default


DEFAULT_CHAPTER_CALL_BUDGET = _env_int("POMELO_CHAPTER_CALL_BUDGET", 18)
DEFAULT_CHAPTER_TOKEN_BUDGET = _env_int("POMELO_CHAPTER_TOKEN_BUDGET", 100000)


class BudgetExceeded(BaseException):
    """单章调用/Token 预算用尽。

    继承 BaseException 是刻意的：流水线里大量可选环节写的是 `except Exception`、
    失败即放行；预算必须能穿透这些兜底，由 run_engine 统一回滚并停在当前章，
    不能被某个可选环节悄悄吞掉后继续烧钱。
    """


class RunBudget:
    """单章预算器：由 TokenTracker 持有并在每次模型调用前检查。"""
    def __init__(self, max_calls: int = 0, max_tokens: int = 0):
        self.max_calls = max(0, int(max_calls or 0))
        self.max_tokens = max(0, int(max_tokens or 0))

    def exceeded_reason(self, calls: int, total_tokens: int) -> str:
        if self.max_calls and int(calls) >= self.max_calls:
            return f"单章模型调用已达上限 {self.max_calls} 次"
        if self.max_tokens and int(total_tokens) >= self.max_tokens:
            return f"单章 Token 已达上限 {self.max_tokens}"
        return ""

    def to_dict(self, calls: int = 0, total_tokens: int = 0) -> dict:
        return {
            "max_calls": self.max_calls,
            "max_tokens": self.max_tokens,
            "calls_left": max(0, self.max_calls - int(calls)) if self.max_calls else None,
            "tokens_left": max(0, self.max_tokens - int(total_tokens)) if self.max_tokens else None,
            "exceeded": bool(self.exceeded_reason(calls, total_tokens)),
        }


class TokenTracker:
    def __init__(self, max_calls: int = 0, max_tokens: int = 0):
        self._lock = threading.Lock()
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.cached_tokens = 0
        self.cache_write_tokens = 0
        self.estimated_calls = 0
        self.real_calls = 0
        self.by_role: dict = {}
        self.by_model: dict = {}
        self.by_stage: dict = {}
        self.by_provider: dict = {}
        self.budget = RunBudget(max_calls, max_tokens)
        self.budget_exceeded = False

    def check_budget(self) -> None:
        """每次模型调用前执行；超限抛 BudgetExceeded，由引擎统一处理。"""
        with self._lock:
            why = self.budget.exceeded_reason(self.calls, self.total_tokens)
            if why:
                self.budget_exceeded = True
                raise BudgetExceeded(why)

    def add(self, prompt_tokens=0, completion_tokens=0, total_tokens=None, *,
            role: str = "", model: str = "", slot: int = 0, estimated: bool = False,
            cached_tokens: int = 0, cache_write_tokens: int = 0, provider: str = "",
            stage: str = ""):
        def _i(v):
            try:
                return max(0, int(v or 0))
            except Exception:
                return 0
        pt, ct = _i(prompt_tokens), _i(completion_tokens)
        tt = _i(total_tokens) or (pt + ct)
        cached = _i(cached_tokens)
        cw = _i(cache_write_tokens)
        pv = str(provider or "openai")
        with self._lock:
            self.calls += 1
            self.input_tokens += pt
            self.output_tokens += ct
            self.total_tokens += tt
            self.cached_tokens += cached
            self.cache_write_tokens += cw
            if estimated:
                self.estimated_calls += 1
            else:
                self.real_calls += 1
            rk = role or "unknown"
            rb = self.by_role.setdefault(rk, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
            rb["calls"] += 1
            rb["input_tokens"] += pt
            rb["output_tokens"] += ct
            rb["total_tokens"] += tt
            mk = (model or "unknown") + (f"#{slot}" if slot else "")
            mb = self.by_model.setdefault(mk, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
            mb["calls"] += 1
            mb["input_tokens"] += pt
            mb["output_tokens"] += ct
            mb["total_tokens"] += tt
            sk = stage or role or "general"
            sb = self.by_stage.setdefault(sk, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0})
            sb["calls"] += 1
            sb["input_tokens"] += pt
            sb["output_tokens"] += ct
            sb["total_tokens"] += tt
            pb = self.by_provider.setdefault(pv, {
                "calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                "cached_tokens": 0, "cache_write_tokens": 0,
            })
            pb["calls"] += 1
            pb["input_tokens"] += pt
            pb["output_tokens"] += ct
            pb["total_tokens"] += tt
            pb["cached_tokens"] += cached
            pb["cache_write_tokens"] += cw

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "total_tokens": self.total_tokens,
                "cached_tokens": self.cached_tokens,
                "cache_write_tokens": self.cache_write_tokens,
                "calls": self.calls,
                "estimated_calls": self.estimated_calls,
                "real_calls": self.real_calls,
                "by_role": {k: dict(v) for k, v in self.by_role.items()},
                "by_model": {k: dict(v) for k, v in self.by_model.items()},
                "by_stage": {k: dict(v) for k, v in self.by_stage.items()},
                "by_provider": {k: dict(v) for k, v in self.by_provider.items()},
                "budget": self.budget.to_dict(self.calls, self.total_tokens),
            }

    def summary_text(self) -> str:
        s = self.snapshot()
        mark = "真实" if s["estimated_calls"] == 0 else (
            "全部估算" if s["real_calls"] == 0 else f"真实+估算({s['estimated_calls']}次估算)")
        extra = ""
        if s.get("cached_tokens") or s.get("cache_write_tokens"):
            extra = f"，缓存读{s.get('cached_tokens', 0)}/写{s.get('cache_write_tokens', 0)}"
        b = s.get("budget") or {}
        b_txt = f"，已达单章调用上限{s['calls']}次" if b.get("exceeded") else ""
        st = sorted((s.get("by_stage") or {}).items(),
                    key=lambda kv: kv[1].get("total_tokens", 0), reverse=True)[:3]
        st_txt = ""
        if st:
            st_txt = "；阶段：" + " / ".join(f"{k} {v.get('total_tokens', 0)}" for k, v in st)
        return (f"输入{s['input_tokens']} + 输出{s['output_tokens']} = {s['total_tokens']}"
                f"（{s['calls']}次调用{b_txt}，{mark}{extra}{st_txt}）")


def start_token_tracking(max_calls: int = 0, max_tokens: int = 0) -> TokenTracker:
    tr = TokenTracker(max_calls=max_calls, max_tokens=max_tokens)
    _token_tracker.set(tr)
    return tr


def current_token_tracker():
    return _token_tracker.get()


def stop_token_tracking():
    tr = _token_tracker.get()
    _token_tracker.set(None)
    return tr


def _estimate_tokens(text) -> int:
    s = str(text or "")
    if not s:
        return 0
    return max(1, int(round(len(s) / 1.5)))


def _prompt_text(messages) -> str:
    parts = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content", "")
        if isinstance(c, list):
            c = "".join((x.get("text", "") if isinstance(x, dict) else str(x)) for x in c)
        parts.append(str(c or ""))
    return "\n".join(parts)


def _extract_usage(obj) -> dict:
    if not isinstance(obj, dict):
        return {}
    u = obj.get("usage")
    if not isinstance(u, dict):
        return {}
    pt = u.get("prompt_tokens", u.get("input_tokens"))
    ct = u.get("completion_tokens", u.get("output_tokens"))
    tt = u.get("total_tokens")
    if pt is None and ct is None and tt is None:
        return {}
    try:
        pt = int(pt) if pt is not None else None
        ct = int(ct) if ct is not None else None
        tt = int(tt) if tt is not None else None
    except (TypeError, ValueError):
        return {}
    if pt is None and tt is not None and ct is not None:
        pt = max(0, tt - ct)
    if ct is None and tt is not None and pt is not None:
        ct = max(0, tt - pt)
    if tt is None and pt is not None and ct is not None:
        tt = pt + ct
    ptd = u.get("prompt_tokens_details") or {}
    cached = (ptd.get("cached_tokens") if isinstance(ptd, dict) else 0) or u.get("prompt_cache_hit_tokens") or 0
    try:
        cached = int(cached or 0)
    except (TypeError, ValueError):
        cached = 0
    cache_write = 0
    if isinstance(ptd, dict):
        cache_write = ptd.get("cache_creation_tokens") or ptd.get("cache_write_tokens") or 0
    cache_write = cache_write or u.get("cache_creation_input_tokens") or 0
    try:
        cache_write = int(cache_write or 0)
    except (TypeError, ValueError):
        cache_write = 0
    return {"prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt,
            "cached_tokens": cached, "cache_write_tokens": cache_write}


def _record_token_usage(messages, output_text, usage=None, *, role: str = "", slot: int = 0,
                        model: str = "", stage: str = "", provider: str = "openai") -> None:
    tr = _token_tracker.get()
    if tr is None:
        return
    u = usage if isinstance(usage, dict) else {}
    pt, ct, tt = u.get("prompt_tokens"), u.get("completion_tokens"), u.get("total_tokens")
    estimated = (pt is None and ct is None and tt is None)
    if estimated:
        pt = _estimate_tokens(_prompt_text(messages))
        ct = _estimate_tokens(output_text)
        tt = pt + ct
    elif pt is None or ct is None:
        if tt is not None and ct is not None:
            pt = max(0, tt - ct)
        elif tt is not None and pt is not None:
            ct = max(0, tt - pt)
        else:
            pt = _estimate_tokens(_prompt_text(messages)) if pt is None else pt
            ct = _estimate_tokens(output_text) if ct is None else ct
        tt = tt if tt is not None else (pt + ct)
    tr.add(pt, ct, tt, role=role, model=model, slot=slot, estimated=estimated,
           cached_tokens=u.get("cached_tokens", 0),
           cache_write_tokens=u.get("cache_write_tokens", 0),
           provider=str(u.get("provider") or provider or "openai"), stage=stage)


# ===== 模型分工：同一个模型池，按角色指定优先使用哪一个 =====
ROLES_PATH = Path(KEYS_FILE).parent / "model_roles.json"
# 默认四个岗位全部走第 1 条线（Agnes）；智谱等备用线保留，可在「密钥 / 模型分工」里手动切换
# reviewer 是“责编/审稿”的独立槽位：现在和写手同用 Agnes，以后有更强免费模型
# 只需把 reviewer 指向那条线，不用动写手和整条流水线（模型是可替换零件）。
DEFAULT_ROLES = {"writer": 1, "reviser": 1, "reviewer": 1, "judge": 1, "planner": 1}

# 密钥池最多支持多少个槽位（1–9）
MAX_SLOTS = 3

# 上游模型/网关的兜底话术：不是正文，遇到就换 key 重试
_REFUSAL_HINTS = ("我还没有学会", "我拒绝回答这个问题", "作为一个AI", "作为一个 AI")


def _is_refusal(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if len(t) > 200:   # 正文里出现这些词是剧情，不算
        return False
    return any(h in t for h in _REFUSAL_HINTS)


def load_roles() -> dict:
    roles = dict(DEFAULT_ROLES)
    try:
        if ROLES_PATH.exists():
            raw = json.loads(ROLES_PATH.read_text(encoding="utf-8"))
            for k in DEFAULT_ROLES:
                if k in raw:
                    try:
                        roles[k] = max(1, min(MAX_SLOTS, int(raw[k])))
                    except (TypeError, ValueError):
                        pass
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return roles


def save_roles(data: dict) -> dict:
    roles = dict(DEFAULT_ROLES)
    for k in DEFAULT_ROLES:
        try:
            roles[k] = max(1, min(MAX_SLOTS, int(data.get(k, roles[k]))))
        except (TypeError, ValueError):
            pass
    atomic_write_json(ROLES_PATH, roles, indent=2)
    return roles


def available_slots() -> list:
    """当前配置了哪些模型槽位（评测台用）"""
    try:
        writer_providers, _ = _build_providers(_load_keys())
        return [{"slot": p.get("slot"), "model": p.get("model"), "name": p.get("name"),
                 "provider": p.get("provider") or "openai",
                 "cache_mode": p.get("cache_mode") or "",
                 "behavior": p.get("behavior") or {}}
                for p in writer_providers]
    except Exception:
        return []


def _order_for_role(providers: list, role: str) -> list:
    """把该角色偏好的模型排到最前，其余保持原有顺序做容灾"""
    if not role or not providers:
        return providers
    slot = load_roles().get(role)
    if not slot:
        return providers
    return sorted(providers, key=lambda p: 0 if p.get("slot") == slot else 1)

# ===== 全局 RPM 限流（Agnes 免费版 10 RPM，留余量到 8 RPM） =====
_call_times: list[float] = []
_rate_lock = threading.Lock()
MIN_INTERVAL = 6.0

# 连接层失败（DNS/连接超时/拒绝连接）的通道进入短期“不可达”冷却，期间直接跳过；
# 429/5xx/拒答属于软失败，不做本地熔断，由服务商限流恢复后自然恢复。
DOWN_COOLDOWN_SEC = 180
_down_until: dict = {}
_down_lock = threading.Lock()


def _rate_limit():
    global _call_times
    with _rate_lock:
        now = time.time()
        _call_times = [t for t in _call_times if now - t < 60]
        if len(_call_times) >= 8:
            wait = 60 - (now - _call_times[0]) + 0.5
            time.sleep(wait)
            now = time.time()
            _call_times = [t for t in _call_times if now - t < 60]
        _call_times.append(now)


def _provider_ok(name: str) -> bool:
    """连接层刚确认挂掉的通道，冷却期内直接跳过；其它情况恒为 True（软失败不熔断）"""
    with _down_lock:
        return _down_until.get(name, 0) <= time.time()


def _record_success(name: str):
    with _down_lock:
        _down_until.pop(name, None)


def _record_failure(name: str, unreachable: bool = False):
    """unreachable=True 表示连接层不通（DNS/连接超时/拒绝），才进短期冷却。
    429/5xx/拒答等软失败不算，避免一两次限流就把通道关掉。"""
    if unreachable:
        with _down_lock:
            _down_until[name] = time.time() + DOWN_COOLDOWN_SEC


def _is_unreachable(exc: Exception) -> bool:
    return isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout))


def _load_keys() -> dict:
    return read_json(KEYS_FILE, default={})


AGNES_BASE = "https://apihub.agnes-ai.cn/v1"

# 带"思考过程"的中文模型（智谱 GLM-4.5 及以上）：必须显式关掉 thinking，
# 否则思考会把 max_tokens 吃光、content 返回空，或者把推理稿混进正文。
_THINKING_OFF_HOSTS = ("bigmodel.cn",)


def _extra_payload(base_url: str, behavior: dict = None) -> dict:
    """按服务商 + 该线路自己的"入职考试"结论，给请求体加私有参数。
    behavior 来自 model_probe 写入的 BEHAVIOR{n}；没考过试就只按 host 兜底。"""
    behavior = behavior or {}
    if behavior.get("disable_thinking"):
        return {"thinking": {"type": "disabled"}}
    for host in _THINKING_OFF_HOSTS:
        if host in base_url:
            return {"thinking": {"type": "disabled"}}
    return {}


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


def _is_free_gateway(base_url: str) -> bool:
    """免费额度网关（Agnes 等）才需要本地限流；官方/自建端点开了只会白白变慢。"""
    u = (base_url or "").lower()
    return any(h in u for h in ("agnes-ai.com", "apihub.agnes"))


def normalize_provider(value) -> str:
    return _providers.normalize_provider(value)


def _build_providers(keys: dict) -> tuple[list, list]:
    # 最多 3 条线：主力 + 备用；每条可分别选 openai / anthropic / gemini / ollama
    writer = []
    for i in range(1, MAX_SLOTS + 1):
        provider = _providers.normalize_provider((keys or {}).get(f"PROVIDER{i}"))
        preset = _providers.preset(provider)
        base_url = str((keys or {}).get(f"BASE_URL{i}", "") or "").strip()
        model = str((keys or {}).get(f"MODEL{i}", "") or "").strip()
        api_key = str((keys or {}).get(f"API_KEY{i}", "") or "").strip()
        # 选了 Anthropic / Gemini / Ollama 但地址留空时用对应预设地址；Ollama 本地密钥可空
        if not base_url and provider != "openai":
            base_url = preset["base_url"]
        if provider == "ollama" and not api_key:
            api_key = "ollama"
        if base_url and model and api_key:
            beh = _load_behavior(keys, i)
            writer.append({"name": f"custom-{i}", "slot": i, "base_url": base_url,
                           "model": model, "key": api_key,
                           "provider": provider,
                           "cache_mode": preset.get("cache_mode") or "",
                           # 限流只对免费额度网关生效：官方/自建端点不限，避免白白拖慢写作
                           "rpm_limited": _is_free_gateway(base_url),
                           "behavior": beh,
                           "extra": _extra_payload(base_url, beh)})
    fast = writer  # 快速模式和写作模式用同一个
    return writer, fast


def chat(messages: list, temperature: float = 0.85, max_tokens: int = 4000, fast: bool = False,
         role: str = "", slot: int = 0, stage: str = "") -> str:
    """自动容灾：熔断 + 多 key 轮换 + 429 退避。role 用来挑首选模型（writer/reviser/judge）
    stage 用来给单章遥测分组（规划/写作/总检/局部修复…），并把所有调用纳入单章预算。

    Provider 适配（第 5 章）：
    - openai（默认）：完全沿用原 /chat/completions 通道，行为不变；
    - ollama：使用规范化后的 OpenAI 兼容 /v1/chat/completions，密钥可留空；
    - anthropic / gemini：先走原生协议（含缓存断点/缓存用量字段），原生失败自动回落该线的
      OpenAI 兼容通道，再失败才切下一条线。上层调用签名完全不变。
    """
    _tr0 = _token_tracker.get()
    if _tr0 is not None:
        _tr0.check_budget()
    stage = stage or role or "general"
    keys = _load_keys()
    writer_providers, fast_providers = _build_providers(keys)
    providers = _order_for_role(fast_providers if fast else writer_providers, role)
    if slot:
        providers = [p for p in providers if p.get("slot") == slot] or providers
    errors = []

    for p in providers:
        if not p["key"]:
            continue
        if not _provider_ok(p["name"]):
            errors.append(f"{p['name']}: 冷却中")
            continue
        provider = _providers.normalize_provider(p.get("provider"))
        native_failed = False

        # ----- 原生 Provider（Anthropic / Gemini）-----
        if provider in _providers.NATIVE_PROVIDERS:
            last_err = ""
            skip_provider = False
            for attempt in range(2):
                try:
                    if p.get("rpm_limited"):
                        _rate_limit()
                    res = _providers.call_native(provider, p, messages, temperature=temperature,
                                                 max_tokens=max_tokens, stream=False)
                    raw_txt = str(res.get("text") or "").strip()
                    _out = _oc.clean(raw_txt)
                    _usage = res.get("usage") or {}
                    # 真实计费统计：空响应/拒答也消耗了 token，一并记账
                    _record_token_usage(messages, _out, _usage, role=role,
                                        slot=p.get("slot", 0), model=p.get("model", ""),
                                        stage=stage, provider=provider)
                    if _is_refusal(raw_txt):
                        errors.append(f"{p['name']}: 上游拒答兜底")
                        skip_provider = True
                        break
                    if not _out:
                        raise RuntimeError("原生接口返回空正文")
                    _record_success(p["name"])
                    return _out
                except InterruptedError:
                    raise
                except Exception as e:
                    _status = int(getattr(e, "status_code", 0) or 0)
                    last_err = f"{provider}原生失败: {str(e)[:100]}"
                    if _is_unreachable(e):
                        _record_failure(p["name"], unreachable=True)
                        errors.append(f"{p['name']}: {last_err}")
                        skip_provider = True
                        break
                    if _status in (429, 500, 502, 503, 504) and attempt == 0:
                        time.sleep(2)
                        continue
                    break
            if skip_provider:
                continue
            native_failed = True
            errors.append(f"{p['name']}: {last_err or (provider + '原生失败')}")
            # 不直接放弃：继续走下面的 OpenAI 兼容回落通道

        # ----- OpenAI 兼容通道（原逻辑；也是新适配器失败后的回落）-----
        max_attempts = 1 if native_failed else 2
        compat_tag = provider if provider in ("openai", "ollama") else (provider + "_compat")
        if p.get("rpm_limited"):
            _rate_limit()
        for attempt in range(max_attempts):
            try:
                if attempt > 0 and p.get("rpm_limited"):
                    _rate_limit()
                if provider == "openai":
                    url = f"{p['base_url']}/chat/completions"
                else:
                    url = _providers.openai_chat_url(provider, p["base_url"])
                extra = {} if native_failed else p.get("extra", {})
                resp = _session().post(
                    url,
                    headers={"Authorization": f"Bearer {p['key']}"},
                    json={**{"model": p["model"], "messages": messages,
                             "temperature": temperature, "max_tokens": max_tokens},
                          **extra},
                    timeout=(10, 120),
                )
                if resp.status_code == 429:
                    time.sleep(2 if attempt == 0 else 5)
                    continue
                if resp.status_code in (500, 502, 503, 504):
                    time.sleep(3)
                    continue
                resp.raise_for_status()
                _record_success(p["name"])
                _data = resp.json()
                _usage = _extract_usage(_data)
                _msg = ((_data.get("choices") or [{}])[0].get("message") or {})
                _txt = (_msg.get("content") or "").strip()
                # 推理模型偶尔把正文全塞进 reasoning_content，content 为空
                if not _txt:
                    _txt = (_msg.get("reasoning_content") or "").strip()
                _out = _oc.clean(_txt)
                # 真实计费统计：上游拒答/空响应也消耗了 token，一并记账
                _record_token_usage(messages, _out, _usage, role=role,
                                    slot=p.get("slot", 0), model=p.get("model", ""),
                                    stage=stage, provider=compat_tag)
                # 上游兜底/拒答话术：当成失败换 key 重试，别把这句话写进正文
                if _is_refusal(_txt):
                    errors.append(f"{p['name']}: 上游拒答兜底")
                    time.sleep(1)
                    continue
                return _out
            except Exception as e:
                errors.append(f"{p['name']}[{compat_tag}]: {str(e)[:80]}")
                _hard = _is_unreachable(e)
                _record_failure(p["name"], unreachable=_hard)
                if _hard:
                    break   # 连接层都不通，重试同一通道只会白等，直接换下一个
                time.sleep(2)
                continue
        _record_failure(p["name"])
    raise RuntimeError(f"所有服务商都失败: {'; '.join(errors) or '未配置 key'}")


def chat_stream(messages: list, temperature: float = 0.85, max_tokens: int = 4000,
                on_delta=None, fast: bool = False, stop_check=None, role: str = "", slot: int = 0,
                stage: str = "") -> str:
    """流式版本：on_delta(str) 每收到一段文本回调一次，返回完整文本
    stop_check: callable, 返回True则立马中断；stage 同时用于遥测分组和单章预算。

    与 chat 同一套 Provider 适配：原生流式失败（尚未输出任何文本时）自动回落 OpenAI 兼容流式；
    若已经吐出部分正文再失败，为避免前端看到重复段落，不回落，直接切下一条线。
    """
    _tr0 = _token_tracker.get()
    if _tr0 is not None:
        _tr0.check_budget()
    stage = stage or role or "general"
    keys = _load_keys()
    writer_providers, fast_providers = _build_providers(keys)
    providers = _order_for_role(fast_providers if fast else writer_providers, role)
    if slot:
        providers = [p for p in providers if p.get("slot") == slot] or providers
    errors = []

    for p in providers:
        if not p["key"]:
            continue
        if not _provider_ok(p["name"]):
            errors.append(f"{p['name']}: 冷却中")
            continue
        provider = _providers.normalize_provider(p.get("provider"))
        native_failed = False

        # ----- 原生 Provider 流式（Anthropic / Gemini）-----
        if provider in _providers.NATIVE_PROVIDERS:
            skip_provider = False
            last_err = ""
            for attempt in range(2):
                emitted = {"v": False}
                state = {}

                def _native_delta(t, _emitted=emitted):
                    _emitted["v"] = True
                    if on_delta:
                        on_delta(t)

                try:
                    if p.get("rpm_limited"):
                        _rate_limit()
                    res = _providers.call_native(provider, p, messages, temperature=temperature,
                                                 max_tokens=max_tokens, stream=True,
                                                 on_delta=_native_delta, stop_check=stop_check, state=state)
                    raw_txt = str(res.get("text") or state.get("text") or "")
                    _out = _oc.clean(raw_txt)
                    _usage = res.get("usage") or state.get("usage") or {}
                    _record_token_usage(messages, _out, _usage, role=role,
                                        slot=p.get("slot", 0), model=p.get("model", ""),
                                        stage=stage, provider=provider)
                    if _is_refusal(raw_txt.strip()):
                        errors.append(f"{p['name']}: 上游拒答兜底")
                        skip_provider = True
                        break
                    if not _out:
                        raise RuntimeError("原生流式接口返回空正文")
                    _record_success(p["name"])
                    return _out
                except InterruptedError:
                    # 用户暂停：已生成部分与已消耗 token 照常记账，异常原样上抛
                    partial = str(state.get("text") or "")
                    if partial or state.get("usage"):
                        _record_token_usage(messages, _oc.clean(partial), state.get("usage"),
                                            role=role, slot=p.get("slot", 0),
                                            model=p.get("model", ""), stage=stage, provider=provider)
                    raise
                except Exception as e:
                    _status = int(getattr(e, "status_code", 0) or 0)
                    last_err = f"{provider}原生流式失败: {str(e)[:100]}"
                    if emitted["v"]:
                        # 已经输出部分文本：不回落，避免同一段正文重复出现
                        errors.append(f"{p['name']}: {last_err}")
                        _record_failure(p["name"], unreachable=_is_unreachable(e))
                        skip_provider = True
                        break
                    if _is_unreachable(e):
                        _record_failure(p["name"], unreachable=True)
                        errors.append(f"{p['name']}: {last_err}")
                        skip_provider = True
                        break
                    if _status in (429, 500, 502, 503, 504) and attempt == 0:
                        time.sleep(2)
                        continue
                    break
            if skip_provider:
                continue
            native_failed = True
            errors.append(f"{p['name']}: {last_err or (provider + '原生流式失败')}")

        # ----- OpenAI 兼容流式（原逻辑；也是新适配器失败后的回落）-----
        max_attempts = 1 if native_failed else 2
        compat_tag = provider if provider in ("openai", "ollama") else (provider + "_compat")
        for attempt in range(max_attempts):
            full = []
            usage = None
            usage_recorded = False
            try:
                if p.get("rpm_limited"):
                    _rate_limit()
                if provider == "openai":
                    url = f"{p['base_url']}/chat/completions"
                else:
                    url = _providers.openai_chat_url(provider, p["base_url"])
                extra = {} if native_failed else p.get("extra", {})
                base_payload = {"model": p["model"], "messages": messages,
                                "temperature": temperature, "max_tokens": max_tokens, "stream": True}
                # 让 OpenAI 兼容网关在流末尾回传真实 usage；不支持的网关（400/422）自动退回普通流式
                base_payload["stream_options"] = {"include_usage": True}

                def _post_stream(payload, _url=url, _extra=extra):
                    return _session().post(
                        _url,
                        headers={"Authorization": f"Bearer {p['key']}"},
                        json={**payload, **_extra},
                        timeout=(10, 120), stream=True,
                    )

                resp = _post_stream(base_payload)
                if resp.status_code in (400, 422) and not native_failed:
                    try:
                        resp.close()
                    except Exception:
                        pass
                    base_payload.pop("stream_options", None)
                    resp = _post_stream(base_payload)
                try:
                    if resp.status_code != 200:
                        errors.append(f"{p['name']}[{compat_tag}]: HTTP {resp.status_code}")
                        _record_failure(p["name"])
                        continue
                    last_recv = time.time()
                    for line in resp.iter_lines():
                        # 立马暂停检查（暂停抛 InterruptedError 走 except InterruptedError 原样上抛）
                        if stop_check and stop_check():
                            raise InterruptedError("用户暂停")
                        # 读超时：60秒没收到有效数据就断开（空行不算收到内容，放在 if not line 之前）
                        if time.time() - last_recv > 60:
                            raise Exception("流式读超时：60秒没收到数据")
                        if not line:
                            continue
                        line = line.decode("utf-8") if isinstance(line, bytes) else line
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].lstrip()
                        if data.strip() == "[DONE]":
                            break
                        try:
                            _obj = json.loads(data)
                        except Exception:
                            continue
                        _u = _extract_usage(_obj)
                        if _u:
                            usage = _u
                        _choices = _obj.get("choices") or []
                        if not _choices:
                            continue
                        _delta = (_choices[0].get("delta") or {})
                        delta = _delta.get("content", "") or ""
                        if delta:
                            full.append(delta)
                            last_recv = time.time()
                            if on_delta:
                                on_delta(delta)
                    _out = _oc.clean("".join(full))
                    _record_token_usage(messages, _out, usage, role=role,
                                        slot=p.get("slot", 0), model=p.get("model", ""),
                                        stage=stage, provider=compat_tag)
                    usage_recorded = True
                    _record_success(p["name"])
                    return _out
                except InterruptedError:
                    # 用户中途暂停：已生成部分与已消耗 token 仍要记账，但异常必须原样上抛
                    _record_token_usage(messages, _oc.clean("".join(full)), usage, role=role,
                                        slot=p.get("slot", 0), model=p.get("model", ""),
                                        stage=stage, provider=compat_tag)
                    usage_recorded = True
                    raise
                finally:
                    # 必须关闭流式连接：非 200 换通道、用户暂停、超时或解析异常都不能泄漏 socket
                    try:
                        resp.close()
                    except Exception:
                        pass
            except InterruptedError:
                # 用户点了暂停：必须原样抛给上层，绝不能当成"这个服务商挂了"去换 key 续写
                raise
            except Exception as e:
                if not usage_recorded and full:
                    _record_token_usage(messages, _oc.clean("".join(full)), usage, role=role,
                                        slot=p.get("slot", 0), model=p.get("model", ""),
                                        stage=stage, provider=compat_tag)
                errors.append(f"{p['name']}[{compat_tag}]: {str(e)[:80]}")
                _record_failure(p["name"], unreachable=_is_unreachable(e))
                continue
        _record_failure(p["name"])
    raise RuntimeError(f"所有服务商都失败: {'; '.join(errors) or '未配置 key'}")
