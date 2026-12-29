# -*- coding: utf-8 -*-
"""测试隔离：所有用例都跑在临时目录里，绝不碰 projects/ 下的真书。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True)
def _isolate_projects(tmp_path, monkeypatch):
    import config
    import main
    import engine.canon_db as canon_db

    monkeypatch.setattr(config, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(canon_db, "PROJECTS_DIR", tmp_path, raising=False)
    yield tmp_path