# -*- coding: utf-8 -*-
"""灵云文创 · 时代/世界观护栏（era guard）

为什么要有这一层：模型是会换的配件。agnes-3.0 这类推理模型天生偏科技/赛博
腔，写 1977 年会自己造出"微型芯片""数据模型""U 盘""防火墙"。靠提示词骂它
没用几次，必须把"这个时代不许出现什么"变成房子里的硬规则：

1. 写作前：给模型一段硬约束（正例 + 反例），压低它自由发挥的空间；
2. 写作后：确定性地扫一遍，命中就进审稿闸门重写一次；
3. 还不改：按替换表机械改写（芯片→机芯/金属片），宁可措辞糙，也不让穿帮
   留在正文里，并打警告让用户知道动过刀。

替换表只收"高频 + 高置信"的词，避免把"网络（关系网）""系统（体制）"这类
正常用法误杀。
"""
import re

# era_key -> (显示名, 禁用词[(词, 建议替换, 说明)])
_BANKS = {
    "era_7090": (
        "年代文（1950-1990）",
        [
            ("微型芯片", "一小片金属簧片", "芯片"),
            ("芯片", "机芯", "芯片"),
            ("智能手机", "带天线的收音机", "智能手机"),
            ("手机", "电话", "手机"),
            ("笔记本电脑", "公文包", "笔记本电脑"),
            ("数据模型", "账本上的算路", "数据模型"),
            ("大数据", "各家各户的账目", "大数据"),
            ("算法", "算盘上的算法", "算法"),
            ("U盘", "磁带盒", "U盘"),
            ("优盘", "磁带盒", "U盘"),
            ("硬盘", "档案柜", "硬盘"),
            ("服务器", "机房里的交换机", "服务器"),
            ("防火墙", "关卡", "防火墙"),
            ("二维码", "手写的条子", "二维码"),
            ("互联网", "电报网", "互联网"),
            ("智能手机", "电话", "智能手机"),
            ("人工智能", "机器", "人工智能"),
            ("区块链", "账房", "区块链"),
            ("纳米", "极细的", "纳米"),
            ("克隆", "复制", "克隆"),
            ("全息", "投影", "全息"),
            ("摄像头", "监控探头", "摄像头"),
            ("激光", "光柱", "激光"),
            # 成品抽检漏网：1977 年写出"席梦思床垫/流行乐/3D 模型/电脑/超市"
            ("席梦思床垫", "硬板床", "席梦思床垫"),
            ("席梦思", "硬板床", "席梦思"),
            ("床垫", "褥子", "床垫"),
            ("流行音乐", "广播里的曲子", "流行音乐"),
            ("流行乐", "广播里的曲子", "流行乐"),
            ("3D模型", "立体图纸", "3D模型"),
            ("三维模型", "立体图纸", "三维模型"),
            ("3D打印", "手工打铁", "3D打印"),
            ("3D", "立体图样", "3D"),
            ("电脑", "电器", "电脑"),
            ("超市", "供销社", "超市"),
            ("网购", "赶集", "网购"),
            ("微信", "书信", "微信"),
            ("塑料瓶", "玻璃瓶", "塑料瓶"),
            ("银行卡", "存折", "银行卡"),
            ("视频通话", "面对面说话", "视频通话"),
        ],
    ),
    "ancient": (
        "古代/历史",
        [
            ("手机", "书信", "手机"),
            ("电话", "书信", "电话"),
            ("汽车", "马车", "汽车"),
            ("火车", "漕船", "火车"),
            ("电灯", "油灯", "电灯"),
            ("芯片", "机关", "芯片"),
            ("互联网", "驿路", "互联网"),
            ("系统面板", "天机", "系统面板"),
            ("灵力", "内息", "灵力"),
            ("筑基", "炼体", "筑基"),
        ],
    ),
    "xianxia": (
        "修仙/玄幻",
        [
            ("手机", "玉简", "手机"),
            ("电脑", "玉简", "电脑"),
            ("芯片", "法器", "芯片"),
            ("互联网", "神识传讯", "互联网"),
            ("汽车", "飞舟", "汽车"),
            ("枪", "飞剑", "枪械"),
        ],
    ),
    "modern": (
        "现代都市",
        [
            ("灵力", "气场", "灵力"),
            ("筑基", "成长", "筑基"),
            ("金丹", "核心", "金丹"),
            ("元婴", "本源", "元婴"),
            ("飞剑", "刀", "飞剑"),
        ],
    ),
}


