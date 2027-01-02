# -*- coding: utf-8 -*-
"""大纲/设定/世界观地图/细纲/设定一致性路由

从 main.py 按职责拆出。共享模型/工具在 main.py 底部 include_router 之前均已定义，
因此在此处 from main import 不会触发循环导入（与 routes/quality.py、misc.py 同一模式）。
"""
import json, time
from fastapi import APIRouter, File, UploadFile

from engine import reference_novel

from main import (
    HTTPException,
    OutlineRequest,
    PROJECTS_DIR,
    SettingsRequest,
    _diag,
    _get_canon_path,
    _volumes_to_text,
    app,
    canon_consistency,
    chat,
    crud,
    get_project_db,
    get_project_dir,
    incidents,
    rulebook,
    safe_project_name,
)

router = APIRouter()


def _outline_text(value) -> str:
    """大纲字段统一转多行文本：兼容模型/历史数据给的 list、dict，避免前端 textarea 显示 [object Object]。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        value = value.get("chapters") or value.get("volumes") or value.get("phases") or []
    return _volumes_to_text(value)


def _atomic_json(path, data):
    from json_io import atomic_write_json
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, data, indent=2)


def _parse_outline_json(text: str):
    """从模型输出中解析 JSON：兼容 ```json 代码块/前后解释文字；解析失败返回 None。"""
    import re as _re
    s = (text or "").strip()
    if not s:
        return None
    if s.startswith("```"):
        try:
            s2 = s.split("\n", 1)[1]
            if "```" in s2:
                s2 = s2.rsplit("```", 1)[0]
            s = s2.strip()
        except Exception:
            pass
    for cand in (s,):
        try:
            data = json.loads(cand)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    m = _re.search(r"\{[\s\S]*\}", s)
    if m:
        try:
            data = json.loads(m.group())
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return None


def _repair_outline_json(raw_text: str, err: str, temperature: float, max_tokens: int):
    """模型输出不是合法 JSON 时，追加一次“只修 JSON 不改内容”的自动重试。"""
    try:
        prompt = (
            "下面这段内容本应是严格 JSON，但解析失败（" + str(err)[:160] + "）。"
            "请在不增删关键内容、不改写设定的前提下，把它修复成合法 JSON。"
            "注意补全被截断的引号/括号，去掉多余逗号和解释文字；只输出 JSON，不要代码块，不要解释。\n\n"
            + str(raw_text or "")[:9000]
        )
        fixed = chat(messages=[{"role": "user", "content": prompt}],
                     temperature=temperature, max_tokens=min(int(max_tokens or 16000), 16000))
        return _parse_outline_json(fixed)
    except Exception:
        return None


