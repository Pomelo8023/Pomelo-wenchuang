# -*- coding: utf-8 -*-
"""原生 Provider 适配（Anthropic / Gemini）与 Ollama/OpenAI 兼容通道辅助。

设计原则（第 5 章）：
- 不改引擎调用签名：上层仍只调用 llm.chat / llm.chat_stream(messages, ...)；
- 默认 provider=openai，完全走原来的 /chat/completions，老配置零变化；
- anthropic / gemini 走原生协议，支持把 usage / cache_read / cache_write 映射成统一 token 口径；
- 原生通道失败时由 llm.py 自动回落 OpenAI 兼容通道，再失败才切换下一条线；
- 所有新协议都只依赖 requests，不引入 SDK / 新依赖，保证单 APK / 离线部署不受影响。
"""
from __future__ import annotations

import json
import re

PRESETS = {
    "openai": {
        "label": "OpenAI 兼容",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o",
        "key_required": True,
        "cache_mode": "automatic_prefix",
        "hint": "任何 OpenAI 兼容接口：DeepSeek、智谱、硅基流动、Kimi、通义等",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "base_url": "https://api.anthropic.com",
        "model": "claude-sonnet-4-5",
        "key_required": True,
        "cache_mode": "explicit_breakpoint",
        "hint": "原生 /v1/messages；system 自动加 cache_control 断点，缓存读/写 token 真实入账",
    },
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
        "key_required": True,
        "cache_mode": "automatic_prefix",
        "hint": "原生 generateContent；自动前缀缓存由服务端处理，读取时回传 cachedContentTokenCount",
    },
    "ollama": {
        "label": "Ollama 本地",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "key_required": False,
        "cache_mode": "none",
        "hint": "本机 / 局域网 Ollama，OpenAI 兼容 /v1/chat/completions；密钥可留空",
    },
}

PROVIDERS = tuple(PRESETS.keys())
NATIVE_PROVIDERS = ("anthropic", "gemini")


class ProviderHTTPError(RuntimeError):
    """带 HTTP 状态码的 Provider 错误，方便上层判断是否值得重试。"""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = int(status_code or 0)


def normalize_provider(value) -> str:
    v = str(value or "").strip().lower()
    return v if v in PRESETS else "openai"


def preset(provider: str) -> dict:
    return dict(PRESETS[normalize_provider(provider)])


