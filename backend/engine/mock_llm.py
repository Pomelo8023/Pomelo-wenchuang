# -*- coding: utf-8 -*-
"""离线 Mock LLM：给质量门做不联网的整条写作链路回归。

做法不是绕过引擎：只在 HTTP 会话层替换 `llm._session()`，让引擎、写手、场记、后处理、
Truth 提交、备份、生产报告全部走真实代码，只是模型响应由本地确定性脚本给出。
仅测试与质量门脚本使用，应用运行不会导入本模块。
"""
from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import time
from pathlib import Path

from engine import llm

# 确定性样章：约 1800 字，含对话、转折、章末钩子，用来稳定通过落库闸门。
CHAPTER_PARAS = [
    "“把账本给我看看。”灰夹克男人堵在旧书店门口，雨水顺着他的帽檐滴到门槛上。",
    "林砚没有回头，手指按住柜台上的蓝布册子，指节微微发白。",
    "柜台后的老人咳了一声，把算盘往旁边推了推，说：“那本账不卖，只借人看。”",
    "“借给谁看？”林砚问。",
    "“谁记得住上面的编号，就借给谁。”老人抬眼，目光在他脸上停了两秒。",
    "灰夹克男人往前走了一步，鞋底在水磨石地面上擦出刺耳的响声。",
    "林砚翻开册子，第一页贴着一张发黄的收据，红章已经洇开。",
    "收据下方写着一行褪色的钢笔字，末尾是一个七位数的编号。",
    "他默念了两遍，把编号记在手心里，又翻到下一页。",
    "“看够了没有？”男人伸手来夺。",
    "林砚手腕一偏，册子擦着柜台滑回老人面前，同时把那张收据翻了个面。",
    "背面粘着一小片复写纸，隐约透出几个字：旧街三号，周贺经手。",
    "他突然把册子往男人怀里一推，趁对方低头接书的空当，转身撞开后门。",
    "后门外是一条窄巷，雨棚上的积水哗啦一声浇下来，挡住视线的正是时候。",
    "林砚沿着墙根往东跑，听见身后传来骂声和踢翻铁桶的动静。",
    "巷口停着一辆收废品的三轮车，他弯腰钻到车后，屏住呼吸。",
    "灰夹克男人追到巷口，左右张望了一阵，朝钟楼方向跑远了。",
    "“你躲什么？”卖废品的老人从车后探出头，手里攥着半截麻绳。",
    "“躲一个不讲理的人。”林砚把湿透的外套脱下来，拧出一把水。",
    "“那人穿灰夹克？”老人压低声问。",
    "“你认识他？”林砚抬起头。",
    "“不认识，只见过他在这条街转了三回。”老人把麻绳往车把上一搭，“每回都问旧书店。”",
    "“问他找什么了吗？”",
    "“问了，他说找一本蓝布账。”老人眯起眼，“可我看你手里拿的，不像账本，倒像一张收据。”",
    "“收据能说明什么？”林砚把那张纸翻过来。",
    "“说明有人先你一步，把账记到了别人头上。”老人把麻绳往肩上一甩，“年轻人，旧街的雨夜，少打听。”",
    "林砚道了谢，绕了两条街才回到住处。",
    "路过钟楼时，他特意抬头看了一眼：钟面指针停在七点一刻，跟书店里的挂钟差着整整十分钟。",
    "这个细节让他心里一沉，脚步却没有停。",
    "街边杂货铺的收音机正在播寻物启事，说的是一批丢失的旧档案。",
    "播音员念到“旧街片区”四个字时，电流声突然大了，像是有人伸手拧动了旋钮。",
    "林砚没有凑近，只把外套领子竖起来，快步穿过马路。",
    "楼下修车摊已经收了，地上留着一摊黑亮的机油。",
    "他绕开油渍上楼，在拐角处停下，侧耳听了一会儿。",
    "楼道里只有水管滴水的声音，一声一声，敲得人心里发紧。",
    "进门后他先反锁房门，又搬了把椅子顶在门把下面。",
    "桌上还摊着昨晚报纸，头版标题写着旧街改造工程即将启动。",
    "报纸边角被人用圆珠笔画了个圈，圈里正是钟楼的位置。",
    "他翻开抽屉，找出放大镜，对着收据上的红章看了一遍。",
    "印章边缘有个细小的缺口，和街道办档案室常用的那枚章一模一样。",
    "林砚把放大镜放下，忽然想起书店老人推算盘时的动作。",
    "老人左手少了一截小指，推算盘却稳得出奇。",
    "这种老练不像普通店主，倒像常年跟单据账目打交道的人。",
    "他把几个疑问记在纸边，用箭头连起来，越看越觉得其中有问题。",
    "窗外的雨小了一些，远处传来货车倒车的提示音。",
    "林砚把窗帘拉开一条缝，看见楼下路口停着一辆没有牌照的面包车。",
    "车灯熄着，驾驶室里却有一点红光，像有人正低头看手机。",
    "他没有开灯，摸黑把账本编号抄进手机备忘录，又删掉原稿。",
    "做完这些，他把那张收据夹进旧字典的夹层，放回书架最上层。",
    "屋里的灯泡忽明忽暗，他把手心里的编号抄到纸上，又对照收据背面那几个模糊的字。",
    "抄到第三遍时，他终于确认自己没看错：编号的开头，对应的是三年前就注销的一批仓库。",
    "可那张收据上的日期，比旧街拆迁公告还早整整三年。",
    "“账不是这么算的。”他低声说。",
    "如果收据是真的，那么当年那批仓库的账，从一开始就有人动过手脚。",
    "林砚把纸折好，压在台灯底座下面，又从抽屉里翻出一张旧地图。",
    "地图上，旧街东头标着一个早已不存在的门牌号，旁边用铅笔画了个圈。",
    "他盯着那个圈看了很久，忽然听见楼道里传来脚步声。",
    "脚步很轻，却每一步都踩在同一个位置，像是有人故意数着台阶往上走。",
    "林砚关掉台灯，屋里顿时暗下来。",
    "窗外雨声正密，门缝底下却透进一线手电光，停在他家门口不动了。",
    "“谁？”他问。“送水的。”门外那人压低嗓音，“开门，查表。”",
    "林砚没有应声，只有一张对折的纸条从门缝底下塞进来。",
    "纸上写着一行字：“别查三号仓，除非你想知道老人是谁。”",
    "林砚捏着纸条，手心慢慢出了汗。",
    "他拨通楼下小卖部的电话：“今晚有人来找过我吗？”",
    "“有个穿灰夹克的，问你是不是住三楼。”",
    "“你怎么说的？”",
    "“我说你刚搬来，什么都没带。”",
    "他重新打开台灯，把那张纸和收据并排放在桌上。",
    "两行字迹的笔画走势几乎一模一样。",
    "就在这时，门外忽然响起三下敲门声。",
    "林砚没有动，只把收据翻到背面——铅笔写的一行小字露了出来：城西三号仓，别让周贺先找到。",
]


