# -*- coding: utf-8 -*-
"""插件管理路由（第 6 章）：列出 / 启用 / 停用 / 重载 / 安装官方示例。

注意：插件 API 只操作 `<ROOT>/plugins` 下的本地插件清单与启停状态，不执行插件代码；
真正的插件钩子只在引擎章节/全书事件中由 engine.plugins.fire 调用，且异常完全隔离。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from engine import plugins as plugin_engine

router = APIRouter(prefix="/api/plugins", tags=["plugins"])


@router.get("")
async def list_plugins():
    return {
        "plugins": plugin_engine.list_plugins(),
        "dir": str(plugin_engine.plugins_dir()),
        "hooks": list(plugin_engine.SUPPORTED_HOOKS),
        "note": "插件默认停用，需手动启用；插件异常不会阻断写作主链路，也改不了正文与设定。",
    }


@router.post("/reload")
async def reload_plugins():
    return {"plugins": plugin_engine.reload(), "ok": True}


@router.post("/install-example")
async def install_example():
    try:
        item = plugin_engine.install_example()
        return {"ok": True, "plugin": item, "created": bool(item.get("created"))}
    except Exception as e:
        raise HTTPException(500, f"安装示例插件失败：{str(e)[:120]}")


@router.post("/{plugin_id}/enable")
async def enable_plugin(plugin_id: str):
    try:
        item = plugin_engine.set_enabled(plugin_id, True)
        return {"ok": True, "plugin": item}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "插件不存在")
    except Exception as e:
        raise HTTPException(500, f"启用插件失败：{str(e)[:120]}")


@router.post("/{plugin_id}/disable")
async def disable_plugin(plugin_id: str):
    try:
        item = plugin_engine.set_enabled(plugin_id, False)
        return {"ok": True, "plugin": item}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError:
        raise HTTPException(404, "插件不存在")
    except Exception as e:
        raise HTTPException(500, f"停用插件失败：{str(e)[:120]}")
