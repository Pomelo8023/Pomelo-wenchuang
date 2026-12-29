# -*- coding: utf-8 -*-
"""引擎开关路由

GET  返回 {"toggles": {...}, "defaults": {...}}，同时把每个开关平铺一份，兼容老前端
POST 支持两种 body：
     {"key": "voice_anchor", "value": false}
     {"voice_anchor": false, "beats_guide": true}
"""
import json
from typing import Optional

from fastapi import APIRouter, Body, Request
from pydantic import BaseModel

from config import PROJECTS_DIR, safe_project_name

router = APIRouter(prefix="/api/projects", tags=["toggles"])


class ToggleRequest(BaseModel):
    project: Optional[str] = ""
    key: Optional[str] = ""
    value: object = None


def _canon_path(name: str):
    return PROJECTS_DIR / safe_project_name(name) / "story" / "state" / "canon.json"


def _load(name: str) -> dict:
    p = _canon_path(name)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save(name: str, canon: dict) -> None:
    p = _canon_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(canon, ensure_ascii=False, indent=2), encoding="utf-8")


def _payload(toggles: dict) -> dict:
    from engine.settings import DEFAULTS
    out = {"toggles": toggles, "defaults": DEFAULTS}
    out.update(toggles)
    return out


@router.get("/{name}/toggles")
async def get_toggles_api(name: str):
    from engine.settings import get_toggles
    return _payload(get_toggles(_load(name)))


@router.post("/{name}/toggles")
async def set_toggle_api(name: str, request: Request, req: ToggleRequest = Body(default=None)):
    from engine.settings import set_toggle, get_toggles, DEFAULTS
    raw = {}
    try:
        raw = await request.json()
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    canon = _load(name)
    changed = 0
    # 批量形式：{"voice_anchor": true, ...}
    for k, v in raw.items():
        if k in DEFAULTS:
            canon = set_toggle(canon, k, v)
            changed += 1
    # 单条形式：{"project": "...", "key": "...", "value": ...}
    if not changed and req and req.key in DEFAULTS:
        canon = set_toggle(canon, req.key, req.value)
        changed += 1
    if changed:
        _save(name, canon)
    return _payload(get_toggles(canon))