def chapter_text() -> str:
    return "\n\n".join(CHAPTER_PARAS)


def _beat_json() -> str:
    return json.dumps({
        "goal": "林砚在旧书店找到旧账本并甩开跟踪",
        "characters": ["林砚", "老人", "灰夹克男人"],
        "conflict": "周贺派来的人跟踪林砚",
        "emotion": "警觉", "intensity": 6, "is_climax": False,
        "cool_point_type": "越级反杀",
        "info_gap": "林砚记住了编号，跟踪者不知道",
        "pressure_release": "压3扬7",
        "must_happen": ["林砚在旧书店发现蓝布封皮旧账本", "林砚抄下账本编号并核对收据日期", "林砚从窄巷甩开灰夹克男人回到住处"],
        "must_not": ["不要写林砚受伤", "不要让老人说出账本来源"],
        "ends_at": "林砚回到住处，把抄下的编号摊在灯下核对",
        "must_cover_nodes": ["林砚发现旧账本并记下编号", "林砚在窄巷反杀甩开跟踪", "收据日期比拆迁公告早三年"],
        "forbidden_zones": ["系统提示音"],
        "hook_to_resolve": None, "hook_resolve_summary": None,
        "hook_to_plant": "编号对应的仓库",
        "ending_hook": "收据日期比拆迁公告早了三年",
        "scenes": [
            {"scene_no": 1, "goal": "林砚在旧书店发现旧账本并记下编号", "location": "旧书店",
             "characters": ["林砚", "老人"], "conflict": "老人试探来意", "transition": "林砚离开书店", "length": "500-600字"},
            {"scene_no": 2, "goal": "林砚在窄巷反杀甩开跟踪", "location": "旧街窄巷",
             "characters": ["林砚", "灰夹克男人"], "conflict": "跟踪者逼近", "transition": "林砚回到住处", "length": "500-600字"},
            {"scene_no": 3, "goal": "林砚回到住处核对编号和收据日期", "location": "住处",
             "characters": ["林砚"], "conflict": "发现日期异常", "transition": "留钩子", "length": "500-600字"},
        ],
        "self_check": {"ok": True, "issues": []},
    }, ensure_ascii=False)


