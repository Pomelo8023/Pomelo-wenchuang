# -*- coding: utf-8 -*-
"""Token 真实统计 + 合并模型调用 + 重写预算的回归测试。"""
import json
import sqlite3

from engine import llm
from engine import continuity_guard as cg
from engine import acceptance


class _FakeResp:
    def __init__(self, payload=None, status_code=200, lines=None):
        self._payload = payload
        self.status_code = status_code
        self._lines = lines or []
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload

    def iter_lines(self):
        for x in self._lines:
            yield x

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(kw)
        return self.responses.pop(0)


def _one_provider(monkeypatch):
    p = {"name": "fake", "slot": 1, "base_url": "http://fake", "model": "fake-model",
         "key": "dummy", "rpm_limited": False, "extra": {}}
    monkeypatch.setattr(llm, "_load_keys", lambda: {})
    monkeypatch.setattr(llm, "_build_providers", lambda keys: ([p], [p]))
    monkeypatch.setattr(llm, "_order_for_role", lambda providers, role: providers)
    monkeypatch.setattr(llm, "_provider_ok", lambda name: True)
    monkeypatch.setattr(llm, "_record_success", lambda name: None)
    monkeypatch.setattr(llm, "_record_failure", lambda name, unreachable=False: None)


def test_chat_records_real_usage(monkeypatch):
    _one_provider(monkeypatch)
    payload = {"choices": [{"message": {"content": "正文内容"}}],
               "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150,
                         "prompt_tokens_details": {"cached_tokens": 20}}}
    fs = _FakeSession([_FakeResp(payload=payload)])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        out = llm.chat([{"role": "user", "content": "写一段"}], role="writer")
    finally:
        llm.stop_token_tracking()
    assert out == "正文内容"
    s = tr.snapshot()
    assert s["input_tokens"] == 120 and s["output_tokens"] == 30 and s["total_tokens"] == 150
    assert s["calls"] == 1 and s["real_calls"] == 1 and s["estimated_calls"] == 0
    assert s["cached_tokens"] == 20
    assert s["by_role"]["writer"]["total_tokens"] == 150
    assert "真实" in tr.summary_text()


def test_chat_without_usage_marks_estimated(monkeypatch):
    _one_provider(monkeypatch)
    fs = _FakeSession([_FakeResp(payload={"choices": [{"message": {"content": "六个字的正文"}}]})])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        llm.chat([{"role": "user", "content": "提示词"}])
    finally:
        llm.stop_token_tracking()
    s = tr.snapshot()
    assert s["calls"] == 1 and s["estimated_calls"] == 1 and s["real_calls"] == 0
    assert s["input_tokens"] > 0 and s["output_tokens"] > 0
    assert s["total_tokens"] == s["input_tokens"] + s["output_tokens"]
    assert "估算" in tr.summary_text()


def test_chat_stream_records_usage_and_falls_back_without_stream_options(monkeypatch):
    _one_provider(monkeypatch)
    lines = [
        b'data: {"choices":[{"delta":{"content":"\xe4\xbd\xa0\xe5\xa5\xbd"}}]}',
        b'data: {"choices":[],"usage":{"prompt_tokens":80,"completion_tokens":12,"total_tokens":92}}',
        b"data: [DONE]",
    ]
    # 第一次 400（模拟网关不支持 stream_options），退回去掉该字段后成功
    fs = _FakeSession([
        _FakeResp(status_code=400),
        _FakeResp(payload={}, status_code=200, lines=lines),
    ])
    monkeypatch.setattr(llm, "_session", lambda: fs)
    tr = llm.start_token_tracking()
    try:
        out = llm.chat_stream([{"role": "user", "content": "写"}])
    finally:
        llm.stop_token_tracking()
    assert out == "你好"
    assert len(fs.calls) == 2
    assert "stream_options" in fs.calls[0]["json"]
    assert "stream_options" not in fs.calls[1]["json"]
    s = tr.snapshot()
    assert s["input_tokens"] == 80 and s["output_tokens"] == 12 and s["total_tokens"] == 92
    assert s["real_calls"] == 1 and s["estimated_calls"] == 0


def test_continuity_check_all_single_call_and_quote_validation(monkeypatch):
    calls = []

    def fake_chat(**kw):
        calls.append(kw)
        return json.dumps({"problems": [
            {"type": "timeline", "para": 2, "quote": "昨天才出发", "issue": "与上一段冲突"},
            {"type": "cross", "para": 2, "quote": "正文里根本没有这句", "issue": "应被丢弃"},
        ]}, ensure_ascii=False)

    monkeypatch.setattr(cg, "chat", fake_chat)
    text = "第一段他说明天出发。\n第二段又说昨天才出发，时间对不上。"
    out = cg.check_all(text, canon={}, plan={}, prev_text="上一章内容。")
    assert len(calls) == 1
    assert out["ok"] is False and len(out["problems"]) == 1
    assert "时间线矛盾" in out["problems"][0] and "第2段" in out["problems"][0]
    assert out["detail"]["mode"] == "merged"


def test_continuity_check_all_bad_json_passes(monkeypatch):
    monkeypatch.setattr(cg, "chat", lambda **kw: "不是JSON")
    out = cg.check_all("第一段。\n第二段。", canon={}, plan={})
    assert out["ok"] is True and out["problems"] == []


