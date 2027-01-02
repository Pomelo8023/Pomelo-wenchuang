# -*- coding: utf-8 -*-
"""第 5 章：缓存感知 + Provider 适配（Anthropic / Gemini / Ollama 预设）。

验收底线：
- 默认 openai 通道行为不变（由既有 test_token_optimization 覆盖）；
- Anthropic / Gemini 原生协议正确解析正文、缓存读/写 token 与 usage；
- 原生失败自动回落 OpenAI 兼容通道，再失败切下一条线；
- Ollama 预设无密钥也能构建与调用；
- 缓存命中率 / 费用估算按作者填写的单价本地计算，不内置/编造厂商价格。
"""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from engine import cache_aware, llm, prompt_inspector, providers
from engine import mock_llm


class _FakeResp:
    def __init__(self, payload=None, status_code=200, lines=None, text=""):
        self._payload = payload
        self.status_code = status_code
        self._lines = lines or []
        self.text = text or (json.dumps(payload, ensure_ascii=False) if payload else "")
        self.closed = False

    def json(self):
        return self._payload

    def iter_lines(self):
        for x in self._lines:
            yield x

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kw):
        self.calls.append({"url": url, **kw})
        return self.responses.pop(0)


def _patch_one(monkeypatch, p):
    monkeypatch.setattr(llm, "_load_keys", lambda: {})
    monkeypatch.setattr(llm, "_build_providers", lambda keys: ([p], [p]))
    monkeypatch.setattr(llm, "_order_for_role", lambda providers_, role: providers_)
    monkeypatch.setattr(llm, "_provider_ok", lambda name: True)
    monkeypatch.setattr(llm, "_record_success", lambda name: None)
    monkeypatch.setattr(llm, "_record_failure", lambda name, unreachable=False: None)


def _native_provider(provider, **kw):
    p = {"name": "custom-1", "slot": 1, "base_url": "", "model": "m",
         "key": "test-key", "provider": provider, "rpm_limited": False,
         "behavior": {}, "extra": {}}
    p.update(kw)
    return p


def test_provider_presets_and_build_providers():
    assert providers.normalize_provider("ANTHROPIC") == "anthropic"
    assert providers.normalize_provider("unknown-x") == "openai"
    assert set(providers.PROVIDERS) == {"openai", "anthropic", "gemini", "ollama"}
    assert providers.preset("gemini")["cache_mode"] == "automatic_prefix"
    assert providers.preset("anthropic")["cache_mode"] == "explicit_breakpoint"

    keys = {
        "PROVIDER1": "anthropic", "MODEL1": "claude-sonnet-4-5", "API_KEY1": "sk-ant",
        "PROVIDER2": "ollama", "MODEL2": "qwen2.5:7b", "BASE_URL2": "http://127.0.0.1:11434",
        "PROVIDER3": "gemini", "MODEL3": "gemini-2.5-flash", "API_KEY3": "g-key",
    }
    writer, _ = llm._build_providers(keys)
    by = {p["slot"]: p for p in writer}
    assert by[1]["provider"] == "anthropic" and by[1]["base_url"] == "https://api.anthropic.com"
    assert by[2]["provider"] == "ollama" and by[2]["key"] == "ollama"
    assert by[3]["provider"] == "gemini" and by[3]["base_url"].startswith("https://generativelanguage.googleapis.com")
    # 未带密钥的 openai 仍按原规则跳过
    writer2, _ = llm._build_providers({"BASE_URL1": "https://x/v1", "MODEL1": "m"})
    assert writer2 == []