def _postprocess_json() -> str:
    return json.dumps({
        "title": "旧账本的编号",
        "summary": "林砚在旧书店发现旧账本并记下编号，被陌生人跟踪后脱身。",
        "characters": [{"name": "林砚", "state_change": "拿到旧账本编号", "is_new": False, "emotion": "警觉", "archetype": "warrior"}],
        "events": [{"type": "discovery", "summary": "林砚在旧书店发现旧账本并记下编号", "location": "旧书店", "elapsed": "1小时", "characters": ["林砚"]}],
        "new_foreshadows": [], "resolved_foreshadows": [], "romance_changes": [],
        "world_extension": {"locations": ["旧书店"], "factions": [], "races": [], "items": ["旧账本"]},
        "protagonist_view": {"saw": "蓝布封皮旧账本", "heard": "钟楼钟声", "thoughts": "账目有问题", "feelings": "警觉", "new_knowledge": "编号与收据日期"},
        "emotion_intensity": 6, "review_score": 8, "critical": [],
        "must_cover_check": {"covered": ["发现旧账本并记下编号"], "missing": []},
        "forbidden_check": {"found": []},
        "scores": {k: 8 for k in ["satisfaction", "pacing", "hook_strength", "characterization",
                                  "conflict_escalation", "ai_tone", "consistency", "show_dont_tell", "genre_consistency"]},
        "overall_score": 8, "next_chapter_hint": "林砚去查编号对应的仓库。",
        "reader": {"hook": 8, "payoff": 7, "desire": 8, "scene_flow": 8, "conflict_resolution": 7,
                   "coherence": 8, "prose": 8, "continuity": 8, "contradiction": False,
                   "worst_quote": "", "note": "节奏稳"},
        "fact_contradictions": [],
    }, ensure_ascii=False)


