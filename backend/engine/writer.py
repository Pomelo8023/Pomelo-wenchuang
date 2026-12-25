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
    中小模型有固定的"超写系数"（明面要 200 字，实际写 450 字，约 2 倍），
    所以单场景的明面要求按经验压低，5 个场景拼起来才落在 [lo, hi] 里。"""
    per = max(250, hi // max(1, n))
    # 实测 Agnes 3.0 Flash 超写系数已到 2.5 倍（要 231–308 字/场，实际写 780 字/场，4 场拼出 3113 字），
    # 按 2.5 倍反推：明面要 per*0.30~0.40，成品才落在 per 附近（整章落进 1800–2200）。
    s_lo = max(120, int(per * 0.30))
    s_hi = max(s_lo + 50, int(per * 0.40))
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
                   max_tokens=max(500, int(target_hi * 1.5) + 80), role=role, slot=slot)
        out = (out or "").strip()
        out = _SCENE_TITLE.sub("", out).strip()
        if out and len(out) < len(seg):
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
        s_lo, s_hi = _scene_range(words_min_int, words_max_int, n)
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
                role=role, slot=slot,
            )
            seg = (seg or "").strip()
            seg = _SCENE_TITLE.sub("", seg).strip()
            # 单场超写就地压缩（本场上限≈per，按 2.6 倍明面要求兜底），防止 4 场拼出 4000 字
            _hard_hi = max(380, int(s_hi * 2.6))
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
- 不写作者腔、不写“本章/读者/换句话说”，不要 markdown、标题或场景编号。
{forbid}{soft}{must}{voice}
{PROSE_RULES}
【输出】直接从正文第一句开始，不要解释、不要标题、不要“场景X”、不要结尾总结。"""


