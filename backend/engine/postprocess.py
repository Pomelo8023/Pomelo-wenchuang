# -*- coding: utf-8 -*-
"""灵云文创 · 一体化后处理：一次 LLM 调用搞定 审稿+提取+审计+标题"""
import json, re
from engine.llm import chat_stream as chat
from engine.deslop import deslop, ai_score
from engine import reflector
from engine import output_contract as _oc
import diagnostics as _diag


def _forbidden_actually_in_text(item, draft: str) -> bool:
    """后处理 LLM 的 forbidden_check 经常把任务单的“禁写项名称”直接抄成 found，
    哪怕正文根本没写（实测：任务单禁写『系统提示音/围观群众反应/赵大媳妇出场』，
    正文没有这些内容，LLM 却回 found=无围观群众反应/无系统提示音/无赵大媳妇出场，
    落库闸门据此拒收整章）。这里用正文做确定性复核：
    - 短词（≤2字）必须原样出现；
    - 长词取其中所有 3 字片段，只要有一个真在正文里才算命中（允许“围观群众反应”命中正文的“围观群众”）。"""
    s = str(item or "").strip()
    if not s:
        return False
    core = re.sub(r"^(没有|无|不要|不得|不许|不能|禁止|避免|别|未出现|不出现)+", "", s).strip() or s
    text = draft or ""
    for c in (s, core):
        if len(c) <= 2:
            if c in text:
                return True
        else:
            if any(c[i:i + 3] in text for i in range(len(c) - 2)):
                return True
    return False


def _retry_empty_extraction(draft: str, stop_check=None) -> dict:
    """主后处理把人物/事件/伏笔全返回空时的兜底：单独重提取一次，只提取不打分。"""
    prompt = f"""你是小说数据提取员。只做结构化提取，不打分、不写标题、不写评语。
阅读下面正文，提取四种数据；没有就返回空数组，但人物和事件在本章有内容时不能空着：
- characters：本章有行动/情绪变化的人物（name 人名，state_change 本章状态变化，is_new 是否首次出场，emotion 当前情绪，archetype: family/warrior/sage/noble/creature/divine/demon/female/mysterious/faction/npc）
- events：按发生顺序列出 2–5 个关键事件（type: fight/dialogue/discovery/transition，summary 50字内，location，elapsed，characters 在场人物）
- new_foreshadows：本章新埋的伏笔（summary，type: 悬念/情感/爽点/世界观，strength，lifecycle）
- resolved_foreshadows：本章回收的旧伏笔摘要
只输出 JSON：{{"characters":[],"events":[],"new_foreshadows":[],"resolved_foreshadows":[]}}
不要解释。

【正文】
{(draft or "")[:6000]}"""
    try:
        raw = chat(messages=[{"role": "user", "content": prompt}],
                   temperature=0.2, max_tokens=1200, fast=True,
                   stop_check=stop_check, role="judge",
                   stage="postprocess_retry")
        r = _oc.extract_json(raw)
        return r if isinstance(r, dict) else {}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return {}




def _balance_pair(s: str, op: str, cl: str) -> tuple[str, int]:
    """只修标点：把“先说后引号错位/漏引号”的段落补齐，不改一个字正文。"""
    if op not in s and cl not in s:
        return s, 0
    depth = 0
    need_prefix = False
    for ch in s:
        if ch == op:
            depth += 1
        elif ch == cl:
            if depth == 0:
                need_prefix = True
            else:
                depth -= 1
    out = s
    changed = 0
    if need_prefix:
        out = op + out
        changed += 1
    if depth > 0:
        out = out + cl * depth
        changed += 1
    return out, changed


def balance_dialogue_quotes(text: str) -> tuple[str, int]:
    """确定性修补引号顺序/缺失，例如『判定权在我。”……“抹杀权。』这类漏开头/漏收尾。"""
    paras = (text or "").split("\n")
    fixed = 0
    out = []
    for p in paras:
        if not p.strip():
            out.append(p)
            continue
        q, c1 = _balance_pair(p, "“", "”")
        q, c2 = _balance_pair(q, "「", "」")
        if c1 or c2:
            fixed += 1
        out.append(q)
    return "\n".join(out), fixed


