# -*- coding: utf-8 -*-
"""灵云文创 · 引擎开关（设置页可调）
所有开关存在项目 canon.json 的 engine_toggles 字段里，未设置时用默认值。
"""

DEFAULTS = {
    "roleplay": False,          # 角色扮演排演 （默认关：整章单次写作已含人物动机，开启每章多约 5 千 Token）
    "scenes": True,             # DOC 场景拆解
    "vector_rag": False,       # 向量语义检索（默认关，需先建索引）
    "auto_patrol": True,        # 跨章矛盾巡检
    "patrol_interval": 10,      # 每 N 章巡检一次
    "auto_export": True,        # 全书写完自动导出
    "state_changes": True,      # 写人物状态变化表
    "inter_chapter_delay": 0,   # 章间等待秒数（防限流，默认不等待）
    # ===== 房子（流水线）开关 =====
    "voice_anchor": True,       # 文风锚：写作时注入你自己的范文和禁用词
    "beats_guide": True,        # 节拍表：把本章必须发生的节点写进 prompt
    "gate_review": True,        # 审核闸门：写完后先查（占位符/字数/节拍），不过就重写一次
    "deep_audit": False,        # 39 维深审（默认关：只记录观察，不再叠加成落库否决）
    "deep_audit_below": 7,      # 低于这个分才跑 39 维（1-10）
    "quality_stop": True,       # 质量熔断：连续 2 章低于 5 分自动停线
    # ===== 通用房子（与题材无关的五层）=====
    "style_guard": True,        # 风格指纹：按成品统计的数值硬约束写，写完校验
    "para_lib": True,           # 段落库：按节拍检索同类段落当参照
    "beat_lib": True,           # 节拍类型库：导演只能从 8 类节拍里选
    "targeted_rewrite": True,   # 定向重写：只改没达标的那几段，不整章重来
    "golden_set": False,         # 黄金集：改完 prompt 跑同一批考题对比分数 （按需开：改 prompt 时才跑黄金集对比）
    "reader_review": False,      # 成品验收：每章让模型当读者打分（开场/进展/想不想看下一章） （默认关：每章多 0.6–1.2 万 Token，实测只打警告不拦稿）
    "truth_confirm": False,      # 作者确认门：每章落库后停在「设定变更回执」，作者确认后再继续下一章（默认关，不打断自动流水线）
    # ===== 局部修复开关（引擎内部按需触发，关掉则只保留整章重写/停章）=====
    "prose_repair": True,               # 重复段/剧本化等文风问题只改命中段
    "targeted_state_repair": True,      # 凭空物件/归属矛盾只改命中段
    "targeted_continuity_repair": True, # 跨章衔接/时间线硬伤只改命中段
    "targeted_term_repair": True,       # 禁写词只改命中段
}


def get_toggles(canon: dict) -> dict:
    """从 canon 读取开关，缺省补默认值。"""
    t = dict(DEFAULTS)
    stored = canon.get("engine_toggles") or {}
    if isinstance(stored, dict):
        t.update({k: v for k, v in stored.items() if k in DEFAULTS})
    return t


def set_toggle(canon: dict, key: str, value) -> dict:
    """写回一个开关（不改 canon 其他字段）。"""
    if key not in DEFAULTS:
        return canon
    t = canon.get("engine_toggles") or {}
    t[key] = value
    canon["engine_toggles"] = t
    return canon