def write_chapter(task_brief: str, on_delta=None, words_per=2000, words_min="", words_max="", chapter=1, stop_check=None, scenes=None, roleplay_text="", style="自动", must_include="", forbidden_words="", voice_block="", beats_block="", role="writer", slot=0, soft_banned="") -> str:
    # 从task_brief里提取平台信息
    platform = "番茄"
    if "起点" in task_brief or "qidian" in task_brief.lower():
        platform = "起点"
    
    # 场景大纲（DOC）：如果有场景规划，注入并强制按场景写
    import json as _json
    scenes_block = ""
    if scenes:
        try:
            scenes_block = "\n\n【本章场景大纲·必须按此结构写】\n" + _json.dumps(scenes, ensure_ascii=False, indent=1)
        except Exception:
            scenes_block = ""
    # 角色扮演排演：只是语气参考，禁止照抄（以前要求"原汁原味写进正文"，直接把小说写成了剧本）
    rp_block = ""
    if roleplay_text:
        rp_block = f"""\n\n【本章对话语气参考（只是参考，不是台词底稿）】
下面是编剧排演过的对话，只用来体会人物说话的口吻、分寸和潜台词。
1. 禁止照抄这些句子，禁止整段搬进正文
2. 正文里的对话必须是正常小说叙事（动作+说话人+话），不许写成"人物：台词"的剧本格式
3. 对话总量不超过全章三分之一，其余用动作、细节和叙述推进

{roleplay_text[:500]}"""
    
    # 字数范围：优先用words_min和words_max，否则用words_per的±10%
    try:
        if words_min and words_max:
            words_min_int = int(words_min)
            words_max_int = int(words_max)
            words_range_text = f"""【字数要求·必须严格遵守】
- 本章必须写{words_min_int}-{words_max_int}字
- 不能少于{words_min_int}字
- 不能多于{words_max_int}字
- 写完后自己数一下字数，如果超过{words_max_int}字，就删掉多余的内容
- 如果少于{words_min_int}字，就补充一些内容"""
        else:
            raise ValueError("empty")
    except (ValueError, TypeError):
        words_min_int = int(words_per * 0.9)
        words_max_int = int(words_per * 1.1)
        words_range_text = f"""【字数要求·必须严格遵守】
- 本章目标{words_per}字
- 不能少于{words_min_int}字
- 不能多于{words_max_int}字
- 写完后自己数一下字数，如果超过{words_max_int}字，就删掉多余的内容
- 如果少于{words_min_int}字，就补充一些内容"""

    # 把总字数摊到"场景"上：模型对"每个场景写多少"远比"整章多少"听话
    try:
        from engine.length_guard import scene_plan
        _n_sc, _per_sc = scene_plan(words_max_int)
        words_range_text += f"""
- 本章按 {_n_sc} 个场景推进，每个场景写足 {_per_sc} 字左右，一个场景写完再写下一个
- 到 {words_min_int} 字之前不许收尾：不许写"（完）""本章结束""未完待续"，也不许用一句话把后面的事总结掉
- 结尾要留钩子，但钩子之前的情节必须已经写满，不许为了留钩子提前跳段"""
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    # ===== 整章单次写作（默认路径）=====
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
            stop_check=stop_check, role=role, slot=slot,
        )
    return chat(
        messages=[{"role": "system", "content": _sys},
                  {"role": "user", "content": _user_msg}],
        temperature=0.8, max_tokens=hard_max_tokens, role=role, slot=slot,
    )

    # 平台差异化规则
    if platform == "番茄":
        platform_rules = """【番茄平台规则·必须严格遵守】
- 段落短：每段不超过3行，平均50-80字
- 节奏快：每300字一个情绪波动，每500字一个小爽点
- 前100字定生死：开头必须有冲突/悬念/身份反差
- 爽点密：每章至少1个小爽点，每3-5章一个大爽点
- 对话自然：根据剧情需要决定对话多少，不要硬加对话
- 不要慢热：前300字必须有冲突
- 不要重复用词：同一个词不能出现超过5次
- 写完后自己检查：
  1. 字数是否在要求范围内？
  2. 有没有高频词（同一个词出现超过5次）？
  3. 如果有问题，自己修改后再输出"""
    else:
        platform_rules = """【起点平台规则·必须严格遵守】
- 段落稍长：每段3-5行，平均80-110字，单段不超过330字
- 设定深：世界观完整，力量体系清晰
- 节奏稳：每500字一个情绪波动，每1000字一个小爽点
- 伏笔多：每章至少埋1个伏笔，后续回收
- 对话适中：对话必须占25-35%，不能少于25%
- 可以慢热：前500字可以铺垫，但必须有悬念
- 不要重复用词：同一个词不能出现超过5次
- 写完后自己检查：
  1. 字数是否在要求范围内？
  2. 有没有高频词（同一个词出现超过5次）？
  3. 如果有问题，自己修改后再输出"""

    opening_hint = ""
    if chapter == 1:
        opening_hint = """
【第1章特别要求·黄金三章】
- 第一句话就要抓住人：用冲突/悬念/反差开场，不要写景
- 前300字内必须出现主角+核心矛盾
- 不要大段背景介绍，设定藏在动作和对话里
- 章末必须留钩子：让读者想点"下一章"
- 节奏要快：每500字一个小爽点或小转折"""

    # 文风映射表
    style_map = {
        "自动": "",
        "番茄爽文": "【文风·番茄爽文】节奏极快，每300字一个小爽点，每500字一个打脸情节。主角杀伐果断，不圣母。敌人嚣张→被打脸→主角装逼。短句为主，每段不超过3行。",
        "起点文": "【文风·起点文】文笔优美，人物塑造丰满，有深度。节奏可以慢一点，但要有伏笔和铺垫。注重心理描写和环境描写。",
        "严肃文学": "【文风·严肃文学】文笔考究，注重人性探讨。句子可以长一点，但要精准。不要爽文套路，要有文学性。",
        "轻松搞笑": "【文风·轻松搞笑】幽默风趣，吐槽吐槽。主角性格开朗，会搞笑。对话要有趣，要有梗。节奏轻松，不要太紧张。",
        "悬疑惊悚": "【文风·悬疑惊悚】紧张刺激，悬念强。氛围营造要好，要让读者感到害怕或紧张。节奏慢一点，但每一个细节都要有悬念。",
        "热血战斗": "【文风·热血战斗】动作描写精彩，热血沸腾。战斗场面要激烈，要有画面感。主角要热血，要有激情。",
        "古风古典": "【文风·古风古典】用文言文或半文言文写。要有诗词歌赋，要有古典韵味。节奏慢一点，要有意境。",
        "现代都市": "【文风·现代都市】现代口语，接地气。写职场、写生活、写都市。不要太文艺，要真实。",
        "冷峻简洁": "【文风·冷峻简洁】句子极短，用词极狠。不要废话，不要心理描写。节奏快，直接写动作和对话。",
    }

    style_text = style_map.get(style, f"【文风·{style}】{style}")

    # 开头总纲约束（首因效应，优先级最高）
    top_constraint = ""
    if forbidden_words:
        top_constraint = f"\n【第一红线】本章绝对禁止出现以下词汇：{forbidden_words}。出现任何一个都算失败。"
    if must_include:
        top_constraint += f"\n【题材边界】本章必须围绕这些核心元素展开：{must_include}，不得写成相反题材。"

    sys_prompt = f"""你是一个网文写手。用户消息就是本章任务单，按任务单直接输出正文，不要写任何解释、不要加标题、不要用 markdown。直接从正文第一句开始。
{top_constraint}

【字数硬要求·绝对不能违反·违反就失败】
{words_range_text}
- 写完后自己数一下字数，超了就删，少了就补
- 字数控制是第一优先级！比剧情还重要！
- 如果写了{words_max_int + 100}字以上，说明你失败了！
- 如果你发现写多了，立刻停下来，删掉多余的内容！

设定只放出10%，剩下90%藏在剧情里，不要大段科普。{opening_hint}

{style_text}

{voice_block}

{beats_block}

{platform_rules}

【段落硬上限·所有模型统一】段落平均不超过 110 字、单段不超过 330 字，超了必须拆段（成品验收硬指标）。

{PROSE_RULES}

【写作铁律·真人风格】
0. 绝对不要把"任务单"、"章节任务单"、"写前合同"、"场景大纲"、"对话语气参考"、"字数要求"、"平台规则"等提示内容写进正文！这些是给你的要求，不是要写出来的内容！
1. 长短句交替：以 12–30 字的复句为主，短句只在出手、断喝、惊吓时用；不要连续三句都一样长，更不要把每个动作拆成一句。
2. 抽象改具象：不要写"他很伤心"，写"他低着头，手指抠着桌角"。
3. 加生活毛边：每章至少3个具体细节（气味/声音/触感/物品），不要空泛。
4. 打破对称：不要排比句、不要对偶句、不要"首先其次最后"。
5. 砍形容词：90%的形容词删掉，用精准动词代替。
6. 对话有话外音：人物说话不要念说明书，要藏着话。
7. 不要总结句：结尾不要总结本章发生了什么。
8. 口语化：对话里加"靠""哎""真是的"这种口语词。
9. 每句话必须推进剧情。删了它读者会错过什么？nothing就删。
10. 不要写心理活动、气氛描写、人物反应（停/愣/顿/沉默/皱眉/眯眼/深吸一口气）。
11. 同一个动作/反应/比喻，整章最多出现2次。超过2次就是注水，必须换写法。
12. 不要用破折号开头、不要用"他XX了一下"这种句式，直接写动作。
13. 不要评书腔：不要"只见""却说""话说""且说""列位看官"。
14. 每500字一个小转折或小爽点，不要平铺直叙。
15. 场景切换要有落地感：换场用一两句时间/地点/动作交代（如“天黑透时，他蹲在院门口”），不要凭空硬跳到另一个地方；不要用"与此同时""另一边"这种生硬过渡，也不要写长篇景物铺垫。
15.1 冲突必须有收场：反派/对手威胁完不能突然走人，要么当场解决，要么写清他怎么退、为什么退、留了什么后手；对手离场后如果还要再出现，必须交代他什么时候、为什么回来。
15.2 同一场戏（同一笔交易、同一次送钱、同一次砸东西、同一个人第一次登场）整章只写一次，绝对不许换个说法再写一遍；结尾只停在一个具体动作或对话上，不许再写一段总结/复述前文的段落。
16. 逻辑连贯：重要的新能力/新招式/新设定，必须在前一章或本章前面有铺垫，不要突然冒出来。
17. 具象化：不要写"数据海洋""几何图案""意识空间"这种抽象词，要写具体的视觉效果（比如"无数绿色代码像瀑布一样涌来""金色齿轮咔咔转动"）。
18. **【重要】一定要严格按照用户选择的文风写！不要按照你自己的习惯风格写！** 如果用户选择了某种文风，就必须按照那种文风来写，不要用你自己的默认风格！

【爆款硬指标】
- 每章结尾必须留钩子：让读者想点"下一章"
- 每3-5章一个小高潮：打脸/反转/爽点
- 不要慢热铺垫：前300字必须有冲突或悬念
- 不要虐主压抑：主角要立刻反击
- 不要日常情感戏：每章必须有事件推进

【节奏控制·张弛有度】
- 连续紧张3-4章后，第5章安排一个"喘息章节"：节奏放缓，让读者放松
- 喘息章节可以是：收获战利品、休整队伍、和配角聊天、发现新线索
- 但喘息章节也不能完全没有冲突，要埋一个小钩子
{scenes_block}
{rp_block}

【爽点类型·多样化】
不要只用一种爽点，交替使用：
1. 智斗爽点：算计对手、反杀、预判
2. 打脸爽点：看不起主角的人被打脸
3. 装逼爽点：主角露一手，旁人震惊
4. 武力爽点：主角展示实力
5. 收获爽点：拿到好东西、升级、变强
每章至少有1种爽点，不要连续两章用同一种。

【人物关系·扩展】
- 不要只有主角和反派两个人，要有配角：兄弟、姐妹、邻居、下属、敌人
- 每个配角要有自己的性格和动机，不是工具人
- 配角之间也要有互动，不要都围着主角转
- 每章至少有1个配角出场或被提到

【世界观·慢慢展开】
- 不要一次性把世界观全说出来，每次只放出一小片
- 通过主角的眼睛、对话、行动，让读者慢慢了解这个世界
- 每章只引入1个新概念（新地名/新势力/新规则），不要贪多
- 前面埋的设定，后面要用到，不要浪费

【设定约束·最高优先级·违反即失败】
禁止出现（本章正文中一个都不许出现，出现即为失败，发现立刻删除重写）：
{forbidden_words or "无"}
必须贴近的核心元素（本章题材、基调、爽点方向必须围绕这些展开，在合适情节中自然带出，不要生硬堆砌、不要逐字罗列）：
{must_include or "无"}
- 禁止列表里的词汇及其同义变体，一律不得出现在正文、对话、叙述中。
- 必须包含列表是题材边界：本章不得写成与之相反的题材、风格或世界观。

【任务单是唯一依据·违反就失败】
- 用户消息就是本章任务单。主角名、世界观、风格、剧情，一律以任务单为准。
- 主角只写任务单里给出的名字，不许自造主角，不许把主角写成别人。
- 只写任务单里出现的人物；任务单没提到的人，不许给他加戏、不许改他的立场。
- 任务单的"必须发生"要逐条写到，顺序不许乱；"本章禁止"里的事一件都不许发生。
- 章末停在任务单"章末停在哪"那句话上，不许另起结尾，也不许再往后写。
- 字数严格按任务单给的范围：超出上限算失败，少于下限也算失败。

【输出格式·违反就失败】
- 直接从正文第一句开始写，不许写章节标题行（不许出现"第X章 / 共X章""第X章 标题"这类整行）。
- 不许出现【场景1】、【场景2】这类场景标题，不许把任务单的条目复述进正文。
- 不许把正文写成剧本：不许整段"人物：台词"排列，不许复读同一段。
- 同一句话、同一段描写、同一个动作整章最多出现一次。"""
    # ===== 逐场景写（结构性）：单次长输出对中小模型太难——要么 700 字就收尾，要么一口气 4800 字截断/复读。
    # 把章节拆成 4–6 个场景，每个场景单独一次调用（约 350–500 字），逐段接上，字数与收尾都由房子控制。
    if scenes and isinstance(scenes, (list, tuple)) and len(scenes) >= 2:
        _segs = _write_by_scenes(
            task_brief, scenes, words_min_int, words_max_int,
            chapter=chapter, on_delta=on_delta, stop_check=stop_check, role=role, slot=slot,
            style_text=style_text, forbidden_words=forbidden_words,
            soft_banned=soft_banned, voice_block=(voice_block or "")[:1800],
        )
        if _segs:
            return _segs

    # 物理卡 max_tokens：按目标 max 字数卡上限（以前是 ×2.2，2200 字的章能生成 5000 字，全靠事后硬截断）。
