# -*- coding: utf-8 -*-
"""读者成品质量链路：场景去重/场景前文台账/责编精修/句级重复闸门/读者8维。"""
from engine import director, writer, final_gate as fg, acceptance


def test_dedup_scenes_merges_same_event():
    scenes = [
        {"scene_no": 1, "goal": "李响敲门提出修收音机换工业券", "characters": ["李响", "队长"], "transition": "队长半信半疑"},
        {"scene_no": 2, "goal": "李响拆机修好收音机，队长态度转变", "characters": ["李响", "队长"], "transition": "谈到报酬"},
        {"scene_no": 3, "goal": "供销社主任宣布下个月要搞一场技术比武", "characters": ["李响", "刘胖子"], "transition": "刘胖子离开"},
        {"scene_no": 4, "goal": "供销社主任宣布下个月举办技术比武，让李响参加", "characters": ["李响", "刘胖子", "村民"], "transition": "李响接下挑战"},
    ]
    out = director._dedup_scenes(scenes)
    assert len(out) == 3
    assert [s["scene_no"] for s in out] == [1, 2, 3]
    assert "村民" in out[-1]["characters"]


def test_scene_prompt_and_done_block_guard_repetition():
    sysp = writer._scene_sys_prompt("", "", False)
    assert "SCENE_RULES" not in sysp
    assert "12–30" in sysp and "称谓" in sysp and "不许再写一遍" in sysp
    b = writer._scene_brief("任务单", {"goal": "新目标"}, 2, 4, 300, 500, "上一场结尾。",
                            "章末停在这", done_block="1. 已写目标：旧目标；停在这里：旧结尾")
    assert "前面已经写完的剧情" in b and "旧目标" in b and "绝对不许再演一遍" in b


def test_line_edit_prompt_keeps_plot_and_asks_fix(monkeypatch):
    captured = {}
    def fake_chat(**kw):
        captured["msgs"] = kw.get("messages")
        return "修正后的正文" * 200
    monkeypatch.setattr(writer, "chat", fake_chat)
    out = writer.line_edit_chapter("原文" * 300, "第3段重复宣布了两次技术比武，删掉一次",
                                   brief="设定", words_min=1800, words_max=2200)
    p = captured["msgs"][1]["content"]
    assert "只修上面指出的问题" in p and "删掉一次" in p
    assert "1800-2200" in p
    assert out.startswith("修正后的正文")


def test_sentence_duplicate_gate_blocks_same_announcement_twice():
    text = ("刘胖子把票子拍在桌上，说下个月供销社要搞一场技术比武，让李响一定参加。\n\n"
            "李响没接话，低头擦着烙铁。\n\n"
            "刘胖子又说下个月供销社要搞一场技术比武，让李响必须来参加。")
    r = fg.check(text)
    assert not r["ok"] and any("句子重复" in p for p in r["problems"])


def test_structure_problems_flags_reader_quality_dims():
    acc = {"dims": [
        {"key": "coherence", "label": "事件因果是否讲得通", "ok": False, "value": 3.0},
        {"key": "continuity", "label": "称谓/地点是否一致", "ok": False, "value": 6.0},
        {"key": "prose", "label": "语言是否干净顺口", "ok": False, "value": 4.0},
    ]}
    sp = fg.structure_problems(acc)
    assert len(sp) == 1 and any("事件因果" in x for x in sp)
    # 单个 4.0 小问题不再一票否决；三个 4.0 累计缺口≥3 才拒收
    mild = {"dims": [{"key": "coherence", "label": "因果", "value": 4.0},
                     {"key": "prose", "label": "语言", "value": 4.5}]}
    assert fg.structure_problems(mild) == []
    many = {"dims": [{"key": "coherence", "label": "因果", "value": 4.0},
                     {"key": "prose", "label": "语言", "value": 4.0},
                     {"key": "continuity", "label": "一致", "value": 4.0}]}
    assert fg.structure_problems(many) and "缺口" in fg.structure_problems(many)[0]


