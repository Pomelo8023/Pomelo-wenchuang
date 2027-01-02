# -*- coding: utf-8 -*-
"""本地插件框架（第 6 章：插件化扩展）。

设计原则（不破坏写作主链路）：
1. 插件只接收“章节已提交 / 全书完成”之后的只读通知，不修改正文、设定、truth.json，
   也不参与验收评分与质量门，因此插件不会把主线写崩。
2. 插件默认全部停用，必须由作者在「插件」页手动启用；插件是本地 Python 代码，
   与主程序同权限，只装可信来源。
3. 插件抛异常、返回不可序列化结果、写盘失败等全部被隔离：记录运行状态并继续主线。
4. 插件返回值由核心统一落盘到项目 `story/plugins/<plugin_id>/chNNNN.json`（全书结果
   为 book.json），前端只读取这些结构化结果展示，不执行插件下发的任何代码/HTML。

插件目录结构（默认 `<ROOT>/plugins/`，可在测试中通过 config.PLUGINS_DIR 隔离）：
    plugins/<id>/plugin.json
    plugins/<id>/main.py

plugin.json:
    {
      "id": "chapter_stats",             # 必须与目录名一致
      "name": "章节统计",
      "version": "1.0.0",
      "description": "...",
      "author": "...",
      "entry": "main.py",               # 目录内相对路径，禁止 ..
      "hooks": ["chapter.after_commit", "book.completed"],
      "permissions": ["read:chapter"]   # 仅作声明，便于作者审查
    }

main.py 提供以下任一写法即可：
    def register(api):
        api.on("chapter.after_commit", fn)

    # 或模块级 HOOKS = {"chapter.after_commit": fn}
    # 或直接定义 on_chapter_after_commit / on_book_completed

钩子入参 ctx（dict，浅拷贝隔离）：
    chapter.after_commit: project, project_dir, chapter, title, text, summary,
                          review_score, meta
    book.completed:       project, project_dir, title, chapters, meta
返回值：JSON 可序列化对象；建议 {"title","summary","metrics","items"}，前端会通用展示。
返回 None 表示本次不产出结果（仍计一次成功运行）。
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

import config

SUPPORTED_HOOKS = ("chapter.after_commit", "book.completed")
_PID_RE = re.compile(r"^[a-z][a-z0-9_\-]{1,40}$")
_MAX_ARTIFACT_CHARS = 300_000
_LOCK = threading.RLock()
_MODCACHE: dict = {}


class PluginAPI:
    """传给插件 register(api) 的最小 API：只允许注册受支持的钩子。"""

    def __init__(self, plugin_id: str):
        self.plugin_id = plugin_id
        self.hooks: dict[str, list] = {}

    def on(self, event: str, fn):
        if event not in SUPPORTED_HOOKS:
            raise ValueError(f"不支持的插件钩子：{event}")
        if not callable(fn):
            raise ValueError("插件钩子必须是可调用函数")
        self.hooks.setdefault(event, []).append(fn)
        return fn


def plugins_dir() -> Path:
    """每次调用时动态读取 config.PLUGINS_DIR，便于测试/便携运行隔离。"""
    return Path(config.PLUGINS_DIR)


def _state_path() -> Path:
    return plugins_dir() / "_state.json"


def _runtime_path() -> Path:
    return plugins_dir() / "_runtime.json"


def _read_json(path: Path, default):
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, type(default)):
                return data
    except Exception:
        pass
    return default


def _write_json_atomic(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_state() -> dict:
    st = _read_json(_state_path(), {})
    return st if isinstance(st, dict) else {}


def _read_runtime() -> dict:
    # 每次从当前 plugins_dir 读取，不做进程级缓存：测试/切换插件目录与外部手改都不会串状态
    with _LOCK:
        rt = _read_json(_runtime_path(), {})
        return rt if isinstance(rt, dict) else {}


def _record_runtime(plugin_id: str, ok: bool, error: str = ""):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _LOCK:
        rt = _read_runtime()
        cur = dict(rt.get(plugin_id) or {})
        cur["last_run"] = now
        cur["runs"] = int(cur.get("runs") or 0) + 1
        cur["ok"] = bool(ok)
        cur["last_error"] = str(error or "")[:300]
        if ok:
            cur["last_ok"] = now
        rt[plugin_id] = cur
        try:
            _write_json_atomic(_runtime_path(), rt)
        except Exception:
            pass


def _validate_manifest(manifest, dir_name: str) -> tuple[dict | None, str]:
    if not isinstance(manifest, dict):
        return None, "plugin.json 必须是 JSON 对象"
    pid = str(manifest.get("id") or "").strip()
    if not _PID_RE.match(pid):
        return None, "id 非法：只允许小写字母开头，后接小写字母/数字/下划线/短横线（2-41 字符）"
    if pid != dir_name:
        return None, f"manifest 的 id（{pid}）必须与目录名（{dir_name}）一致"
    name = str(manifest.get("name") or "").strip()
    version = str(manifest.get("version") or "").strip()
    if not name:
        return None, "缺少 name"
    if not version:
        return None, "缺少 version"
    entry = str(manifest.get("entry") or "main.py").strip()
    if not entry or entry.startswith("/") or entry.startswith("\\") or ".." in Path(entry).parts:
        return None, "entry 必须是插件目录内的相对路径"
    if not entry.endswith(".py"):
        return None, "entry 必须是 .py 文件"
    hooks_raw = manifest.get("hooks")
    if not isinstance(hooks_raw, list) or not hooks_raw:
        return None, "hooks 必须是非空数组"
    hooks = []
    for h in hooks_raw:
        hs = str(h or "").strip()
        if hs not in SUPPORTED_HOOKS:
            return None, f"不支持的钩子：{hs}（可用：{', '.join(SUPPORTED_HOOKS)}）"
        if hs not in hooks:
            hooks.append(hs)
    perms_raw = manifest.get("permissions")
    perms = [str(p) for p in perms_raw][:12] if isinstance(perms_raw, list) else []
    clean = {
        "id": pid, "name": name[:60], "version": version[:30],
        "description": str(manifest.get("description") or "").strip()[:500],
        "author": str(manifest.get("author") or "").strip()[:80],
        "entry": entry, "hooks": hooks, "permissions": perms,
    }
    return clean, ""


def _scan() -> list[dict]:
    """扫描插件目录，返回带校验错误信息的条目（不执行插件代码）。"""
    root = plugins_dir()
    out: list[dict] = []
    if not root.is_dir():
        return out
    try:
        dirs = sorted([p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))],
                      key=lambda p: p.name)
    except Exception:
        return out
    for d in dirs:
        mf, err = None, ""
        try:
            raw = json.loads((d / "plugin.json").read_text(encoding="utf-8"))
            mf, err = _validate_manifest(raw, d.name)
        except FileNotFoundError:
            err = "缺少 plugin.json"
        except Exception as e:
            err = f"plugin.json 解析失败：{str(e)[:80]}"
        item = {
            "id": d.name, "name": (mf or {}).get("name") or d.name,
            "version": (mf or {}).get("version") or "",
            "description": (mf or {}).get("description") or "",
            "author": (mf or {}).get("author") or "",
            "entry": (mf or {}).get("entry") or "main.py",
            "hooks": (mf or {}).get("hooks") or [],
            "permissions": (mf or {}).get("permissions") or [],
            "valid": bool(mf), "error": err,
            "dir": d,
        }
        if mf and not (d / mf["entry"]).is_file():
            item["valid"] = False
            item["error"] = f"找不到入口文件：{mf['entry']}"
        out.append(item)
    return out


def list_plugins() -> list[dict]:
    state = _read_state()
    runtime = _read_runtime()
    out = []
    for it in _scan():
        enabled = bool((state.get(it["id"]) or {}).get("enabled")) if it["valid"] else False
        rt = runtime.get(it["id"]) or {}
        out.append({
            "id": it["id"], "name": it["name"], "version": it["version"],
            "description": it["description"], "author": it["author"],
            "hooks": list(it["hooks"]), "permissions": list(it["permissions"]),
            "valid": bool(it["valid"]), "error": it["error"],
            "enabled": enabled,
            "last_run": rt.get("last_run") or "", "last_ok": rt.get("last_ok") or "",
            "last_error": rt.get("last_error") or "", "runs": int(rt.get("runs") or 0),
        })
    return out


def get_plugin(plugin_id: str) -> dict | None:
    pid = str(plugin_id or "").strip()
    for it in _scan():
        if it["id"] == pid:
            state = _read_state()
            runtime = _read_runtime()
            rt = runtime.get(pid) or {}
            enabled = bool((state.get(pid) or {}).get("enabled")) if it["valid"] else False
            return {
                "id": it["id"], "name": it["name"], "version": it["version"],
                "description": it["description"], "author": it["author"],
                "hooks": list(it["hooks"]), "permissions": list(it["permissions"]),
                "valid": bool(it["valid"]), "error": it["error"], "enabled": enabled,
                "last_run": rt.get("last_run") or "", "last_ok": rt.get("last_ok") or "",
                "last_error": rt.get("last_error") or "", "runs": int(rt.get("runs") or 0),
            }
    return None


def set_enabled(plugin_id: str, enabled: bool) -> dict:
    pid = str(plugin_id or "").strip()
    if not _PID_RE.match(pid):
        raise ValueError("插件 id 非法")
    item = get_plugin(pid)
    if not item:
        raise KeyError("插件不存在")
    if enabled and not item["valid"]:
        raise ValueError(f"插件配置有误，无法启用：{item['error']}")
    with _LOCK:
        state = _read_state()
        cur = dict(state.get(pid) or {})
        cur["enabled"] = bool(enabled)
        state[pid] = cur
        _write_json_atomic(_state_path(), state)
        if not enabled:
            for k in [k for k in _MODCACHE if k[0] == pid]:
                _MODCACHE.pop(k, None)
    return get_plugin(pid) or item


def reload():
    with _LOCK:
        _MODCACHE.clear()
    return list_plugins()


def install_example() -> dict:
    """把内置示例插件复制到用户插件目录（不覆盖已有目录、默认保持停用）。"""
    src = Path(__file__).resolve().parent.parent / "plugins_builtin" / "chapter_stats"
    if not (src / "plugin.json").is_file():
        raise RuntimeError("内置示例插件缺失")
    dst = plugins_dir() / "chapter_stats"
    created = False
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst)
        created = True
    item = get_plugin("chapter_stats")
    if not item:
        raise RuntimeError("示例插件安装失败")
    item["created"] = created
    return item


def _load_hooks(item: dict) -> dict:
    """加载并缓存插件模块，返回 {event: [fn]}（仅保留 manifest 声明的钩子）。"""
    pid = item["id"]
    entry = item["dir"] / item["entry"]
    mtime = entry.stat().st_mtime_ns
    key = (pid, str(entry), mtime)
    with _LOCK:
        cached = _MODCACHE.get(key)
        if cached is not None:
            return cached
    mod_name = f"pomelo_plugin_{pid}_{mtime}"
    spec = importlib.util.spec_from_file_location(mod_name, str(entry))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载插件入口：{item['entry']}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    api = PluginAPI(pid)
    reg = getattr(module, "register", None)
    if callable(reg):
        reg(api)
    declared = set(item.get("hooks") or [])
    hooks: dict[str, list] = {}

    def _add(ev: str, fn):
        if callable(fn) and fn not in hooks.get(ev, []):
            hooks.setdefault(ev, []).append(fn)

    for ev, fns in api.hooks.items():
        for fn in fns:
            _add(ev, fn)
    mod_hooks = getattr(module, "HOOKS", None)
    if isinstance(mod_hooks, dict):
        for ev, fn in mod_hooks.items():
            if callable(fn):
                _add(str(ev), fn)
            elif isinstance(fn, (list, tuple)):
                for f in fn:
                    _add(str(ev), f)
    # 兼容直接定义 on_chapter_after_commit / on_book_completed 的简单写法；
    # 若 register 里已经注册了同一个函数，按身份去重，避免一次事件执行两遍。
    for ev in SUPPORTED_HOOKS:
        alias = "on_" + ev.replace(".", "_")
        fn = getattr(module, alias, None)
        if callable(fn):
            _add(ev, fn)
    # 只允许 manifest 声明的钩子，避免插件悄悄监听未声明事件
    hooks = {ev: fns for ev, fns in hooks.items() if ev in declared and ev in SUPPORTED_HOOKS and fns}
    with _LOCK:
        _MODCACHE[key] = hooks
    return hooks


def _artifact_path(proj_dir: Path, plugin_id: str, event: str, ctx: dict) -> Path:
    base = Path(proj_dir) / "story" / "plugins" / plugin_id
    if event == "chapter.after_commit":
        try:
            ch = int(ctx.get("chapter") or 0)
        except Exception:
            ch = 0
        return base / f"ch{ch:04d}.json"
    return base / "book.json"


def _save_result(proj_dir: Path, plugin_id: str, plugin_name: str, version: str,
                 event: str, ctx: dict, result) -> Path:
    base = Path(proj_dir) / "story" / "plugins" / plugin_id
    base.mkdir(parents=True, exist_ok=True)
    fp = _artifact_path(proj_dir, plugin_id, event, ctx)
    payload = {
        "plugin_id": plugin_id,
        "plugin_name": plugin_name,
        "plugin_version": version,
        "hook": event,
        "project": str(ctx.get("project") or ""),
        "chapter": int(ctx.get("chapter") or 0),
        "title": str(ctx.get("title") or ""),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data": result,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    if len(text) > _MAX_ARTIFACT_CHARS:
        payload["data"] = {"_truncated": True, "preview": text[:_MAX_ARTIFACT_CHARS]}
        payload["truncated"] = True
        text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    tmp = fp.with_name(fp.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(fp)
    return fp


def fire(event: str, ctx: dict) -> list[dict]:
    """触发插件钩子。永远不向上抛出插件异常，返回每个插件的运行结果摘要。"""
    if event not in SUPPORTED_HOOKS:
        return []
    results: list[dict] = []
    try:
        items = _scan()
    except Exception:
        return []
    state = _read_state()
    base_ctx = dict(ctx or {})
    for item in items:
        pid = item["id"]
        if not item["valid"] or not bool((state.get(pid) or {}).get("enabled")):
            continue
        if event not in item["hooks"]:
            continue
        try:
            hooks = _load_hooks(item)
            fns = hooks.get(event) or []
            if not fns:
                continue
            call_ctx = dict(base_ctx)
            call_ctx["meta"] = dict(base_ctx.get("meta") or {}) if isinstance(base_ctx.get("meta"), dict) else {}
            call_ctx["plugin_id"] = pid
            vals = []
            for fn in fns:
                # 传给插件的是再拷贝一份，插件改 ctx 不会影响核心落盘路径/元数据
                fn_ctx = dict(call_ctx)
                fn_ctx["meta"] = dict(call_ctx.get("meta") or {})
                val = fn(fn_ctx)
                if val is not None:
                    vals.append(val)
            result = None if not vals else (vals[0] if len(vals) == 1 else vals)
            artifact = ""
            if result is not None:
                proj_dir = base_ctx.get("project_dir")
                if not proj_dir:
                    raise ValueError("插件上下文缺少 project_dir")
                fp = _save_result(Path(proj_dir), pid, item["name"], item["version"], event, call_ctx, result)
                artifact = str(fp)
            _record_runtime(pid, True)
            results.append({"plugin_id": pid, "name": item["name"], "ok": True,
                            "artifact": artifact, "error": ""})
        except BaseException as e:  # 插件异常绝不拖垮写作链路
            err = f"{type(e).__name__}: {str(e)[:200]}"
            try:
                _record_runtime(pid, False, err)
            except Exception:
                pass
            results.append({"plugin_id": pid, "name": item["name"], "ok": False,
                            "artifact": "", "error": err})
    return results


def list_results(proj_dir, limit: int = 20, plugin_id: str = "") -> dict:
    """读取项目里由插件结果落盘的结构化记录（按时间倒序，不执行插件代码）。"""
    base = Path(proj_dir) / "story" / "plugins"
    try:
        limit = max(1, min(int(limit or 20), 100))
    except Exception:
        limit = 20
    items = []
    if not base.is_dir():
        return {"items": [], "count": 0}
    try:
        pid_filter = str(plugin_id or "").strip()
        files = []
        for pd in base.iterdir():
            if not pd.is_dir():
                continue
            if pid_filter and pd.name != pid_filter:
                continue
            for fp in pd.glob("*.json"):
                try:
                    files.append((fp.stat().st_mtime, fp))
                except Exception:
                    pass
        files.sort(key=lambda x: x[0], reverse=True)
        for _mtime, fp in files[:limit]:
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            data = raw.get("data")
            summary = ""
            title = ""
            metrics = {}
            bullets = []
            if isinstance(data, dict):
                summary = str(data.get("summary") or "")
                title = str(data.get("title") or "")
                if isinstance(data.get("metrics"), dict):
                    metrics = data["metrics"]
                if isinstance(data.get("items"), list):
                    bullets = [str(x) for x in data["items"][:12]]
            items.append({
                "plugin_id": str(raw.get("plugin_id") or fp.parent.name),
                "plugin_name": str(raw.get("plugin_name") or fp.parent.name),
                "plugin_version": str(raw.get("plugin_version") or ""),
                "hook": str(raw.get("hook") or ""),
                "chapter": int(raw.get("chapter") or 0),
                "title": title or str(raw.get("title") or ""),
                "generated_at": str(raw.get("generated_at") or ""),
                "summary": summary, "metrics": metrics, "items": bullets,
                "data": data, "truncated": bool(raw.get("truncated")),
            })
    except Exception:
        pass
    return {"items": items, "count": len(items)}
