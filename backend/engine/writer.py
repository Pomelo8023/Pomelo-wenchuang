# -*- coding: utf-8 -*-
"""灵云文创 · 写稿（writer）"""
from engine.llm import chat, chat_stream
from engine.prose_rules import PROSE_RULES
import diagnostics as _diag
import re

_SCENE_TITLE = re.compile(r"^\s*[#*\-【\[]*\s*(?:第\s*\d+\s*场景|场景\s*\d+)\s*[】\]*]?[\s:：·\-—]*")

# 逐场景写作也要带上的"产物规格"精简版：以前只给整章模式塞 PROSE_RULES，逐场景模式漏掉了，
# 结果成品碎句多、文言腔、同一个人两个称呼、同一场戏换个说法再写一遍。
SCENE_RULES = """【本场景写作规格·违反算失败】
1. 叙述句以 12–30 字复句为主；短句只在出手、断喝、惊吓时用，不许连续三句都短。
2. 每段 2–5 句、约 50–120 字；一段里至少有一句带连续动作或动作+环境。
3. 一律现代白话；心理活动最多两行，用动作和对话表现；不要每段都甩金句。
4. 主角下结论前，先写他看见/摸到/听到了什么，不许开天眼直接知道。
5. 人名、地名、称谓只能用任务单和前文已经出现的；同一个人第一次叫刘胖子，后面就一直叫刘胖子，不许一会儿叫刘胖子一会儿又叫主任；新人物第一次出场要带身份，不许把甲写成乙。只许出现任务单出场人物名单里的名字，绝不给路人起名字；需要背景路人就写“有人/人影/屋外的人”。
6. 本章前面已经写过的事（同一场交易、同一次刁难、同一个宣布、同一个动作）绝对不许再写一遍，换了说法也不行。
7. 生活细节要有：每 400–500 字写一个和主线无关的具体动作（搓手、添水、擦工具、数东西）。
8. 结尾停在具体动作或对话上，不写总结、感悟、决心。
9. 每句对话必须让读者一眼看出是谁说的：写清“某某说”，不要用含糊的“他”连指两个人；一个人刚开口，下一句就不能写成他“没答/没接话”；动作和台词必须归同一个人。
10. 任务单里的必发生节点一个都不能漏、不能跳；本章第一场必须从必发生节点1（开篇人物/场面）直接写起，不许先跳到别的场面，也不许把必写的事塞成一句回忆。
11. 开写前先接住上一场结束时：人站在哪、东西在谁手里/放在哪、天色时间到哪一步。同一件东西（收音机、电容、票证、工具）不许凭空换地方、凭空消失或凭空出现；本场新用到的工具/零件必须交代从哪来的（身上带着、向人借、屋里原有、从旧件拆的）。"""