def test_reader_from_dict_reuses_merged_reader_fields():
    r = acceptance.reader_from_dict({
        "hook": 7, "payoff": 6, "desire": 8, "scene_flow": 5,
        "conflict_resolution": 6, "coherence": 7, "prose": 6, "continuity": 8,
        "contradiction": False, "worst_quote": "原句", "note": "换场略硬",
    })
    assert r["score"] == 7
    assert r["worst_quote"] == "原句"
    assert any(d["key"] == "note" and "换场" in str(d["value"]) for d in r["dims"])
    assert acceptance.reader_from_dict("bad") == {}


def test_save_token_usage_writes_row(tmp_path):
    from engine import engine as eng
    db = tmp_path / "t.db"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE token_usage (chapter INTEGER PRIMARY KEY, input_tokens INTEGER DEFAULT 0,"
              " output_tokens INTEGER DEFAULT 0, total_tokens INTEGER DEFAULT 0, calls INTEGER DEFAULT 0,"
              " estimated_calls INTEGER DEFAULT 0, detail_json TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    c.commit()
    c.close()
    tr = llm.TokenTracker()
    tr.add(100, 20, 120, role="writer", model="m", slot=1)
    snap = eng._save_token_usage(db, 3, tr)
    assert snap["total_tokens"] == 120
    c = sqlite3.connect(str(db))
    row = c.execute("SELECT input_tokens,output_tokens,total_tokens,calls FROM token_usage WHERE chapter=3").fetchone()
    c.close()
    assert row == (100, 20, 120, 1)
    # 同一 tracker 重复落账不重复累加
    eng._save_token_usage(db, 3, tr)
    c = sqlite3.connect(str(db))
    assert c.execute("SELECT input_tokens,output_tokens,total_tokens,calls FROM token_usage WHERE chapter=3").fetchone() == (100, 20, 120, 1)
    c.close()
    # 重试产生的新 tracker 应把上一次真实消耗累加，而不是覆盖
    tr2 = llm.TokenTracker()
    tr2.add(60, 15, 75, role="writer", model="m", slot=1)
    eng._save_token_usage(db, 3, tr2)
    c = sqlite3.connect(str(db))
    assert c.execute("SELECT input_tokens,output_tokens,total_tokens,calls FROM token_usage WHERE chapter=3").fetchone() == (160, 35, 195, 2)
    c.close()
    assert eng.MAX_DRAFTS_PER_CHAPTER == 4

def test_active_token_usage_exposes_budget_and_stage():
    from engine import engine as eng
    tr = llm.start_token_tracking(max_calls=18, max_tokens=100000)
    tr.add(400, 100, 500, role="writer", stage="scene_write")
    eng._ACTIVE_TOKEN_TRACKERS["_tok_test_book"] = {"chapter": 2, "tracker": tr}
    try:
        live = eng.active_token_usage("_tok_test_book")
    finally:
        eng._ACTIVE_TOKEN_TRACKERS.pop("_tok_test_book", None)
        llm.stop_token_tracking()
    assert live["total_tokens"] == 500
    assert live["by_stage"]["scene_write"]["total_tokens"] == 500
    assert live["budget"]["max_tokens"] == 100000 and live["budget"]["max_calls"] == 18


def test_progress_endpoint_returns_stage_breakdown_and_recent_chapters(tmp_path, monkeypatch):
    import config, main
    from fastapi.testclient import TestClient
    from database import crud
    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path)
    c = TestClient(main.app)
    r = c.post("/api/projects", json={"name": "tok-book", "title": "测试"})
    assert r.status_code in (200, 201), r.text
    db = config.get_project_db("tok-book")
    crud.init_db(db)
    conn = crud.get_conn(db)
    detail = json.dumps({"by_stage": {
        "scene_write": {"calls": 3, "input_tokens": 3000, "output_tokens": 1200, "total_tokens": 4200},
        "postprocess": {"calls": 1, "input_tokens": 2000, "output_tokens": 500, "total_tokens": 2500},
    }}, ensure_ascii=False)
    conn.execute("INSERT OR REPLACE INTO token_usage(chapter,input_tokens,output_tokens,total_tokens,calls,estimated_calls,detail_json) "
                 "VALUES(?,?,?,?,?,?,?)", (2, 5000, 1700, 6700, 4, 0, detail))
    conn.commit()
    conn.close()
    r = c.get("/api/projects/tok-book/progress")
    assert r.status_code == 200, r.text
    tu = r.json()["token_usage"]
    assert tu["total_tokens"] == 6700 and tu["calls"] == 4
    assert tu["by_stage"]["scene_write"]["total_tokens"] == 4200
    assert tu["by_stage"]["postprocess"]["calls"] == 1
    assert tu["recent_chapters"][0]["chapter"] == 2 and tu["recent_chapters"][0]["total_tokens"] == 6700
    assert tu["budget"]["max_tokens"] == llm.DEFAULT_CHAPTER_TOKEN_BUDGET
    assert tu["budget"]["max_calls"] == llm.DEFAULT_CHAPTER_CALL_BUDGET


def test_default_token_budget_is_tightened():
    assert 0 < llm.DEFAULT_CHAPTER_TOKEN_BUDGET <= 100000
    assert 0 < llm.DEFAULT_CHAPTER_CALL_BUDGET <= 18
