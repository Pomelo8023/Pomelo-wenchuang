# -*- coding: utf-8 -*-
"""灵云文创 · LLM 客户端（Agnes 3.0 Flash 为主，多服务商容灾 + 熔断）"""
import json
from engine import output_contract as _oc
import time
import threading
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter

from config import KEYS_PATH as KEYS_FILE
import diagnostics as _diag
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


def _build_providers(keys: dict) -> tuple[list, list]:
    # 最多 9 个配置：主力 + 备用若干
    writer = []
    for i in range(1, MAX_SLOTS + 1):
        base_url = keys.get(f"BASE_URL{i}", "")
        model = keys.get(f"MODEL{i}", "")
        api_key = keys.get(f"API_KEY{i}", "")
        if base_url and model and api_key:
            beh = _load_behavior(keys, i)
            writer.append({"name": f"custom-{i}", "slot": i, "base_url": base_url,
                           "model": model, "key": api_key,
                           # 限流只对免费额度网关生效：官方/自建端点不限，避免白白拖慢写作
                           "rpm_limited": _is_free_gateway(base_url),
                           "behavior": beh,
                           "extra": _extra_payload(base_url, beh)})
    fast = writer  # 快速模式和写作模式用同一个
    return writer, fast


def chat(messages: list, temperature: float = 0.85, max_tokens: int = 4000, fast: bool = False,
         role: str = "", slot: int = 0) -> str:
    """自动容灾：熔断 + 多 key 轮换 + 429 退避。role 用来挑首选模型（writer/reviser/judge）"""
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
        # 每个 provider 最多重试 2 次
        for attempt in range(2):
            try:
                if p.get("rpm_limited"):
                    _rate_limit()
                resp = _session().post(
                    f"{p['base_url']}/chat/completions",
                    headers={"Authorization": f"Bearer {p['key']}"},
                    json={**{"model": p["model"], "messages": messages,
                             "temperature": temperature, "max_tokens": max_tokens},
                          **p.get("extra", {})},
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
                _msg = resp.json()["choices"][0]["message"] or {}
                _txt = (_msg.get("content") or "").strip()
                # 推理模型偶尔把正文全塞进 reasoning_content，content 为空
                if not _txt:
                    _txt = (_msg.get("reasoning_content") or "").strip()
                # 上游兜底/拒答话术：当成失败换 key 重试，别把这句话写进正文
                if _is_refusal(_txt):
                    errors.append(f"{p['name']}: 上游拒答兜底")
                    time.sleep(1)
                    continue
                return _oc.clean(_txt)
            except Exception as e:
                errors.append(f"{p['name']}: {str(e)[:80]}")
                _hard = _is_unreachable(e)
                _record_failure(p["name"], unreachable=_hard)
                if _hard:
                    break   # 连接层都不通，重试同一通道只会白等，直接换下一个
                time.sleep(2)
                continue
        _record_failure(p["name"])
    raise RuntimeError(f"所有服务商都失败: {'; '.join(errors) or '未配置 key'}")


def chat_stream(messages: list, temperature: float = 0.85, max_tokens: int = 4000,
                on_delta=None, fast: bool = False, stop_check=None, role: str = "", slot: int = 0) -> str:
    """流式版本：on_delta(str) 每收到一段文本回调一次，返回完整文本
    stop_check: callable, 返回True则立马中断"""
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
        try:
            if p.get("rpm_limited"):
                _rate_limit()
            resp = _session().post(
                f"{p['base_url']}/chat/completions",
                headers={"Authorization": f"Bearer {p['key']}"},
                json={**{"model": p["model"], "messages": messages,
                         "temperature": temperature, "max_tokens": max_tokens, "stream": True},
                      **p.get("extra", {})},
                timeout=(10, 120), stream=True,
            )
            try:
                if resp.status_code != 200:
                    errors.append(f"{p['name']}: HTTP {resp.status_code}")
                    _record_failure(p["name"])
                    continue
                full = []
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
                        _choice = (json.loads(data).get("choices") or [{}])[0]
                        _delta = _choice.get("delta") or {}
                        delta = _delta.get("content", "") or ""
                    except Exception:
                        continue
                    if delta:
                        full.append(delta)
                        last_recv = time.time()
                        if on_delta:
                            on_delta(delta)
                _record_success(p["name"])
                return _oc.clean("".join(full))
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
            errors.append(f"{p['name']}: {str(e)[:80]}")
            _record_failure(p["name"], unreachable=_is_unreachable(e))
            continue
    raise RuntimeError(f"所有服务商都失败: {'; '.join(errors) or '未配置 key'}")
