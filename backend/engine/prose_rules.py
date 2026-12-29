# -*- coding: utf-8 -*-
"""产物规则（单一事实源）：把"这本书读起来像人写的"翻译成能给模型的硬规则 + 能给代码算的指标。

为什么要有这个文件：
- 之前 writer.py 里写着"长句拆成3-7字短句"，结果全章 40% 的句子不到 12 字，
  读起来像每句都在拍桌子——规则本身在生产碎句。
- 第16章还出现了半文半白（"箭尖非铸造圆头，乃后期打磨的尖锥"）、大纲批注漏进正文、
  全员金句对白、苏牧凭空全知。这些都是"规则缺位"，靠事后改章节治不好。

用法：
  1) writer.py 把 PROSE_RULES 拼进系统提示词（生成期就约束）；
  2) engine.py 落库前跑 audit()，有硬伤就告警（不拦截，避免卡住写作）；
  3) 验收页/体检页展示 audit() 的数字，换模型时直接对比。
"""
import re

from engine.text_sanitize import leak_lines

# ===== 给模型的规则文本 =====
PROSE_RULES = """【产物规格·违反即失败·比剧情优先】
一、句子节奏（最重要）
- 叙述句以 12–30 字为主；短句（10 字以内）只在出手、惊吓、断喝时用，整章占比不超过 20%
- 不许连续三句都是短句；一个动作写完整，不要拆成"他起身。握刀。看人。"这种电报体
- 每段 2–5 句、大约 50–120 字；一段里至少有一句是连着两个动作或一个动作带环境的复句
二、语言统一
- 叙述一律现代白话。禁止"乃、遂、亦、焉、哉、兮、其…之"这类文言虚词；除非人物设定就是古人，也只能在对话里少量用
- 不许为了显得高级而写"非铸造圆头，乃后期打磨的尖锥"这种半文半白，直接说"这箭头不是铸的，是后来磨尖的"
三、推理要给依据（防主角开天眼）
- 主角每次下结论之前，必须先写他看到/闻到/摸到的具体东西，再写结论；不许直接宣布答案
- 一章最多两次"主角一句话点破全局"；其余靠对话来回试、靠做实验验证
四、生活毛边（防"全员博弈"）
- 每 400–500 字必须有一处与主线无关的具体动作：添柴、搓绳、数箭、啃干肉、补皮甲、赶蝇子、舔裂口、把陶罐挪开火边
- 每场戏里至少有一个"不是冲突"的动作，让人物像活人而不是辩论选手
五、对白
- 不许每句都是金句。一章里"格言式对白"（说完让人想鼓掌的那种）最多两句，其余对白要交代信息、讨价还价、抱怨、说错话
- 对话要带具体物件或动作，不要两个人干站着互相反问
六、人物与设定
- 只用设定卡里已经出现过的人名；要出现新人物，必须当场给一句身份介绍（"这是管盐的跛脚老陈"），不许直接扔个称呼上来就用
- 上一章死掉、被关、被揭穿的人，状态必须延续；不能这一章又活蹦乱跳地当跟班
七、输出格式
- 正文里绝对不许出现：** 加粗、# 标题、场景1、第2幕、幕次说明、（本节完）、字数说明、"以下是正文"
- 不许写"本章将……""接下来……"这种提纲句；直接写事
"""

CLASSICAL = ["乃", "遂", "亦", "焉", "哉", "兮", "既已", "而非", "方才", "此乃", "使然"]
SLOP = ["瞳孔骤缩", "瞳孔微缩", "瞳孔一缩", "嘴角勾起", "嘴角微微上扬", "眼中闪过",
        "眼中闪过一丝", "意味深长", "若有所思", "空气仿佛凝固", "时间仿佛静止",
        "心中一凛", "呼吸一滞", "倒吸一口凉气", "不寒而栗", "毛骨悚然", "语重心长"]

# 生活动作：与主线无关的身体/家务动作
LIFE_ACTIONS = ["添柴", "拨火", "搓绳", "数箭", "啃", "嚼", "舔", "抠", "捏", "搓", "蹭",
                "掸", "拍灰", "缝", "补", "磨刀", "擦刀", "赶", "蝇", "盛", "舀", "倒水",
                "烤", "烘", "裹", "勒", "系", "解", "扛", "挑", "背", "蹲", "坐", "靠",
                "挠", "抓痒", "打哈欠", "揉", "呵气", "跺脚", "缩脖", "掩", "掖"]