def test_reader_model_returns_8_dims_and_worst_quote(monkeypatch):
    import json
    import engine.llm as llm
    payload = {"hook": 7, "payoff": 7, "desire": 7, "scene_flow": 7, "conflict_resolution": 7,
               "coherence": 4, "prose": 5, "continuity": 4.5,
               "worst_quote": "下个月，供销社要搞一场技术比武。", "note": "同一件事说了两遍"}
    monkeypatch.setattr(llm, "chat", lambda **kw: json.dumps(payload, ensure_ascii=False))
    r = acceptance.llm_check("正文" * 100, "梗概", 1)
    keys = {d["key"] for d in r["dims"]}
    assert {"coherence", "prose", "continuity"}.issubset(keys)
    assert r["worst_quote"] == payload["worst_quote"]
    assert r["score"] == 5  # 8 项里 3 项低于 5.5


def test_scene_ends_at_not_cut_mid_sentence(monkeypatch):
    """章末要求超过80字时不能硬切在半个分句上，否则模型会照着半句停笔。"""
    long_end = ("李响用工业券换来的电阻在掌心发出微温，他抬头看向村口那条通往集市的黄土路，"
                "第一辆满载的牛车正扬起尘土驶出村子，广播里正播着关于“集市开放”的只言片语，"
                "而李响知道，真正的战场才刚刚开始。")
    brief = "任务单\n章末停在哪：" + long_end
    seen = []
    def fake_chat(**kw):
        seen.append(kw["messages"][1]["content"])
        return "他攥紧票子，转身关上门。"
    monkeypatch.setattr(writer, "chat", fake_chat)
    scenes = [{"goal": f"目标{i}"} for i in range(4)]
    writer._write_by_scenes(brief, scenes, 1800, 2200)
    assert seen and "真正的战场才刚刚开始" in seen[-1]


def test_ensure_beats_covered_prepends_missing_opening_beat():
    """验证本13实测：场景表漏掉第1条必发生节点，正文直接从队长家写起被判缺节点。"""
    beat = {
        "goal": "修收音机换工业券",
        "characters": ["李响", "刘大柱", "刘大柱之妻"],
        "conflict": "缺衣少食",
        "must_happen": [
            "李响在破旧的土屋中醒来，确认重生至1977年，立刻清点仅有的一把螺丝刀和半块干硬的窝头，确立用手艺换饭吃的底线。",
            "李响敲开队长刘大柱家门，被嘲讽修不好破烂，指出故障在第二中周线圈和C4电容，提出修好换工业券。",
            "李响十分钟修好收音机，刘大柱被迫认输交出压炕席下的工业券。",
        ],
    }
    scenes = [
        {"scene_no": 1, "goal": "展示收音机故障现状，李响主动提出修理。", "conflict": "刘大柱态度冷淡"},
        {"scene_no": 2, "goal": "李响用前世电路知识定位并修复收音机故障。", "conflict": "被质疑"},
        {"scene_no": 3, "goal": "李响以修好收音机为筹码换工业券，刘大柱不情愿地答应。", "conflict": "压价"},
        {"scene_no": 4, "goal": "刘大柱在巷口散布李响有后台的谣言。", "conflict": "嫉妒"},
    ]
    out = director._ensure_beats_covered(scenes, beat)
    assert len(out) == 5
    assert "土屋" in out[0]["goal"] and "1977" in out[0]["goal"]
    assert [s["scene_no"] for s in out] == [1, 2, 3, 4, 5]
    assert "巷口" in out[-1]["goal"]


def test_scene_prompt_carries_must_happen_and_cast(monkeypatch):
    seen = {}
    def fake_chat(**kw):
        seen["p"] = kw["messages"][-1]["content"]
        return '[{"scene_no":1,"goal":"李响在土屋醒来确认重生","location":"土屋","characters":["李响"]},' \
               '{"scene_no":2,"goal":"李响指出第二中周线圈故障提出换工业券","location":"队长家","characters":["李响","刘大柱"]},' \
               '{"scene_no":3,"goal":"十分钟修好收音机刘大柱交出工业券","location":"队长家","characters":["李响","刘大柱"]}]'
    monkeypatch.setattr(director, "chat", fake_chat)
    beat = {"goal": "修收音机换工业券", "characters": ["李响", "刘大柱"],
            "must_happen": ["李响在土屋醒来，确认重生至1977年。",
                            "李响指出第二中周线圈故障，提出换工业券。",
                            "李响十分钟修好收音机，刘大柱交出工业券。"],
            "must_not": ["不要写系统面板"]}
    out = director.generate_scenes(beat)
    assert "必发生节点" in seen["p"] and "土屋醒来" in seen["p"] and "不要写系统面板" in seen["p"]
    assert "不许加有名有姓的新角色" in seen["p"]
    assert len(out) == 3
    assert any("土屋" in s["goal"] for s in out)