def test_anthropic_native_chat_and_cache_usage(monkeypatch):
    p = _native_provider("anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5")
    _patch_one(monkeypatch, p)
    payload = {
        "content": [{"type": "text", "text": "账本上的编号"}],
        "usage": {"input_tokens": 100, "output_tokens": 40,
                  "cache_read_input_tokens": 800, "cache_creation_input_tokens": 200},
    }
    fs = _FakeSession([_FakeResp(payload=payload)])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        out = llm.chat([{"role": "system", "content": "稳定的写法规则"},
                        {"role": "user", "content": "本章任务单"}], role="writer", max_tokens=1234)
    finally:
        llm.stop_token_tracking()
    assert out == "账本上的编号"
    call = fs.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == "test-key"
    assert call["headers"]["anthropic-version"] == "2023-06-01"
    body = call["json"]
    assert body["max_tokens"] == 1234 and body["model"] == "claude-sonnet-4-5"
    assert body["system"][0]["text"] == "稳定的写法规则"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["messages"][0] == {"role": "user", "content": "本章任务单"}
    s = tr.snapshot()
    assert s["input_tokens"] == 1100 and s["cached_tokens"] == 800 and s["cache_write_tokens"] == 200
    assert s["output_tokens"] == 40 and s["total_tokens"] == 1140
    assert s["by_provider"]["anthropic"]["cached_tokens"] == 800
    assert s["by_provider"]["anthropic"]["cache_write_tokens"] == 200
    assert "缓存读800" in tr.summary_text()


def test_anthropic_stream_usage_and_deltas(monkeypatch):
    p = _native_provider("anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-4-5")
    _patch_one(monkeypatch, p)
    lines = [
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":50,"cache_read_input_tokens":1000,"cache_creation_input_tokens":0}}}',
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"\xe7\xac\xac\xe4\xb8\x80\xe6\xae\xb5"}}',
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"\xe7\xac\xac\xe4\xba\x8c\xe6\xae\xb5"}}',
        b'data: {"type":"message_delta","usage":{"output_tokens":30}}',
        b'data: {"type":"message_stop"}',
    ]
    fs = _FakeSession([_FakeResp(status_code=200, lines=lines)])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    deltas = []
    tr = llm.start_token_tracking()
    try:
        out = llm.chat_stream([{"role": "system", "content": "sys"},
                               {"role": "user", "content": "task"}],
                              on_delta=deltas.append, role="writer")
    finally:
        llm.stop_token_tracking()
    assert out == "第一段第二段" and deltas == ["第一段", "第二段"]
    s = tr.snapshot()
    assert s["input_tokens"] == 1050 and s["cached_tokens"] == 1000
    assert s["output_tokens"] == 30 and s["cache_write_tokens"] == 0
    assert fs.calls[0]["json"].get("stream") is True


def test_gemini_native_chat_and_cache(monkeypatch):
    p = _native_provider("gemini", model="gemini-2.5-flash", key="g-key")
    _patch_one(monkeypatch, p)
    payload = {
        "candidates": [{"content": {"parts": [{"text": "旧街的灯"}]}}],
        "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 50,
                          "totalTokenCount": 250, "cachedContentTokenCount": 150},
    }
    fs = _FakeSession([_FakeResp(payload=payload)])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        out = llm.chat([{"role": "system", "content": "规则"}, {"role": "user", "content": "写"}],
                       role="writer")
    finally:
        llm.stop_token_tracking()
    assert out == "旧街的灯"
    call = fs.calls[0]
    assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert call["headers"]["x-goog-api-key"] == "g-key"
    body = call["json"]
    assert body["systemInstruction"]["parts"][0]["text"] == "规则"
    assert body["contents"][0]["role"] == "user"
    s = tr.snapshot()
    assert s["input_tokens"] == 200 and s["cached_tokens"] == 150 and s["output_tokens"] == 50
    assert s["by_provider"]["gemini"]["calls"] == 1