def _headers(provider: str, key: str) -> dict:
    p = normalize_provider(provider)
    k = str(key or "")
    if p == "anthropic":
        h = {"x-api-key": k, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        return h
    if p == "gemini":
        h = {"content-type": "application/json"}
        if k:
            h["x-goog-api-key"] = k
        return h
    h = {"content-type": "application/json"}
    if k:
        h["Authorization"] = f"Bearer {k}"
    return h


def _content_text(content) -> str:
    if isinstance(content, list):
        parts = []
        for x in content:
            if isinstance(x, dict):
                parts.append(str(x.get("text") or ""))
            else:
                parts.append(str(x or ""))
        return "".join(parts)
    return str(content or "")


def _split_messages(messages) -> tuple[str, list]:
    """拆成 system 静态前缀 + 其余对话消息；不改原 messages 结构。"""
    systems = []
    others = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user").lower()
        text = _content_text(m.get("content"))
        if role in ("system", "developer"):
            if text:
                systems.append(text)
        else:
            others.append(("assistant" if role == "assistant" else "user", text))
    if not others:
        others = [("user", "")]
    return "\n\n".join(systems), others


def anthropic_messages_url(base_url: str) -> str:
    b = str(base_url or PRESETS["anthropic"]["base_url"]).strip().rstrip("/")
    if b.endswith("/messages"):
        return b
    if b.endswith("/v1"):
        return b + "/messages"
    return b + "/v1/messages"


def gemini_url(base_url: str, model: str, stream: bool = False) -> str:
    b = str(base_url or PRESETS["gemini"]["base_url"]).strip().rstrip("/")
    m = re.match(r"^(.*?/v1(?:beta|alpha)?)/models/[^:]+:(?:generateContent|streamGenerateContent)(?:\?.*)?$", b)
    if m:
        root = m.group(1)
    elif re.search(r"/v1(?:beta|alpha)?$", b):
        root = b
    else:
        root = b + "/v1beta"
    model = str(model or "").strip()
    action = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return f"{root}/models/{model}:{action}"


def openai_chat_url(provider: str, base_url: str) -> str:
    """OpenAI 兼容通道 URL：用于 Ollama 规范化，以及 Anthropic/Gemini 原生失败时的回落。"""
    p = normalize_provider(provider)
    b = str(base_url or PRESETS[p]["base_url"]).strip().rstrip("/")
    if b.endswith("/chat/completions"):
        return b
    if p == "gemini":
        if b.endswith("/openai"):
            return b + "/chat/completions"
        root = re.sub(r"/v1(?:beta|alpha)?$", "", b)
        return root + "/v1beta/openai/chat/completions"
    if p == "anthropic":
        if b.endswith("/v1"):
            return b + "/chat/completions"
        if b.endswith("/v1/messages"):
            return b[:-len("/messages")] + "/chat/completions"
        return b + "/v1/chat/completions"
    if p == "ollama":
        if not re.search(r"/v1(?:/|$)", b):
            b = b + "/v1"
        return b + "/chat/completions"
    return b + "/chat/completions"


def _clamp_temp(v) -> float:
    try:
        t = float(v)
    except Exception:
        t = 0.85
    return max(0.0, min(1.0, t))


def _anthropic_usage(raw: dict) -> dict:
    u = raw if isinstance(raw, dict) else {}
    try:
        base_in = int(u.get("input_tokens") or 0)
        out = int(u.get("output_tokens") or 0)
        read = int(u.get("cache_read_input_tokens") or 0)
        write = int(u.get("cache_creation_input_tokens") or 0)
    except (TypeError, ValueError):
        base_in = out = read = write = 0
    prompt_total = base_in + read + write
    return {
        "prompt_tokens": prompt_total,
        "completion_tokens": out,
        "total_tokens": prompt_total + out,
        "cached_tokens": read,
        "cache_write_tokens": write,
        "provider": "anthropic",
    }


def _gemini_usage(raw: dict) -> dict:
    m = raw if isinstance(raw, dict) else {}
    try:
        prompt = int(m.get("promptTokenCount") or 0)
        out = int(m.get("candidatesTokenCount") or 0)
        total = int(m.get("totalTokenCount") or (prompt + out))
        cached = int(m.get("cachedContentTokenCount") or 0)
    except (TypeError, ValueError):
        prompt = out = cached = total = 0
    if not total:
        total = prompt + out
    return {
        "prompt_tokens": prompt,
        "completion_tokens": out,
        "total_tokens": total,
        "cached_tokens": cached,
        "cache_write_tokens": 0,
        "provider": "gemini",
    }


def _line_text(raw) -> str:
    if isinstance(raw, bytes):
        try:
            return raw.decode("utf-8")
        except Exception:
            return raw.decode("utf-8", errors="replace")
    return str(raw or "")


def _raise_http(resp, provider: str):
    status = int(getattr(resp, "status_code", 0) or 0)
    body = ""
    try:
        if hasattr(resp, "text") and resp.text:
            body = str(resp.text)[:200]
        else:
            body = str(getattr(resp, "content", "") or "")[:200]
    except Exception:
        body = ""
    raise ProviderHTTPError(status or 500, f"{provider} HTTP {status}: {body[:160]}")


def _anthropic_messages_payload(messages, temperature, max_tokens, stream: bool) -> tuple[dict, str]:
    system_text, others = _split_messages(messages)
    msgs = []
    for role, text in others:
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": role, "content": text})
    if not msgs:
        msgs = [{"role": "user", "content": ""}]
    # Anthropic 要求对话从 user 开始；若有尾随 assistant 前缺 user，补一个空 user 占位
    if msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "（继续）"})
    payload = {
        "model": "",
        "max_tokens": int(max_tokens or 4000),
        "temperature": _clamp_temp(temperature),
        "messages": msgs,
    }
    if system_text:
        payload["system"] = [{
            "type": "text",
            "text": system_text,
            "cache_control": {"type": "ephemeral"},
        }]
    if stream:
        payload["stream"] = True
    return payload, system_text