def _clean_title_candidate(raw: str) -> str:
    t = str(raw or "").strip().splitlines()[0] if str(raw or "").strip() else ""
    t = t.strip().strip('#《》“”"\' \t')
    t = re.sub(r"^第\s*\d+\s*章[\s：:·、-]*", "", t).strip()
    return t


def _valid_title(t: str) -> bool:
    if not t or len(t) < 2 or len(t) > 14:
        return False
    if re.match(r"^第\d+章$", t):
        return False
    return not any(x in t for x in "{}[]\n\r\t\"：:")


def postprocess_chapter(draft: str, brief: str, beat: dict, words_min: int = 0, words_max: int = 99999, stop_check=None, forbidden_words: str = "") -> dict:
    """一次调用输出所有需要的结构化结果，省 3 次 LLM 往返"""

    # ===== 自动检查：有没有出现禁止词汇 =====
    violations = []
    if forbidden_words:
        words = [w.strip() for w in forbidden_words.split(",") if w.strip()]
        for word in words:
            if word in draft:
                violations.append(word)

    if violations:
        # 有违反！返回一个特殊的结果，让engine知道要重写
        return {
            "title": "",
            "summary": "",
            "characters": [],
            "events": [],
            "new_foreshadows": [],
            "resolved_foreshadows": [],
            "romance_changes": [],
            "world_extension": {"locations": [], "factions": [], "races": [], "items": []},
            "protagonist_view": {"saw": "", "heard": "", "thoughts": "", "feelings": "", "new_knowledge": ""},
            "emotion_intensity": 5,
            "review_score": 0,
            "violations": violations,  # 标记有违反
            "draft": draft
        }

    # 7道门去AI味
    draft = deslop(draft)
    # 引号顺序/缺失是确定性标点错误：直接补标点，不交给模型重写
    draft, _quote_fixed = balance_dialogue_quotes(draft)
    # AI味评分（存进结果，界面和日志都能看到，别算完就丢）
    ai = ai_score(draft)

    # 从brief里提取题材
    genre = ""
    for line in brief.split("\n"):
        if "题材" in line or "genre" in line.lower():
            genre = line.split("：")[-1].split(":")[-1].strip()
            break

    # 悬念事前规划：beat 里导演定的埋/收伏笔，强制后处理对齐
    hook_plan = ""
    try:
        hp = beat.get("hook_to_plant") or ""
        hr = beat.get("hook_resolve_summary") or ""
        if hp or hr:
            hook_plan = f"""【本章伏笔计划（导演已定，必须遵守）】
- 要回收：{hr or "无"}
- 要新埋：{hp or "无"}
resolved_foreshadows 必须包含要回收的伏笔摘要；new_foreshadows 必须包含要新埋的伏笔摘要。"""
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    prompt = f"""你是网文编辑+数据提取员+审计员。处理以下章节，一次输出全部 JSON。

【任务书】
{brief[:1500]}

{hook_plan}

【本章必须覆盖的节点（must_cover_nodes）】
{chr(10).join([f"- {node}" for node in beat.get("must_cover_nodes", [])]) or "无"}

【本章禁止出现的内容（forbidden_zones）】
{chr(10).join([f"- {zone}" for zone in beat.get("forbidden_zones", [])]) or "无"}

【正文】
{draft}

输出一个 JSON，包含以下部分：

【字段说明】
- emotion_intensity：本章的情绪强度（1-10分）。1分=平淡铺垫，5分=正常，10分=高潮紧张刺激。好的故事应该有起伏，不要一直是5分。
- review_score：你对本章质量的评分（1-10分）。看看这一章写得好不好，有没有按大纲写，人物有没有OOC。

{{
  "title": "4-8字章节标题，要有网文感，必须从正文内容提炼，不能用'第X章'",
  "summary": "本章100字摘要",
  "characters": [{{"name":"人名","state_change":"状态变化","is_new":false,"emotion":"当前情绪","archetype":"角色原型，只能从以下选一个：family/warrior/sage/noble/creature/divine/demon/female/mysterious/faction/npc"}}],
  "events": [{{"type":"fight|dialogue|discovery|transition","summary":"50字","location":"地点","elapsed":"本章过了多久，比如'3天'/'1小时'/'一周'","characters":["出场人物1","出场人物2"]}}],
  "new_foreshadows": [{{"summary":"伏笔","type":"悬念|情感|爽点|世界观","strength":"strong|medium|weak","lifecycle":"immediate|near-term|mid-arc|slow-burn|endgame"}}],
  "resolved_foreshadows": ["本章明确解答/回收的之前埋下的伏笔摘要，没有就空数组"],
  "romance_changes": [{{"entity1":"人物1","entity2":"人物2","change":"关系变化描述，比如'好感度+10'/'发生误会'/'确认关系'","strength_delta":-50到50的整数，正数是好感增加，负数是减少"}}],
  "world_extension": {{"locations": ["新出现的地点1","新出现的地点2"], "factions": ["新出现的势力1","新出现的势力2"], "races": ["新出现的种族1","新出现的种族2"], "items": ["新出现的重要物品1","新出现的重要物品2"]}},
  "protagonist_view": {{"saw": "主角在这一章看到了什么（具体场景、物品、人物外貌）", "heard": "主角听到了什么（对话、声音、消息）", "thoughts": "主角在想什么（内心活动、判断、疑虑）", "feelings": "主角的情绪和感受（恐惧、兴奋、愤怒、疑惑等）", "new_knowledge": "主角在这一章新知道了什么信息"}},
  "emotion_intensity": 5,
  "review_score": 7,
  "critical": ["严重问题1","严重问题2"],
  "must_cover_check": {{
    "covered": ["已覆盖的节点1","已覆盖的节点2"],
    "missing": ["未覆盖的节点1","未覆盖的节点2"]
  }},
  "forbidden_check": {{
    "found": ["发现的禁写内容1","发现的禁写内容2"]
  }},
  "scores": {{
    "satisfaction": 1-10,
    "pacing": 1-10,
    "hook_strength": 1-10,
    "characterization": 1-10,
    "conflict_escalation": 1-10,
    "ai_tone": 1-10,
    "consistency": 1-10,
    "show_dont_tell": 1-10,
    "genre_consistency": 1-10,
    "dialogue_quality": 1-10,
    "scene_vividness": 1-10,
    "information_density": 1-10,
    "foreshadow_recovery": 1-10,
    "world_building": 1-10,
    "originality": 1-10,
    "sensory_richness": 1-10,
    "character_balance": 1-10,
    "dialogue_distinctiveness": 1-10,
    "tone_consistency": 1-10,
    "emotional_investment": 1-10,
    "structure_completeness": 1-10,
    "outline_alignment": 1-10
  }},
  "overall_score": 1-10,
  "next_chapter_hint": "下一章写什么",
  "reader": {{
    "hook": 1-10, "payoff": 1-10, "desire": 1-10, "scene_flow": 1-10,
    "conflict_resolution": 1-10, "coherence": 1-10, "prose": 1-10, "continuity": 1-10,
    "contradiction": false, "worst_quote": "最出戏的一句原文", "note": "一句话挑刺"
  }},
  "fact_contradictions": ["与给定梗概/设定明显矛盾的事实，没有就空数组"]
}}

【读者模拟 reader（与上面 22 维编辑评分分开，用挑剔付费读者视角，1–10，可用小数）】
- hook 开场吸引力；payoff 本章实质进展/反转；desire 想不想点下一章
- scene_flow 换场有没有过渡（是否突然跳到另一个地方）；conflict_resolution 冲突有没有推进或合理收束
- coherence 因果和人物行为讲不讲得通；prose 是否干净顺口（有没有重复说两遍/车轱辘话）
- continuity 称谓/时间/地点/物件是否前后一致
- contradiction：正文有明确前后硬矛盾才填 true（物件归属/人物进退场/时间地点这类一眼能指出），文笔问题填 false
- worst_quote 最出戏的一处原文原句（≤35字），note 一句话挑刺
【事实核对】fact_contradictions 只列正文与上面【章节梗概/任务书】明确冲突的事实，没有就 []，不要编。

二十二维评分说明（10=最好，1=最差）：
核心维度（必须≥8分）：
- satisfaction：爽点满足度，读者看完爽不爽
- pacing：节奏，每300字有没有情绪波动，有没有拖沓
- hook_strength：章末钩子强不强，想不想看下一章
- characterization：人物立不立得住，有没有辨识度
- conflict_escalation：冲突有没有升级，剧情有没有推进
- ai_tone：AI味重不重（10=完全没有AI味，1=全是AI味）
- consistency：前后连贯性，有没有矛盾
- show_dont_tell：有没有用动作代替心理描写
- genre_consistency：题材一致性，有没有偏离{genre or '设定题材'}

辅助维度（参考）：
- dialogue_quality：对话质量，自然不自然，有没有话外音
- scene_vividness：场景描写生不生动，有没有具体细节
- information_density：信息密度合不合适，有没有注水
- foreshadow_recovery：伏笔回收好不好，有没有埋了不回收
- world_building：世界观自洽不自洽，有没有设定崩坏
- originality：创意新颖度，有没有套路化
- sensory_richness：感官描述丰富度，有没有视觉/听觉/嗅觉/味觉/触觉
- character_balance：角色平衡度，每个角色有没有戏份，不要主角独角戏
- dialogue_distinctiveness：角色对白独特性，不同角色说话方式能不能听出区别
- tone_consistency：语气一致性，全章语气统一，不要一会冷峻一会搞笑
- emotional_investment：情感投入，读者能不能共情，看完心里有没有波动
- structure_completeness：结构完整性，本章有没有开头/发展/高潮/结尾，不要半截
- outline_alignment：大纲一致性，本章和大纲一致吗，有没有跑偏

标题要求：
- 必须从正文内容提炼，不能用"第X章"
- 4-8个字，要有网文感
- 要包含本章核心事件或悬念

没有的字段给空数组。直接输出 JSON。"""

    text = chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3, max_tokens=2000, fast=True,
        stop_check=stop_check, role="judge", stage="postprocess",
    )
    result = _oc.extract_json(text)
    if result is None:
        # 一次修复重问：模型只被要求"把刚才那段修成合法 JSON"
        try:
            fix = chat(messages=[{"role": "user", "content":
                       "下面这段本该是 JSON，但格式坏了。请只输出修正后的合法 JSON，"
                       "字段结构保持不变，不要解释、不要围栏：\n" + (text or "")[:1500]}],
                       temperature=0.1, max_tokens=2000, fast=True, role="judge", stage="json_fix")
            result = _oc.extract_json(fix)
        except Exception:
            result = None
    if result is None:
        result = {"title": "", "summary": "", "characters": [], "events": [],
                "new_foreshadows": [], "resolved_foreshadows": [],
                "critical": [], "scores": {},
                "must_cover_check": {"covered": [], "missing": []},
                "forbidden_check": {"found": []},
                "protagonist_view": {"saw": "", "heard": "", "thoughts": "", "feelings": "", "new_knowledge": ""},
                "overall_score": 5, "next_chapter_hint": ""}

    # ===== 结构护栏：模型返回的 JSON 常缺字段（实测缺 critical → 整个后处理 KeyError 崩溃，
    # 结果被引擎清成默认 5 分、整章白写）。这里先把下游会直接用的字段补齐、类型校正。=====
    if not isinstance(result, dict):
        result = {}
    for _k in ("title", "summary", "next_chapter_hint"):
        if not isinstance(result.get(_k), str):
            result[_k] = ""
    for _k in ("characters", "events", "new_foreshadows", "resolved_foreshadows",
               "critical", "violations"):
        _v = result.get(_k)
        if isinstance(_v, str):
            _v = [x.strip() for x in re.split(r"[\n；;]+", _v) if x.strip()]
        elif not isinstance(_v, list):
            _v = []
        result[_k] = [x for x in _v if x not in (None, "")]
    for _k in ("must_cover_check", "forbidden_check", "protagonist_view", "scores"):
        if not isinstance(result.get(_k), dict):
            result[_k] = {}
    result["must_cover_check"].setdefault("missing", [])
    result["forbidden_check"].setdefault("found", [])
    # 禁写命中必须正文里真的出现，防 LLM 抄禁写项名称造成冤杀
    try:
        _raw_found = result["forbidden_check"].get("found") or []
        if isinstance(_raw_found, str):
            _raw_found = [x.strip() for x in re.split(r"[\n；;,，]+", _raw_found) if x.strip()]
        result["forbidden_check"]["found"] = [
            x for x in _raw_found if _forbidden_actually_in_text(x, draft)
        ]
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    if not isinstance(result.get("overall_score"), (int, float)):
        try:
            result["overall_score"] = float(result.get("overall_score"))
        except Exception:
            result["overall_score"] = 5
    # 兼容"覆盖检查"名字不同：有些返回把 covered/missing 放在顶层
    if not result["must_cover_check"].get("missing") and isinstance(result.get("missing_nodes"), list):
        result["must_cover_check"]["missing"] = result["missing_nodes"]

    # ===== 合并后的读者打分 + 事实矛盾：复用本次主调用结果，省掉整章读者打分与事实核验两次请求 =====
    _rd = result.get("reader")
    if isinstance(_rd, str):
        try:
            _rd = _oc.extract_json(_rd)
        except Exception:
            _rd = None
    if isinstance(_rd, dict):
        result["reader_check"] = _rd
    # 无论 reader 是否返回，writer/后处理主调用覆盖的正文都记下来，供引擎判断能否直接复用
    result["_checked_draft"] = str(result.get("draft") or draft)

    _fc = result.get("fact_contradictions")
    if isinstance(_fc, str):
        _fc = [x.strip() for x in re.split(r"[\n；;]+", _fc) if x.strip()]
    if isinstance(_fc, list):
        for _item in _fc[:3]:
            _txt_fc = str(_item or "").strip()
            if _txt_fc and "无矛盾" not in _txt_fc:
                result["critical"].append(f"矛盾：{_txt_fc[:100]}")

    # 标题兜底：如果标题是空的或者是"第X章"，重新生成
    result.setdefault("ai_score", ai)
    title = _clean_title_candidate(result.get("title") or "")
    if not _valid_title(title):
        # 最多重新生成两次；第一次仍可能吐“第1章”，第二次改成更硬约束并放宽清洗后校验
        for _ti in range(2):
            try:
                if _ti == 0:
                    title_prompt = f"""根据以下章节内容，生成一个4-8字的网文标题，要有网文感，必须包含核心事件或悬念，不能用"第X章"。

【章节内容】
{draft[:1000]}

直接输出标题，不要解释。"""
                else:
                    title_prompt = f"""只输出一个4到8个汉字的标题，概括下面这段小说正文的核心事件或悬念。
禁止输出“第几章”，禁止标点、书名号、引号、解释和换行，只输出标题本身。

【正文摘录】
{draft[:700]}"""
                new_title = chat(messages=[{"role": "user", "content": title_prompt}],
                               temperature=0.7, max_tokens=30, fast=True, role="judge", stage="title").strip()
                cand = _clean_title_candidate(new_title)
                if _valid_title(cand):
                    result["title"] = cand
                    title = cand
                    break
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
        if not _valid_title(title):
            _ch = (beat or {}).get("chapter") if isinstance(beat, dict) else None
            result["title"] = f"第{_ch}章" if _ch else "未命名"
    else:
        result["title"] = title

    # 兜底：如果events是空的！就用章节标题作为event！
    if not result.get("events"):
        result["events"] = [{
            "type": "transition",
            "summary": result.get("summary", "")[:50],
            "location": ""
        }]
    
    # 题材一致性检查：如果分数低，加入critical
    genre_score = result.get("scores", {}).get("genre_consistency", 10)
    if genre_score < 6:
        result["critical"].append(f"题材一致性低（{genre_score}/10），可能偏离设定题材")
    
    # must_cover_nodes检查：未覆盖的节点加入critical
    must_cover_check = result.get("must_cover_check", {})
    missing_nodes = must_cover_check.get("missing", [])
    if missing_nodes:
        result["critical"].append(f"未覆盖必须节点：{', '.join(missing_nodes[:3])}")
    
    # forbidden_zones检查：发现的禁写内容加入critical
    forbidden_check = result.get("forbidden_check", {})
    found_forbidden = forbidden_check.get("found", [])
    if found_forbidden:
        result["critical"].append(f"出现禁写内容：{', '.join(found_forbidden[:3])}")

    # 量化检查：自动计算，不用LLM
    quant_check = quantitative_check(draft, words_min, words_max)
    result["quantitative"] = quant_check
    if quant_check["issues"]:
        result["critical"].extend(quant_check["issues"])

    # 事实核验已并入上面的主调用 fact_contradictions，不再单独发一次整章请求。

    # ===== 提取全空兜底重试：小模型偶发把人物/事件/伏笔全部返回空（实测 v5 第1章），只重提取一次 =====
    _empty_ext = not (result.get("characters") or result.get("events")
                      or result.get("new_foreshadows") or result.get("resolved_foreshadows"))
    if _empty_ext and len(draft or "") >= 200:
        _r2 = _retry_empty_extraction(draft, stop_check=stop_check)
        if isinstance(_r2, dict) and _r2:
            for _k in ("characters", "events", "new_foreshadows", "resolved_foreshadows"):
                _v2 = _r2.get(_k)
                if not result.get(_k) and isinstance(_v2, list) and _v2:
                    result[_k] = _v2
            result["extraction_retried"] = True
            print("[postprocess] 提取结果全空，已单独重提取一次")

    # ===== Reflector 层：模型只提议，代码来裁决 =====
    # 白名单 + 范围钳制 + 去重。非法项丢弃，不阻断本章。
    result, _rep = reflector.normalize_pp(result)
    if _rep.get("dropped") or _rep.get("clamped"):
        print(f"[reflector] 后处理整形：丢弃 {_rep.get('dropped', 0)} 项，钳制 {_rep.get('clamped', 0)} 项")
    result["_checked_draft"] = str(result.get("draft") or draft)
    # 读者字段单独保存（reflector 可能不认识它，但原始 dict 仍保留）

    # 打印审查结果
    if result.get("critical"):
        print(f"[postprocess] 发现问题：{len(result['critical'])}个，分数{result.get('overall_score', 5)}/10")
        for issue in result["critical"][:5]:
            print(f"  - {issue}")

    return result