def test_native_failure_falls_back_to_openai_compat_then_next_slot(monkeypatch):
    anthropic = _native_provider("anthropic", base_url="https://api.anthropic.com")
    ok = {"choices": [{"message": {"content": "回落通道成功"}}],
          "usage": {"prompt_tokens": 80, "completion_tokens": 10, "total_tokens": 90,
                    "prompt_tokens_details": {"cached_tokens": 20}}}
    fs = _FakeSession([
        _FakeResp(status_code=404, text="not found"),
        _FakeResp(payload=ok, status_code=200),
    ])
    _patch_one(monkeypatch, anthropic)
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        out = llm.chat([{"role": "user", "content": "写"}], role="writer")
    finally:
        llm.stop_token_tracking()
    assert out == "回落通道成功"
    assert len(fs.calls) == 2
    assert fs.calls[0]["url"] == "https://api.anthropic.com/v1/messages"
    assert fs.calls[1]["url"] == "https://api.anthropic.com/v1/chat/completions"
    assert fs.calls[1]["json"]["messages"][0]["content"] == "写"
    s = tr.snapshot()
    assert s["cached_tokens"] == 20
    assert s["by_provider"].get("anthropic_compat", {}).get("calls") == 1

    # 原生 + 回落都失败 → 切下一条线（openai 默认通道）成功
    bad = _native_provider("gemini", model="gemini-2.5-flash")
    good = {"name": "custom-2", "slot": 2, "base_url": "http://second/v1", "model": "m2",
            "key": "k2", "provider": "openai", "rpm_limited": False, "behavior": {}, "extra": {}}
    fs2 = _FakeSession([
        _FakeResp(status_code=404, text="gemini no"),
        _FakeResp(status_code=404, text="compat no"),
        _FakeResp(payload={"choices": [{"message": {"content": "第三条线成功"}}]}, status_code=200),
    ])
    monkeypatch.setattr(llm, "_load_keys", lambda: {})
    monkeypatch.setattr(llm, "_build_providers", lambda keys: ([bad, good], [bad, good]))
    monkeypatch.setattr(llm, "_order_for_role", lambda providers_, role: providers_)
    monkeypatch.setattr(llm, "_session", lambda: fs2)
    out2 = llm.chat([{"role": "user", "content": "写"}], role="writer")
    assert out2 == "第三条线成功"
    urls = [c["url"] for c in fs2.calls]
    assert urls[0].startswith("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent")
    assert urls[1] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert urls[2] == "http://second/v1/chat/completions"


