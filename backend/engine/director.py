# -*- coding: utf-8 -*-
"""灵云文创 · Director Agent（导演）"""
"""根据全局大纲，为每章生成具体 beat（节拍），含爽点工程学+题材特化"""
import json
import re
import difflib
from engine.llm import chat
from engine.genres import get_genre_rules
import diagnostics as _diag


COOL_POINT_TYPES = ["装逼打脸", "扮猪吃虎", "越级反杀", "打脸权威", "反派翻车", "甜蜜超预期"]


def generate_outline(total: int, canon: dict) -> dict:
    """生成全书大纲（大框架）"""
    genre = canon.get("genre", "都市重生智斗")
    title = canon.get("title", "")
    prompt = f"""你是网文大纲规划师。书名：{title}，题材：{genre}，共{total}章。

请输出JSON格式的全书大纲：
{{
  "phases": [
    {{
      "name": "开局",
      "chapters": "1-{max(10, total//10)}",
      "summary": "主角穿越/重生，展现金手指，第一个小爽点",
      "main_conflict": "主角适应新世界，建立初步优势",
      "emotion_curve": "压抑3章→爽2章→压抑2章→大爽1章"
    }},
    {{
      "name": "发展",
      "chapters": "{max(10, total//10)+1}-{total//2}",
      "summary": "主角势力扩大，遇到更强对手，打脸升级",
      "main_conflict": "主角与中期反派的对抗",
      "emotion_curve": "压2爽3交替，每10章一个中高潮"
    }},
    {{
      "name": "高潮",
      "chapters": "{total//2+1}-{total*3//4}",
      "summary": "大反派现身，主角面临最大危机，逆袭翻盘",
      "main_conflict": "主角与最终BOSS的正面冲突",
      "emotion_curve": "大压抑5章→大爽3章→更大压抑5章→终极爽"
    }},
    {{
      "name": "结局",
      "chapters": "{total*3//4+1}-{total}",
      "summary": "最终决战，主角登顶，收尾伏笔",
      "main_conflict": "最终决战",
      "emotion_curve": "一路爽到结局，最后大高潮"
    }}
  ],
  "villain_progression": [
    {{"chapter": "1-{total//10}", "villain": "小恶霸", "power": "街头级"}},
    {{"chapter": "{total//10+1}-{total//4}", "villain": "帮派老大", "power": "地区级"}},
    {{"chapter": "{total//4+1}-{total//2}", "villain": "城市大佬", "power": "城市级"}},
    {{"chapter": "{total//2+1}-{total*3//4}", "villain": "省级巨头", "power": "省级"}},
    {{"chapter": "{total*3//4+1}-{total}", "villain": "最终BOSS", "power": "国家级"}}
  ],
  "cool_points": [
    {{"chapter": "1", "type": "开局杀", "desc": "第一章就打脸"}},
    {{"chapter": "10", "type": "小高潮", "desc": "第一次大爽"}},
    {{"chapter": "{total//4}", "type": "中高潮", "desc": "阶段胜利"}},
    {{"chapter": "{total//2}", "type": "大高潮", "desc": "翻盘"}},
    {{"chapter": "{total*3//4}", "type": "超大高潮", "desc": "逆袭"}},
    {{"chapter": "{total}", "type": "结局爽", "desc": "登顶"}}
  ],
  "events": [
    {{"no": 1, "chapter_range": "1-3", "type": "主线|支线|伏笔", "title": "事件名", "summary": "事件发生了什么，30字内", "characters": ["涉及人物"], "hook": "关联伏笔（无则null）"}},
    {{"no": 2, "chapter_range": "4-7", "type": "主线", "title": "事件名", "summary": "...", "characters": [], "hook": null}}
  ]
}}

要求 events：生成 {max(15, total//3)} 个核心事件，覆盖全书，事件之间有因果递进，伏笔事件分散埋设。只输出JSON，不要解释。"""
    raw = chat(messages=[{"role": "user", "content": prompt}], temperature=0.7, max_tokens=1000, role="planner")
    try:
        result = json.loads(raw)
        # 确保phases至少有4个
        if "phases" not in result or len(result.get("phases", [])) < 4:
            result["phases"] = [
                {"name": "开局", "chapters": f"1-{total//4}", "summary": "主角登场，建立初步优势"},
                {"name": "发展", "chapters": f"{total//4+1}-{total//2}", "summary": "势力扩大，遇到更强对手"},
                {"name": "高潮", "chapters": f"{total//2+1}-{total*3//4}", "summary": "大反派现身，逆袭翻盘"},
                {"name": "结局", "chapters": f"{total*3//4+1}-{total}", "summary": "最终决战，主角登顶"},
            ]
        if "events" not in result or not result.get("events"):
            result["events"] = [
                {"no": i+1, "chapter_range": f"{i*5+1}-{min((i+1)*5, total)}", "type": "主线",
                 "title": f"主线事件{i+1}", "summary": "推进主线", "characters": [], "hook": None}
                for i in range(max(15, total // 3))
            ]
        return result
    except Exception:
        return {"phases": [
            {"name": "开局", "chapters": f"1-{total//4}", "summary": "主角登场，建立初步优势"},
            {"name": "发展", "chapters": f"{total//4+1}-{total//2}", "summary": "势力扩大，遇到更强对手"},
            {"name": "高潮", "chapters": f"{total//2+1}-{total*3//4}", "summary": "大反派现身，逆袭翻盘"},
            {"name": "结局", "chapters": f"{total*3//4+1}-{total}", "summary": "最终决战，主角登顶"},
        ], "events": [
            {"no": i+1, "chapter_range": f"{i*5+1}-{min((i+1)*5, total)}", "type": "主线",
             "title": f"主线事件{i+1}", "summary": "推进主线", "characters": [], "hook": None}
            for i in range(max(15, total // 3))
        ]}


def generate_chapter_beat(chapter: int, total: int, canon: dict, active_hooks: dict, emotional_arc: list, scenes_enabled: bool = True, fix_note: str = "", chapter_hint: str = "", prev_handoff: str = "") -> dict:
    last_climax_ch = 0
    for c in emotional_arc:
        if c.get("climax"):
            last_climax_ch = c["chapter"]
    chapters_since_climax = chapter - last_climax_ch

    hooks_brief = []
    aging_hooks = []  # 埋了太久的老伏笔：必须开始收，否则越积越多
    _all = sorted(active_hooks.items(), key=lambda kv: kv[1].get("plant_chapter", 0))
    for k, v in _all:
        plant_ch = v.get("plant_chapter", 0)
        age = chapter - plant_ch
        if len(hooks_brief) < 8:
            hooks_brief.append({"id": k, "summary": v.get("summary", ""), "planted_ch": plant_ch, "age": age})
        if age > 15:
            aging_hooks.append({"id": k, "summary": v.get("summary", ""), "age": age})
    aging_hooks = aging_hooks[:6]

    genre = canon.get("genre", "都市重生智斗")
    genre_rules = get_genre_rules(genre)

    # 题材特化规则
    genre_specific = ""
    if genre in ("历史古代", "历史脑洞", "种田", "年代", "抗战谍战"):
        genre_specific = """【历史题材铁律·绝对不能违反】
- 不要系统流！不要"叮！"的系统提示音！不要任务奖励！
- 金手指必须是：穿越者记忆/现代知识/医术/工匠技术/历史先知
- 不要修仙/灵力/筑基/金丹等修仙元素
- 要有具体的历史细节：物价、官制、服饰、饮食、礼仪
- 主角靠知识和智慧碾压，不靠超能力"""
    elif genre in ("都市重生智斗", "都市异能", "都市脑洞"):
        genre_specific = """【都市题材铁律】
- 可以有系统/重生/异能，但要有明确规则和代价
- 要有现代都市真实感：职场/商业/社会规则
- 不要修仙元素"""
    elif genre == "修仙":
        genre_specific = """【修仙题材铁律】
- 境界严格：练气→筑基→金丹→元婴→化神
- 机缘四步：传闻→探索→争夺→收获
- 黑暗森林法则，不要圣母"""

    aging_warning = ""
    if aging_hooks:
        aging_warning = f"""【⚠ 伏笔老化警告·硬要求】以下伏笔埋了超过15章，读者已经快忘了，本章必须回收其中一个：
{json.dumps(aging_hooks, ensure_ascii=False)}
hook_to_resolve 必须填其中一条的 id，hook_resolve_summary 写清楚"这一章怎么把它收掉的"，不许留 null。"""

    # 黄金三章特化
    golden_rules = ""
    if chapter == 1:
        golden_rules = """【黄金第1章 铁律】
- 前300字必须出现钩子（悬念/生死危机/金手指三选一）
- 主角立刻陷入绝境，不要铺垫天气/环境
- 设定只放10%，剩下90%藏在后续剧情里
- 章末必须留强钩子"""
    elif chapter == 2:
        golden_rules = """【黄金第2章 铁律】
- 金手指必须发威，降维打击小反派
- 解释主角为什么能翻盘
- 不要回忆过去，不要大段设定科普"""
    elif chapter == 3:
        golden_rules = """【黄金第3章 铁律】
- 第一个小高潮，爽点兑现
- 解决一个小问题后立刻抛出更大的新冲突
- 让读者明确知道这本书要讲什么（核心目标）"""

    try:
        from engine import beatlib as _bl
        beat_lib_block = _bl.prompt_block()
    except Exception:
        beat_lib_block = ""

    fix_block = ("【必须修正上一版的问题】" + fix_note) if fix_note else ""
    hint_block = ("【本章既定大纲·必须照这个写，不许自己换方向】\n" + chapter_hint) if chapter_hint else ""
    prev_block = ""
    if prev_handoff:
        prev_block = (
            "【上一章交接便条·硬约束（本章任务单必须从这里接住）】\n" + prev_handoff +
            "\n要求：上一章最后画面里谁拿着什么东西、谁已经离场/走远，本章开头必须原样接住；"
            "不许把上一章已经完成的交易/结果重写一遍，不许让已经到手的东西又回到柜台重新交换，"
            "也不许让已经离开的人无交代地原地重来。"
        )
    scene_req = (
        "scenes 必须正好 3 个场景（不许 1 个、2 个或超过 3 个）：第1个场景必须原样落实必发生节点1，"
        "后面每个必发生节点都必须至少落到一个场景里并按顺序分配；最后一个场景停在章末落点；"
        "前一场完成的事后一场只接着往下推进，绝不许两场写同一场交易/同一次刁难/同一个宣布；"
        "只在 characters 名单内选人，路人写“有人/人影”，不许起名；每个场景目标写清这一场结束时局面有什么变化。"
        if scenes_enabled else "scenes 输出空数组 []（本章不拆场景）。"
    )
    prompt = f"""你是顶级网文导演，精通爽点工程学。为第 {chapter}/{total} 章生成具体 beat。

【全局设定】
{json.dumps(canon, ensure_ascii=False, indent=2)[:1500]}

{genre_rules}

{genre_specific}

{golden_rules}

【待回收伏笔】（从中选一个回收，或 null）
{json.dumps(hooks_brief, ensure_ascii=False)}

{aging_warning}

【情绪历史】最近3章：{json.dumps(emotional_arc[-3:], ensure_ascii=False)}
距上次高潮：{chapters_since_climax} 章（>5章必须小高潮）

【爽点工程学】
1. 六种模式：装逼打脸/扮猪吃虎/越级反杀/打脸权威/反派翻车/甜蜜超预期
2. 结构 30%铺垫 → 40%兑现 → 30%微反转
3. 压扬比按题材定
4. 信息差：读者知道但反派不知道
5. 打脸四步：铺垫→挑衅→拉扯→爆发

【读者契约理论】（InkOS精华）
1. 开头建立了什么承诺（爽点/悬念/情感），后面每章都要兑现这个承诺
2. 每章至少推进2个轴：剧情/知识/关系/地位/危险/资源/自我认知——至少1主1辅
3. 后果必须来自角色选择，不能靠巧合/敌人降智/突然开挂
4. 事件发生日期 ≠ 主角发现日期——发现过程要演出来
5. 安静章节也要有不可逆的变化，不能水

【番茄节奏公式】
- 每3章必须一个小爽点（打脸/赚第一桶金/突破）
- 每10章必须一个大高潮（打败Boss/身份揭示/大反转）
- 不连续两章无冲突
- 章末钩子强度逐章递增
{beat_lib_block}

{prev_block}

{hint_block}

{fix_block}

输出 JSON：
{{
  "goal": "本章核心目标（一句话，具体到人和事，不许写'推进剧情'）",
  "characters": ["出场人物（只写本章真的出场的，用设定里的名字）"],
  "conflict": "核心冲突",
  "emotion": "主情绪",
  "intensity": 1-10,
  "is_climax": true,
  "cool_point_type": "{COOL_POINT_TYPES[0]}",
  "info_gap": "读者知道但反派不知道的",
  "pressure_release": "压3扬7",
  "must_happen": ["本章必须按顺序发生的第1件事（具体到动作/结果）", "第2件事", "第3件事"],
  "must_not": ["本章禁止出现的事（例：不要重复上一章已经写过的那场冲突）"],
  "ends_at": "本章最后停在哪：最后一个画面/最后一句话的落点，写具体",
  "must_cover_nodes": ["节点1","节点2","节点3"],
  "forbidden_zones": ["禁写1","禁写2"],
  "hook_to_resolve": "伏笔id或null",
  "hook_resolve_summary": "怎么收的或null",
  "hook_to_plant": "新伏笔或null",
  "ending_hook": "章末钩子",
  "scenes": [
    {{"scene_no": 1, "goal": "本场景要达成的目标", "location": "地点", "characters": ["出场人物"], "conflict": "场景冲突", "transition": "如何过渡到下一场景", "length": "300-500字"}}
  ],
  "self_check": {{"ok": true, "issues": []}}
}}
要求：
1. must_happen 必须 3 条、每条都写具体事件，不许写"展开剧情"这种空话；must_not 至少 2 条；ends_at 必须写。
2. {scene_req}
3. 输出前先自检（self_check）：只查硬矛盾——关键物品/胜负归属在 must_happen 与 ends_at 是否一致、必发生各条是否互相打架/重复、点名人物是否都在 characters、must_not 是否否定 must_happen、是否退回上一章交接便条之前的状态。有矛盾就把 ok 设为 false 并在 issues 里写清怎么改；没有就输出 ok=true、issues=[]。
硬一致性（违反就直接作废）：
- must_happen 最后的结果（谁拿到什么、谁占上风）必须和 ends_at 里拿着东西/站在哪里的人完全一致；不许一边写甲拿到关键物件、一边在 ends_at 写乙拿着它。
- must_happen 里出现的所有人物都必须列进 characters；正文必写到的配角不能漏出名单。
- must_not 不许否定 must_happen 里必须发生的事（例：must_happen 要主角主动提出方案，must_not 就不能写“不要让主角主动提条件”）。
- 同一件事只做一次：已经解决的事不许后面当作没发生再写一遍。
- 必须接住上一章交接便条：上一章最后已经完成的动作/结果，本章必须从它的下一步开始写；不许回到更早的场景重来一遍。
- 冲突解决手段要直接、当场见效，具体手段必须来自本章设定和现有线索；不要临时换一件与设定无关的物件或另起一个故事，也不许反派没有合理理由突然服软。
直接输出 JSON。"""

    # 预算：单次输出里同时带 3 场景 + 自检，给够 2200 tokens；合并后总额仍比“规划+场景拆解”两次调用省
    text = chat(messages=[{"role": "user", "content": prompt}], temperature=0.7, max_tokens=2200, fast=True,
                role="planner", stage="plan")
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        beat = json.loads(text)
        if not isinstance(beat, dict):
            raise ValueError("beat 不是 JSON 对象")
    except Exception:
        # 解析失败不补造默认剧情：打上 _parse_failed 标记，让 plan_store 的校验直接拒掉这一章
        beat = {"goal": "", "characters": [], "conflict": "", "emotion": "",
                "intensity": 5, "is_climax": False, "ending_hook": "", "_parse_failed": True}
    for k, v in [("cool_point_type", "反派翻车"), ("info_gap", ""), ("pressure_release", "压3扬7"),
                 ("must_happen", []), ("must_not", []), ("ends_at", ""),
                 ("must_cover_nodes", []), ("forbidden_zones", []),
                 ("hook_to_resolve", None), ("hook_resolve_summary", None), ("hook_to_plant", None)]:
        beat.setdefault(k, v)
    # 字数目标由 canon 的单一真相给（导演不自己拍数字）
    try:
        _wp = int(canon.get("words_per") or 2200)
        beat["word_target"] = [int(canon.get("words_min") or int(_wp * 0.9)),
                               int(canon.get("words_max") or int(_wp * 1.1))]
    except (TypeError, ValueError):
        beat["word_target"] = [1800, 2200]
    # 模型没挑伏笔就直接给它派一条最老的：不许让老伏笔无限期挂着
    if aging_hooks and not beat.get("hook_to_resolve"):
        beat["hook_to_resolve"] = aging_hooks[0]["id"]
        beat["hook_resolve_summary"] = f"回收伏笔：{aging_hooks[0]['summary']}"
        beat["_hook_forced"] = True
    # 自检结果随任务单一起返回，引擎用 plan_self_check 读取；不再为自检多发一次 judge 调用
    _sc = beat.pop("self_check", None) if isinstance(beat, dict) else None
    if isinstance(_sc, dict):
        beat["_self_check"] = {
            "ok": bool(_sc.get("ok", True)),
            "issues": [str(x).strip() for x in (_sc.get("issues") or []) if str(x).strip()],
        }
    # 场景层（DOC）：优先进同一次规划调用里生成的 scenes，省掉第二次 planner 请求；
    # 模型没给 scenes 时用确定性 _split_scenes 兜底，不再额外调一次模型。
    if scenes_enabled and not beat.get("_parse_failed"):
        raw_scenes = beat.get("scenes") if isinstance(beat.get("scenes"), list) else []
        raw_scenes = [s for s in raw_scenes if isinstance(s, dict)]
        try:
            if len(raw_scenes) >= 3:
                beat["scenes"] = _ensure_beats_covered(_dedup_scenes(raw_scenes)[:3], beat)
            elif len(raw_scenes) in (1, 2):
                beat["scenes"] = _ensure_beats_covered(_split_scenes(beat, raw_scenes[0], 3), beat)
            else:
                beat["scenes"] = _ensure_beats_covered(_split_scenes(beat, None, 3), beat)
        except Exception:
            beat["scenes"] = []
    else:
        beat["scenes"] = []
    return beat


def plan_self_check(beat: dict, prev_handoff: str = "") -> dict:
    """任务单写前自检：先用规划同一次调用里产出的 self_check，再补齐确定性互检。
    只有旧任务单/模型漏输出 self_check 时，才退回独立的 audit_beat_consistency 调用。
    返回 {"ok": bool, "issues": [str]}；模型异常默认放行。"""
    if not isinstance(beat, dict):
        return {"ok": True, "issues": []}
    det_issues = []
    if prev_handoff:
        try:
            from engine import handoff_guard as _hg
            det_issues = _hg.check_plan(beat, prev_handoff) or []
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    sc = beat.get("_self_check")
    if isinstance(sc, dict):
        issues = [str(x).strip() for x in (sc.get("issues") or []) if str(x).strip()]
        if sc.get("ok") is False and not issues:
            issues = ["任务单自检发现未说明的硬矛盾"]
        for x in det_issues:
            if x not in issues:
                issues.insert(0, x)
        return {"ok": not issues, "issues": issues}
    return audit_beat_consistency(beat, prev_handoff=prev_handoff)


def simplify_beat(chapter: int, beat: dict, canon: dict, reject_reason: str = "", prev_handoff: str = "") -> dict:
    """同一章连续两次被落库闸门拒收后的最后一次机会：不改主线，只把任务单压简单。
    实测问题不是模型不会写，而是 2000 字里塞“多人物+多次物件转手+多轮拉扯”，Flash 模型必乱。
    压成：2 个必发生节点（一个核心冲突：出手解决→拿到结果）、最多 3 个出场人物、ends_at 与节点2一致。"""
    old = dict(beat or {})
    for k in ("beat_issues", "scenes"):
        old.pop(k, None)
    prev_block = ""
    if prev_handoff:
        prev_block = (
            "\n【上一章交接便条·硬约束（简化后也不能丢）】\n" + prev_handoff +
            "\n本章第一条必须直接从便条的最后画面往下接；上一章已经拿在手里的东西/已经离开的人，"
            "不许重新回到更早的柜台画面再交易一遍。\n"
        )
    prompt = f"""你是网文责编。第{chapter}章任务单连续两次没过质检，拒收原因：{reject_reason[:260]}
这不是要换剧情，而是原任务单对单章 2000 字太重：节点多、人物多、东西转手多，写手一写就乱。
{prev_block}
请保留本章核心目标和故事走向，重写一张"更简单、一次能写顺"的任务单（所有人物、物件、地点必须沿用原任务单和设定，禁止凭空换成别的故事）：
1. must_happen 只保留 2 条，按“先受压、再翻盘”拆成两场：第1条=对手当面发难、把主角逼到墙角（冲突起来，别急着解决）；第2条=主角用本章已有的手艺/线索/证据当场破局并立刻拿到结果（谁认账、得到什么、谁服软）。不要把解决动作塞进第1条、更不要让第2条只剩对手认输离场（那样第二场没戏可写）。
2. characters 最多 3 人：主角 + 对手 + 1 个必要的人；只能从原任务单和设定里取人名，其余路人只写"有人/围观的人"，不许新起名字。
3. ends_at 必须与第2条必发生的结果完全一致：写清最后谁拿着关键东西、站在哪里、说什么，不许再转手。
4. 只保留原任务单里的一个关键物件作为主线，不要同时让多件东西在多人手里换。
5. 允许把 goal 改写成一句直接、当场见效的目标，但不能改变原任务单的核心事件，也不能引入原任务单没有的人物和物件。
6. 解决问题的手段必须直接、当场见效，且只能用原任务单已有的线索和道具；不许临时引入无关的机器/物品，更不许换成另一个故事。
7. ending_hook 只能写第2条结果画面里的一个动作或一句话，不许在结尾再引入新人物、新物件、新场景；hook_to_plant 填 null。
注意：下面只给格式要求，不含任何剧情范例；不要把“任务单/示例”等词写进正文或字段。

【原任务单】
{json.dumps(old, ensure_ascii=False)[:2600]}

输出 JSON（字段同原任务单，可省略伏笔字段）：
{{"goal":"一句话核心目标","characters":["人名1","人名2"],"conflict":"核心冲突","emotion":"主情绪","intensity":7,"is_climax":false,"cool_point_type":"反派翻车","info_gap":"","pressure_release":"压3扬7","must_happen":["第1件事（具体动作/结果）","第2件事（最终结果）"],"must_not":["禁写1","禁写2"],"ends_at":"最后停在哪（谁拿着什么/站在哪里）","forbidden_zones":["禁写1"],"hook_to_resolve":null,"hook_resolve_summary":null,"hook_to_plant":null,"ending_hook":"章末钩子"}}
直接输出 JSON。"""
    try:
        text = chat(messages=[{"role": "user", "content": prompt}], temperature=0.4, max_tokens=1400, fast=True,
                    role="planner", stage="simplify")
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        new = json.loads(text)
        if not isinstance(new, dict):
            raise ValueError("simplify beat 不是 JSON 对象")
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        new = {}
    # 防止模型把提示词里的示例人物/剧情当成正文设定照抄：
    # 简化单的人物只能来自原任务单或本书设定，出现陌生人物就整体弃用，回退到原任务单。
    try:
        _old_chars = [str(x).strip() for x in (old.get("characters") or []) if str(x).strip()]
        _new_chars = [str(x).strip() for x in (new.get("characters") or []) if str(x).strip()]
        _canon_text = json.dumps(canon, ensure_ascii=False)
        _aliens = [c for c in _new_chars if c not in _old_chars and c not in _canon_text]
        if _aliens:
            print(f"[DIRECTOR] 简化单引入设定外人物 {_aliens}，已弃用并回退原任务单", flush=True)
            new = {}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 模型输出缺字段时兜底拷贝原任务单，不让简化动作本身把章节搞崩
    for k in ("goal", "characters", "conflict", "emotion", "cool_point_type", "info_gap",
              "pressure_release", "must_happen", "must_not", "ends_at", "forbidden_zones",
              "hook_to_resolve", "hook_resolve_summary"):
        if not new.get(k):
            new[k] = old.get(k) if old.get(k) not in (None, "", []) else None
    # 简化单不许在结尾再开新人物/新物件的新戏（实测旧 ending_hook 写“老陈又送来一箱旧货”，
    # 写手塞在收尾后，结果赵大柱走了又回来、单据递给“对面的人”）
    new["hook_to_plant"] = None
    # 兜底直接丢掉模型新写的钩子：旧单里多出的“老陈送旧货”等新人物不在 characters 名单里，
    # 仅靠名字比对拦不住；简化单就停在结果画面，要续戏留给下一章开头。
    if not new.get("goal"):
        new["goal"] = old.get("goal") or ""
    if not new.get("characters"):
        new["characters"] = [x for x in (old.get("characters") or []) if isinstance(x, str)][:3]
    else:
        new["characters"] = [str(x).strip() for x in (new.get("characters") or []) if str(x).strip()][:3]
    if not new.get("must_happen"):
        new["must_happen"] = [str(x) for x in (old.get("must_happen") or [])][:2]
    else:
        new["must_happen"] = [str(x).strip() for x in (new.get("must_happen") or []) if str(x).strip()][:2]
    # 简化单的章末落点直接钉死在最后一条必发生节点上：模型另写的 ends_at 常跟
    # must_happen 打架（实测"券拍在桌上"vs"券扔在手里"、"抱着收音机站在门口"vs"坐在桌前"），
    # 写手照着两头写就必乱。钉死之后，场景2的 transition/ending_hook 也自动同源。
    if new.get("must_happen"):
        new["ends_at"] = str(new["must_happen"][-1]) + "（画面停在这一刻，不再加戏）"
    elif not new.get("ends_at"):
        new["ends_at"] = str(old.get("ends_at") or "")
    # 简化单就停在结果画面，要续戏留给下一章开头：ending_hook 与钉死的 ends_at 同源
    new["ending_hook"] = str(new.get("ends_at") or (new.get("must_happen") or [""])[-1]).strip()
    # 简化单禁止收尾再加新交易（实测第3章主冲突解决后又谈"二斤粮票手工钱"，冲淡收尾）
    _mn = [str(x).strip() for x in (new.get("must_not") or []) if str(x).strip()]
    if not any("主冲突解决后" in x for x in _mn):
        _mn.append("主冲突解决后直接停在结果画面，不许再谈新交易/新条件，不许再引出新人物")
    new["must_not"] = _mn
    new["intensity"] = new.get("intensity") or old.get("intensity") or 6
    new["is_climax"] = bool(new.get("is_climax", old.get("is_climax", False)))
    try:
        _wp = int(canon.get("words_per") or 2200)
        new["word_target"] = [int(canon.get("words_min") or int(_wp * 0.9)),
                              int(canon.get("words_max") or int(_wp * 1.1))]
    except (TypeError, ValueError):
        new["word_target"] = [1800, 2200]
    # 简化版固定只拆 2 场（修复/出手 → 拿到结果）：场景接缝越少，Flash 模型越不容易
    # 把"券在谁手里/东西在哪/门开没开"写串（实测 3–4 场版本每场之间都在丢状态）。
    try:
        _old_scenes = old.get("scenes") or []
        _loc = ""
        for _s in _old_scenes:
            if isinstance(_s, dict) and _s.get("location"):
                _loc = str(_s.get("location"))
                break
        _mh = [str(x).strip() for x in (new.get("must_happen") or []) if str(x).strip()][:2]
        _chs = [str(x).strip() for x in (new.get("characters") or []) if str(x).strip()][:3]
        if len(_mh) >= 2:
            new["scenes"] = [
                {"scene_no": 1, "goal": _mh[0], "location": _loc, "characters": _chs,
                 "conflict": str(new.get("conflict") or "主角出手解决核心麻烦"),
                 "transition": "第1件事当场做出结果，人物还在原地", "length": "900-1100字"},
                {"scene_no": 2, "goal": _mh[1], "location": _loc, "characters": _chs,
                 "conflict": "主角当场出手翻盘，对方认账、兑现结果", "transition": str(new.get("ends_at") or "停在结果落定"),
                 "length": "900-1100字"},
            ]
        else:
            new["scenes"] = []
    except Exception:
        new["scenes"] = []
    # 简化单的 ends_at 已由代码钉死在最后一条 must_happen 上；自检只保留确定性交接互检，
    # 不再额外调用一次 judge（简化流程本身就是为了在预算内收尾）。
    new["_self_check"] = {"ok": True, "issues": []}
    return new


def audit_beat_consistency(beat: dict, prev_handoff: str = "") -> dict:
    """任务单自洽审查（写前）：专门拦"任务单自己打架"导致写手怎么写都不过闸。
    实测验证本13 第1章：must_happen 写李响换到工业券，ends_at 却写赵大柱捏着那张券走出土屋，
    三稿都在"券到底在谁手里"上打转，读者/审计/闸门连环拒收——根源在任务单，不在写手。
    返回 {"ok": bool, "issues": [str]}；模型异常时默认放行（不让审查本身卡死生成）。"""
    if not isinstance(beat, dict):
        return {"ok": True, "issues": []}
    must = [str(x).strip() for x in (beat.get("must_happen") or []) if str(x).strip()]
    must_not = [str(x).strip() for x in (beat.get("must_not") or []) if str(x).strip()]
    chars = [str(x).strip() for x in (beat.get("characters") or []) if str(x).strip()]
    det_issues = []
    if prev_handoff:
        try:
            from engine import handoff_guard as _hg
            det_issues = _hg.check_plan(beat, prev_handoff)
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    prev_audit_block = ("【上一章交接便条】" + prev_handoff + "\n") if prev_handoff else ""
    prompt = f"""你是网文责编，开写前检查下面这张章节任务单有没有自相矛盾、能不能照着写。只挑硬矛盾，不评价文采。

【本章目标】{beat.get("goal") or ""}
【必发生节点（按顺序）】
{chr(10).join(f"{i + 1}. {m}" for i, m in enumerate(must)) or "无"}
【绝不能写】
{chr(10).join(f"- {m}" for m in must_not) or "无"}
【章末落点】{beat.get("ends_at") or ""}
【出场人物】{"、".join(chars) or "无"}
【禁写内容】{"、".join(str(x) for x in (beat.get("forbidden_zones") or [])) or "无"}
{prev_audit_block}
只检查这6类硬矛盾：
1. 关键物品/胜负归属：ends_at 里最后拿着东西、占上风的人，和 must_happen 最后的结果不是同一个人（例：必发生写甲拿到关键物件，章末却写乙拿着它）。
2. must_happen 各条互相打架或重复同一动作（例：先写已经解决成功，后面又写重新解决一遍）。
3. must_happen 或 ends_at 里点名的人物不在【出场人物】里。
4. must_not 禁止的事正好是 must_happen 必须发生的事。
5. 禁写内容/题材设定与 must_happen 冲突。
6. 任务单与【上一章交接便条】冲突：上一章最后已经完成的交易/已经到手的物件/已经离开的人，任务单又退回更早状态重写一遍。

输出 JSON：
{{"ok": true, "issues": []}} 或 {{"ok": false, "issues": ["矛盾点1（写清哪两处冲突、怎么改）", "矛盾点2"]}}
直接输出 JSON，不要解释。"""
    try:
        text = chat(messages=[{"role": "user", "content": prompt}], temperature=0.1, max_tokens=400, fast=True,
                    role="judge", stage="audit")
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        r = json.loads(text)
        issues = [str(x).strip() for x in (r.get("issues") or []) if str(x).strip()]
        if r.get("ok") is False and not issues:
            issues = ["任务单存在未说明的自相矛盾"]
        for x in det_issues:
            if x not in issues:
                issues.insert(0, x)
        return {"ok": not issues, "issues": issues}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
        return {"ok": not det_issues, "issues": det_issues}


def _split_scenes(beat: dict, base: dict | None = None, n: int = 3) -> list:
    """结构兜底：一章至少拆 3 个场景。
    单场景会让 writer 走整章单次生成那条路，字数（1290/1776）和节拍都不受控；
    模型只给出 1 场或解析失败时，按 must_happen 的节点顺序均分/标上起承合，合成 3 场。"""
    goal = str(beat.get("goal") or "推进剧情")
    chars = beat.get("characters", []) or []
    conflict = str(beat.get("conflict") or "")
    must = [str(x).strip() for x in (beat.get("must_happen") or []) if str(x).strip()]
    phases = ["铺垫起势", "冲突升级", "高潮收束"]
    chunks = []
    if len(must) >= n:
        per = (len(must) + n - 1) // n
        for i in range(n):
            part = must[i * per:(i + 1) * per] if i < n - 1 else must[i * per:]
            chunks.append("；".join(part) if part else goal)
    else:
        for i in range(n):
            if i < len(must):
                chunks.append(f"{must[i]}（{phases[i % len(phases)]}）")
            else:
                chunks.append(f"{goal}（{phases[i % len(phases)]}）")
    out = []
    for i in range(n):
        out.append({
            "scene_no": i + 1,
            "goal": chunks[i][:140],
            "location": ((base or {}).get("location", "") if i == 0 else ""),
            "characters": chars,
            "conflict": conflict,
            "transition": ("过渡到下一场景" if i < n - 1 else ""),
            "length": "本章约三分之一",
        })
    return out


def _scene_goal_sim(a: str, b: str) -> float:
    """两个场景目标的相似度（0-1）：用于拦住"同一场戏拆成两个场景"。"""
    na = re.sub(r"[^\u4e00-\u9fff]", "", a or "")
    nb = re.sub(r"[^\u4e00-\u9fff]", "", b or "")
    if len(na) < 6 or len(nb) < 6:
        return 0.0
    if na in nb or nb in na:
        return 0.95
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _dedup_scenes(scenes: list) -> list:
    """相邻场景如果写的是同一件事，合并成一场（只合并，不丢剧情）。
    实测模型会把"宣布技术比武"拆成两场，逐场写时后一场就把前一场又演了一遍。"""
    if not scenes or len(scenes) <= 3:
        return scenes
    out = []
    for cur in scenes:
        if out and _scene_goal_sim(out[-1].get("goal", ""), cur.get("goal", "")) >= 0.68:
            prev = out[-1]
            if len(cur.get("goal") or "") > len(prev.get("goal") or ""):
                prev["goal"] = cur.get("goal")
            if not prev.get("conflict") and cur.get("conflict"):
                prev["conflict"] = cur.get("conflict")
            if cur.get("transition"):
                prev["transition"] = cur.get("transition")
            # 合并人物表，别把后一场才出场的人弄丢
            pc = list(prev.get("characters") or [])
            for c in (cur.get("characters") or []):
                if c not in pc:
                    pc.append(c)
            prev["characters"] = pc
            continue
        out.append(dict(cur))
    if len(out) < 3:
        return scenes
    for i, s in enumerate(out, 1):
        s["scene_no"] = i
    return out


def _clause_cov(clause: str, text: str, minlen: int = 2) -> float:
    """一个分句有多少比例的汉字，被 text 里长度≥minlen 的连续块覆盖。"""
    a = re.sub(r"[^\u4e00-\u9fff]", "", clause or "")
    b = re.sub(r"[^\u4e00-\u9fff]", "", text or "")
    if not a or not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    hit = [False] * len(a)
    for bl in sm.get_matching_blocks():
        if bl.size >= minlen:
            for k in range(bl.a, bl.a + bl.size):
                hit[k] = True
    return sum(hit) / len(a)


def _beat_scene_cov(must: str, scenes: list) -> float:
    """一条必发生节点在场景表里的覆盖度：按分句取最大值。
    实测：节点完全没拆进场景时最高只有 0.18，正常拆进去的有 0.6–0.7。"""
    clauses = [c.strip() for c in re.split(r"[，。；、,.;（）()‘’\"“”]", str(must or ""))
               if len(re.sub(r"[^\u4e00-\u9fff]", "", c)) >= 4]
    if not clauses:
        return 0.0
    best = 0.0
    for c in clauses:
        for s in scenes:
            blob = " ".join(str(s.get(k) or "") for k in ("goal", "conflict", "transition"))
            r = _clause_cov(c, blob)
            if r > best:
                best = r
    return best


def _ensure_beats_covered(scenes: list, beat: dict) -> list:
    """房子兜底：must_happen 每一条都必须至少落到一个场景里。
    实测验证本13：第1条必发生节点"李响在土屋醒来确认重生1977"没进场景表，
    正文直接从队长家堂屋写起，整章被后处理判缺节点、39维拒收。
    这里只补没被任何场景覆盖的节点，已有场景不动；补完重新编号。"""
    must = [str(x).strip() for x in (beat.get("must_happen") or []) if str(x).strip()]
    if not must or not scenes:
        return scenes
    out = [dict(s) for s in scenes]
    chars = list(beat.get("characters") or [])
    fill = 0
    for mi, m in enumerate(must):
        if _beat_scene_cov(m, out) >= 0.35:
            continue
        ns = {
            "goal": m[:140],
            "location": "",
            "characters": chars,
            "conflict": str(beat.get("conflict") or "")[:60],
            "transition": "完成本节拍后过渡到下一场",
            "length": "300-500字",
            "_from_beat": True,
        }
        if mi == 0:
            out.insert(0, ns)
        elif len(out) >= 2:
            out.insert(len(out) - 1, ns)
        else:
            out.append(ns)
        fill += 1
    if fill:
        out = out[:6]
    for i, s in enumerate(out, 1):
        s["scene_no"] = i
    return out


def generate_scenes(beat: dict) -> list:
    """DOC 场景层：把一章 beat 拆成 3-5 个具体场景，每个场景有目标/地点/人物/冲突"""
    goal = beat.get("goal", "推进剧情")
    hook_resolve = beat.get("hook_resolve_summary") or ""
    hook_plant = beat.get("hook_to_plant") or ""
    characters = beat.get("characters", [])
    must = [str(x).strip() for x in (beat.get("must_happen") or []) if str(x).strip()]
    must_not = [str(x).strip() for x in (beat.get("must_not") or []) if str(x).strip()]
    _must_txt = "\n".join(f"{i + 1}. {m}" for i, m in enumerate(must)) or "无"
    _not_txt = "\n".join(f"{i + 1}. {m}" for i, m in enumerate(must_not)) or "无"
    prompt = f"""你是网文分镜导演。把下面这一章的剧情拆成 3 个场景（最多 3 个，不许拆 4 个以上），每个场景都要能独立成段、推进剧情。

【本章目标】{goal}
【必发生节点（按顺序，一条都不能少）】
{_must_txt}
【绝不能写】
{_not_txt}
【出场人物（正文只许出现这些名字，不许加有名有姓的新角色）】{json.dumps(characters, ensure_ascii=False)}
【本章要回收的伏笔】{hook_resolve or "无"}
【本章要埋的新伏笔】{hook_plant or "无"}
【章末落点】{beat.get("ends_at") or "无"}
【禁写内容】{json.dumps(beat.get("forbidden_zones", []), ensure_ascii=False)}

输出 JSON 数组：
[
  {{"scene_no": 1, "goal": "本场景要达成的目标", "location": "地点", "characters": ["出场人物"], "conflict": "场景冲突", "transition": "如何过渡到下一场景", "length": "300-500字"}}
]

要求：
1. 场景顺序符合起承转合；第1个场景必须原样落实"必发生节点1"，不许跳过、不许把它改成回忆或一句带过
2. 后面每个必发生节点都必须至少有一个场景真正把它演出来，按顺序分配，不能漏
3. 最后一个场景必须停在章末钩子/章末落点上
4. 每个场景长度 300-500 字
5. 每个场景必须是不同时间、不同事件、不同目的：前一场完成的事，后一场只接着往下推进，绝对不许两场写同一场交易/同一次刁难/同一个宣布。
6. 每场只写清"这一场结束时局面有什么变化"，不要在目标里重复上一场已经完成的内容。
7. 只在【出场人物】名单内选人；需要背景路人时写"有人/人影"，绝不给路人起名字。
8. 直接输出 JSON 数组，不要解释。"""
    try:
        text = chat(messages=[{"role": "user", "content": prompt}], temperature=0.6, max_tokens=900, fast=True,
                    role="planner", stage="scenes")
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        scenes = json.loads(text)
        if isinstance(scenes, list):
            scenes = [s for s in scenes if isinstance(s, dict)]
            if len(scenes) >= 3:
                # 实测给 5 个场景时，Flash 写手会在每场交界把“进门/施压”重写一遍（赵大柱走了又进）。
                # 单章 2000 字最多 3 场，每场只推进一件事。
                return _ensure_beats_covered(_dedup_scenes(scenes)[:3], beat)
            if len(scenes) in (1, 2):
                # 拆得太少会走单场景/双场景，字数不受控：按必发生节点补足到 3 场
                base = scenes[0] if scenes else None
                return _ensure_beats_covered(_split_scenes(beat, base, 3), beat)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 兜底：合成 3 个场景（不再退回单场景）
    return _ensure_beats_covered(_split_scenes(beat, None, 3), beat)
