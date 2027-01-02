# -*- coding: utf-8 -*-
"""API 密钥与模型角色配置路由

从 main.py 按职责拆出。共享模型/工具在 main.py 底部 include_router 之前均已定义，
因此在此处 from main import 不会触发循环导入（与 routes/quality.py、misc.py 同一模式）。
"""
import asyncio, json
from fastapi import APIRouter

from main import (
    HTTPException,
    KeysRequest,
    _diag,
    app,
    crud,
)

router = APIRouter()


@router.get("/api/keys")
async def get_keys():
    keys = crud.load_keys()
    # 返回完整配置，让 keys.html 能正确显示
    result = {}
    for i in range(1, 4):
        result[f"PROVIDER{i}"] = str(keys.get(f"PROVIDER{i}") or "openai")
        for k in (f"BASE_URL{i}", f"MODEL{i}"):
            if keys.get(k):
                result[k] = keys[k]
        _key = keys.get(f"API_KEY{i}") or ""
        if _key:
            # 只回显尾 4 位；前端只用来显示"已配置"，保存时用新输入的值
            result[f"API_KEY{i}"] = "****" + _key[-4:]
        if keys.get(f"BEHAVIOR{i}"):
            try:
                result[f"BEHAVIOR{i}"] = (json.loads(keys[f"BEHAVIOR{i}"])
                                          if isinstance(keys[f"BEHAVIOR{i}"], str)
                                          else keys[f"BEHAVIOR{i}"])
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
    for k in ("MAX_TOKENS", "TEMPERATURE", "PRICE_INPUT", "PRICE_CACHED_INPUT", "PRICE_OUTPUT"):
        if keys.get(k):
            result[k] = keys[k]
    return result


@router.get("/api/providers")
async def list_providers():
    """Provider 预设（前后端共用一份，避免界面占位符与适配层不一致）。"""
    from engine import providers
    out = []
    for pid in providers.PROVIDERS:
        p = providers.preset(pid)
        out.append({"id": pid, **p})
    return {"providers": out}


@router.post("/api/keys")
async def save_keys(req: KeysRequest):
    crud.save_keys(req.dict(exclude_unset=True))
    return {"status": "saved"}


@router.post("/api/keys/test")
async def test_key_slot(req: dict = None):
    """试一下某个槽位的模型通不通：返回延迟、模型名、样例输出。不写库。

    与正式写作共用 Provider 适配层：Anthropic / Gemini 走原生协议，OpenAI / Ollama 走兼容通道。
    """
    from engine import llm, providers
    slot = int((req or {}).get("slot") or 0)
    if slot < 1 or slot > 3:
        raise HTTPException(400, "槽位必须是 1~3")
    keys = crud.load_keys()
    provider = providers.normalize_provider(keys.get(f"PROVIDER{slot}"))
    preset = providers.preset(provider)
    base_url = str(keys.get(f"BASE_URL{slot}", "") or "").strip().rstrip("/")
    if not base_url and provider != "openai":
        base_url = preset["base_url"]
    model = str(keys.get(f"MODEL{slot}", "") or "").strip()
    api_key = str(keys.get(f"API_KEY{slot}", "") or "").strip()
    if provider != "ollama" and not api_key:
        raise HTTPException(404, f"槽{slot} 没配齐地址/模型/密钥")
    if not (base_url and model):
        raise HTTPException(404, f"槽{slot} 没配齐地址/模型")
    extra = llm._extra_payload(base_url, llm._load_behavior(keys, slot)) if provider in ("openai", "ollama") else {}
    messages = [{"role": "user", "content": "用一句大白话写：外卖员把汤洒了，客人骂他。只给正文。"}]

    def _do_call():
        return providers.simple_call(provider, base_url, model, api_key, messages,
                                     temperature=0.7, max_tokens=200, extra=extra)

    try:
        txt, _reasoning, ms = await asyncio.to_thread(_do_call)
    except providers.ProviderHTTPError as e:
        raise HTTPException(502, f"HTTP {e.status_code}：{str(e)[:200]}")
    except Exception as e:
        raise HTTPException(502, f"连不上：{str(e)[:120]}")
    txt = str(txt or "").strip()
    return {"ok": bool(txt), "model": model, "provider": provider, "ms": int(ms or 0),
            "sample": txt[:120], "empty": not txt,
            "hint": "" if txt else "返回空正文：可能开了思考模式、max_tokens 太小或模型拒答"}


@router.post("/api/keys/probe")
async def probe_key_slot(req: dict = None):
    """入职考试：让这条线路写一段作文，判定它的脾气（思考外泄/围栏/废话/字数/节奏），
    结果写回该线路的 BEHAVIOR，之后清洗和参数自动按它走。"""
    from engine import model_probe
    slot = int((req or {}).get("slot") or 0)
    if slot < 1 or slot > 3:
        raise HTTPException(400, "槽位必须是 1~3")
    # 考试要跑十几秒，丢到线程里，别把整个服务卡住
    return await asyncio.to_thread(model_probe.run, slot, True)


@router.get("/api/models")
async def list_models():
    from engine import llm
    return {"slots": llm.available_slots(), "roles": llm.load_roles()}


@router.post("/api/model_roles")
async def set_model_roles(req: dict = None):
    from engine import llm
    return {"roles": llm.save_roles(req or {}), "slots": llm.available_slots()}