def test_line_edit_prompt_includes_beat_nodes_and_cast(monkeypatch):
    captured = {}
    def fake_chat(**kw):
        captured["msgs"] = kw.get("messages")
        return "修正后的正文" * 200
    monkeypatch.setattr(writer, "chat", fake_chat)
    beat = {"must_happen": ["李响在破旧土屋醒来确认重生1977年", "修好收音机换工业券"],
            "characters": ["李响", "刘大柱"], "must_not": ["不要系统面板"],
            "ends_at": "李响攥着工业券听见刘大柱说他‘有背景’"}
    writer.line_edit_chapter("原文" * 300, "缺开篇节点", brief="设定", words_min=1800,
                             words_max=2200, beat=beat)
    p = captured["msgs"][1]["content"]
    assert "必须保留的情节节点" in p and "土屋醒来" in p and "修好收音机换工业券" in p
    assert "只许出现的人物" in p and "李响、刘大柱" in p and "不给名字" in p
    assert "不要系统面板" in p
    assert "开篇、必发生节点或结尾整段删掉" in p


def test_critics_prompt_checks_must_nodes_cast_and_attribution(monkeypatch):
    captured = {}
    def fake_chat(**kw):
        captured["p"] = kw["messages"][-1]["content"]
        return '{"verdict":"revise","top_issues":["缺第1条必发生节点：土屋醒来"],"logic_issues":[]}'
    monkeypatch.setattr("engine.critics.chat", fake_chat)
    beat = {"goal": "修收音机换工业券", "characters": ["李响", "刘大柱"],
            "must_happen": ["李响在土屋醒来确认重生1977年"], "must_not": ["不要写系统面板"],
            "ends_at": "李响攥着券子"}
    out = __import__("engine.critics", fromlist=["collective_review"]).collective_review("正文", beat, "")
    p = captured["p"]
    assert "土屋醒来确认重生" in p and "李响、刘大柱" in p and "不要写系统面板" in p
    assert "缺任何一条" in p and "名单外有名有姓" in p and "归属矛盾" in p
    assert out["verdict"] == "revise"


def test_final_gate_rejects_missing_must_node_and_forbidden():
    text = "李响走进队长家堂屋，三下五除二修好了收音机。\n\n“票子拿来。”他伸手。"
    r = fg.check(text, 0, 0, missing_nodes=["李响在土屋醒来，确认重生至1977年"])
    assert not r["ok"] and any("缺少任务单必写节点" in p for p in r["problems"])
    r2 = fg.check(text, 0, 0, forbidden_found=["出现了系统面板"])
    assert not r2["ok"] and any("出现任务单禁写内容" in p for p in r2["problems"])


def test_next_scene_sees_previous_scene_body_for_continuity(monkeypatch):
    """验证本13实测：只给上一场尾巴220字，下一场把收音机/电容写丢或凭空出现。"""
    seen = []
    def fake_chat(**kw):
        seen.append(kw["messages"][1]["content"])
        if len(seen) == 1:
            return "李响把收音机搬到堂屋桌上，从工具包里掏出螺丝刀。" + "他拧开背板。" * 60 + "赵队长站在门边盯着。"
        return "李响拧下最后一颗螺丝，收音机响了。"
    monkeypatch.setattr(writer, "chat", fake_chat)
    scenes = [{"goal": "诊断故障", "characters": ["李响"]}, {"goal": "修好收音机", "characters": ["李响"]}]
    writer._write_by_scenes("任务单\n章末停在哪：收音机响了", scenes, 1800, 2200)
    p2 = seen[1]
    assert "上一场景正文" in p2 and "收音机搬到堂屋桌上" in p2
    assert "不许本场凭空换地方" in p2


