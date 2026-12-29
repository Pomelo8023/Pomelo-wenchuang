# -*- coding: utf-8 -*-
"""引擎开关 + Story Bible 纯逻辑测试（不调 LLM）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.settings import DEFAULTS, get_toggles, set_toggle


def test_get_toggles_default():
    t = get_toggles({})
    for k, v in DEFAULTS.items():
        assert t[k] == v, f"{k} 默认值不对"


def test_get_toggles_override():
    canon = {"engine_toggles": {"roleplay": False, "patrol_interval": 20}}
    t = get_toggles(canon)
    assert t["roleplay"] is False
    assert t["patrol_interval"] == 20
    # 未设置的仍用默认
    assert t["scenes"] is True


def test_set_toggle_unknown_key():
    canon = {}
    canon = set_toggle(canon, "not_exist_key", True)
    assert "not_exist_key" not in canon.get("engine_toggles", {})


def test_set_toggle_writes():
    canon = {}
    canon = set_toggle(canon, "roleplay", False)
    assert canon["engine_toggles"]["roleplay"] is False


def test_toggles_unknown_value_ignored():
    # 存储里如果有不在 DEFAULTS 的 key，get_toggles 应过滤掉
    canon = {"engine_toggles": {"scenes": True, "hacker_key": "x"}}
    t = get_toggles(canon)
    assert "hacker_key" not in t


def test_all_engine_toggles_are_declared_and_exposed_in_frontend():
    """新增/改名的引擎开关必须在 DEFAULTS 和两个前端页面都有入口，避免后端生效、前端开不了。"""
    import re, pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    engine_src = (root / "engine" / "engine.py").read_text(encoding="utf-8")
    used = set(re.findall(r'toggles\.get\(["\']([a-z0-9_]+)["\']', engine_src))
    assert used, "没扫到任何引擎开关使用"
    assert used <= set(DEFAULTS), f"引擎用了但 DEFAULTS/前端没有：{sorted(used - set(DEFAULTS))}"

    app_src = (root / "web" / "app.js").read_text(encoding="utf-8")
    main_ui = set(re.findall(r"\[\s*'([a-z0-9_]+)'\s*,\s*'", app_src))
    index_src = (root / "web" / "index.html").read_text(encoding="utf-8")
    main_ui |= set(re.findall(r"saveToggleNum\('([a-z0-9_]+)'", index_src))
    assert set(DEFAULTS) <= main_ui, f"主界面设置页缺开关：{sorted(set(DEFAULTS) - main_ui)}"

    old_src = (root / "web" / "settings.html").read_text(encoding="utf-8")
    old_ui = set(re.findall(r'\{key:\s*"([a-z0-9_]+)"', old_src))
    assert set(DEFAULTS) <= old_ui, f"设定页缺开关：{sorted(set(DEFAULTS) - old_ui)}"