def _call_anthropic(cfg: dict, messages, temperature, max_tokens, stream=False,
                    on_delta=None, stop_check=None, state=None) -> dict:
    from engine import llm as _llm
    url = anthropic_messages_url(cfg.get("base_url") or PRESETS["anthropic"]["base_url"])
    payload, _sys = _anthropic_messages_payload(messages, temperature, max_tokens, stream)
    payload["model"] = str(cfg.get("model") or "")
    resp = _llm._session().post(url, headers=_headers("anthropic", cfg.get("key") or ""),
                                json=payload, timeout=(10, 120), stream=bool(stream))
    try:
        if int(getattr(resp, "status_code", 0) or 0) != 200:
            _raise_http(resp, "anthropic")
        if not stream:
            data = resp.json()
            blocks = data.get("content") or []
            text = "".join(str(b.get("text") or "") for b in blocks
                           if isinstance(b, dict) and (b.get("type") == "text" or "text" in b))
            usage = _anthropic_usage(data.get("usage") or {})
            if state is not None:
                state["text"] = text
                state["usage"] = usage
            return {"text": text, "usage": usage}
        parts = []
        raw_usage = {}
        if state is not None:
            state["text"] = ""
            state["usage"] = None
        for raw_line in resp.iter_lines():
            if stop_check and stop_check():
                raise InterruptedError("用户暂停")
            line = _line_text(raw_line).strip()
            if not line.startswith("data:"):
                continue
            data_txt = line[5:].strip()
            if not data_txt or data_txt == "[DONE]":
                continue
            try:
                obj = json.loads(data_txt)
            except Exception:
                continue
            typ = str(obj.get("type") or "")
            if typ == "error":
                err = obj.get("error") if isinstance(obj.get("error"), dict) else {}
                raise ProviderHTTPError(int(err.get("status") or 500) or 500,
                                        f"anthropic stream error: {str(err.get('message') or '')[:140]}")
            if typ == "message_start":
                u = ((obj.get("message") or {}).get("usage") or {})
                if isinstance(u, dict):
                    raw_usage.update(u)
            elif typ == "content_block_delta":
                delta = obj.get("delta") or {}
                if str(delta.get("type") or "") in ("text_delta", "") and delta.get("text"):
                    t = str(delta.get("text") or "")
                    parts.append(t)
                    if state is not None:
                        state["text"] = "".join(parts)
                    if on_delta:
                        on_delta(t)
            elif typ == "message_delta":
                u = obj.get("usage") or {}
                if isinstance(u, dict):
                    if u.get("output_tokens") is not None:
                        raw_usage["output_tokens"] = u.get("output_tokens")
                    for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                        if u.get(k) is not None:
                            raw_usage[k] = u.get(k)
            elif typ == "message_stop":
                break
        text = "".join(parts)
        usage = _anthropic_usage(raw_usage)
        if state is not None:
            state["text"] = text
            state["usage"] = usage
        return {"text": text, "usage": usage}
    finally:
        try:
            resp.close()
        except Exception:
            pass


def _gemini_payload(messages, temperature, max_tokens) -> dict:
    system_text, others = _split_messages(messages)
    contents = []
    for role, text in others:
        r = "model" if role == "assistant" else "user"
        if contents and contents[-1].get("role") == r:
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": r, "parts": [{"text": text}]})
    payload = {
        "contents": contents or [{"role": "user", "parts": [{"text": ""}]}],
        "generationConfig": {
            "temperature": float(temperature if temperature is not None else 0.85),
            "maxOutputTokens": int(max_tokens or 4000),
        },
    }
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}
    return payload


def _gemini_text(data: dict) -> str:
    cands = data.get("candidates") or []
    if not cands:
        pf = data.get("promptFeedback") or {}
        if pf.get("blockReason"):
            raise ProviderHTTPError(400, f"gemini blocked: {pf.get('blockReason')}")
        return ""
    parts = ((cands[0] or {}).get("content") or {}).get("parts") or []
    out = []
    for p in parts:
        if not isinstance(p, dict):
            continue
        if p.get("thought") is True:
            continue
        t = p.get("text")
        if t:
            out.append(str(t))
    return "".join(out)