def quantitative_check(draft: str, words_min: int = 0, words_max: int = 99999) -> dict:
    """量化检查：自动计算冲突密度、爽点密度、情绪波动、高频词、段落长度、开篇检查、字数检查"""
    issues = []
    
    # 0. 字数检查：按非空白字数和传入的可接受区间比（调用方传的是拒收带 words_per ±15%）
    char_count = len(re.sub(r"\s", "", draft or ""))
    if char_count < words_min:
        issues.append(f"字数不足：{char_count}字（可接受下限{words_min}）")
    elif char_count > words_max:
        issues.append(f"字数超标：{char_count}字（可接受区间{words_min}-{words_max}字）")

    # 1. 段落长度检查：平均≤3行
    paragraphs = [p for p in draft.split("\n") if p.strip()]
    avg_para_len = sum(len(p) for p in paragraphs) / max(len(paragraphs), 1)
    if avg_para_len > 100:  # 超过100字算长段落
        issues.append(f"段落过长（平均{avg_para_len:.0f}字），建议拆短")

    # 2. 高频词检查：同一个词出现≤3次/章
    words = re.findall(r'[\u4e00-\u9fa5]{2,4}', draft)
    word_count = {}
    for w in words:
        word_count[w] = word_count.get(w, 0) + 1
    high_freq = {w: c for w, c in word_count.items() if c > 5 and len(w) >= 2}
    if high_freq:
        top3 = sorted(high_freq.items(), key=lambda x: x[1], reverse=True)[:3]
        issues.append(f"高频词过多：{', '.join([f'{w}({c}次)' for w, c in top3])}")

    # 3. 开篇检查：前100字必须有冲突/悬念/动作
    first_100 = draft[:100]
    conflict_words = ["杀", "死", "打", "骂", "逼", "威胁", "危机", "危险", "秘密", "竟然", "居然", "突然", "猛地", "一把", "狠狠", "冷笑", "怒吼", "惨叫"]
    has_conflict = any(w in first_100 for w in conflict_words)
    if not has_conflict:
        issues.append("开篇100字内没有冲突/动作，建议加强开头")

    # 4. 情绪波动检查：每500字至少1个情绪变化（通过动作词判断）
    emotion_words = ["愤怒", "恐惧", "悲伤", "喜悦", "惊讶", "紧张", "焦虑", "绝望", "希望", "激动", "冷静", "犹豫", "坚定", "咬牙", "握拳", "颤抖", "皱眉", "冷笑"]
    emotion_count = sum(draft.count(w) for w in emotion_words)
    emotion_density = emotion_count / max(len(draft) / 500, 1)
    if emotion_density < 0.5:
        issues.append(f"情绪波动不足（每500字{emotion_density:.1f}次），建议增加情绪变化")

    # 5. 对话占比（旧版数的是引号条目数，恒为千分之几，等于没用）
    dialogue_chars = sum(len(m) for m in re.findall(r'[“"「]([^”"」]{1,600})[”"」]', draft))
    dialogue_ratio = round(dialogue_chars / max(len(re.sub(r'\s', '', draft)), 1) * 100, 1)

    # 6. AI味词汇检查（只检查典型AI味句式）
    ai_words = ["愣了一下", "停了一下", "顿了一下", "深吸一口气", "瞳孔微缩", "心中一凛", "不由得", "不禁", "仿佛", "似乎", "好像"]
    ai_count = sum(draft.count(w) for w in ai_words)
    if ai_count > 8:
        issues.append(f"AI味词汇过多（{ai_count}次），建议替换")

    # 7. 连续"了"字（机器味打字感）
    if "了了" in draft:
        issues.append("出现连续'了'字，句子收尾要改")

    # 8. 章末安全着陆（把钩子写没了）
    tail = draft[-200:]
    for ending in ("他终于睡了", "一切都结束了", "日子恢复了平静"):
        if ending in tail:
            issues.append("章末安全着陆，没有留钩子")
            break

    # 9. 年龄/时间线硬矛盾
    ages = re.findall(r'(\d{1,3})岁', draft)
    if len(set(ages)) >= 2:
        issues.append(f"同章年龄不一致：{'/'.join(sorted(set(ages)))}岁")
    time_words = ["昨天", "今天", "明天", "上周", "下周", "上个月", "下个月", "三年前", "五年前", "十年前"]
    found_time = [w for w in time_words if w in draft]
    if len(found_time) >= 4:
        issues.append(f"时间词过密（{len(found_time)}种），容易读起来乱")

    return {
        "avg_para_len": avg_para_len,
        "high_freq_words": top3 if high_freq else [],
        "has_opening_conflict": has_conflict,
        "emotion_density": emotion_density,
        "dialogue_ratio": dialogue_ratio,
        "ai_word_count": ai_count,
        "issues": issues
    }
