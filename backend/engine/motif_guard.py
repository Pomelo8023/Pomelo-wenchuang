# -*- coding: utf-8 -*-
"""道具/意象去重：别让三章都在摔咖啡杯、敲指尖。

只看"具体道具"和"身体动作"两类高频词，不碰情节词。
用途：写完一章后扫一遍，命中就警告，并把"本章已经用过"写进下一章提示。
"""
# 具体道具（可替换）
PROPS = [
    "咖啡", "咖啡杯", "茶杯", "茶壶", "酒杯", "烟", "打火机", "钢笔", "签字笔",
    "文件", "协议", "合同", "账本", "算盘", "报表", "U盘", "手机", "屏幕", "笔记本",
    "西装", "领带", "皮鞋", "腕表", "手表", "眼镜", "公文包", "红木", "皮椅",
    "落地窗", "电梯", "走廊", "车钥匙", "名片", "印章", "票据", "粮票", "搪瓷缸",
    "铁锅", "灶", "柴", "煤油灯", "自行车", "军大衣", "布鞋", "草帽", "扁担",
]

# 反复出现的身体动作（软约束，改起来最容易）
BODY = [
    "指尖", "眼神", "瞳孔", "嘴角", "喉结", "指节", "呼吸", "眉头", "目光",
    "沉默", "死寂", "冷笑", "嗤笑", "颤抖", "僵硬", "前倾", "后仰", "敲击", "敲了敲",
]


def _count(text: str, word: str) -> int:
    return (text or "").count(word)


def scan(new_text: str, prev_texts=None, prop_limit: int = 2, body_limit: int = 3) -> dict:
    """new_text 里某个道具出现 > prop_limit 次、或前文累计已用过 3 次以上 → 算重复。"""
    prev_texts = [t for t in (prev_texts or []) if t]
    prev = "\n".join(prev_texts)
    props, body = [], []
    for w in PROPS:
        n_new, n_prev = _count(new_text, w), _count(prev, w)
        if n_new > prop_limit or (n_new >= 2 and n_prev >= 3):
            props.append({"word": w, "now": n_new, "before": n_prev})
    for w in BODY:
        n_new, n_prev = _count(new_text, w), _count(prev, w)
        if n_new > body_limit:
            body.append({"word": w, "now": n_new, "before": n_prev})
    props.sort(key=lambda x: -x["now"])
    body.sort(key=lambda x: -x["now"])
    return {"props": props[:6], "body": body[:6], "clean": not props and not body}


def hint(result: dict, limit: int = 4) -> str:
    """给下一章的写作提示：这些别再用。"""
    words = [x["word"] for x in (result.get("props") or [])][:limit]
    if not words:
        return ""
    return "上一章已经反复用过这些道具/意象：" + "、".join(words) + "。本章换一批具体物件和动作，不要再写同样的东西。"