def mock_reply(messages: list) -> str:
    """按提示词特征返回确定性模型输出；覆盖引擎主链路会走到的各类请求。"""
    sys = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system")
    usr = "\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    text = sys + "\n" + usr

    if "你是顶级网文导演" in usr:
        return _beat_json()
    if "你是网文责编，开写前检查" in usr:
        return json.dumps({"ok": True, "issues": []}, ensure_ascii=False)
    if "只判断“这一章正文应该在第几段收尾”" in usr:
        n = len(re.findall(r"^\[\d+\] ", usr, re.M))
        return json.dumps({"cut_after": n, "reason": "最后一段停在落点"}, ensure_ascii=False)
    if "对话戏明显偏少" in usr:
        ids = [int(x) for x in re.findall(r"^(\d+)｜", usr, re.M)]
        after = ids[0] if ids else -1
        return json.dumps({"after_para": after, "paras": [
            "“你确定这本账是真的？”林砚问。",
            "“真假不重要。”老人说。",
            "“那什么重要？”",
            "“记住编号的人。”",
        ]}, ensure_ascii=False)
    if "只输出一个4到8个汉字的标题" in text or "生成一个4-8字的网文标题" in text:
        return "旧账本的编号"
    if "你是网文编辑+数据提取员+审计员" in usr:
        return _postprocess_json()
    if "你是小说场记兼连贯性校对员" in usr:
        return json.dumps({"state_problems": [], "continuity_problems": [], "ledger": {}, "new_props": []}, ensure_ascii=False)
    if "你是小说故事线管理员" in usr:
        return json.dumps({"facts": [], "relationships": [], "timeline": []}, ensure_ascii=False)
    if "你是网文审稿编辑" in usr:
        return json.dumps({"summary": "林砚拿到旧账本编号", "critical": [], "warnings": [],
                           "ooc_issues": [], "pacing_score": 8, "has_climax": False}, ensure_ascii=False)
    if "只做一次批量局部修改" in usr or "只做局部文字修改" in usr:
        return json.dumps({"paras": []}, ensure_ascii=False)
    if "只把指定的一段写厚" in sys:
        return "林砚把账本翻到下一页，纸页边缘留着一道旧折痕，折痕里夹着半粒干掉的红印泥。"
    if "你是网文写手" in sys or "你是网文作者" in sys:
        return chapter_text()
    if "JSON" in text or "json" in text:
        return "{}"
    return chapter_text()


