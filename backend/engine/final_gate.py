# -*- coding: utf-8 -*-
"""落库前黑名单闸门（final_gate）。

只拦"一眼就是废稿/串台"的硬伤，不做审美判断：

【格式硬伤·永远检查】
1. 段落重复：≥30 字的段落整章重复出现 ≥3 次（模型复读）；
2. 剧本化：对话占全章字数 > 70%（把排演台词原样搬进正文）；
3. 标记泄漏：正文里出现"第22章 / 共150章""【第一章：xxx】"这类标题行，或"【场景1·…】"这类场景标题；
4. 字数跑偏（传了 words_min / words_max 时）只记警告、不拒收，交局部改稿处理。

【内容一致性·传了 canon / plan 时检查】
5. 主角整章没出场（写飞/换了主角）；
6. 任务单里的出场人物只出现不到 2 个（换了人）；
7. 时代/世界观违禁词（era_guard 扫描命中）；
8. canon.forbidden_words 里用户明令禁止的词出现；
9. 现实题材出现奇幻词（异界/魔法/修仙……）——题材串台。

命中即拒收：调用方应当抛异常/回退，让整章回滚不落库，而不是硬截断/打补丁。
"""
import re
import difflib
from collections import Counter

_NUM = r"(?:\d+|[一二三四五六七八九十百千零两]+)"
TITLE_LEAK = re.compile(rf"^\s*[【\[]?\s*第\s*{_NUM}\s*章\s*[】\]]?\s*[/／|｜]?\s*共\s*{_NUM}\s*章")
TITLE_LINE = re.compile(rf"^\s*[【\[]?\s*第\s*{_NUM}\s*章\s*[】\]]?[\s　]*[/／|｜·:：]")
TITLE_BARE = re.compile(rf"^\s*[【\[]?\s*第\s*{_NUM}\s*章\s*[】\]]?\s*$")
SCENE_LEAK = re.compile(r"^\s*[#*\-\s]*【\s*场景\s*\d+")
# 提示词/工作单术语泄漏进正文（实测弱模型写出“他想起任务单上的‘钟楼第七码’”）
PROMPT_LEAK = re.compile(r"任务单(?:上的|里|中|要求|写着|规定)|本章任务单|【?(?:本章目标|必须发生|章末落点|出场人物)】?\s*[：:]")

DUPLICATE_MIN_LEN = 30
DUPLICATE_MAX_COUNT = 3
DIALOG_RATIO_LIMIT = 0.70

# 结构性废稿（近重复 / 结尾复述 / 审核硬伤）阈值，均用验证本08/09/10 标定过：
# - 验证本08 三章 0 命中、验证本09 只有第2章（公认注水章）命中，验证本10 第3章命中；
# - 结尾复述：验证本10 第1章命中，验证本08/09 各章无误杀。
NEAR_DUP_RATIO = 0.42       # 两段中文去标点后的相似覆盖度阈值（dilf 匹配块 ≥5 字）
NEAR_DUP_MIN_CN = 16        # 参与比较的段落至少这么多个汉字，太短的对答/感叹句不查
END_RECAP_MIN_CN = 30       # 结尾段至少这么多汉字才查"复述前文"
END_RECAP_BLOCK = 8         # 与前面正文连续相同的字块阈值
END_RECAP_BLOCKS = 2        # 至少出现这么多块才算复述/总结段（单块偶尔是固定称呼）
AUDIT_FAIL_LIMIT = 8        # 深度审核 39 维硬伤达到这么多项就不许落库（本10 第1章10项、第3章18项）
SENT_DUP_RATIO = 0.62       # 同一句话换个说法写两遍的相似度阈值（按句比对，补段落级检测的漏）
SENT_DUP_MIN_CN = 14        # 参与句子去重的最少汉字数，避免把常见短对白误杀

