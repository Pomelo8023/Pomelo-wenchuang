# -*- coding: utf-8 -*-
"""前端接线检查：点了按钮没反应、id 写重了，这类问题后端测试抓不到。

规则只有三条，但能挡住最常见的手滑：
1. 每个 onclick/oninput/onchange 调用的函数，app.js 里得有定义
2. 页面里的 id 不能重复
3. 资源版本号格式正确
"""
import re
import pathlib

WEB = pathlib.Path(__file__).resolve().parents[1] / "web"
HTML = (WEB / "index.html").read_text(encoding="utf-8")
JS = (WEB / "app.js").read_text(encoding="utf-8")

HANDLER_RE = re.compile(r'on(?:click|change|input|submit|keydown)="([A-Za-z_$][\w$]*)\s*\(')
DEF_RE = re.compile(r'(?:function\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\())')


def _defined():
    names = set()
    for a, b in DEF_RE.findall(JS):
        names.add(a or b)
    # 形如 window.fn = function / fn: function 也要算
    names |= set(re.findall(r'window\.([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?function', JS))
    return names


JS_KEYWORDS = {"if", "for", "while", "switch", "return", "typeof", "new"}


def test_all_handlers_defined():
    called = {n for n in HANDLER_RE.findall(HTML) if n not in JS_KEYWORDS}
    missing = sorted(n for n in called if n not in _defined())
    assert not missing, f"这些按钮调用的函数在 app.js 里没有定义：{missing}"


def test_no_duplicate_ids():
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    assert not dup, f"重复的 id：{dup}"


def test_asset_versions():
    assert re.search(r'app\.js\?v=\d+', HTML)
    assert re.search(r'style\.css\?v=\d+', HTML)