def test_ollama_provider_without_key(monkeypatch):
    p = _native_provider("ollama", base_url="http://127.0.0.1:11434", model="qwen2.5:7b", key="ollama")
    _patch_one(monkeypatch, p)
    payload = {"choices": [{"message": {"content": "本地模型输出"}}],
               "usage": {"prompt_tokens": 30, "completion_tokens": 8, "total_tokens": 38}}
    fs = _FakeSession([_FakeResp(payload=payload)])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        out = llm.chat([{"role": "user", "content": "写"}])
    finally:
        llm.stop_token_tracking()
    assert out == "本地模型输出"
    assert fs.calls[0]["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert fs.calls[0]["headers"]["Authorization"] == "Bearer ollama"
    assert tr.snapshot()["by_provider"]["ollama"]["calls"] == 1


def test_cache_plan_and_cost_math():
    long_sys = "写法规则与书级风格。" * 260  # 约 2860 字 ≈ 1900 token
    plan = cache_aware.plan_messages(
        [{"role": "system", "content": long_sys}, {"role": "user", "content": "任务单"}],
        provider="anthropic")
    assert plan["mode"] == "explicit_breakpoint" and plan["eligible"] is True
    assert plan["static_prefix"]["tokens"] >= 1024 and plan["dynamic_tail"]["tokens"] > 0
    assert cache_aware.plan_messages([{"role": "system", "content": "短"}], "openai")["eligible"] is False
    assert cache_aware.plan_messages([{"role": "system", "content": "短"}], "ollama")["mode"] == "none"

    keys = {"PRICE_INPUT": "10", "PRICE_CACHED_INPUT": "1", "PRICE_OUTPUT": "20"}
    c = cache_aware.compute_cost(1000, 100, cached_tokens=600, cache_write_tokens=100, keys=keys)
    assert c["configured"] is True
    assert c["base_cost"] == pytest.approx(0.012)
    assert c["actual_cost"] == pytest.approx(0.00685)
    assert c["saved"] == pytest.approx(0.00515)
    # 未填单价：不给金额
    c0 = cache_aware.compute_cost(1000, 100, cached_tokens=600, keys={})
    assert c0["configured"] is False and c0["actual_cost"] is None and c0["saved"] is None
    # 只写不读（cache_write 有溢价）时净节省可以为负
    c2 = cache_aware.compute_cost(1000, 0, cached_tokens=0, cache_write_tokens=1000, keys=keys)
    assert c2["saved"] < 0


def test_progress_and_report_expose_cache_cost(tmp_path, monkeypatch):
    import config, main
    from database import crud
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(crud, "load_keys", lambda: {"PRICE_INPUT": "10", "PRICE_CACHED_INPUT": "1", "PRICE_OUTPUT": "20"})
    c = TestClient(main.app)
    r = c.post("/api/projects", json={"name": "cache-book", "title": "缓存测试"})
    assert r.status_code in (200, 201), r.text
    db = config.get_project_db("cache-book")
    crud.init_db(db)
    conn = crud.get_conn(db)
    detail = json.dumps({
        "cached_tokens": 600, "cache_write_tokens": 100,
        "by_stage": {"writing": {"calls": 1, "input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100}},
        "by_provider": {"anthropic": {"calls": 1, "input_tokens": 1000, "output_tokens": 100,
                                      "total_tokens": 1100, "cached_tokens": 600, "cache_write_tokens": 100}},
    }, ensure_ascii=False)
    conn.execute("INSERT OR REPLACE INTO token_usage(chapter,input_tokens,output_tokens,total_tokens,calls,estimated_calls,detail_json) "
                 "VALUES(?,?,?,?,?,?,?)", (1, 1000, 100, 1100, 1, 0, detail))
    conn.commit()
    conn.close()
    r = c.get("/api/projects/cache-book/progress")
    assert r.status_code == 200, r.text
    tu = r.json()["token_usage"]
    assert tu["cached_tokens"] == 600 and tu["cache_write_tokens"] == 100
    assert tu["cache"]["hit_rate_pct"] == 60.0
    assert tu["cost"]["configured"] is True
    assert tu["cost"]["saved"] == pytest.approx(0.00515)
    assert tu["by_provider"]["anthropic"]["cached_tokens"] == 600
    # 没填单价时 configured=False
    monkeypatch.setattr(crud, "load_keys", lambda: {})
    tu2 = c.get("/api/projects/cache-book/progress").json()["token_usage"]
    assert tu2["cost"]["configured"] is False and tu2["cache"]["hit_rate_pct"] == 60.0


def test_prompt_inspector_cache_and_save_keys_provider(tmp_path, monkeypatch):
    res = mock_llm.run_mock_chain(root=tmp_path, name="cache-inspect")
    assert res["ok"], res
    d = prompt_inspector.inspect(res["root"], chapter=1)
    assert "cache" in d and d["cache"]["static_prefix"]["tokens"] > 0
    assert d["cache"]["dynamic_tail"]["tokens"] > 0
    assert d["cache"]["mode"] in ("explicit_breakpoint", "automatic_prefix", "none")

    # 保存 Provider 与单价到临时密钥文件（不碰真实配置）
    from database import crud
    kp = tmp_path / "keys.json"
    monkeypatch.setattr(crud, "KEYS_FILE", str(kp))
    crud.save_keys({"PROVIDER1": "anthropic", "BASE_URL1": "https://api.anthropic.com",
                    "MODEL1": "claude-sonnet-4-5", "API_KEY1": "sk-test",
                    "PRICE_INPUT": "2", "PRICE_CACHED_INPUT": "0.2", "PRICE_OUTPUT": "8"})
    saved = crud.load_keys()
    assert saved["PROVIDER1"] == "anthropic"
    assert saved["PRICE_INPUT"] == "2.0" and saved["PRICE_CACHED_INPUT"] == "0.2"
    crud.save_keys({"PROVIDER1": "hack-type"})
    assert crud.load_keys()["PROVIDER1"] == "openai"
