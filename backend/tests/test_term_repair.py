# -*- coding: utf-8 -*-
"""后处理提取全空重试（局部修复合并逻辑已迁移到 test_chapter_pipeline.py）。"""
import json
from engine import postprocess


def test_retry_empty_extraction_recovers_people_and_events(monkeypatch):
    def fake_chat(messages, **kw):
        return json.dumps({
            "characters": [{"name": "林川", "state_change": "修好手表", "is_new": False,
                            "emotion": "冷静", "archetype": "sage"}],
            "events": [{"type": "discovery", "summary": "林川拆表发现游丝缠结", "location": "钟表铺",
                        "elapsed": "半小时", "characters": ["林川", "沈月"]}],
            "new_foreshadows": [], "resolved_foreshadows": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(postprocess, "chat", fake_chat)
    r = postprocess._retry_empty_extraction("林川坐在柜台前，拿起镊子拨开缠死的游丝。" * 20)
    assert r["characters"][0]["name"] == "林川"
    assert r["events"][0]["summary"].startswith("林川拆表")