def _sents(text: str):
    return [s.strip() for s in re.split(r"[。！？…”]+", text or "") if s.strip(" “”\n\t")]


def _plain_len(s: str) -> int:
    return len(re.sub(r"\s", "", s))


def audit(text: str) -> dict:
    """纯统计，不花 token。返回指标 + 违规清单（issues 每条都带可执行修法）。"""
    body = text or ""
    sents = _sents(body)
    n_char = max(_plain_len(body), 1)
    n_sent = max(len(sents), 1)
    paras = [p for p in re.split(r"\n\s*\n|\n", body) if p.strip()]

    short = sum(1 for s in sents if _plain_len(s) <= 10)
    staccato = short / n_sent
    avg_sent = n_char / n_sent
    avg_para = n_char / max(len(paras), 1)

    classical = sum(body.count(w) for w in CLASSICAL)
    classical_density = classical / n_char * 1000
    slop = sum(body.count(w) for w in SLOP)
    slop_density = slop / n_char * 1000
    life = sum(body.count(w) for w in LIFE_ACTIONS)
    life_density = life / n_char * 1000

    # 金句对白：引号内 ≤16 字且带逗号/句读的短对白
    maxim = len([m for m in re.finditer(r"[“\"]([^”\"]{4,16})[”\"]", body)
                 if re.search(r"[，,。、]", m.group(1))])

    issues = []
    leaks = leak_lines(body)
    if leaks["hard"]:
        issues.append(("format_leak", "正文里混进了写作指令/大纲批注/格式标记", "运行正文净化，把整行批注删掉"))
    if leaks["soft"]:
        issues.append(("markup", f"有 {len(leaks['soft'])} 处分隔线/加粗章名残留", "删掉 ***、**第N章** 这类排版标记"))
    if staccato > 0.30:
        issues.append(("staccato", f"碎句率 {staccato:.0%}（10 字以内短句占比，上限 20%）",
                       "把相邻短句并成一句复句，补动作或环境"))
    if avg_sent < 11:
        issues.append(("avg_sent", f"平均句长 {avg_sent:.1f} 字（应为 12–30）", "合并碎句，允许复句"))
    if avg_para < 35:
        issues.append(("avg_para", f"段均 {avg_para:.0f} 字，太碎", "每段至少两句，一段一个完整动作"))
    if classical_density > 1.2:
        issues.append(("classical", f"文言虚词密度 {classical_density:.1f}/千字（上限 1.2）",
                       "改回现代白话，'乃/遂/亦'换'是/就/也'"))
    if slop_density > 2.5:
        issues.append(("slop", f"AI 套话密度 {slop_density:.1f}/千字（上限 2.5）",
                       "换成具体身体动作（手指抠桌角、后背贴墙）"))
    if life_density < 2.0:
        issues.append(("life", f"生活细节 {life_density:.1f}/千字（目标 ≥2）",
                       "每 400–500 字补一个与主线无关的动作（添柴、数箭、啃干肉）"))
    if maxim > 3:
        issues.append(("maxim", f"金句对白 {maxim} 句（上限 3）", "把其中几句改成普通信息交流或抱怨"))

    hard = [k for k, _, _ in issues if k in ("format_leak", "staccato", "classical", "slop")]
    return {
        "ok": not hard,
        "chars": n_char,
        "sentences": n_sent,
        "staccato_rate": round(staccato, 3),
        "avg_sent": round(avg_sent, 1),
        "avg_para": round(avg_para, 1),
        "classical_per_k": round(classical_density, 1),
        "slop_per_k": round(slop_density, 1),
        "life_per_k": round(life_density, 1),
        "maxim": maxim,
        "issues": [{"key": k, "msg": m, "fix": f} for k, m, f in issues],
    }


def brief(audit_result: dict, limit: int = 4) -> str:
    """把 audit 结果压成一行给提示词/日志用"""
    iss = audit_result.get("issues", [])[:limit]
    if not iss:
        return "句式/文风体检通过"
    return "；".join(i["msg"] for i in iss)


if __name__ == "__main__":
    demo = ("他起身。握刀。看人。瞳孔骤缩，嘴角勾起。此乃天意，遂行。"
            "苏牧冷笑：“狼和狗，咬人不一样。”")
    r = audit(demo)
    print(r)