def _scene_range(lo: int, hi: int, n: int) -> tuple:
    """把整章字数区间摊到每个场景。
    单场明面要求按整章目标均摊（每场占目标 90%–105%），不再压到 30%–40% 赌模型超写。
    实测《夜市第一锅》第4章只有 2 场，旧公式每场只要求 315–420 字，模型照做后整章 700–1200 字，
    连续触发护栏失败/整章重写直到撞预算；超写问题改由 _write_by_scenes 的单场硬上限 + 单场压缩兜底。"""
    per = max(300, hi // max(1, n))
    s_lo = max(260, int(per * 0.90))
    s_hi = max(s_lo + 60, int(per * 1.05))
    return s_lo, s_hi


def _scene_sys_prompt(style_text: str, forbidden_words: str, first: bool,
                      soft_banned: str = "", voice_block: str = "") -> str:
    """逐场景写用的精简系统提示词。
    实测：把整段 200 行的规则清单塞给中小模型，它反而超写（要 300 写 700）甚至截断；
    精简到"只写一个场景 + 几条硬规矩"后，每个场景 400–500 字、自然收尾，整章正好落进区间。
    voice_block：声音锚点 + 风格指纹硬指标 + 时代硬约束（以前逐场景模式没传，等于这些约束丢了）。"""
    forbid = f"\n- 绝对禁止出现：{forbidden_words}" if forbidden_words else ""
    soft = f"\n- 少用这些套话口癖词（尽量一个都别用，用具体动作/神态代替）：{soft_banned}" if soft_banned else ""
    open_hint = "\n- 这是本章第一个场景：第一句就要有动作或冲突，前 100 字内出现主角。" if first else ""
    voice = f"\n{voice_block}" if voice_block else ""
    return f"""你是网文写手。用户消息是本章任务单 + 本场景的写作指令。现在只写这一个场景的正文：
- 直接从正文第一句写，不要章节标题、不要“场景X”标题、不要解释、不要 markdown
- 只写任务单里的出场人物，主角必须在本场景里做事/说话
- 每段 40–90 字（段落平均不超过 110 字，单段不超过 330 字，超了必须拆段），长短句交替
- 对话要少：本场景对话最多 3 个来回（对话总字数不超过本场景的三分之一），其余用动作、环境、细节和叙述推进；不许整段一问一答，不许写成剧本
- 同一个动作、同一句描写只出现一次，不许复读，不许总结陈词，不要写“完”
- 同一个角色/同一场戏（交易、递东西、砸东西、送钱）整章只写一次，绝对不许换个说法再写一遍
- 换场要有交代：本场景开头用一句动作/时间/地点接上上一场，禁止凭空硬跳到别处；也不要用“与此同时/另一边”
- 冲突推进严格按任务单：任务单要求当场解决的冲突要写出结果；任务单明确要求停在悬念/沉默对峙/章末落点（例如“只写到指向挂钟”）时，必须停在落点，禁止提前拆表、解释、认错、交易、离场等抢写下一章内容；也不许威胁一半无交代消失
- 任务单的章末落点/本场景目标是唯一终点：写够本场景字数就停，不要顺手写下一个场景或下一章{forbid}{soft}{open_hint}
{SCENE_RULES}
{style_text}{voice}"""


def _scene_brief(task_brief: str, sc, idx: int, n: int, s_lo: int, s_hi: int,
                 prev_tail: str, ends_at: str, done_block: str = "") -> str:
    parts = [task_brief, "", f"【本次只写第 {idx}/{n} 个场景（其他场景不要写，不要写章节标题）】"]
    if isinstance(sc, dict):
        if sc.get("goal"):
            parts.append(f"本场景目标：{sc['goal']}")
        if sc.get("location"):
            parts.append(f"地点：{sc['location']}")
        chs = sc.get("characters")
        if chs:
            parts.append("本场景人物：" + ("、".join(str(x) for x in chs) if isinstance(chs, (list, tuple)) else str(chs)))
        if sc.get("conflict"):
            parts.append(f"本场景冲突：{sc['conflict']}")
        if sc.get("transition") and idx < n:
            parts.append(f"本场景结尾要自然带向：{sc['transition']}")
    if idx == n:
        if ends_at:
            parts.append(f"这是本章最后一个场景：章末必须停在「{ends_at}」上，不要写“完”或总结，不要另起新情节。")
        else:
            parts.append("这是本章最后一个场景：写到这里自然停住，留一点钩子，不要写“完”或总结。")
    else:
        parts.append("这是中间场景：写完就停，不要收尾，不要总结，不要写“完”，不要提前写下一场景的内容。")
    parts.append(f"字数：只写本场景，必须写够 {s_lo} 字以上、{s_hi} 字以内。")
    parts.append("直接输出本场景的正文（人物动作、对话、细节），不要写“场景X”之类的标题，不要解释，不要复述任务单。")
    if done_block:
        parts.append("\n【前面已经写完的剧情（都已发生过，绝对不许再演一遍，也不许换个说法再宣布/再交易一遍）】\n" + done_block)
        parts.append("你只写本场景的新目标；如果任务单里某个节点在前面场景已经完成，直接跳过，不要重复交代，更不要重写前面的结尾。")
    if prev_tail:
        parts.append("\n【上一场景正文（用来承接人物位置、物件在谁手里/放在哪、时间天色；只接住，不要复述）】\n" + prev_tail)
        parts.append("本场景开头先用一句动作/时间/地点自然接上（不要用“与此同时/另一边”），不要重演上一场已经写完的事；上一场摆在桌上/拿在手里的东西，不许本场凭空换地方或消失，新用的工具/零件要交代从哪来。")
    return "\n".join(parts)


def _compress_scene(seg: str, target_hi: int, role: str = "writer", slot: int = 0) -> str:
    """单场超写兜底：只压这一场，不整章重写也不搞全文选句。
    保留所有动作、对话、物件归属，只删重复/形容词/心理铺垫，把这场压回 target_hi 字内。"""
    try:
        msg = f"""下面是一段小说场景正文，太长了（{len(seg)} 字），请压到 {target_hi} 字以内。
硬要求：
1. 只删重复的形容、心理铺垫、车轱辘话；每一句对话、每一个动作、每一件东西在谁手里/放在哪都必须保留，不许改情节、不许换人名、不许补新内容。
2. 保持原有段落顺序，直接输出压缩后的正文，不要解释。
【原文】
{seg}"""
        out = chat(messages=[{"role": "user", "content": msg}], temperature=0.2,
                   max_tokens=max(500, int(target_hi * 1.5) + 80), role=role, slot=slot,
                   stage="scene_compress")
        out = (out or "").strip()
        out = _SCENE_TITLE.sub("", out).strip()
        # 防止模型偷懒把整场压成摘要：压完至少保留目标的 72% 且确实变短才收
        if out and len(out) < len(seg) and len(out) >= max(200, int(target_hi * 0.72)):
            return out
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return seg


def _write_by_scenes(task_brief: str, scenes, words_min_int: int,
                     words_max_int: int, chapter: int = 1, on_delta=None,
                     stop_check=None, role: str = "writer", slot: int = 0,
                     style_text: str = "", forbidden_words: str = "",
                     soft_banned: str = "", voice_block: str = "") -> str:
    """逐场景生成整章正文；任何异常都返回空串让调用方退回单次生成。"""
    try:
        n = len(scenes)
        ends_at = ""
        m = re.search(r"章末停在哪[：:]\s*(.+)", task_brief or "")
        if m:
            _ea = m.group(1).strip().split("\n")[0].strip()
            # 结构性修复：以前硬切 [:80] 会把"……而李响知道，真正的战场才刚刚开始。"切在"而李响知道"，
            # 模型就照着半句停笔，三稿全被判"结尾停在半句"。现在保留完整句，超长时按句末标点截。
            if len(_ea) > 200:
                _cut = max(_ea.rfind("。", 0, 200), _ea.rfind("！", 0, 200), _ea.rfind("？", 0, 200))
                _ea = _ea[:_cut + 1] if _cut >= 80 else _ea[:200]
            ends_at = _ea
        s_lo, s_hi = _scene_range(words_min_int, words_max_int, n)
        segs = []
        done = []
        for i, sc in enumerate(scenes, 1):
            if stop_check and stop_check():
                raise InterruptedError("用户暂停")
            # 续写要看到上一场的"正文"而不只是最后 220 字：物件在谁手里、收音机摆在哪、
            # 新零件从哪来，这些都写在上一场中段；只给尾巴会让下一场把东西写丢/凭空出现（验证本13实测）。
            if segs:
                _ps = segs[-1]
                prev_tail = _ps if len(_ps) <= 1000 else (_ps[:250] + "……" + _ps[-700:])
            else:
                prev_tail = ""
            done_block = ""
            if done:
                lines = []
                for k, (g, tail) in enumerate(done, 1):
                    lines.append(f"{k}. 已写目标：{g[:80]}；停在这里：{tail}")
                done_block = "\n".join(lines)
            msg = _scene_brief(task_brief, sc, i, n, s_lo, s_hi, prev_tail, ends_at, done_block=done_block)
            seg = chat(
                messages=[{"role": "system", "content": _scene_sys_prompt(style_text, forbidden_words, i == 1, soft_banned, voice_block)},
                          {"role": "user", "content": msg}],
                temperature=0.8,
                max_tokens=max(700, int(s_hi * 3.2) + 120),
                role=role, slot=slot, stage="scene_write",
            )
            seg = (seg or "").strip()
            seg = _SCENE_TITLE.sub("", seg).strip()
            # 单场超写兜底：单场硬上限按整章目标均摊的 1.10 倍控制（如 3 场上限约 770 字/场）。
            # 明面要求已改回真实目标后，模型若仍超写 1.5–2.5 倍，只压这一场，
            # 不靠整章重写，也不让 2 场/3 场拼出 3000+ 字撞爆量重写。
            _hard_hi = max(450, int((words_max_int / max(1, n)) * 1.10))
            if seg and len(seg) > _hard_hi:
                _cseg = _compress_scene(seg, _hard_hi, role=role, slot=slot)
                if _cseg and len(_cseg) < len(seg):
                    seg = _cseg
            if seg:
                segs.append(seg)
                _goal = ""
                if isinstance(sc, dict):
                    _goal = str(sc.get("goal") or "").strip()
                _tail = re.sub(r"\s+", " ", seg[-90:])
                done.append((_goal or f"场景{i}", _tail))
                if on_delta:
                    try:
                        on_delta("\n\n" + seg)
                    except InterruptedError:
                        raise
                    except Exception as _exc:
                        _diag.swallow(__name__, _exc)
        if not segs:
            return ""
        return "\n\n".join(segs)
    except InterruptedError:
        raise
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return ""


_STYLE_HINT = {
    "番茄爽文": "节奏快，短句和动作多，对话有火气，不写大段景物。",
    "起点文": "叙述稳，细节和人物心理写透，但不堆砌辞藻。",
    "严肃文学": "语言克制准确，重细节和人物处境，不写爽文腔。",
    "悬疑惊悚": "信息一点点漏，氛围紧，关键处留白。",
    "热血战斗": "动作干脆，有画面感，少解释多写身体反应。",
    "冷峻简洁": "句子短，动词准，少形容词和心理独白。",
    "现代都市": "口语自然，生活细节具体，不端着。",
    "古风古典": "半文半白，措辞雅但要让读者读得懂。",
}


def _clean_chapter_sys_prompt(style: str, voice_block: str, forbidden_words: str,
                              soft_banned: str, must_include: str,
                              words_min_int: int, words_max_int: int, chapter: int) -> str:
    """整章单次写作的精简系统提示词。

    同行（InkOS / StartDrafts / ainovel-cli）的共同做法：写手只拿
    “本章任务单 + 编译后的少量上下文 + 一套短而一致的写法规则”，
    不再把互相对冲的平台规则、爽点指标、配角要求全部塞给模型。
    """
    forbid = f"\n- 绝对禁止出现：{forbidden_words}" if forbidden_words else ""
    soft = f"\n- 少用套话口癖：{soft_banned}（用具体动作/神态替代）" if soft_banned else ""
    must = (f"\n- 题材元素参考：{must_include}。只作背景边界，自然带到即可，"
            "不要在每一段反复提同一件东西") if must_include else ""
    style_hint = _STYLE_HINT.get(style, "")
    style_line = f"\n- 文风：{style_hint}" if style_hint else ""
    open_line = ("\n- 这是第 1 章：第一句就进入动作或冲突，前 100 字内出现主角。"
                 if int(chapter or 1) == 1 else "")
    voice = f"\n{voice_block}" if voice_block else ""
    return f"""你是网文写手。用户消息就是本章任务单 + 本章上下文，按任务单写完整一章正文，只输出正文。

【最高优先级：任务单是唯一依据】
1. 按任务单的“必须发生”逐条写，顺序不许乱；“本章禁止”的事一件都不许出现。
2. 章末必须停在任务单“章末停在哪”指定的画面；主冲突一有结果就收尾，禁止顺手写下一章、下一场景或新交易。
3. 只写任务单“出场人物”里的名字；需要路人就写“有人/屋外的人”，不要自造新名字、新身份、新势力。
4. 同一件事整章只写一次：同一个动作、同一件东西、同一句对话，不许换个说法再写一遍；结尾不要总结前文、不要写“完”。
5. 字数控制在 {words_min_int}–{words_max_int} 字之间，按任务单的进程自然写够，不靠重复描写凑字数。{open_line}

【写法】
- 现代白话；叙述句以 12–30 字为主，短句只在出手、惊吓、断喝时用。
- 每段 2–5 句、约 50–120 字；单段不超过 330 字，超了拆段。
- 用动作、对话、具体细节推进；人物下结论前先写他看见/听见/摸到的依据，不开天眼。
- 对话要像真人说话，写清是谁说的；不写成“人物：台词”的剧本格式。
- 只写任务单里的人物和已出现的地点/物件；新用到的工具要交代从哪来，东西不能凭空换手或消失。{style_line}
- 不写作者腔、不写“本章/读者/换句话说”，不要 markdown、标题或场景编号；正文里绝不能出现“任务单/本章目标/必须发生/章末落点/出场人物”这类提示词原话，所有要求都要化成故事里的动作、物件和对话。
{forbid}{soft}{must}{voice}
{PROSE_RULES}
【输出】直接从正文第一句开始，不要解释、不要标题、不要“场景X”、不要结尾总结。"""


def write_chapter(task_brief: str, on_delta=None, words_per=2000, words_min="", words_max="", chapter=1, stop_check=None, scenes=None, roleplay_text="", style="自动", must_include="", forbidden_words="", voice_block="", beats_block="", role="writer", slot=0, soft_banned="", multi_scene: bool = False) -> str:
    # 字数范围：优先用 words_min/words_max，否则用 words_per 的 ±10%
    try:
        if words_min and words_max:
            words_min_int = int(words_min)
            words_max_int = int(words_max)
        else:
            raise ValueError("empty")
    except (ValueError, TypeError):
        words_min_int = int(words_per * 0.9)
        words_max_int = int(words_per * 1.1)

    # ===== 逐场景写作（仅显式要求时开启）=====
    # 实测逐场景写 3 次 + 超长再压场景，单章多花约 3.5–5.5 万 Token；
    # 单次整章写配合场景走向参考，同样能落在 1800–2200 字，且少两次重复提示词。
    # 默认合并成 1 次调用；保留 multi_scene=True 给需要按场精修的旧模式。
    if multi_scene and scenes and isinstance(scenes, (list, tuple)) and len(scenes) >= 2:
        seg_text = _write_by_scenes(
            task_brief, scenes, words_min_int, words_max_int,
            chapter=chapter, on_delta=on_delta, stop_check=stop_check,
            role=role, slot=slot, style_text=style if style != "自动" else "",
            forbidden_words=forbidden_words or "", soft_banned=soft_banned or "",
            voice_block=voice_block or "")
        if seg_text and len(re.sub(r"\s", "", seg_text)) >= 300:
            return seg_text

    # ===== 整章单次写作（兜底）=====
    # 不把整章拆成 4–6 个百字小场景：实测小场景接缝会诱发复读、抢写和物件丢状态。
    # 一次写完整章，配合精简提示词和任务单落点，更接近同行 Writer 的做法。
    _user_msg = task_brief
    if scenes and isinstance(scenes, (list, tuple)):
        _goals = []
        for _i, _sc in enumerate(scenes[:6], 1):
            if isinstance(_sc, dict):
                _g = str(_sc.get("goal") or "").strip()
                if _g:
                    _goals.append(f"{_i}. {_g}")
        if _goals:
            _user_msg += "\n\n【场景走向·仅作节奏参考，不必逐场照搬、不要写场景标题】\n" + "\n".join(_goals)
    if roleplay_text:
        _user_msg += "\n\n【对话语气参考·禁止照抄】\n" + roleplay_text[:320]
    _sys = _clean_chapter_sys_prompt(style, voice_block or "", forbidden_words or "",
                                     soft_banned or "", must_include or "",
                                     words_min_int, words_max_int, chapter)
    hard_max_tokens = int(words_max_int * 1.75) + 220
    if on_delta:
        return chat_stream(
            messages=[{"role": "system", "content": _sys},
                      {"role": "user", "content": _user_msg}],
            temperature=0.8, max_tokens=hard_max_tokens, on_delta=on_delta,
            stop_check=stop_check, role=role, slot=slot, stage="writing",
        )
    return chat(
        messages=[{"role": "system", "content": _sys},
                  {"role": "user", "content": _user_msg}],
        temperature=0.8, max_tokens=hard_max_tokens, role=role, slot=slot, stage="writing",
    )


def rewrite_chapter(draft: str, issues: str, brief: str = "", words_min: int = 0,
                    words_max: int = 0) -> str:
    """针对性修正：把问题列表和整章给LLM，让LLM只改有问题的部分。
    字数约束和主写共用同一套区间，max_tokens 也按区间算（以前固定 6000，改完动辄 8000 字）。"""
    _book = f"""【本书设定·一个字都不许改】
{brief[:1500]}

""" if brief else ""
    _wc = ""
    _mt = 6000
    if words_max:
        _lo = int(words_min or int(words_max * 0.9))
        _mt = int(words_max * 1.45) + 120
        _wc = (f"\n【字数硬要求】改完后的整章必须在 {_lo}-{int(words_max)} 字之间，"
               f"超过 {int(words_max)} 字算失败（该删就删，但只删啰嗦，不删剧情）。\n")
    prompt = f"""你是一个网文编辑。以下是小说章节，以及需要修正的问题。

{_book}【需要修正的问题】
{issues}
{_wc}
【章节原文】
{draft}

【修正要求】
1. 只改有问题的部分，不要改其他内容
2. 保持原来的风格、剧情、人物性格
3. 不要加新的剧情，不要删原来的剧情
4. 原文里的人名、地名、机构名必须原样保留，不许换人、不许换世界
5. 不许复读：同一句话、同一段描写整章只能出现一次
6. 不许输出章节标题行（如"第N章 / 共N章"），不许输出【场景1】这类场景标题
7. 直接输出修正后的完整章节，不要解释"""
    try:
        fixed = chat(
            messages=[
                {"role": "system", "content": "你是网文编辑，直接输出修正后的章节，不要解释。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.7,
            max_tokens=_mt,
            role="reviser",
            stage="rewrite",
        )
        if fixed and len(fixed) > 500:
            return fixed
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 兜底：如果修正失败，返回原文
    return draft
