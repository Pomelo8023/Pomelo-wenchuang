# -*- coding: utf-8 -*-
"""节拍类型库（beat library）

房子化的第三层：导演不许自由发挥"这一章该发生什么"。

把一章压成 4±1 个节拍，每个节拍只能从固定的 8 类里选。
类型固定 = 节奏固定 = 换模型也不跑偏。
题材只是换皮，节拍表不变。
"""
import json

# 8 类节拍：类型、干什么、典型写法
LIB = {
    "试探": {"desc": "一方先动手试探，另一方接住但不亮底", "shape": "问一句 → 答半句 → 留一个破绽"},
    "交换": {"desc": "拿东西换东西：钱、物、人情、消息", "shape": "开价 → 压价 → 附加条件 → 成交或翻脸"},
    "威胁": {"desc": "把代价摆到桌面上，逼对方选", "shape": "摆证据 → 说后果 → 给期限"},
    "物证": {"desc": "用一件具体东西推进：票、章、编号、文件、伤口", "shape": "东西出现 → 有人认出 → 指向一个新名字"},
    "揭示": {"desc": "抛出新信息，改变读者对前面的理解", "shape": "一句断言 → 一句反证 → 一个更大的问号"},
    "反杀": {"desc": "主角用信息差把局面翻过来", "shape": "被逼到底 → 亮一张牌 → 对方失态 → 收走战利品"},
    "转折": {"desc": "计划外的人或事插进来，改变走向", "shape": "按计划走 → 意外出现 → 目标被迫改"},
    "收尾": {"desc": "本章最后一段，只做一件事：让读者点下一章", "shape": "短句收束 → 新信息/新威胁/新身份 三选一"},
}

COOL_MAP = {
    "装逼打脸": ["反杀", "揭示"],
    "扮猪吃虎": ["反杀", "试探"],
    "越级反杀": ["反杀", "威胁"],
    "打脸权威": ["反杀", "揭示"],
    "反派翻车": ["反杀", "转折"],
    "甜蜜超预期": ["交换", "揭示"],
}


def prompt_block() -> str:
    lines = ["【节拍类型库·本章只能从这里选，不许自创类型】"]
    for name, d in LIB.items():
        lines.append(f"- {name}：{d['desc']}｜写法：{d['shape']}")
    lines.append("规则：① 每章 4±1 个节拍；② 必须含 1 个‘物证’或‘揭示’；"
                 "③ 收尾只能是‘收尾’类，且三种钩子（新信息/新威胁/新身份）轮着用，不许连着两章同一种；"
                 "④ 不许连续两章用同一种反杀方式。")
    return "\n".join(lines)


def classify(beat: dict) -> list:
    """从 beat 里读出它实际用了哪几类节拍"""
    text = " ".join(str(beat.get(k, "")) for k in ("goal", "conflict", "ending_hook"))
    text += " " + " ".join(str(x) for x in (beat.get("must_cover_nodes") or []))
    types = []
    rule = [
        ("反杀", ["反杀", "翻盘", "反将", "打脸", "亮出", "压回去", "反手", "逆转", "扳回"]),
        ("揭示", ["真相", "原来是", "原来他", "密件", "名单", "编号", "身份", "秘密", "才明白",
                 "才知道", "终于知道", "发现", "底细", "答案", "竟是", "居然是", "竟然是", "真面目"]),
        ("物证", ["车票", "门票", "那封信", "来信", "信件", "文件", "公章", "盖章", "章子",
                 "账本", "螺丝", "钢笔", "照片", "纸条", "单据", "档案", "证据", "证物",
                 "凭证", "收据", "发票", "字据", "欠条", "票据", "清单", "封条", "刻着", "印记"]),
        ("威胁", ["威胁", "逼他", "逼着", "代价", "否则", "限期", "警告", "要挟", "最后通牒"]),
        ("交换", ["交换", "换走", "交易", "买卖", "进货", "出货", "赚差价", "开价", "压价", "附加条件", "人情", "合作"]),
        ("试探", ["试探", "打听", "套话", "盘问", "追问", "摸底", "探口风"]),
        ("转折", ["意外", "突然", "变故", "插进来", "没想到", "谁知", "偏偏", "没想到是"]),
    ]
    for t, words in rule:
        if any(w in text for w in words):
            types.append(t)
    return types or ["试探"]


def verify(beat: dict) -> list:
    """检查这一章的节拍是否合格，返回问题清单（不阻断，只提示/驱动重规划）"""
    issues = []
    nodes = [str(x) for x in (beat.get("must_cover_nodes") or []) if str(x).strip()]
    if len(nodes) < 3:
        issues.append(f"节拍不足（{len(nodes)} 个，建议 4±1）")
    types = classify(beat)
    if "物证" not in types and "揭示" not in types:
        issues.append("缺少物证或揭示拍")
    cool = beat.get("cool_point_type") or ""
    want = COOL_MAP.get(cool, [])
    if want and not any(t in types for t in want):
        issues.append(f"爽点类型‘{cool}’没有对应节拍（应为 {'/'.join(want)}）")
    if not (beat.get("ending_hook") or "").strip():
        issues.append("章末无钩子")
    return issues


def normalize(beat: dict) -> dict:
    """把 beat 标上类型，供前端和统计使用"""
    beat["beat_types"] = classify(beat)
    issues = verify(beat)
    if issues:
        beat["beat_issues"] = issues
    return beat