def _call_gemini(cfg: dict, messages, temperature, max_tokens, stream=False,
                 on_delta=None, stop_check=None, state=None) -> dict:
    from engine import llm as _llm
    model = str(cfg.get("model") or "")
    url = gemini_url(cfg.get("base_url") or PRESETS["gemini"]["base_url"], model, stream=bool(stream))
    payload = _gemini_payload(messages, temperature, max_tokens)
    resp = _llm._session().post(url, headers=_headers("gemini", cfg.get("key") or ""),
                                json=payload, timeout=(10, 120), stream=bool(stream))
    try:
        if int(getattr(resp, "status_code", 0) or 0) != 200:
            _raise_http(resp, "gemini")
        if not stream:
            data = resp.json()
            text = _gemini_text(data)
            usage = _gemini_usage(data.get("usageMetadata") or {})
            if state is not None:
                state["text"] = text
                state["usage"] = usage
            return {"text": text, "usage": usage}
        parts = []
        last_meta = {}
        if state is not None:
            state["text"] = ""
            state["usage"] = None
        for raw_line in resp.iter_lines():
            if stop_check and stop_check():
                raise InterruptedError("用户暂停")
            line = _line_text(raw_line).strip()
            if not line.startswith("data:"):
                continue
            data_txt = line[5:].strip()
            if not data_txt or data_txt == "[DONE]":
                continue
            try:
                obj = json.loads(data_txt)
            except Exception:
                continue
            if obj.get("error"):
                err = obj.get("error") or {}
                raise ProviderHTTPError(int(err.get("code") or 500) or 500,
                                        f"gemini stream error: {str(err.get('message') or '')[:140]}")
            meta = obj.get("usageMetadata")
            if isinstance(meta, dict) and meta:
                last_meta = meta
            t = _gemini_text(obj)
            if t:
                parts.append(t)
                if state is not None:
                    state["text"] = "".join(parts)
                if on_delta:
                    on_delta(t)
        text = "".join(parts)
        usage = _gemini_usage(last_meta)
        if state is not None:
            state["text"] = text
            state["usage"] = usage
        return {"text": text, "usage": usage}
    finally:
        try:
            resp.close()
        except Exception:
            pass


def call_native(provider: str, cfg: dict, messages, temperature=0.85, max_tokens=4000,
                stream: bool = False, on_delta=None, stop_check=None, state=None) -> dict:
    """按 provider 原生协议请求一次，返回 {text, usage}；失败抛异常（含 ProviderHTTPError）。"""
    p = normalize_provider(provider)
    if p == "anthropic":
        return _call_anthropic(cfg, messages, temperature, max_tokens, stream=stream,
                               on_delta=on_delta, stop_check=stop_check, state=state)
    if p == "gemini":
        return _call_gemini(cfg, messages, temperature, max_tokens, stream=stream,
                            on_delta=on_delta, stop_check=stop_check, state=state)
    raise ValueError(f"不支持的原生 Provider：{provider}")


def simple_call(provider: str, base_url: str, model: str, api_key: str, messages,
                temperature: float = 0.7, max_tokens: int = 200, extra: dict | None = None) -> tuple:
    """给「试一下这条线」与「入职考试」用的一次性调用；返回 (content, reasoning, ms)。

    与主链路复用同一套 Provider 适配，避免测试通过但正式调用不兼容。
    """
    import time as _time
    import requests
    p = normalize_provider(provider)
    cfg = {"base_url": base_url, "model": model, "key": api_key or ""}
    t0 = _time.time()
    if p in NATIVE_PROVIDERS:
        res = call_native(p, cfg, messages, temperature=temperature, max_tokens=max_tokens, stream=False)
        return str(res.get("text") or "").strip(), "", int((_time.time() - t0) * 1000)
    url = openai_chat_url(p, base_url) if p == "ollama" else (f"{str(base_url).rstrip('/')}/chat/completions")
    resp = requests.post(
        url,
        headers=_headers(p, api_key or ""),
        json={"model": model, "messages": messages,
              "temperature": temperature, "max_tokens": max_tokens, **(extra or {})},
        timeout=(10, 180),
    )
    ms = int((_time.time() - t0) * 1000)
    if resp.status_code != 200:
        raise ProviderHTTPError(resp.status_code, f"HTTP {resp.status_code}：{resp.text[:160]}")
    try:
        msg = (resp.json()["choices"][0]["message"] or {})
        content = (msg.get("content") or "").strip()
        reasoning = (msg.get("reasoning_content") or "").strip()
        return content, reasoning, ms
    except Exception as e:
        raise ProviderHTTPError(500, f"返回格式异常：{str(e)[:120]}")
