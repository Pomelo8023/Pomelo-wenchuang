# -*- coding: utf-8 -*-
"""正文净化：把模型漏出来的"写作指令 / 大纲批注 / 格式标记"从正文里摘掉。

第16章实际漏出来的那行：
    **场景2·锁定叛徒猎手，展示苏牧的算计布局。同时让叛徒在不知情的情况下藏匿燧石伏笔。**
这种行一旦落库，读者看到直接出戏，而且字数、验收、导出全部被污染。

设计原则：只删"明显是写给作者看的东西"，绝不改写正文句子——宁可少删，不能误删。
"""
import re

# 整行判废：写作指令、场景批注、字数说明、AI 自述
LINE_DROP = [
    # 整行只有一段加粗/下划线小标题：**场景2·xxx**、**第3幕：xxx**
    re.compile(r"^\s*(?:\*\*|__)\s*[^*_]{1,60}?\s*(?:\*\*|__)\s*$"),
    # 明确的场景/幕标记：第3场、第2幕、Scene 4、场景二、
    re.compile(r"^\s*(?:第\s*[0-9一二三四五六七八九十]+\s*[场幕]|Scene\s*\d+|场景\s*[0-9一二三四五六七八九十]+\s*[：:、.）)])"),
    # 作者向批注：展示XX、铺垫XX、伏笔XX、呼应XX（常见于把节拍卡写进正文）
    re.compile(r"^\s*[（(\[【]?\s*(?:展示|体现|铺垫|埋下|呼应|承接|引出|为后文|本节|本章)\s*(?:苏牧|主角|人物|读者|剧情|伏笔|节拍)"),
    # 字数/规则说明
    re.compile(r"^\s*(?:【)?\s*(?:字数|目标字数|本章字数|本章目标|总字数|要求字数)\s*[：:]"),
    re.compile(r"^\s*(?:【)?\s*(?:本章|接下来|下面)\s*(?:将|会|要)\s*(?:写|讲述|介绍)"),
    # "以下是正文""正文开始"
    re.compile(r"^\s*(?:以下|下面)(?:是|为)?(?:正文|故事|章节)"),
    re.compile(r"^\s*正文\s*(?:开始|如下)"),
    # 分隔线 / markdown 标题
    re.compile(r"^\s*(?:-{3,}|={3,}|\*{3,})\s*$"),
    re.compile(r"^\s*#{1,6}\s+"),
    # 孤立的"（完）""本章完"（整行）
    re.compile(r"^\s*[（(【]?\s*(?:本章完|完|未完待续|全文完|章节结束)\s*[）)】]?\s*$"),
    # 第22章泄漏的那行：第22章 / 共150章（第1卷 · 本卷第22章）
    re.compile(r"^\s*第\s*\d+\s*章\s*[/／|｜]\s*共\s*\d+\s*章"),
    # 模型另起章名的泄漏行：【第一章：异世觉醒】 / 第一章：异世觉醒（整行只有章名，带中文数字）
    re.compile(r"^\s*[【\[]?\s*第\s*(?:\d+|[一二三四五六七八九十百千零两]+)\s*章\s*[】\]]?\s*[：:·|｜/／].{0,30}$"),
    # 光秃秃的章号行：整行只有"第二章"/"第2章"（没有章名，后面也不带标点）
    re.compile(r"^\s*[【\[]?\s*第\s*(?:\d+|[一二三四五六七八九十百千零两]+)\s*章\s*[】\]]?\s*$"),
    # 场景标题泄漏：【场景1·锁定…】【场景 2：…】
    re.compile(r"^\s*[#*\-\s]*【\s*场景\s*\d+"),
]

# 行内残留：行首的 ** 包裹，或结尾多余的 #、*
INLINE_MARKS = [
    re.compile(r"\*\*(.+?)\*\*"),
    re.compile(r"__(.+?)__"),
]

# 行首多余符号（去掉批注符号，不动机内文字）
LEADING_NOISE = re.compile(r"^\s*(?:[-*•>#]+\s+)")


