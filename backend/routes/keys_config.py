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
    for k in ("MAX_TOKENS", "TEMPERATURE"):
        if keys.get(k):
            result[k] = keys[k]
    return result


@router.post("/api/keys")
async def save_keys(req: KeysRequest):
    crud.save_keys(req.dict(exclude_unset=True))
    return {"status": "saved"}


@router.post("/api/keys/test")
async def test_key_slot(req: dict = None):
    """试一下某个槽位的模型通不通：返回延迟、模型名、样例输出。不写库。"""
    import time as _t
    import requests as _rq
    from engine import llm
    slot = int((req or {}).get("slot") or 0)
    if slot < 1 or slot > 3:
        raise HTTPException(400, "槽位必须是 1~3")
    keys = crud.load_keys()
    base_url = str(keys.get(f"BASE_URL{slot}", "") or "").rstrip("/")
    model = keys.get(f"MODEL{slot}", "")
    api_key = keys.get(f"API_KEY{slot}", "")
    if not (base_url and model and api_key):
        raise HTTPException(404, f"槽{slot} 没配齐地址/模型/密钥")
    extra = llm._extra_payload(base_url, llm._load_behavior(keys, slot))
    t0 = _t.time()
    # 真实网络请求可能跑十几秒：放到线程里等，别卡住整个事件循环
    def _do_post():
        return _rq.post(f"{base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {api_key}"},
                        json={"model": model, "max_tokens": 200, "temperature": 0.7,
                              "messages": [{"role": "user",
                                            "content": "用一句大白话写：外卖员把汤洒了，客人骂他。只给正文。"}],
                              **extra},
                        timeout=(10, 120))
    try:
        r = await asyncio.to_thread(_do_post)
    except Exception as e:
        raise HTTPException(502, f"连不上：{str(e)[:100]}")
    ms = int((_t.time() - t0) * 1000)
    if r.status_code != 200:
        raise HTTPException(502, f"HTTP {r.status_code}：{r.text[:160]}")
    try:
        msg = (r.json()["choices"][0]["message"] or {})
        txt = (msg.get("content") or "").strip()
    except Exception:
        raise HTTPException(502, f"返回格式异常：{r.text[:160]}")
    return {"ok": bool(txt), "model": model, "ms": ms,
            "sample": txt[:120], "empty": not txt,
            "hint": "" if txt else "返回空正文：可能开了思考模式或 max_tokens 太小"}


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
