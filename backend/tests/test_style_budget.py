# -*- coding: utf-8 -*-
"""风格指纹兜底 + 承上预算 + 逐场景写作提示词的结构性回归测试。

背景（验证本09 / GLM-4-Flash 暴露）：
1. 风格目标是从"已经写出来的章节"统计的，第一章段落均长 181 字、短句占比 1.5% 时，
   原样喂给下一章 = 把毛病锁成标准，还会写出"每段控制在 182 字上下"这种反方向预算；
2. 逐场景写作模式没把 voice_block（声音锚点 + 风格指纹 + 时代硬约束）传给写手模型。
"""
import json
from pathlib import Path

from engine import style_profile as sp
from engine import writer


def _write_style(project: str, target: dict, budget=None):
    d = Path(sp._path(project)).parent
    d.mkdir(parents=True, exist_ok=True)
    Path(sp._path(project)).write_text(json.dumps({
        "enabled": True,
        "target": target,
        "bounds": {},
        "budget": budget or [],
    }, ensure_ascii=False), encoding="utf-8")


def test_sane_target_clamps_pathological_values():
    t = sp.sane_target({"sent_avg": 32.1, "short_ratio": 0.015, "long_ratio": 0.632,
                        "para_avg": 181.7, "dialog_ratio": 0.247,
                        "cliche_per_k": 3.2, "inner_per_k": 3.2, "simile_per_k": 0.46})
    assert t["para_avg"] == 110.0
    assert t["short_ratio"] == 0.10
    assert t["sent_avg"] == 26.0
    assert t["long_ratio"] == 0.45
    # 本来就合理的值不动
    assert t["dialog_ratio"] == 0.247
    assert t["simile_per_k"] == 0.46


def test_prompt_block_never_asks_for_long_paragraphs():
    _write_style("风格测试甲", {"sent_avg": 32.1, "short_ratio": 0.015, "long_ratio": 0.632,
                             "para_avg": 181.7, "dialog_ratio": 0.247,
                             "cliche_per_k": 3.2, "inner_per_k": 3.2, "simile_per_k": 0.46})
    block = sp.prompt_block("风格测试甲")
    assert "上限 110 字" in block
    assert "181" not in block and "545" not in block
    # 短句占比下限 10%：区间上限至少 18%
    assert "18%" in block


def test_budget_block_caps_para_target_and_keeps_direction():
    target = {"sent_avg": 32.1, "short_ratio": 0.015, "long_ratio": 0.632,
              "para_avg": 181.7, "dialog_ratio": 0.247,
              "cliche_per_k": 3.2, "inner_per_k": 3.2, "simile_per_k": 0.46}
    budget = [{"chapter": 2, "notes": [
        {"key": "para_avg", "label": "段落均长", "actual": 62.4, "target": 181.7},
        {"key": "short_ratio", "label": "短句占比", "actual": 0.028, "target": 0.015},
        {"key": "sent_avg", "label": "平均句长", "actual": 18.6, "target": 32.1},
    ]}]
    _write_style("风格测试乙", target, budget=budget)
    block = sp.prompt_block("风格测试乙")
    assert "承上预算" in block
    assert "110 字以内" in block and "182 字上下" not in block and "181 字上下" not in block
    # 短句占比 2.8% 低于下限 10% → 要催它用短句，而不是压短句
    assert "4–8 字短句占比提到 10% 以上" in block
    # 句长 18.6 < 目标 26 → 说"句子偏碎、合并"，而不是"写短"
    assert "句子偏碎" in block


def test_scene_sys_prompt_carries_voice_block():
    sys_p = writer._scene_sys_prompt("", "手机", True, "", "【风格指纹·硬指标】段落平均不超过 110 字")
    assert "【风格指纹·硬指标】" in sys_p
    assert "段落平均不超过 110 字" in sys_p
    assert "段落平均不超过 110 字" in sys_p  # 硬上限行也在
    assert "单段不超过 330 字" in sys_p


def test_scene_mode_passes_voice_block(monkeypatch):
    seen = {}

    def fake_chat(messages, **kw):
        seen["sys"] = messages[0]["content"]
        return "李响把收音机放到桌上。"

    monkeypatch.setattr(writer, "chat", fake_chat)
    out = writer._write_by_scenes("任务单", [{"goal": "修收音机"}, {"goal": "收钱"}],
                                  1800, 2200, chapter=2, style_text="",
                                  forbidden_words="手机", voice_block="【风格指纹·硬指标】段落均长≤110")
    assert out and "李响" in out
    assert "【风格指纹·硬指标】" in seen["sys"]