def test_audit_beat_consistency_flags_contradictory_owner(monkeypatch):
    seen = {}
    def fake_chat(**kw):
        seen["p"] = kw["messages"][-1]["content"]
        return '{"ok": false, "issues": ["must_happen 写李响拿到工业券，ends_at 却写赵大柱捏着券走出土屋"]}'
    monkeypatch.setattr(director, "chat", fake_chat)
    beat = {"goal": "修收音机换券", "characters": ["李响", "赵大柱"],
            "must_happen": ["李响修好收音机", "李响拿到工业券"],
            "must_not": ["不要出现系统面板"],
            "ends_at": "赵大柱捏着那张工业券走出土屋"}
    r = director.audit_beat_consistency(beat)
    assert r["ok"] is False and "李响拿到工业券" in r["issues"][0]
    assert "只检查这6类硬矛盾" in seen["p"] and "李响、赵大柱" in seen["p"]
    assert "ends_at" in seen["p"] and "关键物品/胜负归属" in seen["p"]


def test_fix_name_typos_repairs_protagonist_corruption_but_keeps_real_cast():
    from engine import rewrite
    canon = {"protagonist_name": "李响", "characters": []}
    beat = {"characters": ["李响", "赵大柱"]}
    out = rewrite.fix_name_typos("李响亮出工业券，李亮亮出那张券，李想站在门口。", canon, beat)
    assert "李亮亮出" not in out and "李想站在门口" not in out
    assert out.count("李响") == 3
    # 真有人物叫李亮时不动
    beat2 = {"characters": ["李响", "李亮"]}
    src = "李亮亮出账本。"
    assert rewrite.fix_name_typos(src, canon, beat2) == src
    # 非两字主角名不碰
    assert rewrite.fix_name_typos("李亮", {"protagonist_name": "李向阳"}) == "李亮"


def test_simplify_beat_caps_nodes_cast_and_keeps_ending_consistent(monkeypatch):
    def fake_chat(**kw):
        p = kw["messages"][-1]["content"]
        assert "先受压、再翻盘" in p and "must_happen 只保留 2 条" in p and "直接、当场见效" in p
        return ('{"goal":"集市当众修好收音机拿到高频头","characters":["李响","赵大柱","老王"],'
                '"conflict":"赵大柱当众逼债","emotion":"爽","intensity":8,"is_climax":true,'
                '"cool_point_type":"打脸权威","info_gap":"","pressure_release":"压3扬7",'
                '"must_happen":["李响当众修好收音机","赵大柱认账交出高频头"],'
                '"must_not":["不要写围观群众起哄"],'
                '"ends_at":"赵大柱把高频头放在摊上，李响伸手按住，围观的人都不说话",'
                '"forbidden_zones":["系统"],"ending_hook":"下一场技术比武"}')
    monkeypatch.setattr(director, "chat", fake_chat)
    monkeypatch.setattr(director, "generate_scenes", lambda b: [{"scene_no": 1, "goal": b["goal"]}])
    old = {"goal": "旧目标", "characters": ["李响", "赵大柱", "老王", "刘德发", "群众甲"],
           "must_happen": ["一", "二", "三", "四"], "ends_at": "旧结尾", "must_not": ["甲", "乙"]}
    out = director.simplify_beat(2, old, {"words_per": 2000}, "结构项不及格")
    assert len(out["must_happen"]) == 2
    assert len(out["characters"]) == 3
    assert out["ends_at"].startswith("赵大柱认账交出高频头")
    assert len(out["scenes"]) == 2 and out["word_target"] == [1800, 2200]
    assert out["scenes"][0]["goal"] == out["must_happen"][0] and out["scenes"][1]["goal"] == out["must_happen"][1]
    assert len(out["scenes"]) <= 2  # 简化版固定 2 场，减少接缝丢状态
    # 简化单丢弃旧钩子，结尾不再引出新人物/新物件的新戏
    assert out["ending_hook"] == out["ends_at"] and out.get("hook_to_plant") is None
    assert any("主冲突解决后" in x for x in out["must_not"])


