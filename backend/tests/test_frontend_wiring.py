# -*- coding: utf-8 -*-
"""前端接线检查：点了按钮没反应、id 写重了，这类问题后端测试抓不到。

规则只有三条，但能挡住最常见的手滑：
1. 每个 onclick/oninput/onchange 调用的函数，必须在页面加载的本地脚本里有定义
   （第 6 章起允许拆到 plugins.js 等增量模块，不再只扫 app.js）
2. 页面里的 id 不能重复
3. 资源版本号格式正确
"""
import re
import pathlib

WEB = pathlib.Path(__file__).resolve().parents[1] / "web"
HTML = (WEB / "index.html").read_text(encoding="utf-8")
# 页面引用的本地脚本全部纳入接线检查（app.js、plugins.js……）
SCRIPTS = []
for _src in re.findall(r'<script\s+src="(/[^"?]+\.js)(?:\?[^"]*)?"', HTML):
    _fp = WEB / _src.lstrip("/")
    if _fp.is_file():
        SCRIPTS.append((_src, _fp.read_text(encoding="utf-8")))
JS = (WEB / "app.js").read_text(encoding="utf-8")

HANDLER_RE = re.compile(r'on(?:click|change|input|submit|keydown)="([A-Za-z_$][\w$]*)\s*\(')
DEF_RE = re.compile(r'(?:function\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function|\())')


def _defined():
    names = set()
    for _name, _js in SCRIPTS:
        for a, b in DEF_RE.findall(_js):
            names.add(a or b)
        # 形如 window.fn = function / window.fn = fn（跨脚本挂载）也要算
        names |= set(re.findall(r'window\.([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?function', _js))
        names |= set(re.findall(r'window\.([A-Za-z_$][\w$]*)\s*=\s*([A-Za-z_$][\w$]*)\s*;', _js))
    # 处理 window.foo = bar; 里的 bar 本身是已定义函数
    for _name, _js in SCRIPTS:
        for alias, target in re.findall(r'window\.([A-Za-z_$][\w$]*)\s*=\s*([A-Za-z_$][\w$]*)\s*;', _js):
            if target in names:
                names.add(alias)
    return names


JS_KEYWORDS = {"if", "for", "while", "switch", "return", "typeof", "new"}


def test_all_handlers_defined():
    called = {n for n in HANDLER_RE.findall(HTML) if n not in JS_KEYWORDS}
    missing = sorted(n for n in called if n not in _defined())
    assert not missing, f"这些按钮调用的函数在页面加载的脚本里没有定义：{missing}"


def test_no_duplicate_ids():
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    assert not dup, f"重复的 id：{dup}"


def test_asset_versions():
    assert re.search(r'app\.js\?v=\d+', HTML)
    assert re.search(r'style\.css\?v=\d+', HTML)
    assert re.search(r'plugins\.js\?v=\d+', HTML)
