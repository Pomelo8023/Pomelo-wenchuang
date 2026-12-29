# -*- coding: utf-8 -*-
"""产物规则与正文净化的回归测试（对应第16章暴露的三类问题）"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import prose_rules
from engine.text_sanitize import sanitize, has_leak


LEAK_CHAPTER = """苏牧立于祭坛前，火光映着他手中的青铜箭簇。

**场景2·锁定叛徒猎手，展示苏牧的算计布局。同时让叛徒在不知情的情况下藏匿燧石伏笔。**

狩猎营地暗角，苏牧手持布满裂纹的黑陶罐，指尖轻敲边缘。

字数：1700-1900
"""

CLASSICAL_CHAPTER = """苏牧立于祭坛前，火光映着他手中的青铜箭簇。箭尖非铸造圆头，乃后期打磨的尖锥，专为穿透新式藤甲改制。
阿公浑浊的眼球剧烈收缩。声音干涩：“你一个后生懂什么兵法？”
苏牧起身。举至火光下。动作优雅如鉴瓷。此乃天意。遂行。亦无人可阻。
"""

GOOD_CHAPTER = """苏牧把最后一根箭杆在膝盖上捋直，箭羽有点歪，他用指甲一点点刮平，火塘里的柴塌了半边，他顺手把陶罐往火边挪了挪，罐底裂了一道缝，得换个新的了。
“今晚谁守夜？”他问得不急，手里还在摆弄那根箭杆。
阿公把手在皮甲上蹭了蹭，蹭掉一层看不见的灰，才慢吞吞地开口，说北坡的狼最近叫得少了，少了就不正常，明天得有人去看。他说这话的时候眼睛没看苏牧，看的是火。
苏牧点点头，把箭杆插进腰后的草绳里，站起来的时候膝盖“咔”了一声。他没接话，先把火塘边那块被踩松的石头踩实了，才转身去拿自己的矛。
"""


def test_sanitize_removes_scene_marker():
    r = sanitize(LEAK_CHAPTER)
    assert r["changed"] is True
    assert "场景2" not in r["text"]
    assert "字数：1700" not in r["text"]
    assert "苏牧立于祭坛前" in r["text"]
    assert has_leak(LEAK_CHAPTER) is True
    assert has_leak(r["text"]) is False


def test_sanitize_keeps_normal_prose():
    r = sanitize(GOOD_CHAPTER)
    assert r["changed"] is False
    assert r["text"].strip() == GOOD_CHAPTER.strip()


def test_audit_flags_classical_and_staccato():
    r = prose_rules.audit(CLASSICAL_CHAPTER)
    keys = {i["key"] for i in r["issues"]}
    assert "classical" in keys
    assert "staccato" in keys
    assert r["ok"] is False


def test_audit_flags_format_leak():
    r = prose_rules.audit(LEAK_CHAPTER)
    assert "format_leak" in {i["key"] for i in r["issues"]}


def test_audit_passes_hand_written_sample():
    r = prose_rules.audit(GOOD_CHAPTER)
    assert r["avg_sent"] >= 11
    assert "format_leak" not in {i["key"] for i in r["issues"]}


def test_rules_text_covers_key_constraints():
    txt = prose_rules.PROSE_RULES
    for kw in ("12–30", "禁止", "生活毛边", "场景1", "新人物"):
        assert kw in txt


def test_writer_prompt_injects_rules_and_drops_staccato_rule(monkeypatch):
    import engine.writer as w
    captured = {}

    def fake_chat(messages=None, **kw):
        captured["sys"] = messages[0]["content"]
        return "正文"

    monkeypatch.setattr(w, "chat", fake_chat)
    w.write_chapter("测试任务书", words_per=2000, chapter=3)
    s = captured["sys"]
    assert "【产物规格" in s
    assert "12–30" in s
    assert "长句拆成3-7字短句" not in s