def test_final_gate_rejects_stray_english_token():
    from engine import final_gate
    txt = "\n\n".join(["李响把收音机接上电，喇叭里响起京剧。"] * 6
                      + ["赵大柱脸色变了，退到门口 step 一声。"] * 2)
    r = final_gate.check(txt)
    assert any("英文" in p for p in r["problems"])


def test_plan_store_force_overwrites_rejected_plan_for_simplified_version(tmp_path):
    from engine import plan_store
    proj = tmp_path
    old = {"goal": "旧任务", "must_happen": ["一", "二", "三"], "ends_at": "旧结尾",
           "characters": ["李响", "赵大柱"]}
    plan_store.save_plan(proj, 2, old)
    new = {"goal": "简化任务", "must_happen": ["一", "二"], "ends_at": "新结尾",
           "characters": ["李响", "赵大柱"]}
    got = plan_store.ensure_plan(proj, 2, new, 1900, 2100, force=True)
    assert got["goal"] == "简化任务" and plan_store.get_plan(proj, 2)["goal"] == "简化任务"
    # 不 force 时仍复用旧任务单
    got2 = plan_store.ensure_plan(proj, 2, {"goal": "另一版", "must_happen": ["一", "二"],
                                            "ends_at": "x", "characters": ["李响"]})
    assert got2["goal"] == "简化任务"
    # 上一轮三次没过质检的任务单会被标 failed，续跑必须换新单，不能复用坏单
    plan_store.mark_status(proj, 2, "failed")
    got3 = plan_store.ensure_plan(proj, 2, {"goal": "重规划任务", "must_happen": ["一", "二"],
                                            "ends_at": "新结尾", "characters": ["李响"]})
    assert got3["goal"] == "重规划任务" and plan_store.get_plan(proj, 2)["status"] == "planned"


def test_forbidden_found_is_verified_against_draft_text():
    from engine import postprocess
    f = postprocess._forbidden_actually_in_text
    body = "屋里只有李响和赵大柱两个人，桌上放着收音机。"
    assert f("无围观群众反应", body) is False
    assert f("无系统提示音", body) is False
    assert f("无赵大媳妇出场", body) is False  # 不能因为正文有“赵大柱”就误判“赵大媳妇”
    assert f("系统提示音", body + "脑子里叮的一声响起系统提示音") is True
    assert f("围观群众反应", body + "围观群众纷纷叫好") is True
    assert f("赵大媳妇", body + "赵大媳妇掀帘进来") is True


def test_scene_range_calibrated_for_flash_overwrite_and_scene_compress(monkeypatch):
    lo, hi = writer._scene_range(1800, 2200, 4)
    # 4 场时每场明面要求不能超过 260 字（否则按 2.5 倍超写会拼出 3000+）
    assert 120 <= lo < hi <= 260
    monkeypatch.setattr(writer, "chat", lambda **kw: "压缩后的场景正文。")
    out = writer._compress_scene("长" * 900, 500)
    assert out == "压缩后的场景正文。"
    # 重复标点：确定性修掉，闸门也拒收漏网
    from engine import rewrite, final_gate
    assert rewrite.fix_punct("他收二斤粮票，，转身就走。。") == "他收二斤粮票，转身就走。"
    r = final_gate.check("他收二斤粮票，，转身就走。")
    assert any("标点重复" in p for p in r["problems"])