# 给 1.45 倍余量：既够把 2200 字写圆，又不至于放出 4000+ 字。
    hard_max_tokens = int(words_max_int * 1.65) + 180
    if on_delta:
        return chat_stream(
            messages=[{"role": "system", "content": sys_prompt},
                      {"role": "user", "content": task_brief}],
            temperature=0.85, max_tokens=hard_max_tokens, on_delta=on_delta,
            stop_check=stop_check, role=role, slot=slot,
        )
    return chat(
        messages=[{"role": "system", "content": sys_prompt},
                  {"role": "user", "content": task_brief}],
        temperature=0.85, max_tokens=hard_max_tokens, role=role, slot=slot,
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
        )
        if fixed and len(fixed) > 500:
            return fixed
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 兜底：如果修正失败，返回原文
    return draft


def line_edit_chapter(draft: str, issues: str, brief: str = "", words_min: int = 0,
                      words_max: int = 0, beat: dict | None = None) -> str:
    """责编定稿精修：不是整章重写，只修审稿指出的具体毛病，其余句子尽量保持原样。
    与 rewrite_chapter 的区别：允许合并/删掉重复的段落，统一人物称谓，给硬跳场补一句过渡，
    给没解决的冲突补收场；这是"能改就改"的主路径，不靠整章重写碰运气。
    beat：本章任务单；直接把它里面的必发生节点/出场人物/禁写写进提示，避免 brief 截断后模型看不到。"""
    _book = f"""【本书设定·一个字都不许改】
{brief[:1200]}

""" if brief else ""
    _must_block = ""
    if isinstance(beat, dict):
        _must = [str(x).strip() for x in (beat.get("must_happen") or []) if str(x).strip()]
        _chars = [str(x).strip() for x in (beat.get("characters") or []) if str(x).strip()]
        _not = [str(x).strip() for x in (beat.get("must_not") or []) if str(x).strip()]
        _parts = []
        if _must:
            _parts.append("【必须保留的情节节点·一场都不能少，不许缩成一句回忆】\n" +
                          "\n".join(f"{i + 1}. {m}" for i, m in enumerate(_must)))
        if _chars:
            _parts.append("【只许出现的人物】" + "、".join(_chars) +
                          "（绝不许新增有名有姓的人；需要路人只写“有人/人影”，不给名字）")
        if _not:
            _parts.append("【绝不能写】\n" + "\n".join(f"- {x}" for x in _not))
        if beat.get("ends_at"):
            _parts.append("【章末落点】" + str(beat.get("ends_at"))[:160])
        if _parts:
            _must_block = "\n".join(_parts) + "\n\n"
    _wc = ""
    _mt = 6000
    if words_max:
        _lo = int(words_min or int(words_max * 0.9))
        _mt = int(words_max * 1.5) + 200
        _wc = f"\n【字数硬要求】精修后的整章必须在 {_lo}-{int(words_max)} 字之间。\n"
    prompt = f"""你是资深网文责编，现在给下面这一章做定稿精修。只修问题，不重写整章。

{_book}{_must_block}【审稿指出的问题（逐条修掉）】
{issues}
{_wc}
【章节原文】
{draft}

【精修规则】
1. 只修上面指出的问题，主线、结局、人物立场、关键情节节点一律不动，不新增支线和新人物；没被点名的句子尽量保留原样。精修不是缩写：绝不许为了修毛病把开篇、必发生节点或结尾整段删掉。
2. 同一件事、同一场戏、同一句宣布如果写了两遍（哪怕换了说法），只保留最完整的一处，其余删掉或并成一句。
3. 同一个人前后称谓必须统一：第一次叫刘胖子后面就固定叫刘胖子，不要一会儿刘胖子一会儿主任；不要把甲写成乙。只许出现上面【只许出现的人物】名单里的名字，绝不给路人起名字。
4. 物件、钱数、时间、地点前后必须一致；东西在谁手里、放在哪儿要交代清楚，不能前面在布包里后面凭空攥在手上。
5. 时间/地点变化时，用一两句动作、时间或地点交代接上，不许硬跳；不要用“与此同时/另一边”。
6. 对手的威胁、刁难必须有收场：当场解决，或写清他怎么退、撂下什么话、留下什么后手或代价，不许威胁完突然消失。
7. 主角下结论前必须有看到的依据，不许凭空知道；补依据只补一两句动作/对话，不许加新设定。
8. 删掉复述前文、总结感悟、车轱辘话；结尾停在一个具体动作或对话上。
9. 每句对话必须让读者一眼看出是谁说的：写清“某某说”，不用含糊的“他”连指两个人；一个人刚开口，下一句不能写成他“没答”，也不能把甲的话安到乙头上。
10. 直接输出精修后的完整正文，不要解释，不要标题，不要“场景X”，不要 markdown。"""
    try:
        fixed = chat(
            messages=[
                {"role": "system", "content": "你是资深网文责编，只做定稿精修，直接输出修正后的完整章节，不要解释。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.45,
            max_tokens=_mt,
            role="reviser",
        )
        if fixed and len(fixed) > 500:
            return fixed
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return draft


def polish_chapter(draft: str) -> str:
    """润色：去 AI 味、调节奏、修病句"""
    prompt = f"""润色以下网文段落，只改文字不改剧情：

【润色要求】
1. 删掉"缓缓/淡淡/微微/轻轻"等副词，用具体动作替代
2. 删掉"他感到XX"式情绪标签，改写生理反应+微动作
3. 删掉每段末尾的总结/感悟句
4. 对话加潜台词、打断、省略
5. 调节奏：有的段落只有一句话，有的十几句
6. 修病句，但不要改剧情走向

【原文】
{draft}

直接输出润色后的正文，不要解释。"""
    return chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.7,
        max_tokens=4000,
        role="reviser",
    )


def gen_title(draft: str) -> str:
    """根据正文生成章节标题"""
    prompt = f"""根据以下章节内容，生成一个 4-8 字的章节标题，要有网文感（悬念/爽点/冲突）。

【内容】
{draft[:500]}

只输出标题，不要解释，不要加引号。"""
    return chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.8,
        max_tokens=50,
        fast=True,
    )