# 现实题材里混进来就是串台的词（修仙/玄幻/奇幻/科幻题材不查）
_CROSS_GENRE = (
    "异界", "修仙", "魔法", "灵力", "法术", "灵根", "筑基", "金丹", "元婴",
    "渡劫", "仙界", "妖兽", "魔兽", "结界", "符文", "飞剑", "异能", "灵气",
    "灵兽", "炼气", "神识", "仙门", "宗门",
)
_REALISTIC_GENRES = ("年代", "都市", "历史", "言情", "悬疑", "现实", "职场", "商战", "抗战", "谍战", "古代", "宫廷")
_FANTASY_GENRES = ("修仙", "玄幻", "仙侠", "奇幻", "科幻", "魔幻", "末世", "灵异")
# 现代日常汉语里常见的通用拉丁词（只在现代题材放行，年代/古代/修仙仍按穿帮拦截）
_MODERN_LATIN_ALLOW = {
    "VIP", "KTV", "LED", "GPS", "WIFI", "CT", "DNA", "ATM", "APP", "OK",
}


def _num(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


_QUOTED = re.compile(r"“([^”]{0,400})”|「([^」]{0,400})」|\"([^\"]{0,400})\"")


def _dialog_len(paras) -> int:
    """只数引号里的字，别把整段叙述算成对话（与 style_profile 的 dialog_ratio 同一口径）。
    以前是"段落里只要有引号就把整段算对话"，叙述里带一句台词就虚高到 90%+。"""
    n = 0
    for p in paras:
        for m in _QUOTED.finditer(p):
            n += len(m.group(1) or m.group(2) or m.group(3) or "")
    return n


_ALIAS_PAREN = re.compile(r"[（(]([^）)]*)[）)]")


def _name_variants(name: str) -> list:
    """计划里的人物常写成"供销社主任（赵德全）""围观社员（张婶、王叔等）"这种带身份/别名的串。
    返回所有可接受的称呼：整串、括号外的身份、括号里用顿号隔开的每个名字（去掉"等"）。
    正文只写其中一个（比如只写"赵德全"）就该算出场，不能因为整串没原样出现就误判"换了人物"。"""
    name = str(name or "").strip()
    if not name:
        return []
    out = [name]
    inner = " ".join(m.group(1) for m in _ALIAS_PAREN.finditer(name))
    outer = _ALIAS_PAREN.sub("", name).strip()
    if len(outer) >= 2 and outer not in out:
        out.append(outer)
    if inner:
        for piece in re.split(r"[、,，/;；\s]+", inner):
            p = piece.strip().rstrip("等").strip()
            if len(p) >= 2 and p not in out:
                out.append(p)
    return [x for x in out if len(x) >= 2]


def _plan_chars(plan: dict) -> list:
    raw = (plan or {}).get("characters")
    if isinstance(raw, str):
        raw = re.split(r"[、,，;；/\n]+", raw)
    out = []
    for x in (raw or []):
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def _forbidden_list(canon: dict) -> list:
    raw = str((canon or {}).get("forbidden_words") or "")
    return [w.strip() for w in re.split(r"[,，、;；\n]+", raw) if w.strip()]


_CN_ONLY = re.compile(r"[^\u4e00-\u9fff]")


def _cn(s: str) -> str:
    return _CN_ONLY.sub("", s or "")


def _cover(a: str, b: str, minlen: int = 5) -> float:
    """a 有多少比例的汉字被 b 中长度 ≥minlen 的连续块覆盖。"""
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    cov = [False] * len(a)
    for bl in sm.get_matching_blocks():
        if bl.size >= minlen:
            for k in range(bl.a, bl.a + bl.size):
                cov[k] = True
    return sum(cov) / len(a)


def _near_dup_pairs(paras: list) -> list:
    """找出近似重复的段落对（同一场戏换个说法又写一遍 / 复读同一段动作描写）。"""
    out = []
    for i in range(len(paras)):
        a = _cn(paras[i])
        if len(a) < NEAR_DUP_MIN_CN:
            continue
        for j in range(i + 1, len(paras)):
            b = _cn(paras[j])
            if len(b) < NEAR_DUP_MIN_CN:
                continue
            m = max(_cover(a, b), _cover(b, a))
            if m >= NEAR_DUP_RATIO:
                out.append((i, j, round(m, 2), paras[i], paras[j]))
    out.sort(key=lambda x: -x[2])
    return out


def _ending_recap(paras: list) -> tuple:
    """最后一段是不是在复述/总结前文（模型写嗨了把前面的事又总结一遍当结尾）。"""
    if len(paras) < 2:
        return False, []
    last = _cn(paras[-1])
    if len(last) < END_RECAP_MIN_CN:
        return False, []
    prev = "".join(_cn(p) for p in paras[:-1])
    sm = difflib.SequenceMatcher(None, last, prev, autojunk=False)
    blocks = sorted([b for b in sm.get_matching_blocks() if b.size >= END_RECAP_BLOCK],
                    key=lambda b: -b.size)
    total_matched = sum(b.size for b in sm.get_matching_blocks() if b.size >= 5)
    if len(blocks) >= END_RECAP_BLOCKS or total_matched >= END_RECAP_BLOCK * 2:
        shown = blocks[:3] or sorted([b for b in sm.get_matching_blocks() if b.size >= 5],
                                     key=lambda b: -b.size)[:3]
        return True, [last[b.a:b.a + b.size] for b in shown]
    return False, []


def _near_dup_sentences(paras: list) -> list:
    """句级近似重复：同一句台词/同一个宣布/同一个动作换个说法又在另一段出现。
    验证本11 第2章"下个月供销社搞技术比武"就说了两遍（当时段落级检测没拦住，因为整段不够像）。"""
    sents = []
    for pi, p in enumerate(paras, 1):
        for s in re.split(r"[。！？…]+", p or ""):
            c = _cn(s)
            if len(c) >= SENT_DUP_MIN_CN:
                sents.append((pi, c, s.strip()))
    out = []
    for i in range(len(sents)):
        pi, a, sa = sents[i]
        for j in range(i + 1, len(sents)):
            pj, b, sb = sents[j]
            if pi == pj:
                continue
            if min(len(a), len(b)) / max(len(a), len(b)) < 0.55:
                continue
            r = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
            if r >= SENT_DUP_RATIO:
                out.append((pi, pj, round(r, 2), sa, sb))
    out.sort(key=lambda x: -x[2])
    return out


def structure_problems(acc: dict | None) -> list:
    """读者打分里结构/连贯/文笔项不及格的硬拦截。
    实测验证本11 第3章：两项分别 4.0 / 5.0，总通过率 15/17 够 80% 仍放行，结果时间线乱、反派威胁完直接跳走；
    以后逻辑连贯、称谓一致、语言干净、换场衔接、冲突收场任一低于 5 分 → 落库闸门拒收并带着原因重写。"""
    STRUCT_DIM_FLOOR = 3.5      # 任一读者结构项低于 3.5：明显出戏，直接拒收
    STRUCT_DEFICIT_MAX = 3.0    # 5 个结构项里"低于 5 分的缺口"合计≥3：多处小毛病变明显出戏，拒收
    out = []
    deficit = 0.0
    acc = acc or {}
    if acc.get("contradiction"):
        # 模型有时把“放大镜不可能既挂胸前又挂挂钩”这类物理/常识挑刺也填成 contradiction=true，
        # 与提示词要求的“物件归属/人物进退场/时间地点”硬矛盾不符。只有挑刺原话确实指向
        # 持有/转手/进退场/时间地点/凭空出现，才按硬矛盾拒收；否则降级为普通挑刺。
        _hard_words = ("手里", "手中", "攥着", "拿着", "捏着", "递给", "交给", "塞给", "转给", "还给",
                       "拿回", "抢回", "夺回", "抢走", "夺走", "离场", "离开", "走出", "走进", "回到",
                       "昨天", "今天", "明天", "后天", "时间", "地点", "站在", "出现在", "凭空",
                       "归属", "调换", "换了", "不见", "凭空多出", "又出现")
        _c_txt = f"{acc.get('model_note') or ''} {acc.get('worst_quote') or ''}".strip()
        if not _c_txt or any(w in _c_txt for w in _hard_words):
            out.append("读者指出正文存在明确的前后硬矛盾（物件归属/人物进退场/时间地点）")
    # 兜底：模型没填 contradiction 字段，但连续性未满分且挑刺原话明确点了前后矛盾。
    # 该结果现在只作为“读者结构提示”警告展示，不再一票拒收，所以可以恢复较敏感的 5.5 阈值。
    _cont_dim = next((d for d in (acc.get("dims") or []) if d.get("key") == "continuity"), None)
    if not out and _cont_dim:
        try:
            _cv = float(_cont_dim.get("value") or 0)
        except (TypeError, ValueError):
            _cv = 0.0
        _txt = str(acc.get("model_note") or "") + " " + str(acc.get("worst_quote") or "")
        if _cv < 5.5 and any(k in _txt for k in ("矛盾", "前后", "前文", "凭空", "又出现", "还在")):
            out.append(f"连续性 {_cv:.1f} 分且挑刺明确指出前后不一致：{_txt.strip()[:60]}")
    for d in (acc or {}).get("dims") or []:
        if d.get("key") not in ("scene_flow", "conflict_resolution", "coherence", "prose", "continuity"):
            continue
        try:
            v = float(d.get("value") or 0)
        except (TypeError, ValueError):
            v = 0.0
        if v < 5.0:
            deficit += 5.0 - v
        # 放宽口径（按用户“阈值别太死”的要求）：单个 4.0 的小问题不再一票否决；
        # 但严重出戏（<3.5）仍一票拒收，多处 4.x 累加缺口≥3 也拒收。
        if v < STRUCT_DIM_FLOOR:
            out.append(f"{d.get('label') or d.get('key')} {v:.1f} 分")
    if not out and deficit >= STRUCT_DEFICIT_MAX:
        out.append(f"读者结构项合计缺口 {deficit:.1f} 分（5 分线以下累计过多）")
    return out


def check(draft: str, words_min: int = 0, words_max: int = 0,
          canon: dict | None = None, plan: dict | None = None,
          audit_fail_count: int = 0, audit39: dict | None = None,
          missing_nodes: list | None = None, forbidden_found: list | None = None) -> dict:
    """返回 {"ok": bool, "problems": [...], "dialog_ratio": float, "dup_paragraphs": int}
    - 不传 canon / plan：只查格式硬伤 + 字数（向后兼容旧调用）；
    - 传了 canon / plan：追加主角/人物/时代/题材/禁写词一致性检查。"""
    text = draft or ""
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    problems = []
    warnings = []
    if not paras:
        return {"ok": False, "problems": ["正文为空"], "warnings": [], "dialog_ratio": 0.0, "dup_paragraphs": 0}

    long_paras = [p for p in paras if len(p) >= DUPLICATE_MIN_LEN]
    cnt = Counter(long_paras)
    dups = sorted([(p, c) for p, c in cnt.items() if c >= DUPLICATE_MAX_COUNT],
                  key=lambda x: -x[1])
    if dups:
        problems.append(
            f"段落复读：{len(dups)} 段重复出现 ≥{DUPLICATE_MAX_COUNT} 次（例：『{dups[0][0][:24]}…』×{dups[0][1]}）")

    near = _near_dup_pairs(paras)
    if near:
        i, j, r, pa, pb = near[0]
        problems.append(
            f"剧情重复：第{i + 1}段与第{j + 1}段近似重复（相似度 {r:.0%}）：『{pa[:18]}…』/『{pb[:18]}…』")

    sent_dups = _near_dup_sentences(paras)
    if sent_dups:
        i, j, r, sa, sb = sent_dups[0]
        problems.append(
            f"句子重复：第{i}段与第{j}段把同一句话写了两遍（相似度 {r:.0%}）：『{sa[:18]}…』/『{sb[:18]}…』")

    recap, blocks = _ending_recap(paras)
    if recap:
        problems.append("结尾像复述/总结前文：" + "、".join(f"『{b}』" for b in blocks))

    try:
        a_fail = int(audit_fail_count or 0)
    except (TypeError, ValueError):
        a_fail = 0
    if not a_fail and isinstance(audit39, dict):
        try:
            a_fail = int(audit39.get("fail_count") or 0)
        except (TypeError, ValueError):
            a_fail = 0
    if a_fail >= AUDIT_FAIL_LIMIT:
        problems.append(f"深度审核硬伤 {a_fail} 项（≥{AUDIT_FAIL_LIMIT}），不许带伤落库")

    # 后处理 LLM 逐条核对任务单后报出的“必写节点缺失 / 禁写内容命中”，属于硬伤，直接拒收。
    # 实测验证本13 第1章：任务单第1条“土屋醒来确认重生1977”整场没写，只被记成警告就落库了，
    # 成品开头直接跳到队长家堂屋，读者根本看不懂主角为什么懂修收音机。
    _miss = [str(x).strip() for x in (missing_nodes or []) if str(x).strip()]
    if _miss:
        problems.append("缺少任务单必写节点：" + "；".join(x[:40] for x in _miss[:3]))
    _fw_found = [str(x).strip() for x in (forbidden_found or []) if str(x).strip()]
    if _fw_found:
        problems.append("出现任务单禁写内容：" + "；".join(x[:40] for x in _fw_found[:3]))

    leaks = [p for p in paras if TITLE_LEAK.search(p) or TITLE_LINE.search(p) or TITLE_BARE.search(p) or SCENE_LEAK.search(p)]
    if leaks:
        problems.append(f"标题/场景标记泄漏 {len(leaks)} 行（例：『{leaks[0][:28]}』）")
    _prompt_leaks = [m.group(0) for p in paras for m in PROMPT_LEAK.finditer(p)]
    if _prompt_leaks:
        _pl_unique = list(dict.fromkeys(_prompt_leaks))
        # 偶发一次“任务单里”这种元叙述词只记警告，避免全关模式下为一个词停掉整本书；
        # 多次泄漏仍按硬伤拦截。
        if len(_prompt_leaks) >= 2 or len(_pl_unique) >= 2:
            problems.append("提示词/工作单术语泄漏进正文：" + "、".join(_pl_unique)[:30])
        else:
            warnings.append("提示词/工作单术语疑似泄漏（不拒收）：" + "、".join(_pl_unique)[:30])

    # 输出截断：模型撞到 max_tokens 会在句子中间断掉（验证本11 第1章结尾断在“却能换成您急需的”）
    _open_q = text.count("“") + text.count("「")
    _close_q = text.count("”") + text.count("」")
    _tail_txt = text.rstrip()
    _bad_q_paras = [i for i, p in enumerate(paras, 1)
                    if p.count("“") != p.count("”") or p.count("「") != p.count("」")]
    if _bad_q_paras:
        problems.append("引号不配对：第" + "、".join(str(i) for i in _bad_q_paras[:5]) + "段（疑似漏写引号或对话被截断）")
    if _open_q > _close_q:
        problems.append(f"引号未闭合（“×{_open_q} / ”×{_close_q}），正文疑似被截断")
    if _tail_txt and _tail_txt[-1] not in "。！？!?…」』”\"”.）)":
        problems.append(f"结尾停在半句（『…{_tail_txt[-14:]}』），正文疑似被截断")

    # 中文正文里混入英文单词/标记（实测残留 “step”“tighter”），属于低级穿帮。
    # 但现代都市语境里 “VIP/KTV/WiFi” 这类已经进入日常汉语的通用词不该误杀：
    # 实测《夜市第一锅》第4章因为“VIP”被连续判废两次，白烧数万 token 重写。
    _en_hits = re.findall(r"[A-Za-z]{2,}", text)
    if _en_hits and canon:
        try:
            from engine import era_guard as _eg_en
            _era_key = _eg_en.era_of(canon)[0]
        except Exception:
            _era_key = ""
        if _era_key not in ("era_7090", "ancient", "xianxia"):
            _en_hits = [w for w in _en_hits if w.upper() not in _MODERN_LATIN_ALLOW]
    if _en_hits:
        _en_unique = list(dict.fromkeys(_en_hits))
        # 单个短碎片（实测模型偶发吐出 "akh" 这种拟声/噪声）只警告，不为一个 3 字母碎片把整本书停掉；
        # 真正成串英文或长英文单词仍按硬伤拦截。
        if len(_en_unique) >= 3 or any((w.islower() and len(w) >= 4) or (w.isupper() and len(w) >= 2) for w in _en_unique):
            problems.append("正文混入英文单词或标记：" + "、".join(_en_unique)[:30])
        else:
            warnings.append("正文混入疑似英文碎片（不拒收）：" + "、".join(_en_unique)[:30])

    # 重复中文标点（实测“，，”直接出现在导出成品里），一眼出戏
    _dup_punct = re.findall(r"[，、；：]{2,}|。{2,}", text)
    if _dup_punct:
        problems.append("标点重复：" + "、".join(dict.fromkeys(_dup_punct))[:20])

    total = sum(len(p) for p in paras)
    ratio = _dialog_len(paras) / max(1, total)
    if ratio > DIALOG_RATIO_LIMIT:
        problems.append(f"对话占比 {ratio:.0%} 超过 {DIALOG_RATIO_LIMIT:.0%}（整章写成了剧本）")

    n = len(re.sub(r"\s", "", text))
    wmin, wmax = _num(words_min), _num(words_max)
    # words_min / words_max 是拒收带（words_per ±15%）。
    # 但后处理/局部修复/确定性清理会自然删掉几十字（实测第2章 1733→1653，只差 2.8% 却被整章拒收重写），
    # 且实测 1608 字这种差 92 字到 1700 的稿子值得放行而非整章重写（多花 2.5–12 万 token）。
    # 与写稿阶段字数护栏同一个宽容口径：下限宽容 5.5%、上限宽容 3%。
    # 字数不再是落库拒收项：字数偏差只做局部删句/局部扩写，修后仍偏差时保留原稿并记警告，
    # 绝不因为字数把整章判废重写或拒收（真机实测第1章 2406 字被反复判废重写）。
    if wmax:
        if n > wmax * 1.03:
            warnings.append(f"字数超出可接受上限：{n} 字（上限 {wmax}），保留原稿并记警告（不整章重写）")
        elif n > wmax:
            warnings.append(f"字数略超上限：{n} 字（可接受上限 {wmax}，宽容 ≤3% 已放行）")
    if wmin:
        if n < wmin * 0.945:
            warnings.append(f"字数低于可接受下限：{n} 字（下限 {wmin}），保留原稿并记警告（不整章重写）")
        elif n < wmin:
            warnings.append(f"字数略低于下限：{n} 字（可接受下限 {wmin}，宽容 ≥5.5% 已放行）")

    # ===== 内容一致性（需要 canon / plan）=====
    canon = canon if isinstance(canon, dict) else None
    if canon is not None:
        pn = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
        if pn and pn not in text:
            problems.append(f"主角「{pn}」整章未出场（疑似写飞/换了主角）")

        # 计划人物没露面只记警告、不拒收：人物称呼常带身份/别名（"供销社主任（赵德全）"），
        # 以前整串硬匹配会误判成"换了人物"，反复重写还拒收，最后把整章/整条引擎搞崩。
        # 真正的硬伤（主角缺席、禁词、串台、复读、标题泄漏）在下面/上面照旧拒收。
        chars = _plan_chars(plan or {})
        if chars:
            present = [c for c in chars if any(v in text for v in _name_variants(c))]
            if len(chars) == 1:
                if not present:
                    warnings.append(f"任务单人物「{chars[0]}」整章未出场")
            elif len(present) < 2:
                warnings.append(f"任务单人物只出场 {len(present)}/{len(chars)} 个（{'、'.join(present) or '无'}）")

        hit_words = set()
        try:
            from engine import era_guard as _eg
            hits = _eg.scan(text, canon)
            if hits:
                hit_words = {h["word"] for h in hits}
                problems.append("世界观/时代违和：出现『" + "、".join(h["word"] for h in hits[:5]) + "』")
        except Exception:
            pass

        fw = [w for w in _forbidden_list(canon) if w and w in text and w not in hit_words]
        if fw:
            problems.append("出现禁写词：『" + "、".join(fw[:5]) + "』")

        genre = str(canon.get("genre") or "") + str(canon.get("style") or "")
        if any(g in genre for g in _REALISTIC_GENRES) and not any(g in genre for g in _FANTASY_GENRES):
            cross = [w for w in _CROSS_GENRE if w in text]
            if cross:
                problems.append("题材串台：现实题材里出现『" + "、".join(cross[:5]) + "』")

    return {"ok": not problems, "problems": problems, "warnings": warnings,
            "dialog_ratio": round(ratio, 3), "dup_paragraphs": len(dups),
            "near_dups": len(near), "sent_dups": len(sent_dups),
            "ending_recap": bool(recap), "audit_fail_count": a_fail}