def era_of(canon: dict) -> tuple[str, str, int]:
    """判断这本书属于哪个时代。返回 (era_key, 显示名, 年份)。"""
    canon = canon or {}
    text = " ".join(str(canon.get(k) or "") for k in
                    ("era", "era_year", "world_setting", "title", "genre", "style", "keywords"))
    year = 0
    m = re.search(r"(1[6-9]\d{2}|20\d{2})\s*年", text) or re.search(r"\b(1[6-9]\d{2}|20\d{2})\b", text)
    if m:
        try:
            year = int(m.group(1))
        except Exception:
            year = 0
    genre = str(canon.get("genre") or "")
    if "修仙" in genre or "玄幻" in genre or "仙侠" in genre:
        return "xianxia", _BANKS["xianxia"][0], year
    if any(k in genre for k in ("历史", "古代", "宫廷", "武侠")) or (year and year < 1900):
        return "ancient", _BANKS["ancient"][0], year
    if any(k in genre for k in ("年代", "抗战", "谍战", "知青")) or (year and 1900 <= year <= 1995):
        return "era_7090", _BANKS["era_7090"][0], year or 1977
    if any(k in text for k in ("1977", "1978", "1980", "1985", "改革开放", "知青", "公社")):
        return "era_7090", _BANKS["era_7090"][0], year or 1977
    return "modern", _BANKS["modern"][0], year


def bank_of(canon: dict) -> list:
    return _BANKS[era_of(canon)[0]][1]


def banned_words(canon: dict) -> list:
    return [w for w, _, _ in bank_of(canon)]


def constraints_block(canon: dict) -> str:
    """写进写作 prompt 的时代硬约束。"""
    key, label, year = era_of(canon)
    bank = bank_of(canon)
    if not bank:
        return ""
    terms = "、".join(w for w, _, _ in bank[:26])
    year_txt = f"{year}年" if year else ""
    if key == "era_7090":
        positive = (
            f"【时代硬约束·{year_txt or '七八十年代'}·最高优先级】\n"
            "这是一个物资匮乏、技术落后的年代：通信靠信件/电报/广播，计算靠算盘和纸笔，"
            "机器靠机械与人力。技术细节只能写齿轮、机芯、铁皮、油污、手工图纸，"
            "不要写任何电子/信息时代的名词，也不要让人物说出超越时代的概念。\n"
            f"绝对禁止出现：{terms}。\n"
            "如果剧情需要『先进技术』，请落到：老师傅的手艺、进口的旧机器、"
            "军工图纸、苏联设备、土法改造。\n"
        )
    elif key == "ancient":
        positive = (
            f"【时代硬约束·{label}·最高优先级】\n"
            f"绝对禁止出现：{terms}。一切科技都要落成当时的器物与人力。\n"
        )
    elif key == "xianxia":
        positive = (
            f"【世界观硬约束·{label}·最高优先级】\n"
            f"绝对禁止出现：{terms}。世界运行靠灵力/神识/法器，不靠科技。\n"
        )
    else:
        positive = (
            f"【世界观硬约束·{label}·最高优先级】\n"
            f"绝对禁止出现：{terms}。本书不是修仙文，不要引入修炼体系。\n"
        )
    extra = []
    tech = str((canon or {}).get("tech_level") or "").strip()
    if tech:
        extra.append(f"【时代技术上限】{tech[:200]}")
    anchors = str((canon or {}).get("style_anchors") or "").strip()
    if anchors:
        extra.append(f"【文风锚点·照着写】{anchors[:400]}")
    taboos = str((canon or {}).get("taboos") or "").strip()
    if taboos:
        extra.append(f"【这本书绝对不写】{taboos[:300]}")
    if extra:
        positive += "\n".join(extra) + "\n"
    return positive


def scan(text: str, canon: dict) -> list:
    """确定性扫描，返回 [{"word","suggest","note","pos"}]（同词只报一次，
    被更长的命中词包含的短词不重复报：『微型芯片』命中后不再报『芯片』）。"""
    text = text or ""
    hits, matched = [], []
    for word, suggest, note in sorted(bank_of(canon), key=lambda x: -len(x[0])):
        if not word or any(word in m for m in matched):
            continue
        pos = text.find(word)
        if pos < 0:
            continue
        matched.append(word)
        hits.append({"word": word, "suggest": suggest, "note": note, "pos": pos})
    hits.sort(key=lambda h: h["pos"])
    return hits


def autofix(text: str, canon: dict) -> tuple[str, list]:
    """按替换表机械改写。返回 (新文本, 实际替换的命中列表)。"""
    text = text or ""
    fixed = []
    for word, suggest, note in sorted(bank_of(canon), key=lambda x: -len(x[0])):
        if word and word in text:
            text = text.replace(word, suggest)
            fixed.append({"word": word, "suggest": suggest, "note": note})
    return text, fixed


def check_and_fix(text: str, canon: dict, allow_autofix: bool = True) -> dict:
    """审稿闸门用：先报，能机械改就改。"""
    hits = scan(text, canon)
    if not hits:
        return {"ok": True, "text": text, "hits": [], "fixed": []}
    if not allow_autofix:
        return {"ok": False, "text": text, "hits": hits, "fixed": []}
    new_text, fixed = autofix(text, canon)
    return {"ok": False, "text": new_text, "hits": hits, "fixed": fixed}