@router.post("/api/generate/outline")
def gen_outline(req: OutlineRequest):
    # 根据用户设定的总章数，计算分卷和阶段的章节范围
    try:
        total = int(req.chapters)
    except (TypeError, ValueError):
        total = 0
    if not 1 <= total <= 5000:
        raise HTTPException(400, "总章数需在 1–5000 之间")
    _outline_asked = min(total, 120)  # 单次只要求前 120 章逐章大纲，避免长书输出被截断
    phases_count = 4  # 4个阶段
    phase_chapters = total // phases_count
    # 题材留"自动"时先粗判一个，别让模型收到"风格：自动"这种没信息量的输入
    if str(req.style or "").strip() in ("", "自动"):
        try:
            from engine import era_guard as _era1
            req.style = _era1.guess_genre(req.topic)
        except Exception:
            req.style = "都市重生智斗"
    # 已有正文的书：一键生成会覆盖整本设定（正文对不上），必须先确认
    if req.project_name:
        # 这个接口的项目名在 body 里，不走路径中间件；必须先确认项目真实存在，
        # 否则旧页面拿已删除的项目名点“AI 生成大纲”会把项目目录重新建出来。
        try:
            _pname_check = safe_project_name(req.project_name)
        except ValueError as _e:
            raise HTTPException(400, str(_e))
        import main as _main_check
        if _pname_check in _main_check._CLEARED_PROJECTS or not (_main_check.PROJECTS_DIR / _pname_check).exists():
            raise HTTPException(404, "项目不存在或已被删除，请先回书架新建一本书")
    if req.project_name and not req.force:
        exist_ch = 0
        try:
            _db = get_project_db(safe_project_name(req.project_name))
            _c = crud.get_conn(_db)
            exist_ch = _c.execute("SELECT COUNT(*) FROM chapters").fetchone()[0]
            _c.close()
        except Exception:
            exist_ch = 0
        if exist_ch > 0:
            raise HTTPException(
                status_code=409,
                detail=f"《{req.project_name}》已经有 {exist_ch} 章正文。用一键生成会覆盖整本设定（年代/主角/大纲全换），正文不会动但会前后对不上。",
            )
    
    volumes_count = max(3, min(10, total // 30))  # 3-10卷，每卷约30章
    volume_chapters = total // volumes_count

    # 参考小说：上传了就按选定的参考方式把节选/规则注入大纲提示词
    ref_mode = ""
    ref_block = ""
    if req.project_name:
        try:
            _pdir_ref = get_project_dir(safe_project_name(req.project_name))
            if reference_novel.load_meta(_pdir_ref):
                _canon_pre = {}
                try:
                    _cp_pre = _pdir_ref / "story" / "state" / "canon.json"
                    if _cp_pre.exists():
                        _canon_pre = json.loads(_cp_pre.read_text(encoding="utf-8"))
                except Exception as _exc:
                    _diag.swallow(__name__, _exc)
                ref_mode = (
                    reference_novel.normalize_mode(req.reference_mode)
                    or reference_novel.normalize_mode(str(_canon_pre.get("reference_mode") or ""))
                    or reference_novel.DEFAULT_MODE
                )
                ref_block = reference_novel.outline_prompt_block(_pdir_ref, ref_mode)
        except Exception as _exc:
            _diag.swallow(__name__, _exc, "读取参考小说失败")
    _ref_prompt = ""
    if ref_block:
        _ref_prompt = (
            "\n\n" + ref_block + "\n\n"
            "补充硬要求：\n"
            "- 上面的【参考小说】和【参考方式】是最高依据；如果和题材自由发挥冲突，以【参考方式】为准。\n"
            "- 题材可以留空或只写一句方向，具体设定优先从参考小说里提取。\n"
            "- 按参考方式生成的书名、主角名、世界观、总大纲、分卷大纲、每章大纲必须彼此对应。\n"
        )

    prompt = f"""你是网文策划。根据以下题材生成一份详细的网文大纲。

【题材】{req.topic or "按参考小说方式生成"}
【风格】{req.style}
【总章数】{total}章{_ref_prompt}

重要要求：
- 这本书总共 {total} 章
- 分卷大纲的每卷章节数加起来必须等于 {total} 章
- 剧情大框架的每个阶段章节数加起来必须等于 {total} 章
- 不要写超过 {total} 章的内容
- 严格按照题材规则生成，符合这个题材的读者期待

输出 JSON：
{{
  "title": "书名（4-6字）",
  "tags": "卖点标签（番茄简介开头用，例：杀伐果断+面板+升级流+无敌碾压）",
  "intro": "简介文案（200字内，和书名呼应，有悬念和期待度）",
  "style": "文风（一句话说明叙述距离/句长/形容词密度，例：冷峻克制，短句为主，少形容词）",
  "must_include": "必须包含的 3-5 个具体意象或元素（要能写进正文的实物/场景，不要写'爽点'这种抽象词）",
  "forbidden_words": "禁止出现的具体名词，10-20个，用逗号分隔，不许重复。只写这个时代确实不存在的东西：年代文写【芯片,U盘,智能手机,数据模型,防火墙,二维码,互联网,人工智能】；古代文写【手机,电话,汽车,电灯】；修仙文写【枪,电脑,手机】。时代已经有的东西（如汽车、飞机、电视）不要写，禁止写'魔法,修仙,玄幻'这类空泛标签",
  "era": "时代标签（例：1977年改革开放前夜 / 北宋末年 / 现代都市2020s / 架空修仙界）",
  "era_year": "故事开始的具体年份（数字，架空写0）",
  "tech_level": "这个时代的技术上限（一句话，例：无电子设备，机械与人力为主，通信靠信件电报）",
  "style_anchors": "3 条文风锚点，每条一句话，描述'怎么写'（例：1. 用物证代替抒情 2. 对话不超过三句就插入动作 3. 每段至少一个具体数字/价格）",
  "taboos": "3 条这本书绝对不写的东西（例：1. 不写系统面板 2. 不写现代科技名词 3. 不让主角靠巧合翻盘）",
  "protagonist_name": "主角名",
  "protagonist_realm": "主角初始身份",
  "protagonist_personality": "主角性格（一句话）",
  "character_tag": "人设标签（越极端越好，根据题材自动匹配最爽的人设）",
  "short_goal": "短期目标（前3章主角要干什么，根据题材自动匹配最紧迫的生存目标）",
  "emotion_hook": "情绪锚点（这本书的核心快感，根据题材自动匹配最爽的模式：碾压/打脸/逆袭/称霸/揭秘）",
  "world_setting": "世界观（200字内，必须写明年代、地点、物质条件、当时的技术水平）",
  "power_system": "力量/能力体系（100字内；年代文写'无超能力，靠信息差和手艺'）",
  "gold_finger": "金手指/核心爽点（根据题材自动匹配最适合的形式：系统/血脉/重生记忆/穿越优势/特殊能力；年代文优先用重生记忆）",
  "villain": "主要反派（一句话）",
  "outline": "总大纲（分3-5卷，每卷一句话）",
  "chapter_outline": "每章大纲（每章一句话，共{_outline_asked}章，格式：第1章：xxx\n第2章：xxx\n...）",
  "phases": [
    {{"chapters": "1-{phase_chapters}", "summary": "第1阶段：主角登场，建立初步优势"}},
    {{"chapters": "{phase_chapters+1}-{phase_chapters*2}", "summary": "第2阶段：势力扩大，遇到更强对手"}},
    {{"chapters": "{phase_chapters*2+1}-{phase_chapters*3}", "summary": "第3阶段：大反派现身，逆袭翻盘"}},
    {{"chapters": "{phase_chapters*3+1}-{total}", "summary": "第4阶段：最终决战，主角登顶"}}
  ],
  "volumes": [
    {{"volume": 1, "title": "卷名", "chapters": "第1-{volume_chapters}章", "conflict": "本卷核心冲突", "climax": "卷末高潮"}}
  ]
}}

硬要求（写错就等于这本书废了）：
1. era / era_year / tech_level / forbidden_words 四者必须互相一致：1977 年就不许出现任何电子、信息时代名词。
2. forbidden_words 必须是具体名词，能直接在正文里被检索到；不要写题材标签。
3. style_anchors 和 taboos 必须具体到"怎么写"，不要写"要精彩""要有张力"。
4. 所有设定都要能落到正文细节：价格、票据、器物、称呼、交通方式。
直接输出 JSON。"""
    if total > _outline_asked:
        prompt += (f"\n\n注意：总章节数 {total} 章，单次输出只列前 {_outline_asked} 章逐章大纲"
                   f"（第1章到第{_outline_asked}章）；其余章节用卷级大纲/阶段承接，不要逐章列出，避免输出被截断。")
    # 加上题材规则
    from engine.genres import get_genre_rules
    genre_rules = get_genre_rules(req.style)
    if genre_rules:
        prompt += f"\n\n{genre_rules}"
    
    # 从keys里读取设置
    keys = crud.load_keys()
    try:
        max_tokens = int(keys.get("MAX_TOKENS", 32000)) if keys.get("MAX_TOKENS") else 32000
    except (TypeError, ValueError) as _exc:
        _diag.swallow(__name__, _exc, "MAX_TOKENS 非法，回落 32000")
        max_tokens = 32000
    try:
        temperature = float(keys.get("TEMPERATURE", 0.8)) if keys.get("TEMPERATURE") else 0.8
    except (TypeError, ValueError) as _exc:
        _diag.swallow(__name__, _exc, "TEMPERATURE 非法，回落 0.8")
        temperature = 0.8
    
    text = chat(
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature, max_tokens=max_tokens,
    )
    result = _parse_outline_json(text)
    if not isinstance(result, dict):
        # 输出可能被截断/夹了说明文字：自动做一次只修 JSON 的模型重试，失败再报错
        _first_err = "输出不是合法 JSON 对象（可能被截断）"
        result = _repair_outline_json(text, _first_err, temperature, max_tokens)
    if not isinstance(result, dict):
        raise HTTPException(502, "大纲生成失败：模型返回非 JSON 格式（已自动重试一次仍未成功），请重试")

    # 主角字段归一：有的模型会只给 protagonist / main_character，或某个字段为空。
    # 页面与 canon 都统一读 protagonist_name，这里一次对齐两个字段，避免“AI 明明写了
    # 主角名，开写校验却读到空值”。AI 真没给名字就保持为空，留给后续校验提示人补。
    _ai_protag = str(
        result.get("protagonist_name") or result.get("protagonist")
        or result.get("main_character") or ""
    ).strip()
    result["protagonist_name"] = _ai_protag
    result["protagonist"] = _ai_protag
    result["chapter_outline"] = _outline_text(result.get("chapter_outline", ""))
    result["volumes"] = result.get("volumes") if isinstance(result.get("volumes"), list) else []
    result["volume_outline"] = _outline_text(result["volumes"])

    if ref_mode:
        # 记录参考方式：save_settings / 写作引擎都靠它决定怎么用参考小说
        result["reference_mode"] = ref_mode

    # 如果指定了项目，顺便生成剧情大框架存到canon
    result["saved"] = False
    if req.project_name:
        try:
            from engine.truth import TruthFile
            from engine.director import generate_outline
            pname = safe_project_name(req.project_name)
            proj_dir = get_project_dir(pname)
            truth = TruthFile(proj_dir)
            canon = truth.get_canon()
            _canon_update = {
                "title": result.get("title", ""),
                "protagonist": _ai_protag,
                "protagonist_name": _ai_protag,
                "protagonist_realm": result.get("protagonist_realm", ""),
                "protagonist_personality": result.get("protagonist_personality", ""),
                "character_tag": result.get("character_tag", ""),
                "short_goal": result.get("short_goal", ""),
                "emotion_hook": result.get("emotion_hook", ""),
                "gold_finger": result.get("gold_finger", ""),
                "power_system": result.get("power_system", ""),
                "villain": result.get("villain", ""),
                "world_setting": result.get("world_setting", ""),
                "must_include": result.get("must_include", ""),
                "forbidden_words": result.get("forbidden_words", ""),
                "style": result.get("style", ""),
                "era": result.get("era", ""),
                "era_year": result.get("era_year", 0),
                "tech_level": result.get("tech_level", ""),
                "style_anchors": result.get("style_anchors", ""),
                "taboos": result.get("taboos", ""),
                "words_per": canon.get("words_per", 2000),
                "genre": req.style,
                "outline": result.get("outline", ""),
                # 每章大纲之前只返回给页面、没写进 canon；如果页面没触发二次保存，
                # 就会出现“页面有章节大纲、后端设定里没有”的分叉。
                "chapter_outline": result["chapter_outline"],
                # 卷级大纲统一存"多行文本"（前端设置页按行渲染；以前存的是 list of dict，
                # 设置页 sVo.value = s.volume_outline 会显示成 [object Object]）
                "volume_outline": result["volume_outline"],
                "phases": result.get("phases", []),
            }
            if ref_mode:
                _canon_update["reference_mode"] = ref_mode
            canon.update(_canon_update)
            # 兜底：模型给的禁用词常常是"魔法,修仙"这种空话，按识别出的时代补实词
            from engine import era_guard as _era
            canon = _era.apply_defaults(canon, topic=req.topic)
            for k in ("era", "era_year", "era_label", "genre", "tech_level", "style",
                      "style_anchors", "taboos", "forbidden_words", "must_include"):
                if canon.get(k) not in (None, ""):
                    result[k] = canon[k]
            truth.set_canon(canon)
            result["saved"] = True
        except Exception as e:
            result["warn"] = f"剧情框架生成失败: {e}"

    return result


@router.post("/api/projects/{name}/reference")
async def upload_reference(name: str, file: UploadFile = File(...)):
    """上传参考小说（TXT/MD），解析章节存到项目的 reference/ 目录。"""
    try:
        pname = safe_project_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    import config as _cfg_ref
    pdir = _cfg_ref.PROJECTS_DIR / pname
    if not pdir.exists():
        raise HTTPException(404, "项目不存在或已被删除，请先回书架新建一本书")
    fname = file.filename or "参考小说.txt"
    raw = await file.read(reference_novel.MAX_BYTES + 1)
    try:
        await file.close()
    except Exception:
        pass
    try:
        reference_novel.save_upload(pdir, fname, raw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    canon = {}
    try:
        cp = pdir / "story" / "state" / "canon.json"
        if cp.exists():
            canon = json.loads(cp.read_text(encoding="utf-8"))
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return {"ok": True, "reference": reference_novel.describe(pdir, canon)}


@router.delete("/api/projects/{name}/reference")
def delete_reference(name: str):
    """删除参考小说，并清掉 canon 里的 reference_mode。"""
    try:
        pname = safe_project_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    import config as _cfg_ref
    pdir = _cfg_ref.PROJECTS_DIR / pname
    if not pdir.exists():
        raise HTTPException(404, "项目不存在或已被删除，请先回书架新建一本书")
    reference_novel.delete_reference(pdir)
    try:
        cp = pdir / "story" / "state" / "canon.json"
        if cp.exists():
            canon = json.loads(cp.read_text(encoding="utf-8"))
            if isinstance(canon, dict) and canon.get("reference_mode"):
                canon["reference_mode"] = ""
                cp.write_text(json.dumps(canon, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return {"ok": True}


@router.get("/api/projects/{name}/romance")
async def get_romance(name: str):
    db = get_project_db(name)
    crud.init_db(db)
    conn = crud.get_conn(db)

    # 获取主角名字
    protagonist_name = "主角"
    try:
        meta_row = conn.execute("SELECT value FROM project_meta WHERE key = 'protagonist_name'").fetchone()
        if meta_row:
            protagonist_name = meta_row["value"]
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    # 获取所有情侣关系
    try:
        rows = conn.execute("""
            SELECT r.*,
                   COALESCE(e1.name, r.entity1_id) as entity1_name,
                   COALESCE(e2.name, r.entity2_id) as entity2_name
            FROM relationships r
            LEFT JOIN entities e1 ON e1.id = r.entity1_id OR e1.name = r.entity1_id
            LEFT JOIN entities e2 ON e2.id = r.entity2_id OR e2.name = r.entity2_id
            WHERE r.relation_type = 'lover'
            ORDER BY r.last_chapter DESC
        """).fetchall()
    except Exception:
        rows = []

    conn.close()
    romance_list = []
    for row in rows:
        romance_list.append({
            "entity1": row["entity1_name"] or "未知",
            "entity2": row["entity2_name"] or "未知",
            "strength": row["strength"],
            "first_chapter": row["first_chapter"],
            "last_chapter": row["last_chapter"],
        })
    return {"romance": romance_list, "protagonist": protagonist_name}


@router.post("/api/projects/{name}/settings")
async def save_settings(name: str, req: SettingsRequest):
    import json
    canon_path = _get_canon_path(name)

    # 读旧设定 -> 只覆盖表单提交的字段，避免把世界观地图/分卷/阶段等结构字段冲掉
    old = {}
    if canon_path.exists():
        try:
            old = json.loads(canon_path.read_text(encoding="utf-8"))
        except Exception:
            old = {}

    data = req.model_dump(exclude_unset=True) if hasattr(req, "model_dump") else req.dict(exclude_unset=True)
    data.pop("force", None)
    # 安全闸：已有正文的书，改书名 = 整本换设定，必须先确认
    prev_title = str(old.get("title") or "").strip()
    new_title = str(data.get("title") or "").strip()
    if new_title and prev_title and new_title != prev_title and not getattr(req, "force", False):
        exist_ch = 0
        try:
            import sqlite3 as _sq
            db0 = PROJECTS_DIR / safe_project_name(name) / "story.db"
            if db0.exists():
                c0 = _sq.connect(db0)
                exist_ch = c0.execute("SELECT COUNT(*) FROM chapters").fetchone()[0]
                c0.close()
        except Exception:
            exist_ch = 0
        if exist_ch > 0:
            raise HTTPException(
                status_code=409,
                detail=f"《{prev_title}》已经有 {exist_ch} 章正文。把书名改成《{new_title}》会直接改写这本书的设定，而不是新建一本。",
            )
    # 结构型字段：前端是 textarea，旧值是非空 dict/list 时不能被字符串覆盖；
    # 但新建项目留下的空列表/空字典（如 chapter_outline=[]）必须允许被新生成的分章大纲替换。
    for key in ("outline", "chapter_outline", "phases", "volume_outline"):
        if isinstance(old.get(key), (dict, list)) and old.get(key) and not isinstance(data.get(key), (dict, list)):
            data.pop(key, None)
    # 用户清空标题时不要让整个项目变成无标题
    if not (data.get("title") or "").strip():
        data.pop("title", None)

    # 每章字数：表单只给一个数，这里展开成区间。
    # 历史 bug：min/max 被写成同一个数，于是写作提示词变成"不少于2000、不多于2000"，设定体检也永远报一条修不掉的冲突。
    fixed_words = 0
    _lo_i, _hi_i = 0, 0
    if "words_min" in data or "words_max" in data or "words_per" in data:
        try:
            _lo_i = int(str(data.get("words_min") or 0).strip() or 0)
            _hi_i = int(str(data.get("words_max") or 0).strip() or 0)
        except (TypeError, ValueError):
            _lo_i, _hi_i = 0, 0
        if _lo_i and _hi_i and _lo_i < _hi_i:
            # 接口直接给了合法区间，尊重它，只补 words_per
            fixed_words = int((_lo_i + _hi_i) / 2)
            fixed_words = max(300, min(10000, fixed_words))
            data["words_per"] = fixed_words
        else:
            try:
                fixed_words = int(str(data.get("words_per") or data.get("words_max")
                                      or data.get("words_min") or 0).strip() or 0)
            except (TypeError, ValueError):
                fixed_words = 0
            if fixed_words > 0:
                fixed_words = max(300, min(10000, fixed_words))
                data["words_per"] = fixed_words
                data["words_min"] = str(max(300, int(fixed_words * 0.9)))
                data["words_max"] = str(int(fixed_words * 1.1))


    # 总章数归一：用户只填一个数，这里把历史遗留的 min/max 两个字段写成同一个值，
    # 以后无论谁读哪个字段（含引擎、进度条）都是同一个数。
    fixed_total = 0
    if "total_ch_min" in data or "total_ch_max" in data:
        try:
            fixed_total = int(str(data.get("total_ch_max") or data.get("total_ch_min") or 0).strip() or 0)
        except (TypeError, ValueError):
            fixed_total = 0
        if not 1 <= fixed_total <= 5000:
            fixed_total = 0
        if fixed_total:
            data["total_ch_min"] = str(fixed_total)
            data["total_ch_max"] = str(fixed_total)
            data["chapters"] = fixed_total

    canon = {**old, **data}
    # 参考小说方式只接受约定值，避免前端传脏值影响写作引擎分支
    if "reference_mode" in data:
        canon["reference_mode"] = reference_novel.normalize_mode(str(canon.get("reference_mode") or ""))
    # 主角字段必须成对：表单只提交 protagonist_name，历史 canon 里可能还留着旧的
    # protagonist（或只有旧的 protagonist）。不同步就会出现“页面填了新主角名，开写时
    # 校验读到旧字段/自动修复又改回旧名”的分叉。这里以本次表单的值为准，两处一起写。
    if "protagonist_name" in data:
        _protag = str(data.get("protagonist_name") or "").strip()
    else:
        _protag = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
    canon["protagonist_name"] = _protag
    canon["protagonist"] = _protag
    # 文风留"自动"时补一条能执行的默认，避免写作端收到"自动"这个空值
    if str(canon.get("style") or "").strip() in ("", "自动"):
        try:
            from engine import era_guard as _era0
            canon["style"] = _era0.default_style(str(canon.get("genre") or ""),
                                                 str(canon.get("title") or ""))
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    _atomic_json(canon_path, canon)
    # 同时更新角色表和 project_meta（用合并后的 canon 值，避免空字符串把已有资料冲掉）
    canon_title = str(canon.get("title") or "")
    canon_genre = str(canon.get("genre") or "")
    canon_protag = str(canon.get("protagonist_name") or canon.get("protagonist") or "").strip()
    canon_world = str(canon.get("world_setting") or "")
    canon_outline = str(canon.get("outline") or "")
    canon_power = str(canon.get("power_system") or "")
    canon_gold = str(canon.get("gold_finger") or "")
    canon_villain = str(canon.get("villain") or "")

    conn = None
    try:
        db = get_project_db(name)
        crud.init_db(db)
        conn = crud.get_conn(db)
        crud.update_meta(
            conn,
            title=canon_title,
            genre=canon_genre,
            protagonist_name=canon_protag,
            world_setting=canon_world,
            outline=canon_outline,
            power_system=canon_power,
            gold_finger=canon_gold,
            villain=canon_villain,
        )
        # 更新 total_chapters：只有这次真的提交了章数才改，别用旧值乱写
        total_ch_max = 0
        if fixed_total:
            total_ch_max = fixed_total
        else:
            try:
                total_ch_max = int(str(req.total_ch_max).strip() or 0)
            except (TypeError, ValueError):
                total_ch_max = 0
        if not 1 <= total_ch_max <= 5000:
            total_ch_max = int(crud.get_progress(conn).get("total_chapters") or 100)
        conn.execute("UPDATE progress SET total_chapters = ?", (total_ch_max,))
        conn.commit()
        if canon_protag:
            _ch = {
                "id": crud.canonical_char_id(canon_protag), "name": canon_protag,
                "role_type": "protagonist",
            }
            # 只在设定里非空时更新对应字段，避免保存一次设定就把人物的状态/首末章清空
            if canon.get("protagonist_realm") is not None and canon.get("protagonist_realm") != "":
                _ch["realm"] = str(canon.get("protagonist_realm"))
            if canon.get("protagonist_personality") is not None and canon.get("protagonist_personality") != "":
                _ch["personality"] = str(canon.get("protagonist_personality"))
            crud.upsert_character(conn, _ch)
    except Exception as e:
        # canon.json 已经写好了，数据库同步失败不该让用户以为"没保存"
        return {"status": "saved", "warning": f"设定已保存，但同步数据库失败：{e}"}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
    return {"status": "saved"}


@router.post("/api/projects/{name}/world-map")
def generate_world_map(name: str):
    import json as _json
    canon_path = _get_canon_path(name)
    canon = _json.loads(canon_path.read_text(encoding="utf-8")) if canon_path.exists() else {}
    title = canon.get("title", name)
    world = canon.get("world_setting", "")
    power = canon.get("power_system", "")
    villain = canon.get("villain", "")

    prompt = f"""根据以下小说设定，生成一个世界地图。只返回 JSON，不要其他文字。

书名：{title}
世界观：{world}
力量体系：{power}
主要反派：{villain}

返回格式：
{{
  "regions": [
    {{"name": "区域名", "x": 0-100, "y": 0-100, "power": "势力/阵营名", "color": "#hex颜色", "desc": "一句话描述"}}
  ]
}}

要求：
- 5-8 个区域
- x、y 坐标在 0-100 之间，代表在地图上的相对位置
- color 用十六进制颜色，不同势力不同色
- desc 一句话概括这个区域的特点
- 只返回 JSON"""

    try:
        result = chat([{"role": "user", "content": prompt}])
        # 提取 JSON
        import re
        m = re.search(r'\{[\s\S]*\}', result)
        if m:
            data = _json.loads(m.group())
            # 存到 canon.json
            canon["world_map"] = data
            _atomic_json(canon_path, canon)
            return data
        return {"regions": [], "error": "LLM 返回格式错误"}
    except Exception as e:
        return {"regions": [], "error": str(e)}


@router.get("/api/projects/{name}/world-map")
async def get_world_map(name: str):
    import json as _json
    import math
    canon_path = _get_canon_path(name)
    if canon_path.exists():
        canon = _json.loads(canon_path.read_text(encoding="utf-8"))
        wm = canon.get("world_map") or {}
        if wm.get("regions"):
            return wm
        # 没点过"生成地图"时，用书里真实写出来的地点兜一张图，别让画布永远空着
        try:
            db = get_project_db(safe_project_name(name))
            if db.exists():
                conn = crud.get_conn(db)
                rows = [dict(r) for r in conn.execute(
                    "SELECT ext_type,name,description,first_chapter FROM world_extensions "
                    "WHERE ext_type IN ('locations','factions') ORDER BY first_chapter, name LIMIT 24"
                )]
                conn.close()
                if rows:
                    palette = ["#8aae3c", "#e4883f", "#6ba3d6", "#c46b8a",
                               "#7d6bd6", "#3fbf9a", "#d6c26b", "#bf523f"]
                    n = len(rows)
                    regions = []
                    for i, r in enumerate(rows):
                        ang = i * 2.399963  # 黄金角，铺得均匀不重叠
                        rad = 12 + 30 * math.sqrt((i + 0.5) / n)
                        regions.append({
                            "name": r["name"][:24],
                            "x": round(50 + rad * math.cos(ang), 1),
                            "y": round(50 + rad * math.sin(ang), 1),
                            "power": "势力" if r["ext_type"] == "factions" else "",
                            "color": palette[i % len(palette)],
                            "desc": (r.get("description") or "")[:60] or f"第{r.get('first_chapter') or 1}章出现",
                        })
                    return {"regions": regions, "source": "db"}
        except Exception as e:
            return {"regions": [], "error": str(e)[:120]}
        return {"regions": []}
    return {"regions": []}


@router.post("/api/expand")
def expand_scene(req: dict):
    project = req.get("project", "")
    description = req.get("description", "")
    if not description:
        return {"expanded": ""}
    
    # 加载项目设定
    canon_path = _get_canon_path(project) if project else None
    canon = {}
    if canon_path and canon_path.exists():
        import json as _json
        canon = _json.loads(canon_path.read_text(encoding="utf-8"))
    
    # 调用 LLM 扩写
    from engine.llm import chat
    prompt = f"""你是网文写作专家。把下面这个简单的场景描述展开成完整的散文，要求：
1. 加感官细节（视觉、听觉、嗅觉、触觉）
2. 加情绪描写
3. 加动作细节
4. 保持网文风格，节奏明快
5. 扩写到 500-800 字

【项目设定】
书名：{canon.get('title', '')}
题材：{canon.get('genre', '')}
主角：{canon.get('protagonist_name', '')}

【简单描述】
{description}

【扩写结果】"""
    
    try:
        expanded = chat([{"role": "user", "content": prompt}], temperature=0.8)
        return {"expanded": expanded}
    except Exception as e:
        return {"expanded": "", "error": str(e)}


@router.post("/api/projects/{name}/chapter-outline")
def gen_chapter_outline(name: str):
    import json as _json
    canon_path = _get_canon_path(name)
    canon = _json.loads(canon_path.read_text(encoding="utf-8")) if canon_path.exists() else {}
    title = canon.get("title", name)
    outline = canon.get("outline", "")
    total = int(canon.get("total_ch_max", 100))
    # 每卷约 60 章，算出总卷数
    volumes = max(8, min(20, (total + 59) // 60))

    prompt = f"""根据以下小说总大纲，生成全本卷级大纲。只返回 JSON，不要其他文字。

书名：{title}
总大纲：{outline}
总章节数：{total}

返回格式：
{{
  "volumes": [
    {{
      "volume": 1,
      "title": "卷名（4-8字）",
      "chapters": "第1-60章",
      "conflict": "本卷核心冲突（一句话）",
      "climax": "卷末高潮（一句话）",
      "arc": "主角状态变化：从XX到XX",
      "hook": "卷末勾子（引向下一卷的悬念）"
    }}
  ]
}}

要求：
- 共 {volumes} 卷，每卷约 60 章
- 每卷是一个完整的小高潮，有起承转合
- 卷末必须有高潮 + 勾子引向下一卷
- 主角实力每卷上一个台阶
- 只返回 JSON"""

    try:
        result = chat([{"role": "user", "content": prompt}])
        from engine.output_contract import extract_json
        data = extract_json(result)
        if isinstance(data, dict) and isinstance(data.get("volumes"), list):
            # 这个接口生成的是“卷级大纲”，必须写到 volume_outline；
            # 以前误写到 chapter_outline，存成 dict 会把分章大纲页面（按字符串 split）直接搞崩。
            canon["volume_outline"] = _volumes_to_text(data["volumes"])
            legacy = canon.get("chapter_outline")
            if isinstance(legacy, dict):
                if not canon.get("volume_outline"):
                    canon["volume_outline"] = _outline_text(legacy)
                canon["chapter_outline"] = ""
            _atomic_json(canon_path, canon)
            return data
        return {"volumes": [], "error": "LLM 返回格式错误"}
    except Exception as e:
        return {"volumes": [], "error": str(e)}


@router.get("/api/projects/{name}/chapter-outline")
async def get_chapter_outline(name: str):
    import json as _json
    canon_path = _get_canon_path(name)
    if canon_path.exists():
        canon = _json.loads(canon_path.read_text(encoding="utf-8"))
        co = canon.get("chapter_outline")
        if isinstance(co, (dict, list)):
            return {"chapters": [], "chapter_outline": _outline_text(co)}
        return {"chapters": [], "chapter_outline": co or ""}
    return {"chapters": [], "chapter_outline": ""}


@router.get("/api/projects/{name}/canon/check")
async def canon_check(name: str):
    """设定体检：只读，不花 token，不认模型。"""
    try:
        pname = safe_project_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    cp = PROJECTS_DIR / pname / "story" / "state" / "canon.json"
    if not cp.exists():
        raise HTTPException(404, "这本书还没有设定")
    canon = json.loads(cp.read_text(encoding="utf-8"))
    _proj = PROJECTS_DIR / pname
    _stats = incidents.stats(_proj)
    _raw = canon_consistency.check(canon)
    res = rulebook.annotate(_raw, _stats, _raw.get("era_kind"))
    _dec = rulebook.decide(res["errors"] + res["warnings"], _stats)
    res["brief"] = canon_consistency.brief(res)
    res["decision"] = {
        "can_start": _dec["can_start"],
        "auto_fix": [f["code"] for f in _dec["auto_fix"]],
        "auto_redo": [f["code"] for f in _dec["auto_redo"]],
        "must_ask": [f["code"] for f in _dec["must_ask"]],
        "warnings": [f["code"] for f in _dec["warnings"]],
    }
    res["incidents"] = _stats
    res["top"] = incidents.top(_proj, 3)
    return res


@router.get("/api/projects/{name}/incidents")
async def project_incidents(name: str, limit: int = 50):
    """事故台账：规则触发记录 + 汇总（复盘用）"""
    try:
        pname = safe_project_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _proj = PROJECTS_DIR / pname
    return {"stats": incidents.stats(_proj), "top": incidents.top(_proj, 3),
            "recent": incidents.read(_proj, limit)}


@router.post("/api/projects/{name}/canon/repair")
async def canon_repair(name: str):
    """一键修复：只做确定性修补，改前备份 canon.json。"""
    try:
        pname = safe_project_name(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    cp = PROJECTS_DIR / pname / "story" / "state" / "canon.json"
    if not cp.exists():
        raise HTTPException(404, "这本书还没有设定")
    canon = json.loads(cp.read_text(encoding="utf-8"))
    before = canon_consistency.check(canon)
    fixed = canon_consistency.repair(canon)
    if not fixed["changes"]:
        return {"status": "nothing_to_fix", "changes": [], "before": before}
    bak = cp.with_suffix(f".json.bak_{time.strftime('%Y%m%d_%H%M%S')}")
    _atomic_json(bak, canon)
    _atomic_json(cp, fixed["canon"])
    after = canon_consistency.check(fixed["canon"])
    _proj = PROJECTS_DIR / pname
    for _ch in fixed["changes"]:
        incidents.log(_proj, "AUTO_FIX", f"{_ch['field']}: {_ch['before']} → {_ch['after']}",
                      "fixed", rule=_ch.get("reason", ""))
    return {"status": "repaired", "changes": fixed["changes"],
            "backup": bak.name, "before": before, "after": after}
