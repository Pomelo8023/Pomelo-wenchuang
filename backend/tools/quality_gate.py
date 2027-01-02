# -*- coding: utf-8 -*-
"""质量门一键入口：Mock LLM 全链路 + 黄金集 Mock 回归 + 移动端 Playwright 冒烟。

用法：python3 backend/tools/quality_gate.py [--skip-e2e]
所有步骤都在临时目录运行，不读写真实 projects/。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
for p in (str(BACKEND), str(BACKEND / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import config
from engine import mock_llm, golden


def main():
    skip_e2e = "--skip-e2e" in sys.argv
    out = {"ok": False, "steps": {}}
    root = Path(tempfile.mkdtemp(prefix="pomelo_gate_"))
    old_projects = config.PROJECTS_DIR
    try:
        # 1) Mock LLM 全链路
        chain = mock_llm.run_mock_chain(root, name="gate_book")
        out["steps"]["mock_chain"] = {
            "ok": bool(chain.get("ok")),
            "calls": chain.get("call_count"),
            "status": (chain.get("report") or {}).get("status"),
            "acceptance": ((chain.get("report") or {}).get("scores") or {}),
            "truth_diff": bool(chain.get("truth_diff")),
            "backup": bool(chain.get("backup_latest")),
        }
        # 2) 黄金集 Mock 回归
        config.PROJECTS_DIR = root
        b = golden.build("gate_book", n=4)
        g = golden.run_mock("gate_book", limit=1)
        out["steps"]["golden_mock"] = {
            "ok": bool(b.get("ok") and g.get("ok")),
            "items": b.get("items"),
            "passed": g.get("passed"),
            "total": g.get("total"),
            "avg_acceptance": g.get("avg_acceptance"),
            "mock_calls": g.get("mock_calls"),
        }
        # 3) 移动端 Playwright 冒烟
        if skip_e2e:
            out["steps"]["e2e_mobile"] = {"ok": True, "skipped": True}
        else:
            import e2e_smoke
            e = e2e_smoke.run_smoke()
            out["steps"]["e2e_mobile"] = {
                "ok": bool(e.get("ok")),
                "skipped": bool(e.get("skipped")),
                "steps": e.get("steps") or [],
                "errors": e.get("errors") or [],
                "console_errors": e.get("console_errors") or [],
            }
        out["ok"] = all(s.get("ok") for s in out["steps"].values())
    finally:
        config.PROJECTS_DIR = old_projects
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
