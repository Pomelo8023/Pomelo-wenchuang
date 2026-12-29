# -*- coding: utf-8 -*-
"""多个校验/交接模块共用的纯函数工具（消除重复实现，语义与原先完全一致）"""
import json
import re

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.S)
_SPLIT_RE = re.compile(r"\n+")
_NORM_RE = re.compile(r"[\s，。！？、；：“”‘’\"'（）()…—\-·.,!?;:]+")


def extract_json(raw: str) -> dict:
    """从模型输出里提取首个 JSON 对象；失败一律返回 {}。"""
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    m = _JSON_OBJ_RE.search(raw)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def split_paras(text) -> list:
    """按换行切分段落并去掉空段。"""
    return [p.strip() for p in _SPLIT_RE.split(text or "") if p.strip()]


def norm_text(s) -> str:
    """去标点空白归一化（与 ending_guard/handoff 原 _norm 规则一致）。"""
    return _NORM_RE.sub("", str(s or ""))


def safe_str(value) -> str:
    """把字典/列表等模型输出值转换成安全的字符串。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("内容", "content", "summary", "text", "name"):
            if key in value:
                return str(value[key]).strip()
        return str(value)
    return str(value).strip()
