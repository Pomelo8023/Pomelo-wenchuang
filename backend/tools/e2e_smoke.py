# -*- coding: utf-8 -*-
"""移动端 Playwright E2E 冒烟：用隔离项目，不污染真实 projects/。

流程：Mock LLM 生成 1 章 → 启动隔离 uvicorn → 390×844 手机视口点真实界面：
项目入口 → 写作控制台（设定回执 / 生产报告 / 提示词检查器）→ 书架阅读 → 我的页。
用法：python3 backend/tools/e2e_smoke.py [--headed]
需要：playwright + 系统 Chromium（POMELO_CHROMIUM 可指定路径；无浏览器时退出码 2）。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

BOOTSTRAP = """
import os, pathlib, config
config.PROJECTS_DIR = pathlib.Path(os.environ["POMELO_E2E_PROJECTS"])
if os.environ.get("POMELO_E2E_PLUGINS"):
    config.PLUGINS_DIR = pathlib.Path(os.environ["POMELO_E2E_PLUGINS"])
import main, uvicorn
uvicorn.run(main.app, host="127.0.0.1", port=int(os.environ["POMELO_E2E_PORT"]), log_level="warning")
"""


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _find_chromium() -> str:
    cands = [
        os.environ.get("POMELO_CHROMIUM", ""),
        "/usr/local/bin/chromium",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/google-chrome",
    ]
    for c in cands:
        if c and Path(c).exists():
            return c
    return ""


def _wait_health(base: str, timeout: float = 20.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/health", timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception as e:
            last = e
        time.sleep(0.25)
    raise RuntimeError(f"隔离服务启动超时：{last}")


def run_smoke(headed: bool = False) -> dict:
    from engine import mock_llm

    exe = _find_chromium()
    if not exe:
        return {"ok": False, "skipped": True, "error": "未找到 Chromium（可设置 POMELO_CHROMIUM）"}
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return {"ok": False, "skipped": True, "error": f"未安装 playwright：{e}"}

    root = Path(tempfile.mkdtemp(prefix="pomelo_e2e_"))
    projects_root = root / "projects"
    projects_root.mkdir()
    plugins_root = root / "plugins"
    plugins_root.mkdir()
    # 第 6 章：在隔离插件目录安装并启用官方示例插件，种子链路会真实触发 chapter.after_commit/book.completed
    import config
    from engine import plugins as _plugins
    old_plugins_dir = config.PLUGINS_DIR
    config.PLUGINS_DIR = plugins_root
    try:
        _plugins.install_example()
        _plugins.set_enabled("chapter_stats", True)
        seeded = mock_llm.run_mock_chain(projects_root, name="e2e_book")
    finally:
        config.PLUGINS_DIR = old_plugins_dir
    if not seeded.get("ok"):
        shutil.rmtree(root, ignore_errors=True)
        return {"ok": False, "error": "种子章节生成失败", "seeded": {k: seeded.get(k) for k in ("ok", "progress")}}
    # 直接种一个分支版本（不依赖真实模型），用于验证控制台“章节分支 What-if”的展示/对照
    from engine import branch_store
    branch_store.create_branch_file(
        projects_root / "e2e_book", 1, "如果林砚没拿到旧账本",
        "第1章 分支测试正文：林砚没有碰旧账本，周贺的人先一步进了书店，账本被留在桌上。",
        title="E2E 分支", summary="E2E 分支测试", acceptance={"pass": True, "score": 1, "total": 1},
    )

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["POMELO_E2E_PROJECTS"] = str(projects_root)
    env["POMELO_E2E_PLUGINS"] = str(plugins_root)
    env["POMELO_E2E_PORT"] = str(port)
    env["PYTHONPATH"] = str(BACKEND) + os.pathsep + env.get("PYTHONPATH", "")
    server = subprocess.Popen(
        [sys.executable, "-c", BOOTSTRAP], cwd=str(BACKEND), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    steps: list[str] = []
    errors: list[str] = []
    console_errors: list[str] = []
    result = {"ok": False, "skipped": False, "steps": steps, "errors": errors,
              "console_errors": console_errors, "base": base, "root": str(root)}
    try:
        _wait_health(base)
        steps.append("服务已启动（隔离目录）")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=exe, headless=not headed, args=["--no-sandbox"])
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, device_scale_factor=2,
                is_mobile=True, has_touch=True,
                user_agent="Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36",
            )
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)[:240]))
            page.on("console", lambda m: console_errors.append(m.text[:240]) if m.type == "error" else None)

            page.goto(base + "/", wait_until="networkidle")
            page.wait_for_timeout(400)

            # 1) 底部导航「写作」→ 项目列表 → 打开项目
            page.locator('.bottom-nav-item[data-page="projects"]').click()
            page.wait_for_selector("#page-projects.active .project-item", timeout=8000)
            body = page.locator("#projectList").inner_text()
            if "测试书" not in body:
                raise AssertionError("项目列表没有显示种子书《测试书》：" + body[:120])
            page.locator("#page-projects .project-item").first.click()
            page.wait_for_selector("#page-setup.active", timeout=8000)
            steps.append("项目入口与设定页打开正常")

            # 2) 手机侧栏 → 写作控制台
            page.locator(".mobile-brand .menu-btn").click()
            page.wait_for_selector(".sidebar.open", timeout=4000)
            page.locator('.sidebar .nav-item[data-page="console"]').click()
            page.wait_for_selector("#page-console.active", timeout=8000)
            page.wait_for_function(
                "() => { const el=document.getElementById('chapterReportBox'); return el && /第\\s*1\\s*章/.test(el.innerText) && /Token/.test(el.innerText) && !/正在汇总|加载中/.test(el.innerText) && /\\d+\\/\\d+/.test(el.innerText); }",
                timeout=12000,
            )
            rep_text = page.locator("#chapterReportBox").inner_text()
            if "11/11" not in rep_text and "10/11" not in rep_text:
                raise AssertionError("生产报告未显示验收分项：" + rep_text[:160])
            page.wait_for_function(
                "() => { const el=document.getElementById('truthDiffBox'); return el && /第\\s*1\\s*章/.test(el.innerText) && !/加载中/.test(el.innerText); }",
                timeout=10000,
            )
            steps.append("控制台：生产报告 + 设定变更回执正常")

            # 2.5) 第 4 章：角色认知账本自动派生展示 + 分支 What-if 查看/对照（只读，不调模型）
            page.wait_for_function(
                "() => { const el=document.getElementById('knowledgeBox'); return el && /林砚/.test(el.innerText) && /自动/.test(el.innerText) && !/加载/.test(el.innerText); }",
                timeout=12000,
            )
            page.wait_for_function(
                "() => { const el=document.getElementById('branchBox'); return el && /E2E 分支/.test(el.innerText) && !/加载/.test(el.innerText); }",
                timeout=12000,
            )
            page.locator("#branchBox button", has_text="查看全文").first.click()
            page.wait_for_function(
                "() => { const els=[...document.querySelectorAll('[id^=branchDetail_]')]; return els.some(el => /分支测试正文/.test(el.innerText)); }",
                timeout=10000,
            )
            page.locator("#branchBox button", has_text="与主线对照").first.click()
            page.wait_for_function(
                "() => { const els=[...document.querySelectorAll('[id^=branchDetail_]')]; return els.some(el => /当前主线第\\s*1\\s*章/.test(el.innerText)); }",
                timeout=10000,
            )
            of2 = page.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
            if of2["sw"] > of2["iw"] + 4:
                errors.append(f"控制台新增卡片导致横向溢出：scrollWidth={of2['sw']} > innerWidth={of2['iw']}")
            steps.append("控制台：角色认知账本 + 章节分支 What-if 对照正常")

            # 2.6) 第 5 章：缓存命中与费用面板（只读，不调模型）
            page.wait_for_function(
                "() => { const el=document.getElementById('cacheCostBox'); return el && /缓存读取/.test(el.innerText) && !/加载中/.test(el.innerText); }",
                timeout=10000,
            )
            steps.append("控制台：缓存命中与费用面板正常")

            # 3) 提示词检查器（只读，不调用模型）
            page.locator("#promptPreviewCard button").click()
            page.wait_for_function(
                "() => { const el=document.getElementById('promptPreviewBox'); return el && getComputedStyle(el).display !== 'none' && /token/i.test(el.innerText) && /缓存感知/.test(el.innerText); }",
                timeout=10000,
            )
            steps.append("提示词检查器（含缓存感知）正常")

            # 4) 标记回执已阅（确认按钮链路）
            if page.locator("#truthDiffBox button", has_text="标记已阅").count():
                page.locator("#truthDiffBox button", has_text="标记已阅").first.click()
                page.wait_for_function(
                    "() => /已核对/.test(document.getElementById('truthDiffBox').innerText)",
                    timeout=8000,
                )
                steps.append("设定回执确认链路正常")

            # 5) 侧栏 → 书架 → 打开书 → 读第 1 章
            page.locator(".mobile-brand .menu-btn").click()
            page.wait_for_selector(".sidebar.open", timeout=4000)
            page.locator('.sidebar .nav-item[data-page="read"]').click()
            page.wait_for_selector("#page-read.active .shelf-book", timeout=8000)
            page.locator("#page-read .shelf-book").first.click()
            # 手机端选书后会自动读第 1 章（阅读正文视图会盖住/隐藏目录项），所以先等“正文出现或目录可见”其一
            page.wait_for_function(
                "() => { const el=document.getElementById('chContent'); if (el && /把账本给我看看/.test(el.innerText)) return true; const it=document.querySelector('#page-read .read-item'); return !!(it && it.offsetParent !== null); }",
                timeout=8000,
            )
            if not page.evaluate("() => { const el=document.getElementById('chContent'); return !!(el && /把账本给我看看/.test(el.innerText)); }"):
                if page.locator('#readerBottom button', has_text="目录").count():
                    page.locator('#readerBottom button', has_text="目录").first.click()
                page.wait_for_selector("#page-read .read-item", state="visible", timeout=8000)
                page.locator("#page-read .read-item").first.click()
            page.wait_for_function(
                "() => { const el=document.getElementById('chContent'); return el && /把账本给我看看/.test(el.innerText); }",
                timeout=10000,
            )
            steps.append("书架与章节阅读正常")

            # 6) 退出阅读（返回书架）→ 底部导航「我的」→ 存储与缓存入口
            page.locator("#page-read .rbtn-back").click()
            page.wait_for_timeout(300)
            page.locator('.bottom-nav-item[data-page="me"]').click()
            page.wait_for_selector("#page-me.active", timeout=8000)
            me_text = page.locator("#page-me").inner_text()
            if "存储与缓存" not in me_text:
                raise AssertionError("我的页缺少存储与缓存入口")
            page.locator("#page-me .me-row", has_text="存储与缓存").first.click()
            page.wait_for_selector("#page-me-storage.active", timeout=8000)
            steps.append("我的页与存储缓存子页正常")

            # 6.5) 第 5 章：密钥页 Provider 预设选择与单价设置（只读检查布局）
            page.evaluate("() => showPage('keys', null)")
            page.wait_for_selector("#page-keys.active", timeout=8000)
            opts = page.evaluate("() => [...document.querySelectorAll('#kProvider1 option')].map(o => o.value)")
            if opts != ["openai", "anthropic", "gemini", "ollama"]:
                errors.append("密钥页 Provider 预设选项不完整：" + str(opts))
            trig = page.locator("#page-keys .cs-trigger").first
            if not trig.is_visible():
                errors.append("密钥页 Provider 自定义下拉触发器不可见")
            trig.click()
            page.locator("#page-keys .cs-item", has_text="Anthropic Claude 原生").first.click()
            ph = page.evaluate("() => document.getElementById('kBaseUrl1').placeholder")
            if "api.anthropic.com" not in ph:
                errors.append("切换 Provider 后未联动填充预设地址：" + ph)
            if not page.locator("#kPriceInput").is_visible():
                errors.append("密钥页缺少缓存估算单价输入")
            trig.click()
            page.locator("#page-keys .cs-item", has_text="OpenAI 兼容").first.click()
            steps.append("密钥页：Provider 预设 + 缓存单价设置正常")

            # 6.6) 第 6 章：插件中心（隔离插件目录里已启用章节统计）
            page.evaluate("() => showPage('plugins', null)")
            page.wait_for_selector("#page-plugins.active", timeout=8000)
            page.wait_for_function(
                "() => { const el=document.getElementById('pluginListBox'); return el && /章节统计/.test(el.innerText) && /已启用/.test(el.innerText) && !/加载中/.test(el.innerText); }",
                timeout=10000,
            )
            page.wait_for_function(
                "() => { const el=document.getElementById('pluginResultsBox'); return el && /章节统计/.test(el.innerText) && /汉字数|本章/.test(el.innerText) && !/加载中/.test(el.innerText); }",
                timeout=10000,
            )
            page.locator("#pluginListBox button", has_text="停用").first.click()
            page.wait_for_function(
                "() => { const el=document.getElementById('pluginListBox'); return el && /未启用/.test(el.innerText) && !/加载中/.test(el.innerText); }",
                timeout=10000,
            )
            page.locator("#pluginListBox button", has_text="启用").first.click()
            page.wait_for_function(
                "() => { const el=document.getElementById('pluginListBox'); return el && /已启用/.test(el.innerText) && !/加载中/.test(el.innerText); }",
                timeout=10000,
            )
            steps.append("插件中心：示例插件结果展示 + 停用/启用正常")

            # 7) 手机视口横向溢出检查（主页面不应出现整体横向滚动）
            overflow = page.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth})")
            if overflow["sw"] > overflow["iw"] + 4:
                errors.append(f"移动端横向溢出：scrollWidth={overflow['sw']} > innerWidth={overflow['iw']}")

            browser.close()
        result["ok"] = not errors and not console_errors
    except Exception as e:
        errors.append(f"{type(e).__name__}: {str(e)[:300]}")
    finally:
        try:
            server.terminate()
            try:
                server.wait(timeout=5)
            except Exception:
                server.kill()
        except Exception:
            pass
        try:
            stderr = server.stderr.read()[-500:] if server.stderr else ""
            if stderr and not result["ok"]:
                result["server_stderr"] = stderr
        except Exception:
            pass
        shutil.rmtree(root, ignore_errors=True)
    return result


def main():
    headed = "--headed" in sys.argv
    res = run_smoke(headed=headed)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if res.get("skipped"):
        sys.exit(2)
    sys.exit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    main()