# 题材 -> 默认文风（一键设定里 style 选"自动"时用）
STYLE_BY_GENRE = [
    (("年代", "知青", "改革开放"), "冷峻克制、细节密、少形容词"),
    (("历史", "古代", "宫廷"), "沉稳、半文半白、重礼数细节"),
    (("抗战", "谍战"), "紧绷、短句、克制"),
    (("修仙", "玄幻", "仙侠"), "热血、爽点密、境界清晰"),
    (("都市", "重生", "商战"), "明快、对话多、节奏快"),
    (("悬疑", "推理"), "克制、信息差、留白"),
    (("言情", "甜宠"), "细腻、心理线、情绪起伏"),
]


def default_style(genre: str = "", topic: str = "") -> str:
    text = f"{genre} {topic}"
    for keys, style in STYLE_BY_GENRE:
        if any(k in text for k in keys):
            return style
    return "明快、对话多、节奏快"


def guess_genre(topic: str = "", style: str = "") -> str:
    """用户把题材留成"自动"时，从一句话里猜一个能用的题材（用于题材规则/风格）。"""
    text = f"{style} {topic}"
    table = [
        (("重生1977", "年代", "知青", "公社", "改革开放", "高考恢复"), "年代"),
        (("北宋", "大唐", "大明", "皇宫", "朝堂", "古代"), "历史古代"),
        (("修仙", "飞升", "宗门", "金丹", "元婴"), "修仙"),
        (("谍战", "抗战", "特工", "地下党"), "抗战谍战"),
        (("悬疑", "凶案", "推理", "密室"), "悬疑"),
        (("言情", "甜宠", "先婚后爱"), "言情"),
        (("都市", "重生", "商战", "系统", "老板"), "都市重生智斗"),
    ]
    for keys, g in table:
        if any(k in text for k in keys):
            return g
    return "都市重生智斗"


def _split_words(v) -> list:
    if isinstance(v, (list, tuple)):
        items = [str(x).strip() for x in v]
    else:
        items = re.split(r"[,，、;；\s]+", str(v or ""))
    return [x for x in items if x]


def _as_text(v, sep: str = "；") -> str:
    """模型经常把本该是一句话的字段写成数组，统一拍平成文本（下游按字符串切）。"""
    if isinstance(v, (list, tuple)):
        return sep.join(str(x).strip() for x in v if str(x).strip())
    return str(v or "").strip()


# 各时代本来就有、不该被当违禁词的东西：模型爱把"汽车/电视"也写进 1977 的禁用表
_ERA_OK = {
    "era_7090": {"汽车", "卡车", "飞机", "火车", "电视", "收音机", "冰箱", "洗衣机",
                 "空调", "电灯", "电话", "电报", "自行车", "缝纫机", "手表", "照相机"},
    "ancient": {"马车", "弓箭", "刀剑", "油灯", "蜡烛", "纸张", "毛笔", "算盘"},
    "modern": set(),
}


def apply_defaults(canon: dict, topic: str = "") -> dict:
    """一键设定的兜底：把"时代/文风/禁用词"补成可执行的值。

    模型生成的 forbidden_words 经常是"魔法,修仙,玄幻"这种题材套话，对年代文
    没有约束力。这里按识别出的时代补上真实会穿帮的词，并与用户已填的合并
    （去重、保序、用户写的优先）。
    """
    canon = dict(canon or {})
    for k in ("style", "tech_level", "world_setting", "era", "title"):
        if k in canon:
            canon[k] = _as_text(canon[k])
    if "must_include" in canon:
        canon["must_include"] = _as_text(canon["must_include"], sep=",")
    if "style_anchors" in canon:
        canon["style_anchors"] = _as_text(canon["style_anchors"], sep="\n")
    if "taboos" in canon:
        canon["taboos"] = _as_text(canon["taboos"], sep="\n")
    g = str(canon.get("genre") or "").strip()
    if g in ("", "自动"):
        canon["genre"] = guess_genre(topic, g)
    key, label, year = era_of(canon)
    if not canon.get("era"):
        canon["era"] = {"era_7090": "年代", "ancient": "古代",
                        "xianxia": "修仙", "modern": "现代"}[key]
    canon["era_label"] = label
    if year:
        canon["era_year"] = year

    own = _split_words(canon.get("forbidden_words"))
    ok = _ERA_OK.get(key, set())
    bank = banned_words(canon)
    # 时代必禁词优先，模型/用户补的词跟在后面：模型爱写重复项和年代无关词，
    # 用去重 + 时代白名单过滤 + 上限，保住真正会穿帮的那批词。
    merged = []
    for w in list(bank) + own:
        if not w or w in merged:
            continue
        if w in ok:          # 这个年代本来就有，禁了反而误伤正文
            continue
        merged.append(w)
    canon["forbidden_words"] = ",".join(merged[:64])

    if not str(canon.get("style") or "").strip() or canon.get("style") == "自动":
        canon["style"] = default_style(str(canon.get("genre") or ""), topic)
    if not str(canon.get("must_include") or "").strip():
        base = [str(canon.get("genre") or "").strip(), "爽点", "章末钩子"]
        canon["must_include"] = ",".join([b for b in base if b])
    return canon