class MockResponse:
    def __init__(self, content: str = "", stream: bool = False, status_code: int = 200):
        self.status_code = status_code
        self._content = content
        self._stream = stream

    def json(self):
        return {
            "choices": [{"message": {"content": self._content}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
        }

    def raise_for_status(self):
        return None

    def close(self):
        return None

    def iter_lines(self):
        text = self._content
        chunks = [text[i:i + 180] for i in range(0, len(text), 180)] or [""]
        for ch in chunks:
            yield ("data: " + json.dumps({"choices": [{"delta": {"content": ch}}]}, ensure_ascii=False)).encode("utf-8")
        yield ("data: " + json.dumps({
            "choices": [],
            "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
        })).encode("utf-8")
        yield b"data: [DONE]"


class MockSession:
    """替换 llm._session() 的请求会话：不联网，记录每次请求。"""

    def __init__(self):
        self.calls: list[dict] = []

    def post(self, url, headers=None, json=None, timeout=None, stream=False):
        payload = json or {}
        msgs = payload.get("messages") or []
        content = mock_reply(msgs)
        sys_txt = next((str(m.get("content") or "") for m in msgs if m.get("role") == "system"), "")
        usr_txt = next((str(m.get("content") or "") for m in msgs if m.get("role") == "user"), "")
        self.calls.append({
            "url": str(url),
            "stream": bool(stream),
            "sys": sys_txt[:80],
            "user": usr_txt[:80],
            "chars": len(content),
        })
        return MockResponse(content, stream=stream)


class MockLLM:
    """上下文管理器：只在 llm 客户端边界替换网络调用，不改业务模块。"""

    def __init__(self):
        self.session = MockSession()
        self._saved = {}

    def __enter__(self):
        self._saved = {
            "_session": llm._session,
            "_load_keys": llm._load_keys,
            "_provider_ok": llm._provider_ok,
            "_record_success": llm._record_success,
            "_record_failure": llm._record_failure,
        }
        llm._session = lambda: self.session
        llm._load_keys = lambda: {"BASE_URL1": "http://mock.local/v1", "MODEL1": "mock-model", "API_KEY1": "mock-key"}
        llm._provider_ok = lambda name: True
        llm._record_success = lambda name: None
        llm._record_failure = lambda name, unreachable=False: None
        return self

    def __exit__(self, exc_type, exc, tb):
        for k, v in self._saved.items():
            if v is not None:
                setattr(llm, k, v)
        return False

    @property
    def calls(self):
        return self.session.calls


def run_mock_chain(root=None, name: str = "mock_quality", chapters: int = 1) -> dict:
    """在隔离目录里跑通「规划→写作→审核→修复/闸门→Truth→备份→导出」整条链路。

    返回报告、事件与调用记录；不写入真实 projects/ 目录。
    """
    import config
    from database import crud
    from engine import engine as eng, production_report, truth_diff
    from engine.truth import TruthFile
    from engine.truth_store import load as load_truth

    own_tmp = root is None
    root_path = Path(root or tempfile.mkdtemp(prefix="pomelo_mock_quality_"))
    old_projects = config.PROJECTS_DIR
    try:
        config.PROJECTS_DIR = root_path
        pdir = root_path / name
        for d in (pdir / "正文", pdir / "设定集", pdir / "story" / "state"):
            d.mkdir(parents=True, exist_ok=True)
        db = pdir / "story.db"
        crud.init_db(db)
        conn = crud.get_conn(db)
        try:
            conn.execute(
                "INSERT OR REPLACE INTO progress (id,current_chapter,total_chapters,status,current_step,retry_count,last_error) "
                "VALUES (1,0,?,'idle','',0,'')", (max(1, int(chapters)),)
            )
            conn.commit()
        finally:
            conn.close()
        tf = TruthFile(pdir)
        tf.set_canon({
            "title": "测试书", "genre": "都市重生智斗", "style": "冷峻克制",
            "protagonist": "林砚", "protagonist_name": "林砚",
            "world": "现代都市旧城区，旧书店与钟楼隔街相望，旧街正在等待拆迁改造，街坊们各自守着旧账本与旧门牌。",
            "outline": "林砚在旧书店发现带编号的旧账本，查清旧街拆迁背后的账目问题。",
            "power_system": "", "gold_finger": "记忆里的旧账本", "villain": "周贺",
            "words_per": 1800, "words_min": "1620", "words_max": "1980",
            "chapter_outline": ["第1章：林砚在旧书店发现带编号的旧账本，被周贺的人盯上，他抄下编号离开。"],
            "engine_toggles": {
                "deep_audit": False, "reader_review": False, "roleplay": False,
                "auto_patrol": False, "truth_confirm": False, "auto_repair": False,
            },
        })
        events: list[dict] = []
        with MockLLM() as mock:
            eng.run_engine(name, max(1, int(chapters)), on_event=lambda e: events.append(dict(e)))
            calls = list(mock.calls)

        conn = crud.get_conn(db)
        try:
            progress = crud.get_progress(conn) or {}
            ch_rows = [dict(r) for r in conn.execute(
                "SELECT chapter,title,word_count,review_score FROM chapters ORDER BY chapter"
            ).fetchall()]
            tok_rows = [dict(r) for r in conn.execute(
                "SELECT chapter,total_tokens,calls,estimated_calls FROM token_usage ORDER BY chapter"
            ).fetchall()]
        finally:
            conn.close()

        report = production_report.build(pdir, 1)
        diff = truth_diff.load_latest(pdir)
        truth = load_truth(pdir)
        backup_meta = pdir / "备份" / "restore_latest" / "meta.json"
        export_txt = pdir / "导出" / "测试书.txt"
        ok = (str(progress.get("status") or "") == "completed"
              and len(ch_rows) >= 1 and (report is not None)
              and bool(diff) and backup_meta.exists())
        return {
            "ok": bool(ok),
            "name": name,
            "root": str(pdir),
            "progress": progress,
            "chapters": ch_rows,
            "tokens": tok_rows,
            "calls": calls,
            "call_count": len(calls),
            "report": report,
            "truth_diff": diff,
            "truth_characters": len((truth.get("characters") or {})),
            "truth_facts": len((truth.get("facts") or [])),
            "backup_latest": backup_meta.exists(),
            "export_exists": export_txt.exists(),
            "events": events,
            "temp_owned": own_tmp,
        }
    finally:
        config.PROJECTS_DIR = old_projects