# 只是排版脏（分隔线、加粗章名），不影响剧情，属"软"问题
SOFT_ONLY = [
    re.compile(r"^\s*(?:-{3,}|={3,}|\*{3,})\s*$"),
    re.compile(r"^\s*\*\*\s*第\s*[0-9一二三四五六七八九十百]+\s*章[^*]{0,20}\*\*\s*$"),
]


def _drop_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    for pat in LINE_DROP:
        if pat.search(s):
            return True
    return False


def _balance_para_quotes(p: str) -> str:
    """修补单段内的常见引号笔误（只处理差 1 个的简单情况，不改字词）：
    - 段首漏了前引号、段末孤零零一个后引号 → 补前引号；
    - 段内多了一个提前闭合的后引号，后面直接接同一人的话 → 删这个多余后引号；
    - 段末漏了后引号 → 补后引号。
    实测验证本11：第2章“修好了，往后供销社的机器，都归你。”缺前引号；
    第3章“响子…对着干。”就凭你…活不过三天。”多一个后引号；“…找供销社登记。”缺后引号。"""
    s = p
    for oq, cq in (("“", "”"), ("「", "」")):
        o, c = s.count(oq), s.count(cq)
        if abs(o - c) != 1:
            continue
        st = s.strip()
        if c == o + 1:
            if oq not in st and st.count(cq) == 1 and st.endswith(cq):
                s = oq + st
            elif st.startswith(oq):
                idx = s.find(cq)
                if idx != -1 and idx + 1 < len(s) and re.match(r"[\u4e00-\u9fff]", s[idx + 1]):
                    s = s[:idx] + s[idx + 1:]
                elif s.count(cq) >= 2:
                    s = s[:idx] + s[idx + 1:]
        elif o == c + 1:
            st = s.rstrip()
            if st and st[-1] in "。！？!?…”，,":
                s = st + "”" if cq == "”" else st + cq
    return s


def _soft_line(line: str) -> bool:
    s = line.strip()
    return any(p.search(s) for p in SOFT_ONLY)


def sanitize(text: str) -> dict:
    """返回 {text, changed, dropped:[被删的行], fixed_inline:int}"""
    raw = text or ""
    lines = raw.split("\n")
    kept, dropped = [], []
    for line in lines:
        if _drop_line(line):
            dropped.append(line.strip()[:80])
            continue
        kept.append(LEADING_NOISE.sub("", line))

    out = "\n".join(kept)
    fixed_inline = 0
    for pat in INLINE_MARKS:
        out, n = pat.subn(r"\1", out)
        fixed_inline += n

    # 引号笔误机械修补（按行处理）
    q_lines = out.split("\n")
    fixed_quotes = 0
    for i, ln in enumerate(q_lines):
        if ("“" in ln or "”" in ln or "「" in ln or "」" in ln) and ln.count("“") != ln.count("”"):
            fixed = _balance_para_quotes(ln)
            if fixed != ln:
                q_lines[i] = fixed
                fixed_quotes += 1
    out = "\n".join(q_lines)

    # 收尾：多余空行压成一行，去首尾空白
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    changed = bool(dropped) or fixed_inline > 0 or out != raw.strip()
    return {"text": out, "changed": changed, "dropped": dropped, "fixed_inline": fixed_inline,
            "fixed_quotes": fixed_quotes}


def leak_lines(text: str) -> dict:
    """区分两类残留：hard=写作指令/批注（必改），soft=分隔线 / 加粗章名（排版脏）"""
    hard, soft = [], []
    for line in (text or "").split("\n"):
        if _soft_line(line):
            soft.append(line.strip()[:60])
        elif _drop_line(line):
            hard.append(line.strip()[:60])
    return {"hard": hard, "soft": soft}


def has_leak(text: str) -> bool:
    return bool(leak_lines(text)["hard"])


if __name__ == "__main__":
    demo = """**场景2·锁定叛徒猎手，展示苏牧的算计布局。同时让叛徒在不知情的情况下藏匿燧石伏笔。**

苏牧立于祭坛前，火光映着他手中的青铜箭簇。

字数：1700-1900
"""
    r = sanitize(demo)
    print("删除行:", r["dropped"])
    print("结果:\n" + r["text"])
    print("还有残留:", has_leak(r["text"]))