def test_state_ledger_catches_prop_and_presence_contradictions(monkeypatch):
    from engine import state_ledger
    # 肉票已从赵大柱转给李响，后文又写赵大柱捏着肉票 → 必须报矛盾
    bad = {"props": ["肉票"],
           "prop_events": [
               {"para": 5, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "李响"},
               {"para": 9, "prop": "肉票", "action": "hold", "person": "赵大柱"}],
           "presence_events": []}
    probs = state_ledger.validate_ledger(bad)
    assert any("肉票" in p and "赵大柱" in p and "李响" in p for p in probs)
    # 正常转手后由李响持有不报
    ok = {"props": ["肉票"],
          "prop_events": [
              {"para": 5, "prop": "肉票", "action": "transfer", "from": "赵大柱", "to": "李响"},
              {"para": 7, "prop": "肉票", "action": "hold", "person": "李响"}],
          "presence_events": []}
    assert state_ledger.validate_ledger(ok) == []
    # 模型把“柜台”当持有人时，后面苏晴从柜台拿出布票交给周砚，不能误报成“在柜台手里”
    place = {"props": ["布票"],
             "prop_events": [
                 {"para": 3, "prop": "布票", "action": "hold", "person": "柜台"},
                 {"para": 17, "prop": "布票", "action": "transfer", "from": "苏晴", "to": "周砚"},
                 {"para": 19, "prop": "布票", "action": "hold", "person": "周砚"}],
             "presence_events": []}
    assert state_ledger.validate_ledger(place) == []
    # 模型把首段“还没有人持有”记成「无」，不能让后文第一次转手被判成“从无手里凭空转出”
    unknown = {"props": ["上海牌手表"],
               "prop_events": [
                   {"para": 1, "prop": "上海牌手表", "action": "hold", "person": "无"},
                   {"para": 36, "prop": "上海牌手表", "action": "transfer", "from": "林川", "to": "沈月"}],
               "presence_events": []}
    assert state_ledger.validate_ledger(unknown) == []
    # 账本漏记“夺回”时，原文这一句明确写了夺回，不能误判成沈月凭空持有
    snatch = {"props": ["上海牌手表"],
              "prop_events": [
                  {"para": 1, "prop": "上海牌手表", "action": "transfer", "from": "沈月", "to": "林川"},
                  {"para": 2, "prop": "上海牌手表", "action": "hold", "person": "沈月"}],
              "presence_events": []}
    text = "前文内容。\n沈月一把夺回上海牌手表，攥在手里。"
    assert state_ledger.validate_ledger(snatch, text) == []
    # 明确离场后又直接动作、没有重新进场 → 必须报矛盾
    gone = {"prop_events": [],
            "presence_events": [{"para": 10, "person": "赵大柱", "action": "exit"},
                                {"para": 12, "person": "赵大柱", "action": "act"}]}
    assert any("离场" in p and "赵大柱" in p for p in state_ledger.validate_ledger(gone))
    back = {"prop_events": [],
            "presence_events": [{"para": 10, "person": "赵大柱", "action": "exit"},
                                {"para": 11, "person": "赵大柱", "action": "enter"},
                                {"para": 12, "person": "赵大柱", "action": "act"}]}
    assert state_ledger.validate_ledger(back) == []
    # 模型返回 JSON 时 check_chapter 串起来能报问题
    import json as _json
    monkeypatch.setattr(state_ledger, "chat", lambda **kw: _json.dumps(bad, ensure_ascii=False))
    res = state_ledger.check_chapter("第5段内容。\n第9段内容。", {"protagonist_name": "李响"},
                                     {"characters": ["李响", "赵大柱"], "goal": "拿到肉票"})
    assert res["ok"] is False and res["problems"]


def test_reader_explicit_contradiction_is_hard_reject():
    from engine import final_gate
    acc = {"contradiction": True, "dims": [], "model_note": "赵大柱又把肉票拿回去了", "worst_quote": ""}
    assert final_gate.structure_problems(acc)
    # 物理/常识挑刺被模型误填成 contradiction=true，但没指向归属/进退场/时间地点 → 不按硬矛盾拒收
    acc_minor = {"contradiction": True, "dims": [],
                 "model_note": "逻辑硬伤：放大镜不可能既挂在胸前又能顺手挂在挂钩上", "worst_quote": ""}
    assert final_gate.structure_problems(acc_minor) == []
    # 模型没填 contradiction，但 continuity 5.0 且挑刺点了“前文”
    acc2 = {"dims": [{"key": "continuity", "label": "前后一致", "value": 5.0}],
            "model_note": "前文赵大柱把肉票扔给了李响，结尾又在他手里", "worst_quote": ""}
    assert final_gate.structure_problems(acc2)
