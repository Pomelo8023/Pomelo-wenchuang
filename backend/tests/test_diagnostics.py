# -*- coding: utf-8 -*-
import sys, pathlib, importlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import diagnostics as diag


def test_swallow_writes_and_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(diag, "_LOG", tmp_path / "app.log")
    diag.clear()
    diag.swallow("unit.test", ValueError("boom"), "备注")
    txt = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert "[swallow]" in txt and "ValueError: boom" in txt and "备注" in txt
    st = diag.stats()
    assert st["total"] == 1 and st["top"][0]["where"] == "unit.test"


def test_recent_returns_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(diag, "_LOG", tmp_path / "app.log")
    diag.clear()
    for i in range(5):
        diag.error("unit.recent", f"line{i}")
    tail = diag.recent(2)
    assert len(tail) == 2 and "line4" in tail[-1]


def test_rotation(tmp_path, monkeypatch):
    log = tmp_path / "app.log"
    monkeypatch.setattr(diag, "_LOG", log)
    monkeypatch.setattr(diag, "_MAX_BYTES", 200)
    diag.clear()
    log.write_text("x" * 300, encoding="utf-8")
    diag.error("unit.rotate", "trigger")
    assert (tmp_path / "app.log.1").exists()
    assert log.exists()
